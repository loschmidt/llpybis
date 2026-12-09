"""Dereferencing regression tests.

Each case here is a failure reproduced against pybis's ``parse_jackson``, which guesses object
fields from a hardcoded field-name allowlist. See ``docs/dereferencing.md``.
"""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.serialization import parse_response, serialize, to_objects


def test_reference_first_seen_under_unlisted_field_is_resolved():
    """pybis writes None here.

    ``validationPlugin`` is not among the field names pybis caches, so the Plugin is never
    indexed and the later reference resolves to None instead of the object.
    """
    payload = {
        "@type": "as.dto.sample.SampleType",
        "validationPlugin": {"@id": 7, "@type": "as.dto.plugin.Plugin", "name": "check"},
        "propertyAssignments": [
            {
                "@type": "as.dto.property.PropertyAssignment",
                "plugin": 7,
            }
        ],
    }
    parse_response(payload)
    assert payload["propertyAssignments"][0]["plugin"]["name"] == "check"


def test_container_reference_is_resolved():
    """`container` is commented out of pybis's allowlist, so the raw int leaked through."""
    payload = {
        "@type": "as.dto.sample.Sample",
        "components": [{"@id": 9, "@type": "as.dto.sample.Sample", "code": "C1"}],
        "container": 9,
    }
    parse_response(payload)
    assert payload["container"]["code"] == "C1"


def test_genuine_numbers_are_not_dereferenced():
    """The reason an allowlist existed at all: a naive deref corrupts real numbers.

    ``immutableDataDate`` is a java.util.Date and a property value is Map<String, Serializable>;
    neither may be replaced even though an object with that @id exists.
    """
    payload = {
        "@type": "as.dto.sample.Sample",
        "modifier": {"@id": 7, "@type": "as.dto.person.Person", "userId": "alice"},
        "immutableDataDate": 7,
        "properties": {"COPY_NUMBER": 7},
    }
    parse_response(payload)
    assert payload["immutableDataDate"] == 7
    assert payload["properties"]["COPY_NUMBER"] == 7


def test_enum_field_is_never_dereferenced():
    """An enum is a @JsonObject in Java but goes over the wire as a bare string.

    Deriving reference-ness from the Java type name classified enums as objects, so an integer in
    an enum-typed field could be replaced by an unrelated object that happened to share the id.
    """
    payload = {
        "@type": "as.dto.sample.fetchoptions.SampleFetchOptions",
        "registrator": {
            "@id": 3,
            "@type": "as.dto.person.fetchoptions.PersonFetchOptions",
        },
        "cacheMode": 3,
    }
    parse_response(payload)
    assert payload["cacheMode"] == 3


def test_map_of_references_is_resolved_without_replacing_nested_objects():
    """Only a map's *values* may be references; a nested object is a dict too and must survive."""
    payload = {
        "@type": "as.dto.sample.Sample",
        "registrator": {"@id": 5, "@type": "as.dto.person.Person", "userId": "alice"},
        "modifier": 5,
    }
    parse_response(payload)
    assert payload["modifier"] is payload["registrator"]


def test_cycles_terminate_and_resolve_both_ways():
    parent = {"@id": 1, "@type": "as.dto.sample.Sample", "code": "P", "children": [2]}
    child = {"@id": 2, "@type": "as.dto.sample.Sample", "code": "C", "parents": [1]}
    payload = {"@type": "as.dto.common.search.SearchResult", "objects": [parent, child]}
    parse_response(payload)
    assert parent["children"][0] is child
    assert child["parents"][0] is parent


def test_unknown_reference_is_left_alone_not_nulled(caplog):
    """A server newer than the type table must degrade to a raw int, never to None."""
    payload = {"@type": "as.dto.sample.Sample", "registrator": 999}
    parse_response(payload)
    assert payload["registrator"] == 999


def test_unknown_type_does_not_crash():
    payload = {"@type": "as.dto.future.NotYetKnown", "whatever": 3}
    parse_response(payload)
    assert payload["whatever"] == 3


def test_instantiates_generated_classes():
    payload = {
        "@type": "as.dto.sample.Sample",
        "code": "S1",
        "registrator": {"@id": 4, "@type": "as.dto.person.Person", "userId": "bob"},
    }
    sample = to_objects(parse_response(payload))
    assert isinstance(sample, dto.Sample)
    assert sample.getCode() == "S1"
    assert isinstance(sample.getRegistrator(), dto.Person)
    assert sample.getRegistrator().getUserId() == "bob"


def test_serialize_assigns_one_id_per_repeated_object():
    person = dto.Person(userId="alice")
    sample = dto.Sample(code="S1", registrator=person, modifier=person)
    out = serialize(sample)
    assert out["@type"] == "as.dto.sample.Sample"
    # The second occurrence is a bare back-reference, as openBIS itself encodes it.
    assert out["registrator"]["@id"] == out["modifier"]


def test_round_trip_preserves_identity():
    person = dto.Person(userId="alice")
    sample = dto.Sample(code="S1", registrator=person, modifier=person)
    restored = to_objects(parse_response(serialize(sample)))
    assert restored.getRegistrator() is restored.getModifier()
    assert restored.getRegistrator().getUserId() == "alice"


def test_escaped_fields_round_trip_under_their_wire_names():
    """An escaped attribute must still reach the server under its real name.

    ``from`` is a Python keyword and ``FetchOptions`` also has a ``from(int)`` method, so the
    field cannot be called either ``from`` or ``from_``; ``count`` collides with ``count(int)``.
    """
    fetch_options = dto.SampleFetchOptions()
    fetch_options.setFrom(10)
    fetch_options.setCount(5)

    wire = serialize(fetch_options)
    assert wire["from"] == 10
    assert wire["count"] == 5
    assert fetch_options.getFrom() == 10 and fetch_options.getCount() == 5


def test_unported_methods_exist_and_say_so():
    """A body the generator cannot recognise becomes a stub, not a missing attribute.

    Leaving it out turns a missing port into an AttributeError at some later call site; the stub
    keeps the signature and names the Java source to port from.
    """
    sample = dto.Sample()
    assert hasattr(sample, "getSpreadsheetProperty")
    with pytest.raises(NotImplementedError, match="getSpreadsheetProperty is not ported"):
        sample.getSpreadsheetProperty("SHEET")


def test_hand_written_list_update_helpers_are_not_stubbed():
    """DtoBase implements set/add/remove/put; a stub must not shadow them."""
    values = dto.ListUpdateMapValues()
    values.put("k", "v")
    assert serialize(values)["actions"][0]["items"] == [{"k": "v"}]


# -- ids render as their value ------------------------------------------------


def test_an_id_stringifies_to_its_value():
    """`str(sample.getPermId())` is passed straight back to the server, so it must not repr."""
    assert str(dto.SamplePermId(permId="X-1")) == "X-1"
    assert str(dto.SampleIdentifier(identifier="/A/B/C")) == "/A/B/C"
    assert str(dto.TagCode(code="T")) == "T"
    assert str(dto.RoleAssignmentTechId(techId=7)) == "7"


def test_a_non_id_dto_keeps_its_repr():
    """A code is an attribute, not an identity: Sample must not collapse to it."""
    sample = dto.Sample()
    sample.setCode("S1")
    assert str(sample).startswith("Sample(")


# -- the public V3 namespace ---------------------------------------------------


def test_v3_exports_every_dto_and_the_facade_types():
    """`llpybis.v3` is the stable import path; `_generated` is an implementation detail."""
    from llpybis import v3
    from llpybis._generated import dto as generated

    assert set(generated.__all__) <= set(v3.__all__)
    # same objects, not copies
    assert v3.SampleSearchCriteria is generated.SampleSearchCriteria
    assert v3.ApplicationServerApi.__name__ == "ApplicationServerApi"
    assert v3.DataStoreServerApi.__name__ == "DataStoreServerApi"


def test_v3_dto_is_the_same_set_under_an_explicit_name():
    from llpybis import v3

    assert v3.dto.SampleCreation is v3.SampleCreation


def test_v3_module_does_not_collide_with_the_client_attribute():
    """`llpybis.v3` is a module; `o.v3` is the per-instance API object."""
    import llpybis
    from llpybis import v3

    assert llpybis.v3 is v3
    assert "v3" in llpybis.client.Openbis.__init__.__code__.co_names
