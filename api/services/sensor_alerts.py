"""Accepted-range checks for INDRA sensor readings.

Shared by POST /sensor-alerts and sensor_alert_consumer.py, so an alert is stored the same way whichever of them raises it.
"""
import uuid
from datetime import datetime, timezone

from services.utils import fetch_one_dict

RANGE_METRICS = (
    'temperature',
    'humidity',
    'uv_intensity',
    'luminosity',
    'atmospheric_pressure',
    'elevation',
)

def parse_timestamp(raw):
    """ISO-8601 string for aware datetime (naive values are taken as UTC), or None."""
    if isinstance(raw, datetime):
        parsed = raw
    else:
        try:
            parsed = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def fetch_ranges(cur, sensor_id):
    """Accepted ranges of one sensor as {metric: (min_value, max_value)}."""
    cur.execute(
        "SELECT metric, min_value, max_value FROM sensor_ranges WHERE sensor_id = %s",
        (sensor_id,)
    )
    return {metric: (min_value, max_value) for metric, min_value, max_value in cur.fetchall()}


def find_breaches(reading, ranges):
    """
    Compares one reading with its sensor's accepted ranges.

    Args:
        reading (dict): A sensor reading, as posted to /sensor-readings.
        ranges (dict): {metric: (min_value, max_value)}, either bound may be None.

    Returns:
        list[dict]: One {metric, value, min_value, max_value} per metric outside its range.
    """
    breaches = []
    for metric, (min_value, max_value) in sorted(ranges.items()):
        value = reading.get(metric)
        if not is_number(value):
            continue
        if (min_value is not None and value < min_value) or \
           (max_value is not None and value > max_value):
            breaches.append({
                'metric': metric,
                'value': value,
                'min_value': min_value,
                'max_value': max_value,
            })
    return breaches


def insert_alert(cur, sensor_id, reading_timestamp, metric, value,
                 min_value=None, max_value=None, reading_id=None):
    """
    Stores one alert, with the limits in force when it was raised.
    One alert per (sensor_id, reading_timestamp, metric): inserting it again is a no-op.

    Returns:
        tuple[bool, dict]: Whether a new row was created, and the stored row.
    """
    cur.execute("""
        INSERT INTO sensor_alerts
            (alert_id, reading_id, sensor_id, reading_timestamp,
             metric, value, min_value, max_value)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (sensor_id, reading_timestamp, metric) DO NOTHING
        RETURNING alert_id
    """, (
        str(uuid.uuid4()),
        reading_id,
        sensor_id,
        reading_timestamp,
        metric,
        value,
        min_value,
        max_value,
    ))
    created = cur.fetchone() is not None

    cur.execute("""
        SELECT * FROM sensor_alerts
        WHERE sensor_id = %s AND reading_timestamp = %s AND metric = %s
    """, (sensor_id, reading_timestamp, metric))
    return created, fetch_one_dict(cur)


def alert_notification(alert_id, sensor_id, metric, reading_timestamp, backfill=False):
    """
    Payload of the sensor_alert_raised Kafka message.

    `backfill` marks an alert raised for a reading that arrived well after it
    was taken (e.g. a sensor uploading its buffer after an outage), so listeners
    can record it without treating it as a current condition.
    """
    if isinstance(reading_timestamp, datetime):
        reading_timestamp = reading_timestamp.isoformat()
    return {
        "alert_id": alert_id,
        "sensor_id": sensor_id,
        "metric": metric,
        "reading_timestamp": reading_timestamp,
        "backfill": backfill,
        "event_type": "sensor_alert_raised",
        "event_timestamp": datetime.now(timezone.utc).isoformat()
    }
