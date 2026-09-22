"""Fluent builders and list updates produce the shapes openBIS actually expects.

Each of these encodes a mistake the server accepts silently: an unfiltered search, fetch options
that fetch nothing, or a metaData update that writes nothing.
"""

from __future__ import annotations

from llpybis._generated import dto
from llpybis.serialization import serialize


def test_search_criterion_appends_to_criteria_list():
    """withCode() appends to `criteria`; it does not set a field of that name."""
    c = dto.SampleSearchCriteria()
    c.withCode().thatEquals("S1")

    wire = serialize(c)
    assert wire["@type"] == "as.dto.sample.search.SampleSearchCriteria"
    (criterion,) = wire["criteria"]
    assert criterion["@type"] == "as.dto.common.search.CodeSearchCriteria"
    assert criterion["fieldValue"] == {
        "@type": "as.dto.common.search.StringEqualToValue",
        "@id": criterion["fieldValue"]["@id"],
        "value": "S1",
    }


def test_repeated_criteria_accumulate():
    c = dto.SampleSearchCriteria()
    c.withCode().thatEquals("A")
    c.withCode().thatEquals("B")
    assert len(serialize(c)["criteria"]) == 2


def test_fetch_option_assigns_a_real_field():
    """withType() sets the `type` field - a fetch option is not a criteria-list append."""
    fo = dto.SampleFetchOptions()
    fo.withType()
    fo.withRegistrator()

    wire = serialize(fo)
    assert wire["type"]["@type"] == "as.dto.sample.fetchoptions.SampleTypeFetchOptions"
    assert wire["registrator"]["@type"] == "as.dto.person.fetchoptions.PersonFetchOptions"
    assert "criteria" not in wire


def test_fetch_option_is_idempotent():
    fo = dto.SampleFetchOptions()
    assert fo.withType() is fo.withType()


def test_terminal_that_returns_none():
    """Java returns void, so the chain must end rather than pretend to be fluent."""
    criterion = dto.SampleSearchCriteria().withCode()
    assert criterion.thatEquals("S1") is None


def test_metadata_update_uses_typed_actions():
    """A bare dict here is accepted by the wire format and then silently ignored."""
    update = dto.SampleUpdate()
    update.setSampleId(dto.SamplePermId(permId="X"))
    meta = dto.ListUpdateMapValues()
    meta.put("llpybis", "written")
    update.setMetaData(meta)

    wire = serialize(update)
    (action,) = wire["metaData"]["actions"]
    assert action["@type"] == "as.dto.common.update.ListUpdateActionAdd"
    assert action["items"] == [{"llpybis": "written"}]


def test_list_update_set_and_remove():
    values = dto.ListUpdateMapValues()
    values.set([{"a": "1"}])
    values.remove(["b"])
    kinds = [a["@type"].rsplit(".", 1)[-1] for a in serialize(values)["actions"]]
    assert kinds == ["ListUpdateActionSet", "ListUpdateActionRemove"]


# -- bodies that forward to a field, ported from Java ---------------------------


def test_relationship_annotation_is_added_to_the_map():
    """addParentAnnotation forwards to the field's ListUpdateMapValues, as the Java body does."""
    update = dto.RelationshipUpdate()
    assert update.addParentAnnotation("ll_rel:PARENT:CHILD", "1") is update

    wire = serialize(update)
    (action,) = wire["parentAnnotations"]["actions"]
    assert action["@type"] == "as.dto.common.update.ListUpdateActionAdd"
    assert action["items"] == [{"ll_rel:PARENT:CHILD": "1"}]


def test_annotations_are_created_on_demand():
    """Java initialises the field at construction; here it must not be left None."""
    update = dto.RelationshipUpdate()
    update.addChildAnnotation("k", "v")
    assert update.getChildAnnotations() is not None


def test_without_criterion_chains_on_the_owner():
    """withoutContainer() adds a criterion but returns the criteria, not the new criterion."""
    criteria = dto.SampleSearchCriteria()
    assert criteria.withoutContainer() is criteria

    (criterion,) = serialize(criteria)["criteria"]
    assert criterion["@type"] == "as.dto.sample.search.NoSampleContainerSearchCriteria"


def test_unportable_body_stays_an_honest_stub():
    """A call forwarded to a Java *collection* cannot be ported: list has no addAll."""
    import pytest

    with pytest.raises(NotImplementedError, match="not ported"):
        dto.ProcessingServiceExecutionOptions().withDataSets(["DS-1"])
