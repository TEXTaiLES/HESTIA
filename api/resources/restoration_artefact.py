"""TexRevAIve restoration artefacts and their results.

Entries live in restoration_artefacts; each entry can have many rows in
restoration_results. Nested sub-objects (images, media, model, parameters) are
stored as JSONB.
"""

import logging
import uuid
from contextlib import closing
from datetime import datetime, timezone

from flask import request
from psycopg2.errors import ForeignKeyViolation
from psycopg2.extras import Json, RealDictCursor
from resources.resource_base import BadRequest, ResourceBase
from services.database import get_db_connection
from services.messaging import (
    TOPIC_RESTORATION_ARTEFACT_CREATED,
    TOPIC_RESTORATION_RESULT_CREATED,
    send_simple_message,
)
from services.utils import fetch_one_dict

logger = logging.getLogger(__name__)

# Field -> kind (also the INSERT column order). Ids are optional; missing ones get a uuid.
ARTEFACT_FIELDS = {
    'restoration_artefact_id': 'string',
    'title': 'string',
    'created_by': 'string',
    'primary_image': 'image',
    'tool_version': 'string',
    'description': 'string',
    'root_artefact_id': 'string',
    'thumbnail_image': 'image',
    'associated_media': 'object_list',
}
ARTEFACT_REQUIRED = ('title', 'created_by', 'primary_image')

RESULT_FIELDS = {
    'result_id': 'string',
    'asset': 'string',
    'model': 'object',
    'created_by': 'string',
    'run_id': 'string',
    'candidate_index': 'index',
    'input_media_ids': 'string_list',
    'parameters': 'object',
}
RESULT_REQUIRED = ('asset', 'model', 'created_by')

# Kind -> (check, error message). Kinds other than string/index are stored as JSONB.
CHECKS = {
    'string': (lambda v: isinstance(v, str) and v.strip(), 'must be a non-empty string'),
    'index': (lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0, 'must be a non-negative integer'),
    'image': (lambda v: isinstance(v, dict) and isinstance(v.get('asset'), str), "must be an object with an 'asset' string"),
    'object': (lambda v: isinstance(v, dict), 'must be an object'),
    'object_list': (lambda v: isinstance(v, list) and all(isinstance(i, dict) for i in v), 'must be a list of objects'),
    'string_list': (lambda v: isinstance(v, list) and all(isinstance(i, str) for i in v), 'must be a list of strings'),
}


def _validate(data, fields, required) -> dict:
    """Return the record ready to bind (absent fields as None, JSON wrapped) or raise BadRequest."""
    if not isinstance(data, dict) or not data:
        raise BadRequest('No data provided')

    if unknown := sorted(set(data) - set(fields)):
        raise BadRequest(f'Unknown fields: {unknown}')

    if missing := [f for f in required if data.get(f) is None]:
        raise BadRequest(f'Missing required fields: {missing}')

    record = {}
    for field, kind in fields.items():
        value = data.get(field)
        if value is not None:
            check, message = CHECKS[kind]
            if not check(value):
                raise BadRequest(f"'{field}' {message}")
            if kind not in ('string', 'index'):
                value = Json(value)
        record[field] = value
    return record


def _insert_sql(table, columns, conflict):
    sql = f"INSERT INTO {table} ({', '.join(columns)})"
    sql += f" VALUES ({', '.join(['%s' for _ in columns])})"
    return sql + f" ON CONFLICT ({conflict}) DO NOTHING RETURNING *"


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
            record = _validate(request.get_json(silent=True), ARTEFACT_FIELDS, ARTEFACT_REQUIRED)
        except BadRequest as e:
            return {'error': str(e)}, 400

        record['restoration_artefact_id'] = record['restoration_artefact_id'] or str(uuid.uuid4())
        artefact_id = record['restoration_artefact_id']
        sql = _insert_sql('restoration_artefacts', list(record), 'restoration_artefact_id')
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, tuple(record.values()))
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


class RestorationResultResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'restoration_results'
    order_by = 'created_at ASC'

    def build_GET_conditions(self):
        conditions = [('restoration_artefact_id', '=', request.view_args['artefact_id'])]
        if run_id := request.args.get('run_id'):
            conditions.append(('run_id', '=', run_id))
        return conditions

    def get(self, artefact_id):
        return super().get()

    def post(self, artefact_id):
        try:
            record = _validate(request.get_json(silent=True), RESULT_FIELDS, RESULT_REQUIRED)
        except BadRequest as e:
            return {'error': str(e)}, 400

        record['result_id'] = record['result_id'] or str(uuid.uuid4())
        result_id = record['result_id']
        record = {'restoration_artefact_id': artefact_id, **record}
        sql = _insert_sql('restoration_results', list(record), 'restoration_artefact_id, result_id')
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, tuple(record.values()))
                row = fetch_one_dict(cur)
                conn.commit()
            if row is None:
                return {'error': f'result {result_id} already exists for restoration artefact {artefact_id}'}, 409

            notification = {
                'restoration_artefact_id': artefact_id,
                'result_id': result_id,
                'event_type': TOPIC_RESTORATION_RESULT_CREATED,
                'event_timestamp': datetime.now(timezone.utc).isoformat(),
            }
            send_simple_message(TOPIC_RESTORATION_RESULT_CREATED, artefact_id, notification)

            return {
                'message': 'restoration result created',
                'result_id': result_id,
                'data': row,
            }, 201
        except ForeignKeyViolation:
            return {'error': f'restoration artefact {artefact_id} not found'}, 404
        except Exception as e:
            logger.error(f'restoration result create failed: {e}')
            return {'error': 'Internal server error'}, 500


class RestorationResultItemResource(ResourceBase):
    # NOTE: Missing avro_schema

    table = 'restoration_results'

    def get(self, artefact_id, result_id):
        try:
            with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    "SELECT * FROM restoration_results WHERE restoration_artefact_id = %s AND result_id = %s",
                    (artefact_id, result_id),
                )
                row = fetch_one_dict(cur)
            if row is None:
                return {'error': f'result {result_id} not found for restoration artefact {artefact_id}'}, 404
            return row, 200
        except Exception as e:
            logger.error(f'restoration result fetch failed: {e}')
            return {'error': 'Internal server error'}, 500
