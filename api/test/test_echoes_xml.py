from xml.etree import ElementTree as ET

import pytest

from services import echoes_xml
from services.echoes_xml import ARTEFACT_FIELDS, artefact_uri, build_artefacts_xml, load_artefact_xml


ARTEFACT_ID = '0b7c1f2e-1111-4a3b-9c55-123456789abc'


def _parse(xml: str) -> ET.Element:
    return ET.fromstring(xml.encode('utf-8'))


class TestBuildArtefactsXml:
    # Checks that each artefact carries its id and the same URI that is registered with ECHOES.
    def test_artefact_has_id_and_registered_uri(self):
        root = _parse(build_artefacts_xml([{'id': ARTEFACT_ID, 'title': 'Linen tunic'}]))

        artefact = root.find('artefact')
        assert root.tag == 'artefacts'
        assert artefact.get('id') == ARTEFACT_ID
        assert artefact.get('uri') == f'https://textailes.athenarc.gr/archive/artefacts/{ARTEFACT_ID}'
        assert artefact.get('uri') == artefact_uri(ARTEFACT_ID)
        assert artefact.findtext('title') == 'Linen tunic'

    # Checks that fields land in their section, nested sections included, and renamed fields use the new name.
    def test_fields_are_grouped_into_sections(self):
        root = _parse(build_artefacts_xml([{
            'id': ARTEFACT_ID,
            'owner': 'Museum',
            'accession_number': 'AN-1',
            'yes_no': True,
            'material_pr_structure': 'linen',
        }]))

        artefact = root.find('artefact')
        assert artefact.findtext('heritage_asset/owner') == 'Museum'
        assert artefact.findtext('conservation/identification/accession_number') == 'AN-1'
        assert artefact.findtext('conservation/interventive_conservation/conservation_performed') == 'true'
        assert artefact.findtext('documentation/primary_structure/material_pr_structure') == 'linen'

    # Checks that empty values and sections with nothing in them are left out.
    @pytest.mark.parametrize('empty', [None, '', '   ', [], {}])
    def test_empty_values_and_sections_are_omitted(self, empty):
        root = _parse(build_artefacts_xml([{'id': ARTEFACT_ID, 'title': empty, 'owner': empty}]))

        artefact = root.find('artefact')
        assert artefact.find('title') is None
        assert artefact.find('heritage_asset') is None
        assert list(artefact) == []

    # Checks that a list becomes one element per item, so the mapping can iterate over them.
    def test_list_values_repeat_the_element(self):
        root = _parse(build_artefacts_xml([{'id': ARTEFACT_ID, 'keywords': ['linen', '', 'funerary']}]))

        assert [k.text for k in root.findall('artefact/heritage_asset/keywords')] == ['linen', 'funerary']

    # Checks that the 3D model file id becomes a public archive asset URL.
    def test_model_url_built_from_gltf_file(self):
        root = _parse(build_artefacts_xml([{'id': ARTEFACT_ID, 'gltf_file': 'file-1'}]))

        assert root.findtext('artefact/model_url') == 'https://textailes.athenarc.gr/archive/assets/file-1'

    # Checks that markup characters in values are escaped rather than breaking the XML.
    def test_special_characters_are_escaped(self):
        xml = build_artefacts_xml([{'id': ARTEFACT_ID, 'description': 'warp < weft & "tabby"'}])

        assert _parse(xml).findtext('artefact/heritage_asset/description') == 'warp < weft & "tabby"'

    # Checks that several artefacts go into one document.
    def test_several_artefacts(self):
        root = _parse(build_artefacts_xml([{'id': 'a'}, {'id': 'b'}]))

        assert [a.get('id') for a in root.findall('artefact')] == ['a', 'b']

    # Checks that an artefact without an id is rejected.
    def test_missing_id_raises(self):
        with pytest.raises(ValueError):
            build_artefacts_xml([{'title': 'No id'}])


class TestLoadArtefactXml:
    # Checks that the Directus query asks for every field the XML uses.
    def test_requests_all_fields(self, mocker):
        spy = mocker.patch.object(echoes_xml, 'get_artefact', return_value={'id': ARTEFACT_ID})

        load_artefact_xml(ARTEFACT_ID)

        requested = spy.call_args.args[1].split(',')
        assert set(requested) == set(ARTEFACT_FIELDS)
        assert {'id', 'title', 'gltf_file', 'yes_no', 'decoration_thread_specific'} <= set(requested)

    # Checks that a missing artefact gives None.
    def test_returns_none_when_missing(self, mocker):
        mocker.patch.object(echoes_xml, 'get_artefact', return_value=None)

        assert load_artefact_xml(ARTEFACT_ID) is None
