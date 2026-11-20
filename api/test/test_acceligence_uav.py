from datetime import datetime, timezone

import pytest
from psycopg2.extras import RealDictCursor


RESOURCE_MODULE = 'resources.acceligence_uav'

LIST_URL = '/uav/photos'
ITEM_URL = '/uav/photos/{}'

PHOTO_ID = 'uav1_mission3_00042'
MISSION_ID = 'uav1_mission3'
DRONE_ID = 'uav_01'
FILE_NAME = 'uav_01_m3_00042.jpg'
TIMESTAMP = '2025-12-11T15:23:45.123Z'

# Every column the resource writes, in the order the INSERT binds them.
FIELDS = (
    'photo_id', 'mission_id', 'drone_id', 'timestamp_utc', 'file_name',
    'lat', 'lon', 'alt', 'rel_alt', 'roll', 'pitch', 'yaw', 'gimbal_pitch',
    'gimbal_yaw', 'groundspeed', 'airspeed', 'battery_remaining', 'mission_seq',
)


# The example payload from the Acceligence schema (acc_uav_schema.json).
def _photo(**overrides):
    body = {
        'photo_id': PHOTO_ID,
        'mission_id': MISSION_ID,
        'timestamp_utc': TIMESTAMP,
        'drone_id': DRONE_ID,
        'file_name': FILE_NAME,
        'lat': 38.0045477,
        'lon': 23.8565786,
        'alt': 205.31,
        'rel_alt': -1.26,
        'roll': -0.0381,
        'pitch': -0.0114,
        'yaw': 0.0354,
        'gimbal_pitch': 0.0,
        'gimbal_yaw': 2.03,
        'groundspeed': 0.5,
        'airspeed': 0.0,
        'battery_remaining': 96,
        'mission_seq': 3,
    }
    body.update(overrides)
    return body


# Column set for a mocked uav_photos row (RETURNING * / SELECT *). POST and the
# item GET run on a RealDictCursor, so their rows are dicts keyed by column. The
# list GET goes through ResourceBase's default cursor, so its rows are tuples in
# ROW_COLS order. The description is always set because rows_to_dicts treats a
# missing one as "no rows".
ROW_COLS = FIELDS + ('created_at',)
ROW_DESC = [(c,) for c in ROW_COLS]
CREATED_AT = datetime(2025, 12, 11, 15, 23, 46, tzinfo=timezone.utc)


def _row(**overrides):
    photo = _photo(**overrides)
    return {**{f: photo[f] for f in FIELDS}, 'created_at': CREATED_AT}


def _tuple_row(**overrides):
    row = _row(**overrides)
    return tuple(row[c] for c in ROW_COLS)


# Patches send_simple_message (the only Kafka helper this resource uses — no Avro).
@pytest.fixture()
def mock_kafka(mocker):
    return mocker.patch('resources.acceligence_uav.send_simple_message', return_value=True)


class TestAuth:
    # GET /uav/photos rejected without an Authorization header.
    def test_get_list_missing_header_returns_401(self, client):
        r = client.get(LIST_URL)
        assert r.status_code == 401

    # A bearer token that doesn't match the configured key is rejected.
    def test_get_list_wrong_bearer_returns_401(self, client):
        r = client.get(LIST_URL, headers={'Authorization': 'Bearer wrong'})
        assert r.status_code == 401

    # POST /uav/photos rejected without an Authorization header.
    def test_post_missing_header_returns_401(self, client):
        r = client.post(LIST_URL, json=_photo())
        assert r.status_code == 401

    # GET /uav/photos/<id> rejected without an Authorization header.
    def test_get_item_missing_header_returns_401(self, client):
        r = client.get(ITEM_URL.format(PHOTO_ID))
        assert r.status_code == 401


class TestGetList:
    # Tuple rows are zipped against the column names and returned as a JSON list.
    def test_returns_rows_as_json_list(self, client, auth_headers, mock_db):
        mock_db(fetchall=[_tuple_row()], description=ROW_DESC)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        [photo] = r.get_json()
        assert photo['photo_id'] == PHOTO_ID
        assert photo['lat'] == 38.0045477
        assert photo['battery_remaining'] == 96

    # datetime values are serialized with .isoformat().
    def test_serializes_datetime_columns(self, client, auth_headers, mock_db):
        mock_db(fetchall=[_tuple_row()], description=ROW_DESC)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.get_json()[0]['created_at'] == CREATED_AT.isoformat()

    # No rows returns an empty list with a 200.
    def test_empty_result_returns_empty_list(self, client, auth_headers, mock_db):
        mock_db(fetchall=[], description=ROW_DESC)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json() == []

    # The list reads from the uav_photos table.
    def test_queries_uav_photos_table(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(LIST_URL, headers=auth_headers)

        sql, _params = cur.execute.call_args.args
        assert 'FROM uav_photos' in sql

    # ?mission_id / ?drone_id append an equality filter and bind the value.
    @pytest.mark.parametrize('param, value', [
        ('mission_id', MISSION_ID),
        ('drone_id', DRONE_ID),
    ])
    def test_equality_filter_appended(self, client, auth_headers, mock_db, param, value):
        _, cur = mock_db(description=ROW_DESC)
        client.get(f'{LIST_URL}?{param}={value}', headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert f'AND {param} = %s' in sql
        assert value in params

    # ?start_date / ?end_date bound the capture time on timestamp_utc.
    @pytest.mark.parametrize('param, operator', [
        ('start_date', '>='),
        ('end_date', '<='),
    ])
    def test_date_filter_appended(self, client, auth_headers, mock_db, param, operator):
        _, cur = mock_db(description=ROW_DESC)
        client.get(f'{LIST_URL}?{param}=2025-12-11', headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert f'AND timestamp_utc {operator} %s' in sql
        assert '2025-12-11' in params

    # Photos come back in capture order, oldest first.
    def test_orders_by_timestamp_ascending(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(LIST_URL, headers=auth_headers)

        sql, _params = cur.execute.call_args.args
        assert 'ORDER BY timestamp_utc ASC' in sql

    # No page/per_page params → LIMIT 50 OFFSET 0 (defaults).
    def test_applies_default_pagination(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(LIST_URL, headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert 'LIMIT %s OFFSET %s' in sql
        assert params[-2:] == (50, 0)

    # page=3, per_page=10 → LIMIT 10 OFFSET 20.
    def test_applies_custom_pagination(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESC)
        client.get(f'{LIST_URL}?page=3&per_page=10', headers=auth_headers)

        _sql, params = cur.execute.call_args.args
        assert params[-2:] == (10, 20)

    # Non-integer pagination params are rejected before the query is built.
    @pytest.mark.parametrize('query', ['page=abc', 'per_page=abc'])
    def test_non_integer_pagination_returns_400(self, client, auth_headers, mock_db, query):
        _, cur = mock_db()

        r = client.get(f'{LIST_URL}?{query}', headers=auth_headers)

        assert r.status_code == 400
        assert r.get_json() == {'error': 'Page and per_page must be integers'}
        cur.execute.assert_not_called()

    # A DB connection failure is caught by the outer try and surfaces as a 500.
    def test_db_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch(
            'resources.resource_base.get_db_connection',
            side_effect=Exception('db down'),
        )
        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 500
        assert 'error' in r.get_json()


class TestPostValidation:
    # An empty or non-object body is rejected before the DB is touched.
    @pytest.mark.parametrize('body', [{}, [], 'not-an-object'])
    def test_empty_or_non_object_body_returns_400(self, client, auth_headers, mock_db, mock_kafka, body):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 400
        assert r.get_json() == {'error': 'No data provided'}
        cur.execute.assert_not_called()
        mock_kafka.assert_not_called()

    # Every required field is enforced, whether absent or explicitly null.
    @pytest.mark.parametrize('missing', [
        'photo_id', 'mission_id', 'drone_id', 'timestamp_utc', 'file_name', 'lat', 'lon', 'alt',
    ])
    @pytest.mark.parametrize('how', ['absent', 'null'])
    def test_missing_required_field_returns_400(self, client, auth_headers, mock_db, mock_kafka, missing, how):
        _, cur = mock_db()
        body = _photo()
        if how == 'absent':
            del body[missing]
        else:
            body[missing] = None

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 400
        assert missing in r.get_json()['error']
        cur.execute.assert_not_called()

    # Optional telemetry may be left out entirely; it is stored as NULL.
    def test_optional_fields_may_be_omitted(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)
        body = {k: v for k, v in _photo().items() if k in (
            'photo_id', 'mission_id', 'drone_id', 'timestamp_utc', 'file_name', 'lat', 'lon', 'alt',
        )}

        r = client.post(LIST_URL, headers=auth_headers, json=body)

        assert r.status_code == 201
        _sql, params = cur.execute.call_args.args
        assert params[FIELDS.index('battery_remaining')] is None
        assert params[FIELDS.index('mission_seq')] is None

    # Keys outside the schema are rejected rather than silently dropped.
    def test_unknown_field_returns_400(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(heading=12.0))

        assert r.status_code == 400
        assert r.get_json() == {'error': "Unknown fields: ['heading']"}
        cur.execute.assert_not_called()

    # Type checks: strings must be non-empty strings, numbers must be numeric (not
    # bools), and the integer fields reject floats.
    @pytest.mark.parametrize('field, value', [
        ('photo_id', 42),
        ('drone_id', '   '),
        ('lat', '38.0'),
        ('alt', True),
        ('yaw', 'north'),
        ('battery_remaining', 96.5),
        ('mission_seq', '3'),
    ])
    def test_wrong_type_returns_400(self, client, auth_headers, mock_db, mock_kafka, field, value):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(**{field: value}))

        assert r.status_code == 400
        assert f"'{field}'" in r.get_json()['error']
        cur.execute.assert_not_called()

    # Integer values are accepted for float columns (JSON doesn't distinguish 0 from 0.0).
    def test_int_accepted_for_float_field(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(alt=205))

        assert r.status_code == 201

    # Coordinates and battery percentage are range-checked.
    @pytest.mark.parametrize('field, value', [
        ('lat', 90.1),
        ('lat', -90.1),
        ('lon', 180.5),
        ('lon', -181),
        ('battery_remaining', 101),
        ('battery_remaining', -1),
    ])
    def test_out_of_range_returns_400(self, client, auth_headers, mock_db, mock_kafka, field, value):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(**{field: value}))

        assert r.status_code == 400
        assert 'must be between' in r.get_json()['error']
        cur.execute.assert_not_called()

    # Boundary values of each range are valid.
    @pytest.mark.parametrize('field, value', [
        ('lat', -90), ('lat', 90), ('lon', -180), ('lon', 180),
        ('battery_remaining', 0), ('battery_remaining', 100),
    ])
    def test_range_boundaries_accepted(self, client, auth_headers, mock_db, mock_kafka, field, value):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(**{field: value}))

        assert r.status_code == 201

    # timestamp_utc must parse as ISO 8601 and carry a timezone, so Postgres never
    # has to guess which zone a naive timestamp was in.
    @pytest.mark.parametrize('value', ['yesterday', '2025-12-11T15:23:45', 1765466625])
    def test_invalid_timestamp_returns_400(self, client, auth_headers, mock_db, mock_kafka, value):
        _, cur = mock_db()

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(timestamp_utc=value))

        assert r.status_code == 400
        assert r.get_json() == {
            'error': "'timestamp_utc' must be an ISO 8601 timestamp with a timezone"
        }
        cur.execute.assert_not_called()

    # Both the 'Z' suffix and an explicit offset are accepted.
    @pytest.mark.parametrize('value', [TIMESTAMP, '2025-12-11T17:23:45+02:00'])
    def test_valid_timestamp_formats_accepted(self, client, auth_headers, mock_db, mock_kafka, value):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_photo(timestamp_utc=value))

        assert r.status_code == 201


class TestPost:
    # A valid photo returns 201 with the id and the stored row.
    def test_happy_path_returns_201(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.post(LIST_URL, headers=auth_headers, json=_photo())

        assert r.status_code == 201
        body = r.get_json()
        assert body['message'] == 'uav photo created'
        assert body['photo_id'] == PHOTO_ID
        assert body['data']['mission_id'] == MISSION_ID
        assert body['data']['file_name'] == FILE_NAME
        assert body['data']['created_at'] == CREATED_AT.isoformat()

    # The INSERT ... RETURNING runs on a RealDictCursor.
    def test_uses_real_dict_cursor(self, client, auth_headers, mock_db, mock_kafka):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_photo())

        conn.cursor.assert_called_once_with(cursor_factory=RealDictCursor)

    # The INSERT names every schema field and binds the values in the same order.
    def test_insert_binds_every_field_in_order(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)
        photo = _photo()

        client.post(LIST_URL, headers=auth_headers, json=photo)

        sql, params = cur.execute.call_args.args
        assert sql.startswith(f"INSERT INTO uav_photos ({', '.join(FIELDS)})")
        assert params == tuple(photo[f] for f in FIELDS)

    # Duplicates are detected atomically with ON CONFLICT rather than a pre-check.
    def test_insert_uses_on_conflict_do_nothing(self, client, auth_headers, mock_db, mock_kafka):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_photo())

        sql, _params = cur.execute.call_args.args
        assert 'ON CONFLICT (photo_id) DO NOTHING RETURNING *' in sql

    # The INSERT is committed; closing the connection alone would roll it back.
    def test_insert_is_committed(self, client, auth_headers, mock_db, mock_kafka):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_photo())

        conn.commit.assert_called_once()

    # An existing photo_id → RETURNING yields nothing → 409, and no notification.
    def test_duplicate_photo_id_returns_409(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=None)

        r = client.post(LIST_URL, headers=auth_headers, json=_photo())

        assert r.status_code == 409
        assert r.get_json() == {'error': f'photo {PHOTO_ID} already exists'}
        mock_kafka.assert_not_called()

    # After the INSERT succeeds, a uav_photo_created notification fires keyed by photo_id.
    def test_notification_published_after_insert(self, client, auth_headers, mock_db, mock_kafka):
        mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_photo())

        topic, key, notification = mock_kafka.call_args.args
        assert topic == 'uav_photo_created'
        assert key == PHOTO_ID
        assert notification['photo_id'] == PHOTO_ID
        assert notification['mission_id'] == MISSION_ID
        assert notification['event_type'] == 'uav_photo_created'

    # The connection is released on the success path.
    def test_db_connection_closed(self, client, auth_headers, mock_db, mock_kafka):
        conn, cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.post(LIST_URL, headers=auth_headers, json=_photo())

        cur.__exit__.assert_called_once()
        conn.close.assert_called_once()

    # DB failure surfaces as a generic 500 and no notification is sent.
    def test_db_error_returns_500(self, client, auth_headers, mocker, mock_kafka):
        mocker.patch(
            'resources.acceligence_uav.get_db_connection',
            side_effect=Exception('db down'),
        )

        r = client.post(LIST_URL, headers=auth_headers, json=_photo())

        assert r.status_code == 500
        assert r.get_json() == {'error': 'Internal server error'}
        mock_kafka.assert_not_called()


class TestItemGet:
    # Existing photo returns 200 with the row.
    def test_found_returns_200(self, client, auth_headers, mock_db):
        mock_db(fetchone=_row(), description=ROW_DESC)

        r = client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        assert r.status_code == 200
        body = r.get_json()
        assert body['photo_id'] == PHOTO_ID
        assert body['drone_id'] == DRONE_ID
        assert body['created_at'] == CREATED_AT.isoformat()

    # The lookup runs on a RealDictCursor.
    def test_uses_real_dict_cursor(self, client, auth_headers, mock_db):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        conn.cursor.assert_called_once_with(cursor_factory=RealDictCursor)

    # The lookup binds the photo_id from the URL.
    def test_selects_by_photo_id(self, client, auth_headers, mock_db):
        _, cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert 'FROM uav_photos WHERE photo_id = %s' in sql
        assert params == (PHOTO_ID,)

    # Missing photo returns 404.
    def test_not_found_returns_404(self, client, auth_headers, mock_db):
        mock_db(fetchone=None)

        r = client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        assert r.status_code == 404
        assert r.get_json() == {'error': f'photo {PHOTO_ID} not found'}

    # The connection is released after the lookup.
    def test_db_connection_closed(self, client, auth_headers, mock_db):
        conn, _cur = mock_db(fetchone=_row(), description=ROW_DESC)

        client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        conn.close.assert_called_once()

    # DB failure surfaces as a generic 500.
    def test_db_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch(
            'resources.acceligence_uav.get_db_connection',
            side_effect=Exception('db down'),
        )

        r = client.get(ITEM_URL.format(PHOTO_ID), headers=auth_headers)

        assert r.status_code == 500
        assert r.get_json() == {'error': 'Internal server error'}
