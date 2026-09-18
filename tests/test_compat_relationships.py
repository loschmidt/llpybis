"""Relationship annotations (``parent_metadata`` / ``child_metadata``).

openBIS stores annotations on the parent<->child *edge*: one RelationshipUpdate per related
sample, holding a parentAnnotations and a childAnnotations map for the two ends of that edge.
Building that by hand is ~25 lines of nested JSON per call site, which is what
``schema_design/schema/data/x_database/obis.py:450`` does today.
"""

from __future__ import annotations

from llpybis._generated import dto
from llpybis.compat.attributes import AttrHolder
from llpybis.compat.relationships import build_relationship_updates
from llpybis.serialization import serialize


def updates_for(holder: AttrHolder) -> dict:
    return build_relationship_updates(holder.pending_annotations())


def wire(holder: AttrHolder) -> dict:
    update = dto.SampleUpdate()
    update.setSampleId(dto.SamplePermId(permId="SELF"))
    update.setRelationships(updates_for(holder))
    result = serialize(update)
    assert isinstance(result, dict)
    return result


def test_add_parent_metadata_emits_the_expected_wire_shape():
    """This is exactly the payload obis.py hand-builds."""
    a = AttrHolder(None, "sample")
    a.add_parent_metadata("20260101-99", {"ll_rel:genetic_modifications:": "1"})

    relationships = wire(a)["relationships"]
    edge = relationships["20260101-99"]
    assert edge["@type"] == "as.dto.common.update.RelationshipUpdate"
    (action,) = edge["parentAnnotations"]["actions"]
    assert action["@type"] == "as.dto.common.update.ListUpdateActionAdd"
    assert action["items"] == [{"ll_rel:genetic_modifications:": "1"}]


def test_child_metadata_targets_the_other_side_of_the_edge():
    """Only the edited side carries actions.

    Both annotation maps are always present — Java initializes them too — but a map with no
    actions is a no-op for the server, so the untouched side must stay empty.
    """
    a = AttrHolder(None, "sample")
    a.add_child_metadata("CHILD-1", {"role": "product"})
    edge = wire(a)["relationships"]["CHILD-1"]
    assert edge["childAnnotations"]["actions"][0]["items"] == [{"role": "product"}]
    assert not edge.get("parentAnnotations", {}).get("actions")


def test_both_sides_of_one_edge_share_a_single_update():
    """Annotations belong to the edge, so one related entity means one RelationshipUpdate."""
    a = AttrHolder(None, "sample")
    a.add_parent_metadata("X", {"a": "1"})
    a.add_child_metadata("X", {"b": "2"})

    relationships = wire(a)["relationships"]
    assert list(relationships) == ["X"]
    assert relationships["X"]["parentAnnotations"]["actions"][0]["items"] == [{"a": "1"}]
    assert relationships["X"]["childAnnotations"]["actions"][0]["items"] == [{"b": "2"}]


def test_set_replaces_and_add_merges():
    a = AttrHolder(None, "sample")
    a.set_parent_metadata("X", {"only": "this"})
    action = wire(a)["relationships"]["X"]["parentAnnotations"]["actions"][0]
    assert action["@type"] == "as.dto.common.update.ListUpdateActionSet"

    b = AttrHolder(None, "sample")
    b.add_parent_metadata("X", {"one": "1"})
    b.add_parent_metadata("X", {"two": "2"})
    actions = wire(b)["relationships"]["X"]["parentAnnotations"]["actions"]
    items = [i for action in actions for i in action["items"]]
    assert {"one": "1"} in items and {"two": "2"} in items


def test_remove_emits_a_remove_action():
    a = AttrHolder(None, "sample")
    a.del_parent_metadata("X", ["stale"])
    actions = wire(a)["relationships"]["X"]["parentAnnotations"]["actions"]
    assert actions[0]["@type"] == "as.dto.common.update.ListUpdateActionRemove"
    assert actions[0]["items"] == ["stale"]


def test_related_entity_may_be_named_any_way():
    """permId string, id DTO or entity object must all address the same edge."""
    a = AttrHolder(None, "sample")
    a.add_parent_metadata("P1", {"x": "1"})
    a.add_child_metadata(dto.SamplePermId(permId="P1"), {"y": "2"})

    relationships = updates_for(a)
    assert list(relationships) == ["P1"]


def test_no_edits_means_no_relationships():
    assert updates_for(AttrHolder(None, "sample")) == {}


def test_reading_annotations_back_from_server_data():
    a = AttrHolder(None, "sample")
    a(
        {
            "parentsRelationships": {
                "P1": {"parentAnnotations": {"ll_rel:a:b": "1"}, "childAnnotations": {}}
            }
        }
    )
    assert a.get_parent_metadata("P1") == {"ll_rel:a:b": "1"}
    assert a.get_parent_metadata("OTHER") == {}


def test_clear_edits_also_clears_annotations():
    a = AttrHolder(None, "sample")
    a.add_parent_metadata("X", {"a": "1"})
    a.clear_edits()
    assert a.pending_annotations() == {}
