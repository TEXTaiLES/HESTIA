import pytest


ARTEFACT_ID = 'artefact-123'
URL = f'/echoes/{ARTEFACT_ID}'


def _echoes_response(mocker, ok=True, status=201, payload=None):
    response = mocker.Mock(ok=ok, status_code=status, text='')
    response.json.return_value = payload if payload is not None else {'dtUri': 'https://echoes/dt/1'}
    return response


class TestPostRegister:
    # Checks that registering an unknown artefact returns 404 and never calls ECHOES.
    def test_returns_404_when_artefact_missing(self, client, auth_headers, mocker):
        mocker.patch('resources.echoes.get_artefact', return_value=None)
        echoes_call = mocker.patch('resources.echoes.requests.post')

        r = client.post(URL, headers=auth_headers)

        assert r.status_code == 404
        assert ARTEFACT_ID in r.get_json()['error']
        echoes_call.assert_not_called()

    # Checks that the artefact's real title and description are sent to ECHOES.
    def test_registers_with_title_and_description(self, client, auth_headers, mocker):
        mocker.patch(
            'resources.echoes.get_artefact',
            return_value={'id': ARTEFACT_ID, 'title': 'Linen tunic', 'description': 'Funerary textile'},
        )
        echoes_call = mocker.patch('resources.echoes.requests.post', return_value=_echoes_response(mocker))
        mocker.patch('resources.echoes.set_artefact_digital_twin_uri', return_value=True)

        r = client.post(URL, headers=auth_headers)

        assert r.status_code == 201
        params = echoes_call.call_args.kwargs['params']
        assert params['name'] == 'Linen tunic'
        assert params['description'] == 'Funerary textile'
        assert params['heritageEntityUri'].endswith(ARTEFACT_ID)

    # Checks that an artefact without a title is registered under its id, with an empty description.
    @pytest.mark.parametrize('artefact', [{'id': ARTEFACT_ID}, {'id': ARTEFACT_ID, 'title': None, 'description': None}])
    def test_falls_back_when_fields_empty(self, client, auth_headers, mocker, artefact):
        mocker.patch('resources.echoes.get_artefact', return_value=artefact)
        echoes_call = mocker.patch('resources.echoes.requests.post', return_value=_echoes_response(mocker))
        mocker.patch('resources.echoes.set_artefact_digital_twin_uri', return_value=True)

        client.post(URL, headers=auth_headers)

        params = echoes_call.call_args.kwargs['params']
        assert params['name'] == ARTEFACT_ID
        assert params['description'] == ''
