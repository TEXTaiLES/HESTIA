from datetime import datetime, timedelta, timezone

import pytest

import sensor_alert_consumer as consumer
from services.sensor_alerts import find_breaches


SENSOR_ID = 'Teapot-Sensor-1'
RANGES = {'temperature': (16, 25), 'humidity': (40, 60), 'luminosity': (None, 200)}
ROW_DESCRIPTION = [
    ('alert_id',), ('reading_id',), ('sensor_id',), ('reading_timestamp',),
    ('metric',), ('value',), ('min_value',), ('max_value',),
]


def reading(**values):
    base = {
        'sensor_id': SENSOR_ID,
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'temperature': 20.0, 'humidity': 50.0, 'luminosity': 100.0,
    }
    base.update(values)
    return base


class TestFindBreaches:
    def test_in_range_reading_has_no_breaches(self):
        assert find_breaches(reading(), RANGES) == []

    # Bounds are inclusive: a value equal to a limit is accepted.
    def test_limits_are_inclusive(self):
        assert find_breaches(reading(temperature=25.0, humidity=40.0, luminosity=200.0), RANGES) == []

    def test_below_min_and_above_max(self):
        breaches = find_breaches(reading(temperature=15.5, humidity=71.3), RANGES)

        assert breaches == [
            {'metric': 'humidity', 'value': 71.3, 'min_value': 40, 'max_value': 60},
            {'metric': 'temperature', 'value': 15.5, 'min_value': 16, 'max_value': 25},
        ]

    def test_one_sided_range(self):
        assert [b['metric'] for b in find_breaches(reading(luminosity=250.0), RANGES)] == ['luminosity']

    # Optional fields are null in readings that don't carry them; they're skipped, not breaches.
    def test_missing_value_is_skipped(self):
        assert find_breaches(reading(luminosity=None), RANGES) == []

    def test_metric_without_range_is_not_checked(self):
        assert find_breaches(reading(uv_intensity=999.0), RANGES) == []


@pytest.fixture()
def db(mocker):
    """A mocked connection whose ranges query returns RANGES and whose inserts all succeed."""
    conn = mocker.MagicMock(name='pg_conn')
    conn.__enter__.return_value = conn
    conn.__exit__.return_value = False
    cur = mocker.MagicMock(name='pg_cursor')
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False
    cur.fetchall.return_value = [(m, lo, hi) for m, (lo, hi) in RANGES.items()]
    cur.description = ROW_DESCRIPTION
    conn.cursor.return_value = cur
    mocker.patch('sensor_alert_consumer.get_db_connection', return_value=conn)
    return conn, cur


@pytest.fixture()
def mock_kafka(mocker):
    return mocker.patch('sensor_alert_consumer.send_simple_message', return_value=True)


def stored_row(metric, value, timestamp):
    return ('alert-' + metric, f'{SENSOR_ID}_{timestamp}', SENSOR_ID, timestamp, metric, value, 40.0, 60.0)


class TestHandleReading:
    def test_in_range_reading_stores_nothing(self, db, mock_kafka):
        conn, cur = db

        assert consumer.handle_reading(reading()) == 0

        # Only the ranges lookup ran.
        assert cur.execute.call_count == 1
        assert 'FROM sensor_ranges' in cur.execute.call_args.args[0]
        conn.close.assert_called_once()
        mock_kafka.assert_not_called()

    def test_breach_is_stored_with_limits_and_notified(self, db, mock_kafka):
        _, cur = db
        r = reading(humidity=71.3)
        cur.fetchone.side_effect = [('alert-humidity',), stored_row('humidity', 71.3, r['timestamp'])]

        assert consumer.handle_reading(r) == 1

        insert_sql, params = cur.execute.call_args_list[1].args
        assert 'INSERT INTO sensor_alerts' in insert_sql
        assert params[1:] == (
            f"{SENSOR_ID}_{r['timestamp']}", SENSOR_ID, datetime.fromisoformat(r['timestamp']),
            'humidity', 71.3, 40, 60,
        )
        topic, key, notification = mock_kafka.call_args.args
        assert topic == 'sensor_alert_raised'
        assert key == 'alert-humidity'
        assert notification['backfill'] is False

    # Reprocessing a reading (e.g. after a restart) hits the unique key: no new alert, no notification.
    def test_already_recorded_breach_is_not_notified(self, db, mock_kafka):
        _, cur = db
        r = reading(humidity=71.3)
        cur.fetchone.side_effect = [None, stored_row('humidity', 71.3, r['timestamp'])]

        assert consumer.handle_reading(r) == 0
        mock_kafka.assert_not_called()

    # A reading uploaded long after it was taken is stored against its own timestamp, flagged as backfill.
    def test_late_reading_is_flagged_as_backfill(self, db, mock_kafka):
        _, cur = db
        old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        r = reading(timestamp=old, humidity=71.3)
        cur.fetchone.side_effect = [('alert-humidity',), stored_row('humidity', 71.3, old)]

        assert consumer.handle_reading(r) == 1

        assert cur.execute.call_args_list[1].args[1][3] == datetime.fromisoformat(old)
        assert mock_kafka.call_args.args[2]['backfill'] is True

    @pytest.mark.parametrize('bad', [{'sensor_id': None}, {'timestamp': 'yesterday'}])
    def test_reading_without_id_or_timestamp_is_skipped(self, db, mock_kafka, bad):
        _, cur = db

        assert consumer.handle_reading(reading(**bad)) == 0
        cur.execute.assert_not_called()

    # Database errors propagate so run_consumer rewinds and retries the reading.
    def test_db_error_propagates(self, mocker, mock_kafka):
        mocker.patch('sensor_alert_consumer.get_db_connection', side_effect=Exception('db down'))

        with pytest.raises(Exception, match='db down'):
            consumer.handle_reading(reading(humidity=71.3))
        mock_kafka.assert_not_called()
