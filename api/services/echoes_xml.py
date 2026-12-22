"""Build the TEXTaiLES XML that the X3ML engine maps to HDTO RDF."""
from __future__ import annotations

import sys
from typing import Any
from xml.etree import ElementTree as ET

from services.directus import get_artefact


ARCHIVE_BASE_URL = "https://textailes.athenarc.gr/archive"
ARTEFACT_BASE_URI = f"{ARCHIVE_BASE_URL}/artefacts/"

# XML layout. Uses the Directus field name as the element name.
ARTEFACT_SECTIONS: list[tuple[str, list]] = [
    ("heritage_asset", [
        "description", "date_timespan", "dimensions", "owner", "textile_category",
        "keywords", "inventory_number", "origin",
    ]),
    ("digital_asset", [
        "digitization_methods", "digitization_actor", "resolution",
    ]),
    ("conservation", [
        ("identification", [
            "accession_number", "reference_name_number", "material_analyzed",
        ]),
        ("condition", [
            "object_status", "condition_assessment", "state_of_preservation", "type_of_preservation",
        ]),
        ("preventive_conservation", [
            "temperature", "humidity", "type_of_container", "mount", "result",
        ]),
        ("interventive_conservation", [
            ("conservation_performed", "yes_no"), "conservation_date", "cleaning",
            "introduction_of_foreign_material", "specific_foreign_material_introduce",
        ]),
    ]),
    ("analysis", [
        ("identification", [
            "material_analyzed_analysis",
        ]),
        ("non_destructive_analysis", [
            "method_of_analysis", "type_of_instrument", "aim", "result_analysis",
        ]),
        ("destructive_analysis", [
            "sample_material", "area_of_sample_on_object", "size_of_samples", "sample_weight",
            "method_of_destructive_analysis", "type_of_destructive_instrument",
            "aim_destructive", "result_destructive",
        ]),
    ]),
    ("documentation", [
        ("identification", [
            "current_location_doc", "external_link_doc", "origin_doc", "location_doc", "provenance_doc",
            "belongs_to_a_group_doc", "belongs_to_a_subgroup", "documented_by", "date_of_upload_doc",
            "type_of_object_doc", "specific_type_of_object", "maximum_dimensions_doc", "date_period_doc",
            "publication_doc",
        ]),
        ("primary_structure", [
            "material_pr_structure", "type_of_weave_pr_structure", "type_of_weave_specification_pr_structure",
            "weave_count_pr_structure",
            "thread_diameter_pr_structure", "thread_ply_pr_structure", "thread_twist_pr_structure",
            "twist_angle_pr_structure", "twist_method_pr_structure",
            "thread_diameter_pr_structure_b", "thread_ply_pr_structure_b", "thread_twist_pr_structure_b",
            "twist_angle_pr_structure_b", "twist_method_pr_structure_b",
        ]),
        ("decoration", [
            "type_of_decoration", "decorations_specifics", "decoration_material",
            "decoration_thread_diameter", "decoration_thread_specific",
        ]),
    ]),
]


def _iter_fields(entries: list) -> list[str]:
    """Return every Directus field named in a section list (DFS)."""
    fields: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            fields.append(entry)
        elif isinstance(entry[1], list):
            fields.extend(_iter_fields(entry[1]))
        else:
            fields.append(entry[1])
    return fields


ARTEFACT_FIELDS: list[str] = ["id", "title", "gltf_file"] + _iter_fields(
    [(name, children) for name, children in ARTEFACT_SECTIONS]
)


def artefact_uri(artefact_id: str) -> str:
    """Return the heritage entity URI of an artefact, as registered with ECHOES."""
    return f"{ARTEFACT_BASE_URI}{artefact_id}"


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict)):
        return not value
    return False


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def _add_value(parent: ET.Element, name: str, value: Any) -> None:
    """Add `value` under `parent`: one element per list item, nested elements for dicts."""
    if _is_empty(value):
        return
    if isinstance(value, list):
        for item in value:
            _add_value(parent, name, item)
        return
    element = ET.SubElement(parent, name)
    if isinstance(value, dict):
        for key, child in value.items():
            _add_value(element, str(key), child)
        if not len(element):
            parent.remove(element)
        return
    element.text = _text(value)


def _add_section(parent: ET.Element, name: str, entries: list, artefact: dict) -> None:
    section = ET.SubElement(parent, name)
    for entry in entries:
        if isinstance(entry, str):
            _add_value(section, entry, artefact.get(entry))
        elif isinstance(entry[1], list):
            _add_section(section, entry[0], entry[1], artefact)
        else:
            _add_value(section, entry[0], artefact.get(entry[1]))
    if not len(section):
        parent.remove(section)


def build_artefacts_xml(artefacts: list[dict]) -> str:
    """Return the TEXTaiLES XML document for one or more Directus artefacts."""
    root = ET.Element("artefacts")
    for artefact in artefacts:
        artefact_id = str(artefact.get("id") or "").strip()
        if not artefact_id:
            raise ValueError("artefact has no id")

        element = ET.SubElement(root, "artefact", {"id": artefact_id, "uri": artefact_uri(artefact_id)})
        _add_value(element, "title", artefact.get("title"))
        if not _is_empty(artefact.get("gltf_file")):
            _add_value(element, "model_url", f"{ARCHIVE_BASE_URL}/assets/{artefact['gltf_file']}")
        for name, entries in ARTEFACT_SECTIONS:
            _add_section(element, name, entries, artefact)

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def load_artefact_xml(artefact_id: str) -> str | None:
    """Read an artefact from Directus and return its TEXTaiLES XML, or None if it is not found."""
    artefact = get_artefact(artefact_id, ",".join(ARTEFACT_FIELDS))
    if not artefact:
        return None
    return build_artefacts_xml([artefact])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m services.echoes_xml <artefact_id>")
    xml = load_artefact_xml(sys.argv[1])
    if xml is None:
        sys.exit(f"artefact {sys.argv[1]} not found")
    print(xml)
