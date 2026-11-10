import pytest


RESOURCE_MODULE = 'resources.sensor_range'

URL = '/sensor-ranges'
SENSOR_ID = 'Teapot-Sensor-1'
ITEM_URL = f'{URL}/{SENSOR_ID}/humidity'

ROW_DESCRIPTION = [('sensor_id',), ('metric',), ('min_value',), ('max_value',), ('updated_at',)]
STORED_ROW = (SENSOR_ID, 'humidity', 40.0, 60.0, '2026-01-01T00:00:00+00:00')


class TestAuth:
    # Every method is rejected without an Authorization header, before touching the DB.
    @pytest.mark.parametrize('method, url', [
        ('get', URL), ('get', ITEM_URL), ('put', ITEM_URL), ('delete', ITEM_URL),
    ])
    def test_missing_header_returns_401(self, client, method, url):
        r = getattr(client, method)(url, json={'min_value': 1})
        assert r.status_code == 401


class TestList:
    def test_returns_rows_as_json_list(self, client, auth_headers, mock_db):
        mock_db(fetchall=[STORED_ROW], description=ROW_DESCRIPTION)

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json() == [{
            'sensor_id': SENSOR_ID, 'metric': 'humidity', 'min_value': 40.0,
            'max_value': 60.0, 'updated_at': '2026-01-01T00:00:00+00:00',
        }]

    def test_filters_and_order(self, client, auth_headers, mock_db):
        _, cur = mock_db()
        client.get(f'{URL}?sensor_id={SENSOR_ID}&metric=humidity', headers=auth_headers)

        sql, params = cur.execute.call_args.args
        assert 'AND sensor_id = %s' in sql
        assert 'AND metric = %s' in sql
        assert 'ORDER BY sensor_id, metric' in sql
        assert params[:2] == (SENSOR_ID, 'humidity')

    # The whole table (sensors x metrics) fits in the default page.
    def test_default_page_size_is_1000(self, client, auth_headers, mock_db):
        _, cur = mock_db()
        client.get(URL, headers=auth_headers)

        _sql, params = cur.execute.call_args.args
        assert params[-2:] == (1000, 0)


class TestGetItem:
    def test_returns_row(self, client, auth_headers, mock_db):
        mock_db(fetchone=STORED_ROW, description=ROW_DESCRIPTION)

        r = client.get(ITEM_URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json()['max_value'] == 60.0

    def test_missing_returns_404(self, client, auth_headers, mock_db):
        mock_db(fetchone=None, description=ROW_DESCRIPTION)

        r = client.get(ITEM_URL, headers=auth_headers)

        assert r.status_code == 404


class TestPut:
    def test_new_range_returns_201(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESCRIPTION)
        cur.fetchone.side_effect = [(True,), STORED_ROW]

        r = client.put(ITEM_URL, headers=auth_headers, json={'min_value': 40, 'max_value': 60})

        assert r.status_code == 201
        assert r.get_json()['message'] == 'Range created'
        upsert_sql, upsert_params = cur.execute.call_args_list[0].args
        assert 'ON CONFLICT (sensor_id, metric) DO UPDATE' in upsert_sql
        assert upsert_params == (SENSOR_ID, 'humidity', 40, 60)

    def test_existing_range_returns_200(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESCRIPTION)
        cur.fetchone.side_effect = [(False,), STORED_ROW]

        r = client.put(ITEM_URL, headers=auth_headers, json={'min_value': 40, 'max_value': 60})

        assert r.status_code == 200
        assert r.get_json()['message'] == 'Range updated'

    # A one-sided limit (e.g. luminosity max only) is fine; the other bound is stored as NULL.
    def test_one_sided_range(self, client, auth_headers, mock_db):
        _, cur = mock_db(description=ROW_DESCRIPTION)
        cur.fetchone.side_effect = [(True,), STORED_ROW]

        r = client.put(f'{URL}/{SENSOR_ID}/luminosity', headers=auth_headers, json={'max_value': 200})

        assert r.status_code == 201
        assert cur.execute.call_args_list[0].args[1] == (SENSOR_ID, 'luminosity', None, 200)

    @pytest.mark.parametrize('body', [
        {},
        {'min_value': None, 'max_value': None},
        {'min_value': 'low'},
        {'max_value': True},
        {'min_value': 61, 'max_value': 60},
        {'max_value': 60, 'nonsense': 1},
    ])
    def test_invalid_body_returns_400(self, client, auth_headers, mock_db, body):
        _, cur = mock_db()

        r = client.put(ITEM_URL, headers=auth_headers, json=body)

        assert r.status_code == 400
        cur.execute.assert_not_called()

    def test_unknown_metric_returns_400(self, client, auth_headers, mock_db):
        _, cur = mock_db()

        r = client.put(f'{URL}/{SENSOR_ID}/teapot_level', headers=auth_headers, json={'max_value': 1})

        assert r.status_code == 400
        cur.execute.assert_not_called()

    def test_db_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch('resources.sensor_range.get_db_connection', side_effect=Exception('db down'))

        r = client.put(ITEM_URL, headers=auth_headers, json={'max_value': 60})

        assert r.status_code == 500


class TestDelete:
    def test_deletes_range(self, client, auth_headers, mock_db):
        _, cur = mock_db(rowcount=1)

        r = client.delete(ITEM_URL, headers=auth_headers)

        assert r.status_code == 200
        assert cur.execute.call_args.args[1] == (SENSOR_ID, 'humidity')

    def test_missing_returns_404(self, client, auth_headers, mock_db):
        mock_db(rowcount=0)

        r = client.delete(ITEM_URL, headers=auth_headers)

        assert r.status_code == 404
