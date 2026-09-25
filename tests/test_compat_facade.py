"""The ``Openbis`` facade: keyword search translation and the ELN aliases."""

from __future__ import annotations

import pytest

from llpybis.compat import search
from llpybis.serialization import serialize


def criteria_of(**kwargs: object) -> dict:
    result = serialize(search.build_sample_criteria(**kwargs))
    assert isinstance(result, dict)
    return result


def types_in(wire: dict) -> list[str]:
    return [c["@type"].rsplit(".", 1)[-1] for c in wire.get("criteria", [])]


def test_type_and_space_become_subcriteria():
    wire = criteria_of(type="HIERARCHY", space="LAB")
    assert "SampleTypeSearchCriteria" in types_in(wire)
    assert "SpaceSearchCriteria" in types_in(wire)


def test_code_search_also_matches_contained_samples():
    """A contained sample's identifier is /SPACE/PROJ/CONTAINER:CODE and a code search misses it."""
    sub = criteria_of(code="HIER_507")["criteria"][0]
    assert sub["operator"] == "OR"
    assert types_in(sub) == ["CodeSearchCriteria", "IdentifierSearchCriteria"]


def test_full_identifier_is_matched_directly():
    wire = criteria_of(code="/SPACE/PROJ/S1")
    assert types_in(wire) == ["IdentifierSearchCriteria"]


def test_property_criterion_carries_code_and_field_type():
    wire = criteria_of(properties={"HIERARCHY.NAME": "x"})
    (criterion,) = wire["criteria"]
    assert criterion["@type"].endswith("StringPropertySearchCriteria")
    assert criterion["fieldName"] == "HIERARCHY.NAME"
    assert criterion["fieldType"] == "PROPERTY"


def test_property_codes_are_uppercased():
    wire = criteria_of(properties={"hierarchy.name": "x"})
    assert wire["criteria"][0]["fieldName"] == "HIERARCHY.NAME"


@pytest.mark.parametrize(
    "value,expected",
    [
        (">= 5", "NumberGreaterThanOrEqualToValue"),
        ("< 3", "NumberLessThanValue"),
        ("plain", "StringEqualToValue"),
        ("= exact", "StringEqualToValue"),
    ],
)
def test_comparison_operators_in_values(value: str, expected: str):
    """pybis lets a value carry its own operator; the grammar is preserved."""
    wire = criteria_of(properties={"COUNT": value})
    assert wire["criteria"][0]["fieldValue"]["@type"].endswith(expected)


def test_wildcards_are_enabled_only_when_asked_for():
    with_star = criteria_of(properties={"NAME": "abc*"})["criteria"][0]
    assert with_star["useWildcards"] is True


def test_parent_prefix_moves_the_criterion_onto_the_relation():
    wire = criteria_of(properties={"parent_NAME": "x"})
    (relation,) = wire["criteria"]
    assert relation["@type"].endswith("SampleParentsSearchCriteria")
    assert relation["criteria"][0]["fieldName"] == "NAME"


def test_date_property_uses_a_date_comparison():
    wire = criteria_of(properties={"START_DATE": ">= 2026-01-01"})
    criterion = wire["criteria"][0]
    assert criterion["@type"].endswith("DatePropertySearchCriteria")
    assert criterion["fieldValue"]["@type"].endswith("DateLaterThanOrEqualToValue")


def test_registration_date_is_an_attribute_not_a_property():
    wire = criteria_of(properties={"registrationDate": "2026-01-01"})
    assert wire["criteria"][0]["@type"].endswith("RegistrationDateSearchCriteria")


def test_project_identifier_splits_into_space_and_code():
    wire = criteria_of(project="/LAB/PROJ")
    (project,) = wire["criteria"]
    nested = types_in(project)
    assert "SpaceSearchCriteria" in nested
    assert "CodeSearchCriteria" in nested


def test_aliases_point_at_the_same_functions():
    from llpybis.compat.facade import Openbis

    assert Openbis.get_objects is Openbis.get_samples
    assert Openbis.get_object is Openbis.get_sample
    assert Openbis.new_object is Openbis.new_sample
    assert Openbis.get_collections is Openbis.get_experiments
    assert Openbis.get_collection is Openbis.get_experiment
    assert Openbis.new_collection is Openbis.new_experiment
    assert Openbis.get_object_type is Openbis.get_sample_type
    assert Openbis.get_object_types is Openbis.get_sample_types
    assert Openbis.get_collection_type is Openbis.get_experiment_type
    assert Openbis.get_collection_types is Openbis.get_experiment_types


def test_single_lookup_routes_permid_and_code():
    from llpybis.compat.entities import _single_lookup

    assert _single_lookup("HIER_1") == {"code": "HIER_1"}
    assert _single_lookup("20260101123456789-1") == {"permId": "20260101123456789-1"}
    assert _single_lookup("/S/P/CODE") == {"code": "CODE"}
    # a contained sample's identifier keeps only the code after the colon
    assert _single_lookup("/S/P/CONT:CODE") == {"code": "CODE"}
