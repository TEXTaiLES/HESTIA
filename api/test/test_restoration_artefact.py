from datetime import datetime, timezone

import pytest
from psycopg2.extras import Json, RealDictCursor


RESOURCE_MODULE = 'resources.restoration_artefact'

LIST_URL = '/restoration-artefacts'
ITEM_URL = '/restoration-artefacts/{}'

ARTEFACT_ID = 'ra_0001'
USER_ID = 'user_42'

# Every column the resource writes, in the order the INSERT binds them.
FIELDS = (
    'restoration_artefact_id', 'title', 'created_by', 'primary_image', 'tool_version',
    'description', 'root_artefact_id', 'thumbnail_image', 'associated_media', 'restoration_results',
)
REQUIRED = ('restoration_artefact_id', 'title', 'created_by', 'primary_image')
JSON_FIELDS = ('primary_image', 'thumbnail_image', 'associated_media', 'restoration_results')


# Example payload following restoration_artifact_record.json.
def _record(**overrides):
    body = {
        'restoration_artefact_id': ARTEFACT_ID,
        'tool_version': 'TexRevAIve v0.1',
        'title': 'Tapestry fragment',
        'description': 'Faded corner',
        'created_by': USER_ID,
        'root_artefact_id': 'art_7',
        'primary_image': {'asset': 'ra/primary.png', 'width': 1024, 'height': 1024, 'mime_type': 'image/png'},
        'thumbnail_image': {'asset': 'ra/thumb.png', 'width': 512, 'height': 512, 'mime_type': 'image/png'},
        'associated_media': [{
            'media_id': 'm1', 'title': 'Mask', 'purpose': 'binary_mask', 'asset': 'ra/mask.png',
            'mime_type': 'image/png', 'width': 1024, 'height': 1024, 'source': 'uploaded',
            'created_at': '2026-12-01T10:00:00Z', 'created_by': USER_ID,
        }],
        'restoration_results': [{
            'result_id': 'r1', 'asset': 'ra/result.png',
            'model': {'mode': 'inpainting', 'name': 'sdxl', 'version': '1.0', 'target_size': 1024},
            'run_id': 'run1', 'candidate_index': 5, 'input_media_ids': ['m1'],
            'created_at': '2026-12-01T10:05:00Z', 'created_by': USER_ID,
            'parameters': {'prompt_1': 'restore', 'strength': 0.99, 'seed': 123},
        }],
    }
    body.update(overrides)
    return body


# Mocked restoration_artefacts row. POST and item GET use a RealDictCursor (dict
# rows); the list GET uses ResourceBase's default cursor (tuple rows).
ROW_COLS = FIELDS + ('created_at', 'updated_at')
ROW_DESC = [(c,) for c in ROW_COLS]
CREATED_AT = datetime(2026, 12, 1, 10, 10, tzinfo=timezone.utc)


def _row(**overrides):
    record = _record(**overrides)
    return {**{f: record[f] for f in FIELDS}, 'created_at': CREATED_AT, 'updated_at': CREATED_AT}


def _tuple_row(**overrides):
    row = _row(**overrides)
    return tuple(row[c] for c in ROW_COLS)


@pytest.fixture()
def mock_kafka(mocker):
    return mocker.patch('resources.restoration_artefact.send_simple_message', return_value=True)


class TestAuth:
    # Every endpoint rejects a request without a valid Authorization header.
    @pytest.mark.parametrize('method, url', [
        ('get', LIST_URL),
        ('post', LIST_URL),
        ('get', ITEM_URL.format(ARTEFACT_ID)),
    ])
    def test_missing_header_returns_401(self, client, method, url):
        r = getattr(client, method)(url, json=_record() if method == 'post' else None)
        assert r.status_code == 401

    def test_wrong_bearer_returns_401(self, client):
        r = client.get(LIST_URL, headers={'Authorization': 'Bearer wrong'})
        assert r.status_code == 401


class TestGetList:
    # Rows come back as a JSON list, with JSONB columns and datetimes serialized.
    def test_returns_rows_as_json_list(self, client, auth_headers, mock_db):
        mock_db(fetchall=[_tuple_row()], description=ROW_DESC)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        [record] = r.get_json()
        assert record['restoration_artefact_id'] == ARTEFACT_ID
        assert record['primary_image']['asset'] == 'ra/primary.png'
        assert record['restoration_results'][0]['parameters']['seed'] == 123
        assert record['created_at'] == CREATED_AT.isoformat()

    def test_empty_result_returns_empty_list(self, client, auth_headers, mock_db):
        mock_db(fetchall=[], description=ROW_DESC)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json() == []

    # Newest first, read from restoration_artefacts.
    def test_queries_table_newest_first(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(LIST_URL, headers=auth_headers)

        sql, _params = cur.execute.call_args.args
        assert 'FROM restoration_artefacts' in sql
        assert 'ORDER BY created_at DESC' in sql

    @pytest.mark.parametrize('param, value', [
        ('created_by', USER_ID),
        ('root_artefact_id', 'art_7'),
    ])
    def test_equality_filter_appended(self, client, auth_headers, mock_db, param, value):
        _, cur = mock_db(description=ROW_DESC)
        client.get(f'{LIST_URL}?{param}={value}', headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert f'AND {param} = %s' in sql
        assert value in params

    def test_applies_pagination(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(f'{LIST_URL}?page=3&per_page=10', headers=auth_headers)

        _sql, params = cur.execute.call_args.args
        assert params[-2:] == (10, 20)

    def test_db_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch('resources.resource_base.get_db_connection', side_effect=Exception('db down'))

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 500


class TestPostValidation:
    @pytest.mark.parametrize('body', [{}, [], 'not-an-object'])
    def test_empty_or_non_object_body_returns_400(self, client, auth_headers, mock_db, mock_kafka, body):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 400
        assert r.get_json() == {'error': 'No data provided'}
        cur.execute.assert_not_called()
        mock_kafka.assert_not_called()

    @pytest.mark.parametrize('missing', REQUIRED)
    @pytest.mark.parametrize('how', ['absent', 'null'])
    def test_missing_required_field_returns_400(self, client, auth_headers, mock_db, mock_kafka, missing, how):
        _, cur = mock_db()
        body = _record()
        if how == 'absent':
            del body[missing]
        else:
            body[missing] = None

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 400
        assert missing in r.get_json()['error']
        cur.execute.assert_not_called()

    # Optional fields may be left out; they are stored as NULL.
    def test_optional_fields_may_be_omitted(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)
        body = {k: v for k, v in _record().items() if k in REQUIRED}

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 201
        _sql, params = cur.execute.call_args.args
        assert params[FIELDS.index('thumbnail_image')] is None
        assert params[FIELDS.index('restoration_results')] is None

    # created_at / updated_at are server-managed, so they count as unknown.
    def test_unknown_field_returns_400(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_record(created_at='2026-12-01T10:00:00Z'))

        assert r.status_code == 400
        assert r.get_json() == {'error': "Unknown fields: ['created_at']"}
        cur.execute.assert_not_called()

    @pytest.mark.parametrize('field, value', [
        ('restoration_artefact_id', 42),
        ('title', '   '),
        ('description', ['x']),
        ('primary_image', 'ra/primary.png'),
        ('primary_image', {'width': 1024}),
        ('thumbnail_image', {'asset': 7}),
        ('associated_media', {'media_id': 'm1'}),
        ('restoration_results', ['r1']),
    ])
    def test_wrong_type_returns_400(self, client, auth_headers, mock_db, mock_kafka, field, value):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_record(**{field: value}))

        assert r.status_code == 400
        assert f"'{field}'" in r.get_json()['error']
        cur.execute.assert_not_called()

    # Empty media/result lists are valid (nothing generated yet).
    def test_empty_lists_accepted(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_record(associated_media=[], restoration_results=[]))

        assert r.status_code == 201


class TestPost:
    def test_happy_path_returns_201(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_record())

        assert r.status_code == 201
        body = r.get_json()
        assert body['message'] == 'restoration artefact created'
        assert body['restoration_artefact_id'] == ARTEFACT_ID
        assert body['data']['title'] == 'Tapestry fragment'
        assert body['data']['created_at'] == CREATED_AT.isoformat()

    def test_uses_real_dict_cursor(self, client, auth_headers, mock_db, mock_kafka):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_record())

        conn.cursor.assert_called_once_with(cursor_factory=RealDictCursor)

    # Every field is bound in order; nested objects are wrapped in Json for JSONB.
    def test_insert_binds_every_field_in_order(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)
        record = _record()

        client.post(LIST_URL, headers=auth_headers, json=record)

        sql, params = cur.execute.call_args.args
        assert sql.startswith(f"INSERT INTO restoration_artefacts ({', '.join(FIELDS)})")
        assert 'ON CONFLICT (restoration_artefact_id) DO NOTHING RETURNING *' in sql
        for field, value in zip(FIELDS, params):
            if field in JSON_FIELDS:
                assert isinstance(value, Json) and value.adapted == record[field]
            else:
                assert value == record[field]

    def test_insert_is_committed(self, client, auth_headers, mock_db, mock_kafka):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_record())

        conn.commit.assert_called_once()

    def test_duplicate_id_returns_409(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=None)

        r = client.post(LIST_URL, headers=auth_headers, json=_record())

        assert r.status_code == 409
        assert r.get_json() == {'error': f'restoration artefact {ARTEFACT_ID} already exists'}
        mock_kafka.assert_not_called()

    def test_notification_published_after_insert(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_record())

        topic, key, notification = mock_kafka.call_args.args
        assert topic == 'restoration_artefact_created'
        assert key == ARTEFACT_ID
        assert notification['created_by'] == USER_ID
        assert notification['event_type'] == 'restoration_artefact_created'

    def test_db_connection_closed(self, client, auth_headers, mock_db, mock_kafka):
        conn, cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_record())

        cur.__exit__.assert_called_once()
        conn.close.assert_called_once()

    def test_db_error_returns_500(self, client, auth_headers, mocker, mock_kafka):
        mocker.patch('resources.restoration_artefact.get_db_connection', side_effect=Exception('db down'))

        r = client.post(LIST_URL, headers=auth_headers, json=_record())

        assert r.status_code == 500
        assert r.get_json() == {'error': 'Internal server error'}
        mock_kafka.assert_not_called()


class TestItemGet:
    def test_found_returns_200(self, client, auth_headers, mock_db):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.get(ITEM_URL.format(ARTEFACT_ID), headers=auth_headers)

        assert r.status_code == 200
        body = r.get_json()
        assert body['restoration_artefact_id'] == ARTEFACT_ID
        assert body['associated_media'][0]['media_id'] == 'm1'

    def test_selects_by_id_with_real_dict_cursor(self, client, auth_headers, mock_db):
        conn, cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.get(ITEM_URL.format(ARTEFACT_ID), headers=auth_headers)

        conn.cursor.assert_called_once_with(cursor_factory=RealDictCursor)
        sql, params = cur.execute.call_args.args
        assert 'FROM restoration_artefacts WHERE restoration_artefact_id = %s' in sql
        assert params == (ARTEFACT_ID,)
        conn.close.assert_called_once()

    def test_not_found_returns_404(self, client, auth_headers, mock_db):
        mock_db(fetchone=None)

        r = client.get(ITEM_URL.format(ARTEFACT_ID), headers=auth_headers)

        assert r.status_code == 404
        assert r.get_json() == {'error': f'restoration artefact {ARTEFACT_ID} not found'}

    def test_db_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch('resources.restoration_artefact.get_db_connection', side_effect=Exception('db down'))

        r = client.get(ITEM_URL.format(ARTEFACT_ID), headers=auth_headers)

        assert r.status_code == 500
        assert r.get_json() == {'error': 'Internal server error'}
