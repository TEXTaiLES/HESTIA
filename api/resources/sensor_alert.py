from flask import request
import logging

from resources.resource_base import ResourceBase
from services.database import get_db_connection
from services.utils import rows_to_dicts
from services.messaging import send_simple_message, TOPIC_SENSOR_ALERT_RAISED
from services.sensor_alerts import parse_timestamp, is_number, insert_alert, alert_notification

logger = logging.getLogger(__name__)


class SensorAlertResource(ResourceBase):
    table = "sensor_alerts"
    order_by = "reading_timestamp DESC"

    def build_GET_conditions(self):
        conditions = []
        if sensor_id := request.args.get('sensor_id'):
            conditions.append(('sensor_id', '=', sensor_id))
        if metric := request.args.get('metric'):
            conditions.append(('metric', '=', metric))
        if start_date := request.args.get('start_date'):
            conditions.append(('reading_timestamp', '>=', start_date))
        if end_date := request.args.get('end_date'):
            conditions.append(('reading_timestamp', '<=', end_date))
        return conditions

    def post(self):
        data = request.get_json(silent=True)
        if not data:
            return {'error': 'No data provided'}, 400

        # Validate
        required_fields = ['sensor_id', 'timestamp', 'metric', 'value']
        if not all(k in data for k in required_fields):
            return {
                'error': f'Missing required fields. Must include: {required_fields}'
            }, 400

        valid_keys = required_fields + ['reading_id', 'min_value', 'max_value']
        if not all([key in valid_keys for key in data.keys()]):
            return {'error': "Not all given keys are valid"}, 400

        if not (reading_timestamp := parse_timestamp(data['timestamp'])):
            return {'error': 'timestamp must be an ISO-8601 date-time'}, 400
        if not is_number(data['value']):
            return {'error': 'value must be a number'}, 400
        for bound in ('min_value', 'max_value'):
            if data.get(bound) is not None and not is_number(data[bound]):
                return {'error': f'{bound} must be a number or null'}, 400

        # Same id format as POST /sensor-readings returns for the reading itself.
        reading_id = data.get('reading_id') or f"{data['sensor_id']}_{data['timestamp']}"

        conn = None
        try:
            with get_db_connection() as conn, conn.cursor() as cur:
                created, row = insert_alert(
                    cur,
                    data['sensor_id'],
                    reading_timestamp,
                    data['metric'],
                    data['value'],
                    data.get('min_value'),
                    data.get('max_value'),
                    reading_id,
                )

            if not created:
                return {'message': 'Alert already recorded',
                        'id': row['alert_id'] if row else None, 'data': row}, 200

            # Notify Listeners via Kafka
            notification = alert_notification(
                row['alert_id'], data['sensor_id'], data['metric'], reading_timestamp
            )
            send_simple_message(TOPIC_SENSOR_ALERT_RAISED, row['alert_id'], notification)

            return {'message': 'Alert recorded', 'id': row['alert_id'], 'data': row}, 201
        except Exception as e:
            logger.error(f"sensor alert create failed: {e}")
            return {'error': 'Internal server error'}, 500
        finally:
            if conn is not None:
                conn.close()


class SensorAlertSummaryResource(ResourceBase):
    """
    One row per sensor and metric with alerts in the period: the latest alert,
    plus how many there were and when the first one was. Readings are checked
    one by one, so a lasting breach produces an alert per reading; this gives
    the panel the overview without paging through all of them.
    """

    table = "sensor_alerts"

    def get(self):
        conditions, params = [], []
        if sensor_id := request.args.get('sensor_id'):
            conditions.append("sensor_id = %s")
            params.append(sensor_id)
        for arg, operator in (('start_date', '>='), ('end_date', '<=')):
            if raw := request.args.get(arg):
                if not parse_timestamp(raw):
                    return {'error': f'{arg} must be an ISO-8601 date-time'}, 400
                conditions.append(f"reading_timestamp {operator} %s")
                params.append(raw)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        conn = None
        try:
            with get_db_connection() as conn, conn.cursor() as cur:
                # Window functions run before DISTINCT ON, so the counts cover every
                # alert of the group while only its newest row is kept.
                cur.execute(f"""
                    SELECT DISTINCT ON (sensor_id, metric) *,
                        count(*) OVER w AS count,
                        min(reading_timestamp) OVER w AS first_reading_timestamp
                    FROM sensor_alerts
                    {where}
                    WINDOW w AS (PARTITION BY sensor_id, metric)
                    ORDER BY sensor_id, metric, reading_timestamp DESC
                """, tuple(params))
                rows = rows_to_dicts(cur)
            rows.sort(key=lambda row: row['reading_timestamp'], reverse=True)
            return rows, 200
        except Exception as e:
            logger.error(f"sensor alert summary failed: {e}")
            return {'error': 'Internal server error'}, 500
        finally:
            if conn is not None:
                conn.close()
