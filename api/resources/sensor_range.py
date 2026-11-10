from flask import request
import logging

from resources.resource_base import ResourceBase
from services.database import get_db_connection
from services.utils import fetch_one_dict
from services.sensor_alerts import RANGE_METRICS, is_number

logger = logging.getLogger(__name__)


class SensorRangeResource(ResourceBase):

    table = "sensor_ranges"
    order_by = "sensor_id, metric"
    # One row per sensor and metric, so the whole table fits in one page.
    per_page_default = 1000
    per_page_max = 1000

    def build_GET_conditions(self):
        conditions = []
        if sensor_id := request.args.get('sensor_id'):
            conditions.append(('sensor_id', '=', sensor_id))
        if metric := request.args.get('metric'):
            conditions.append(('metric', '=', metric))
        return conditions


class SensorRangeItemResource(ResourceBase):
    """The accepted range of one sensor and metric. Readings outside it raise an alert."""

    table = "sensor_ranges"

    def get(self, sensor_id, metric):
        conn = None
        try:
            with get_db_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM sensor_ranges WHERE sensor_id = %s AND metric = %s",
                    (sensor_id, metric)
                )
                row = fetch_one_dict(cur)
            if row is None:
                return {'error': 'No accepted range set for this sensor and metric'}, 404
            return row, 200
        except Exception as e:
            logger.error(f"sensor range fetch failed: {e}")
            return {'error': 'Internal server error'}, 500
        finally:
            if conn is not None:
                conn.close()

    def put(self, sensor_id, metric):
        """
        Creates or replaces the accepted range. Either bound may be null for a
        one-sided limit, but not both. Applies to readings received from now on.
        """
        if metric not in RANGE_METRICS:
            return {'error': f'metric must be one of: {list(RANGE_METRICS)}'}, 400

        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data:
            return {'error': 'No data provided'}, 400

        valid_keys = ['min_value', 'max_value']
        if not all([key in valid_keys for key in data.keys()]):
            return {'error': "Not all given keys are valid"}, 400

        min_value, max_value = data.get('min_value'), data.get('max_value')
        for name, bound in (('min_value', min_value), ('max_value', max_value)):
            if bound is not None and not is_number(bound):
                return {'error': f'{name} must be a number or null'}, 400
        if min_value is None and max_value is None:
            return {'error': 'At least one of min_value and max_value is required'}, 400
        if min_value is not None and max_value is not None and min_value > max_value:
            return {'error': 'min_value must not be greater than max_value'}, 400

        conn = None
        try:
            with get_db_connection() as conn, conn.cursor() as cur:
                # xmax = 0 only on a freshly inserted row, which tells create from update.
                cur.execute("""
                    INSERT INTO sensor_ranges (sensor_id, metric, min_value, max_value)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (sensor_id, metric) DO UPDATE
                    SET min_value = EXCLUDED.min_value,
                        max_value = EXCLUDED.max_value,
                        updated_at = now()
                    RETURNING (xmax = 0) AS created
                """, (sensor_id, metric, min_value, max_value))
                created = cur.fetchone()[0]

                cur.execute(
                    "SELECT * FROM sensor_ranges WHERE sensor_id = %s AND metric = %s",
                    (sensor_id, metric)
                )
                row = fetch_one_dict(cur)

            if created:
                return {'message': 'Range created', 'data': row}, 201
            return {'message': 'Range updated', 'data': row}, 200
        except Exception as e:
            logger.error(f"sensor range update failed: {e}")
            return {'error': 'Internal server error'}, 500
        finally:
            if conn is not None:
                conn.close()

    def delete(self, sensor_id, metric):
        """Removes the range, so this metric of this sensor is no longer checked."""
        conn = None
        try:
            with get_db_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM sensor_ranges WHERE sensor_id = %s AND metric = %s",
                    (sensor_id, metric)
                )
                deleted = cur.rowcount > 0
            if not deleted:
                return {'error': 'No accepted range set for this sensor and metric'}, 404
            return {'message': 'Range deleted'}, 200
        except Exception as e:
            logger.error(f"sensor range delete failed: {e}")
            return {'error': 'Internal server error'}, 500
        finally:
            if conn is not None:
                conn.close()
