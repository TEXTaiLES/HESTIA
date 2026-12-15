import pytest

from resources import artefact_multispectral


ARTEFACT_ID = '1'
LIST_URL = f'/artefacts/{ARTEFACT_ID}/multispectral-images'
IMAGE_ID = '4376718f-2df0-5ac2-b574-fc5c2bca03a9'
ITEM_URL = f'{LIST_URL}/{IMAGE_ID}'


def _image(image_id=IMAGE_ID, view_label='top'):
    return {
        'image_id': image_id, 'view_label': view_label, 'filename': 'test.tif',
        'width': 256, 'height': 192, 'channel_count': 5,
    }


def _cursor(mocker, *, fetchall=None, fetchone=None, rowcount=0):
    """Patch get_db_connection and return the cursor every helper will use."""
    cursor = mocker.MagicMock(rowcount=rowcount)
    cursor.fetchall.return_value = fetchall or []
    cursor.fetchone.return_value = fetchone
    conn = mocker.patch('resources.artefact_multispectral.get_db_connection').return_value
    conn.cursor.return_value.__enter__.return_value = cursor
    return cursor


class TestAuth:
    @pytest.mark.parametrize('method, url', [('get', LIST_URL), ('put', ITEM_URL), ('delete', ITEM_URL)])
    def test_missing_header_returns_401(self, client, method, url):
        assert getattr(client, method)(url).status_code == 401

    def test_wrong_bearer_returns_401(self, client):
        assert client.get(LIST_URL, headers={'Authorization': 'Bearer wrong'}).status_code == 401


class TestList:
    # Checks that every linked image is returned, in the order the helper gives.
    def test_returns_linked_images(self, client, auth_headers, mocker):
        images = [_image(view_label='bottom'), _image('212a35f9-5536-46a5-855f-ab4e94e87b96', 'top')]
        spy = mocker.patch('resources.artefact_multispectral.list_artefact_images', return_value=images)

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json() == {'artefact_id': ARTEFACT_ID, 'images': images}
        spy.assert_called_once_with(1)

    # Checks that an artefact with no linked image gets an empty list, so THOTH hides the button.
    def test_returns_empty_list(self, client, auth_headers, mocker):
        mocker.patch('resources.artefact_multispectral.list_artefact_images', return_value=[])

        r = client.get(LIST_URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.get_json()['images'] == []

    # Checks that a non-integer artefact id is rejected before any database query.
    @pytest.mark.parametrize('bad_id', ['abc', '0', '-1', '01', '1.5'])
    def test_invalid_artefact_id_returns_400(self, client, auth_headers, mocker, bad_id):
        spy = mocker.patch('resources.artefact_multispectral.list_artefact_images')

        r = client.get(f'/artefacts/{bad_id}/multispectral-images', headers=auth_headers)

        assert r.status_code == 400
        spy.assert_not_called()

    # Checks that a database failure is reported as 500.
    def test_database_error_returns_500(self, client, auth_headers, mocker):
        mocker.patch('resources.artefact_multispectral.list_artefact_images', side_effect=RuntimeError('db down'))

        assert client.get(LIST_URL, headers=auth_headers).status_code == 500


class TestLink:
    @pytest.fixture()
    def artefact(self, mocker):
        return mocker.patch('resources.artefact_multispectral.get_artefact', return_value={'id': 1})

    # Checks that the image is linked with its trimmed view label.
    def test_links_image_with_label(self, client, auth_headers, mocker, artefact):
        spy = mocker.patch('resources.artefact_multispectral.link_image', return_value=_image())

        r = client.put(ITEM_URL, headers=auth_headers, json={'view_label': '  top  '})

        assert r.status_code == 200
        assert r.get_json() == {'artefact_id': ARTEFACT_ID, 'image': _image()}
        spy.assert_called_once_with(1, IMAGE_ID, 'top')
        artefact.assert_called_once_with('1', 'id')

    # Checks that a PUT without a body (or with an empty label) stores no label.
    @pytest.mark.parametrize('kwargs', [{}, {'json': {}}, {'json': {'view_label': '   '}}, {'json': {'view_label': None}}])
    def test_links_image_without_label(self, client, auth_headers, mocker, artefact, kwargs):
        spy = mocker.patch('resources.artefact_multispectral.link_image', return_value=_image(view_label=None))

        r = client.put(ITEM_URL, headers=auth_headers, **kwargs)

        assert r.status_code == 200
        spy.assert_called_once_with(1, IMAGE_ID, None)

    # Checks that the image id is normalised to lowercase.
    def test_normalises_image_id(self, client, auth_headers, mocker, artefact):
        spy = mocker.patch('resources.artefact_multispectral.link_image', return_value=_image())

        client.put(f'{LIST_URL}/{IMAGE_ID.upper()}', headers=auth_headers)

        assert spy.call_args.args[1] == IMAGE_ID

    @pytest.mark.parametrize('kwargs, message', [
        ({'json': {'view_label': 5}}, 'view_label must be a string'),
        ({'json': {'view_label': 'x' * 101}}, 'at most 100'),
        ({'json': ['top']}, 'JSON object'),
        ({'data': 'not json', 'content_type': 'application/json'}, 'valid JSON'),
    ])
    def test_invalid_body_returns_400(self, client, auth_headers, mocker, artefact, kwargs, message):
        spy = mocker.patch('resources.artefact_multispectral.link_image')

        r = client.put(ITEM_URL, headers=auth_headers, **kwargs)

        assert r.status_code == 400
        assert message in r.get_json()['error']
        spy.assert_not_called()

    def test_invalid_image_id_returns_400(self, client, auth_headers, artefact):
        assert client.put(f'{LIST_URL}/not-a-uuid', headers=auth_headers).status_code == 400

    # Checks that an artefact unknown to Directus is not linked.
    def test_unknown_artefact_returns_404(self, client, auth_headers, mocker):
        mocker.patch('resources.artefact_multispectral.get_artefact', return_value=None)
        spy = mocker.patch('resources.artefact_multispectral.link_image')

        r = client.put(ITEM_URL, headers=auth_headers)

        assert r.status_code == 404
        assert 'Artefact' in r.get_json()['error']
        spy.assert_not_called()

    def test_unknown_image_returns_404(self, client, auth_headers, mocker, artefact):
        mocker.patch('resources.artefact_multispectral.link_image', return_value=None)

        r = client.put(ITEM_URL, headers=auth_headers)

        assert r.status_code == 404
        assert IMAGE_ID in r.get_json()['error']


class TestUnlink:
    def test_unlinks_image(self, client, auth_headers, mocker):
        spy = mocker.patch('resources.artefact_multispectral.unlink_image', return_value=True)

        r = client.delete(ITEM_URL, headers=auth_headers)

        assert r.status_code == 204
        spy.assert_called_once_with(1, IMAGE_ID)

    # Checks that unlinking an image that belongs to another artefact (or none) is a 404.
    def test_image_not_linked_returns_404(self, client, auth_headers, mocker):
        mocker.patch('resources.artefact_multispectral.unlink_image', return_value=False)

        assert client.delete(ITEM_URL, headers=auth_headers).status_code == 404

    def test_invalid_ids_return_400(self, client, auth_headers):
        assert client.delete(f'/artefacts/x/multispectral-images/{IMAGE_ID}', headers=auth_headers).status_code == 400
        assert client.delete(f'{LIST_URL}/nope', headers=auth_headers).status_code == 400


class TestDatabaseHelpers:
    # Checks the list query filters by artefact and orders unlabelled images last.
    def test_list_queries_by_artefact(self, mocker):
        row = {**_image(), 'image_id': artefact_multispectral.uuid.UUID(IMAGE_ID)}
        cursor = _cursor(mocker, fetchall=[row])

        assert artefact_multispectral.list_artefact_images(1) == [_image()]
        sql, params = cursor.execute.call_args.args
        assert 'WHERE artefact_id = %s' in sql
        assert 'ORDER BY view_label NULLS LAST, created_at' in sql
        assert params == (1,)

    def test_link_returns_updated_row(self, mocker):
        cursor = _cursor(mocker, fetchone=_image())

        assert artefact_multispectral.link_image(1, IMAGE_ID, 'top') == _image()
        assert cursor.execute.call_args.args[1] == (1, 'top', IMAGE_ID)

    def test_link_returns_none_for_missing_image(self, mocker):
        _cursor(mocker, fetchone=None)

        assert artefact_multispectral.link_image(1, IMAGE_ID, None) is None

    # Checks that unlinking only touches an image linked to this artefact.
    @pytest.mark.parametrize('rowcount, expected', [(1, True), (0, False)])
    def test_unlink_scopes_to_artefact(self, mocker, rowcount, expected):
        cursor = _cursor(mocker, rowcount=rowcount)

        assert artefact_multispectral.unlink_image(1, IMAGE_ID) is expected
        sql, params = cursor.execute.call_args.args
        assert 'artefact_id = NULL' in sql and 'AND artefact_id = %s' in sql
        assert params == (IMAGE_ID, 1)
