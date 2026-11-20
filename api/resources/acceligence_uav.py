"""Acceligence UAV photo metadata.

One row per photo captured during a UAV mission, keyed by the drone-assigned
``photo_id``. Rows are written directly (not via a Kafka JDBC sink) so a
duplicate ``photo_id`` can be reported back to the caller as a 409.
"""

import logging
from contextlib import closing
from datetime import datetime, timezone

from flask import request
from psycopg2.extras import RealDictCursor
from resources.resource_base import BadRequest, ResourceBase
from services.database import get_db_connection
from services.messaging import (
    TOPIC_UAV_PHOTO_CREATED,
    send_simple_message,
)
from services.utils import fetch_one_dict

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = (
    'photo_id',
    'mission_id',
    'drone_id',
    'timestamp_utc',
    'file_name',
    'lat',
    'lon',
    'alt',
)
OPTIONAL_FIELDS = (
    'rel_alt',
    'roll',
    'pitch',
    'yaw',
    'gimbal_pitch',
    'gimbal_yaw',
    'groundspeed',
    'airspeed',
    'battery_remaining',
    'mission_seq',
)
FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

STRING_FIELDS = ('photo_id', 'mission_id', 'drone_id', 'file_name')
INT_FIELDS = ('battery_remaining', 'mission_seq')
FLOAT_FIELDS = tuple(
    f for f in FIELDS if f not in STRING_FIELDS + INT_FIELDS + ('timestamp_utc',)
)
RANGES = {
    'lat': (-90, 90),
    'lon': (-180, 180),
    'battery_remaining': (0, 100),
}


def _validate_photo(data) -> dict:
    """Return the full record (absent optional fields as None) or raise BadRequest."""
    if not isinstance(data, dict) or not data:
        raise BadRequest('No data provided')

    if unknown := sorted(set(data) - set(FIELDS)):
        raise BadRequest(f'Unknown fields: {unknown}')

    if missing := [f for f in REQUIRED_FIELDS if data.get(f) is None]:
        raise BadRequest(f'Missing required fields: {missing}')

    record = {f: data.get(f) for f in FIELDS}
    for field, value in record.items():
        if value is None:
            continue
        if field in STRING_FIELDS and (not isinstance(value, str) or not value.strip()):
            raise BadRequest(f"'{field}' must be a non-empty string")
        elif field in INT_FIELDS and (isinstance(value, bool) or not isinstance(value, int)):
            raise BadRequest(f"'{field}' must be an integer")
        elif field in FLOAT_FIELDS and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise BadRequest(f"'{field}' must be a number")
        if field in RANGES:
            low, high = RANGES[field]
            if not low <= value <= high:
                raise BadRequest(f"'{field}' must be between {low} and {high}")

    try:
        stamp = datetime.fromisoformat(record['timestamp_utc'])
    except (TypeError, ValueError):
        stamp = None
    if stamp is None or stamp.tzinfo is None:
        raise BadRequest("'timestamp_utc' must be an ISO 8601 timestamp with a timezone")

    return record


class UavPhotoResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'uav_photos'
    order_by = 'timestamp_utc ASC'

    def build_GET_conditions(self):
        conditions = []
        if mission_id := request.args.get('mission_id'):
            conditions.append(('mission_id', '=', mission_id))
        if drone_id := request.args.get('drone_id'):
            conditions.append(('drone_id', '=', drone_id))
        if start_date := request.args.get('start_date'):
            conditions.append(('timestamp_utc', '>=', start_date))
        if end_date := request.args.get('end_date'):
            conditions.append(('timestamp_utc', '<=', end_date))
        return conditions

    def post(self):
        try:
            record = _validate_photo(request.get_json(silent=True))
        except BadRequest as e:
            return {'error': str(e)}, 400

        photo_id = record['photo_id']
        sql = f"INSERT INTO uav_photos ({', '.join(FIELDS)})"
        sql += f" VALUES ({', '.join(['%s' for _ in FIELDS])})"
        sql += " ON CONFLICT (photo_id) DO NOTHING RETURNING *"
        conn = None
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, tuple(record[f] for f in FIELDS))
                row = fetch_one_dict(cur)
                # closing() only closes the connection; without an explicit commit
                # psycopg2 rolls the INSERT back on close.
                conn.commit()
            if row is None:
                return {'error': f'photo {photo_id} already exists'}, 409

            notification = {
                'photo_id': row['photo_id'],
                'mission_id': row['mission_id'],
                'event_type': TOPIC_UAV_PHOTO_CREATED,
                'event_timestamp': datetime.now(timezone.utc).isoformat(),
            }
            send_simple_message(TOPIC_UAV_PHOTO_CREATED, row['photo_id'], notification)

            return {
                'message': 'uav photo created',
                'photo_id': photo_id,
                'data': row,
            }, 201
        except Exception as e:
            logger.error(f'uav photo create failed: {e}')
            return {'error': 'Internal server error'}, 500


class UavPhotoItemResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'uav_photos'

    def get(self, photo_id):
        conn = None
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT * FROM uav_photos WHERE photo_id = %s", (photo_id,))
                row = fetch_one_dict(cur)
            if row is None:
                return {'error': f'photo {photo_id} not found'}, 404
            return row, 200
        except Exception as e:
            logger.error(f'uav photo fetch failed: {e}')
            return {'error': 'Internal server error'}, 500
