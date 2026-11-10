"""
Checks every incoming sensor reading against its accepted range.

Reads the `sensor_readings` topic that POST /sensor-readings writes to, under
its own consumer group, so it sees each reading independently of the JDBC sink
and of whether anyone has the INDRA panel open. A reading outside a range in
`sensor_ranges` is stored in `sensor_alerts` with the limits in force, and
announced on `sensor_alert_raised`.

Each reading is judged on its own values, so readings arriving late or out of
order (e.g. a sensor uploading its buffer after an outage) are recorded against
their own timestamp and never affect alerts of other readings.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

from confluent_kafka import Consumer, TopicPartition
from confluent_kafka.schema_registry.avro import AvroDeserializer
from confluent_kafka.serialization import SerializationContext, MessageField

from services.database import get_db_connection
from services.messaging import (
    schema_registry_client,
    send_simple_message,
    TOPIC_SENSOR_READINGS,
    TOPIC_SENSOR_ALERT_RAISED,
)
from services.sensor_alerts import (
    parse_timestamp,
    fetch_ranges,
    find_breaches,
    insert_alert,
    alert_notification,
)

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Config
KAFKA_BROKER = os.environ.get('KAFKA_BROKER', 'kafka:29092')
GROUP_ID = 'sensor-alert-consumer'
# Where a brand-new consumer group starts. 'latest' checks readings from now on;
# 'earliest' also checks every reading still retained in the topic.
OFFSET_RESET = os.environ.get('SENSOR_ALERT_OFFSET_RESET', 'latest')
# A reading older than this when it arrives is flagged as backfill in the notification.
BACKFILL_AFTER = timedelta(minutes=int(os.environ.get('SENSOR_ALERT_BACKFILL_MINUTES', '15')))
RETRY_DELAY_MAX = 60


def handle_reading(reading: dict) -> int:
    """
    Stores an alert for each metric of `reading` outside its sensor's accepted range.

    Args:
        reading (dict): A deserialized sensor reading.

    Returns:
        int: Number of new alerts (re-processing a reading creates none).

    Raises:
        Exception: On database errors, so the caller can retry the reading.
    """
    sensor_id = reading.get('sensor_id')
    reading_timestamp = parse_timestamp(reading.get('timestamp'))
    if not sensor_id or not reading_timestamp:
        logger.warning(f"Skipping reading without sensor_id or valid timestamp: {reading}")
        return 0

    created = []
    conn = get_db_connection()
    try:
        with conn, conn.cursor() as cur:
            for breach in find_breaches(reading, fetch_ranges(cur, sensor_id)):
                is_new, row = insert_alert(
                    cur,
                    sensor_id,
                    reading_timestamp,
                    breach['metric'],
                    breach['value'],
                    breach['min_value'],
                    breach['max_value'],
                    # Same id format as POST /sensor-readings returns for the reading itself.
                    f"{sensor_id}_{reading.get('timestamp')}",
                )
                if is_new:
                    created.append(row)
    finally:
        conn.close()

    # Notify only after the commit above, so listeners can read the alert back.
    backfill = datetime.now(timezone.utc) - reading_timestamp > BACKFILL_AFTER
    for row in created:
        logger.info(
            f"Alert {row['alert_id']}: {sensor_id} {row['metric']}={row['value']} "
            f"at {row['reading_timestamp']}{' (backfill)' if backfill else ''}"
        )
        send_simple_message(
            TOPIC_SENSOR_ALERT_RAISED,
            row['alert_id'],
            alert_notification(row['alert_id'], sensor_id, row['metric'],
                               row['reading_timestamp'], backfill),
        )
    return len(created)


def run_consumer():
    """Main loop for consuming Kafka messages."""
    consumer = Consumer({
        'bootstrap.servers': KAFKA_BROKER,
        'group.id': GROUP_ID,
        'auto.offset.reset': OFFSET_RESET,
        # Offsets are committed only once a reading has been checked.
        'enable.auto.commit': False,
    })
    deserialize = AvroDeserializer(schema_registry_client)
    consumer.subscribe([TOPIC_SENSOR_READINGS])
    logger.info(f"Listening on {TOPIC_SENSOR_READINGS}...")

    retry_delay = 1
    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None: continue
            if msg.error():
                logger.error(f"Kafka Error: {msg.error()}")
                continue

            try:
                reading = deserialize(
                    msg.value(), SerializationContext(msg.topic(), MessageField.VALUE)
                )
            except Exception as e:
                # A message that can't be decoded never will be: skip it.
                logger.error(f"Undecodable message at offset {msg.offset()}: {e}")
                consumer.commit(message=msg, asynchronous=False)
                continue

            try:
                handle_reading(reading or {})
            except Exception as e:
                # Most likely Postgres is unavailable: rewind and try this reading
                # again, so no reading goes unchecked.
                logger.error(f"Processing Error (retrying in {retry_delay}s): {e}")
                consumer.seek(TopicPartition(msg.topic(), msg.partition(), msg.offset()))
                time.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, RETRY_DELAY_MAX)
                continue

            retry_delay = 1
            consumer.commit(message=msg, asynchronous=False)
    finally:
        consumer.close()

if __name__ == '__main__':
    run_consumer()
