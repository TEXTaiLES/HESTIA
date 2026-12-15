from resources import artefact_multispectral


ARTEFACT_ID = '1'
URL = f'/artefacts/{ARTEFACT_ID}/multispectral-image'
IMAGE_ID = '4376718f-2df0-5ac2-b574-fc5c2bca03a9'


def _artefact(mocker, value):
    return mocker.patch(
        'resources.artefact_multispectral.get_artefact',
        return_value=None if value is ... else {'id': 1, 'multispectral_image_id': value},
    )


def _existing(mocker, return_value):
    return mocker.patch(
        'resources.artefact_multispectral._existing_image_id',
        return_value=return_value,
    )


class TestAuth:
    def test_missing_header_returns_401(self, client):
        assert client.get(URL).status_code == 401

    def test_wrong_bearer_returns_401(self, client):
        assert client.get(URL, headers={'Authorization': 'Bearer wrong'}).status_code == 401


class TestGet:
    # Checks that a linked, existing image id is returned.
    def test_returns_linked_image(self, client, auth_headers, mocker):
        spy = _artefact(mocker, IMAGE_ID)
        _existing(mocker, IMAGE_ID)

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json() == {'artefact_id': ARTEFACT_ID, 'multispectral_image_id': IMAGE_ID}
        spy.assert_called_once_with(ARTEFACT_ID, 'id,multispectral_image_id')

    # Checks that an artefact without a linked image returns null without touching the database.
    def test_returns_null_when_field_empty(self, client, auth_headers, mocker):
        _artefact(mocker, None)
        existing = _existing(mocker, None)

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json()['multispectral_image_id'] is None
        existing.assert_not_called()

    # Checks that an id naming a missing image is reported as null, so THOTH hides the button.
    def test_returns_null_when_image_missing(self, client, auth_headers, mocker):
        _artefact(mocker, IMAGE_ID)
        _existing(mocker, None)

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json()['multispectral_image_id'] is None

    # Checks that a Directus failure (or a missing artefact) is reported as 502.
    def test_returns_502_when_directus_fails(self, client, auth_headers, mocker):
        _artefact(mocker, ...)

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 502
        assert ARTEFACT_ID in r.get_json()['error']


class TestExistingImageId:
    # Checks that a value that is not a UUID is rejected before any database query.
    def test_invalid_uuid_skips_database(self, mocker):
        db = mocker.patch('resources.artefact_multispectral.get_db_connection')

        assert artefact_multispectral._existing_image_id('not-a-uuid') is None
        db.assert_not_called()

    # Checks that the id is normalised to lowercase and returned when the row exists.
    def test_returns_normalised_id_when_row_exists(self, mocker):
        cursor = mocker.MagicMock()
        cursor.fetchone.return_value = (1,)
        conn = mocker.patch('resources.artefact_multispectral.get_db_connection').return_value
        conn.cursor.return_value.__enter__.return_value = cursor

        assert artefact_multispectral._existing_image_id(IMAGE_ID.upper()) == IMAGE_ID
        cursor.execute.assert_called_once()
        assert cursor.execute.call_args.args[1] == (IMAGE_ID,)

    # Checks that None is returned when no row has that id.
    def test_returns_none_when_row_missing(self, mocker):
        cursor = mocker.MagicMock()
        cursor.fetchone.return_value = None
        conn = mocker.patch('resources.artefact_multispectral.get_db_connection').return_value
        conn.cursor.return_value.__enter__.return_value = cursor

        assert artefact_multispectral._existing_image_id(IMAGE_ID) is None
