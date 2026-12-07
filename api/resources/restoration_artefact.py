"""TexRevAIve restoration artefact records.

One row per restoration artefact. Image, media and result sub-objects are stored
as JSONB, since result parameters vary between restoration runs.
"""

import logging
from contextlib import closing
from datetime import datetime, timezone

from flask import request
from psycopg2.extras import Json, RealDictCursor
from resources.resource_base import BadRequest, ResourceBase
from services.database import get_db_connection
from services.messaging import (
    TOPIC_RESTORATION_ARTEFACT_CREATED,
    send_simple_message,
)
from services.utils import fetch_one_dict

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ('restoration_artefact_id', 'title', 'created_by', 'primary_image')
OPTIONAL_FIELDS = (
    'tool_version',
    'description',
    'root_artefact_id',
    'thumbnail_image',
    'associated_media',
    'restoration_results',
)
FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

STRING_FIELDS = ('restoration_artefact_id', 'title', 'created_by', 'tool_version', 'description', 'root_artefact_id')
IMAGE_FIELDS = ('primary_image', 'thumbnail_image')
LIST_FIELDS = ('associated_media', 'restoration_results')


def _validate_record(data) -> dict:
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
        elif field in IMAGE_FIELDS and (not isinstance(value, dict) or not isinstance(value.get('asset'), str)):
            raise BadRequest(f"'{field}' must be an object with an 'asset' string")
        elif field in LIST_FIELDS and (not isinstance(value, list) or not all(isinstance(v, dict) for v in value)):
            raise BadRequest(f"'{field}' must be a list of objects")

    return record


class RestorationArtefactResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'restoration_artefacts'
    order_by = 'created_at DESC'

    def build_GET_conditions(self):
        conditions = []
        if created_by := request.args.get('created_by'):
            conditions.append(('created_by', '=', created_by))
        if root_artefact_id := request.args.get('root_artefact_id'):
            conditions.append(('root_artefact_id', '=', root_artefact_id))
        return conditions

    def post(self):
        try:
            record = _validate_record(request.get_json(silent=True))
        except BadRequest as e:
            return {'error': str(e)}, 400

        artefact_id = record['restoration_artefact_id']
        values = tuple(
            Json(record[f]) if f in IMAGE_FIELDS + LIST_FIELDS and record[f] is not None else record[f]
            for f in FIELDS
        )
        sql = f"INSERT INTO restoration_artefacts ({', '.join(FIELDS)})"
        sql += f" VALUES ({', '.join(['%s' for _ in FIELDS])})"
        sql += " ON CONFLICT (restoration_artefact_id) DO NOTHING RETURNING *"
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, values)
                row = fetch_one_dict(cur)
                conn.commit()
            if row is None:
                return {'error': f'restoration artefact {artefact_id} already exists'}, 409

            notification = {
                'restoration_artefact_id': artefact_id,
                'created_by': row['created_by'],
                'event_type': TOPIC_RESTORATION_ARTEFACT_CREATED,
                'event_timestamp': datetime.now(timezone.utc).isoformat(),
            }
            send_simple_message(TOPIC_RESTORATION_ARTEFACT_CREATED, artefact_id, notification)

            return {
                'message': 'restoration artefact created',
                'restoration_artefact_id': artefact_id,
                'data': row,
            }, 201
        except Exception as e:
            logger.error(f'restoration artefact create failed: {e}')
            return {'error': 'Internal server error'}, 500


class RestorationArtefactItemResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'restoration_artefacts'

    def get(self, artefact_id):
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    "SELECT * FROM restoration_artefacts WHERE restoration_artefact_id = %s",
                    (artefact_id,),
                )
                row = fetch_one_dict(cur)
            if row is None:
                return {'error': f'restoration artefact {artefact_id} not found'}, 404
            return row, 200
        except Exception as e:
            logger.error(f'restoration artefact fetch failed: {e}')
            return {'error': 'Internal server error'}, 500
