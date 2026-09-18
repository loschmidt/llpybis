"""Property and attribute holders, including the case fix.

pybis lowercases property codes and keys its registry that way, but only its *writes* fold case.
``p["DISPLAY_NAME"]`` misses the registry and returns ``None`` with no error, which is why callers
write ``p["display_name"]`` instead. Both spellings work here.
"""

from __future__ import annotations

import pytest

from llpybis.compat import AttrHolder, OpenBisObject, PropertyHolder, PropertyTypeInfo
from llpybis.errors import LLPybisError


def holder(**types: str) -> PropertyHolder:
    return PropertyHolder(
        None,
        {code: PropertyTypeInfo(code=code, data_type=dt) for code, dt in types.items()},
    )


def test_property_reads_are_case_insensitive():
    p = holder(DISPLAY_NAME="VARCHAR")
    p["DISPLAY_NAME"] = "SAK EvolvePro"

    assert p["DISPLAY_NAME"] == "SAK EvolvePro"
    assert p["display_name"] == "SAK EvolvePro"
    assert p.display_name == "SAK EvolvePro"
    assert p.DISPLAY_NAME == "SAK EvolvePro"


def test_property_writes_are_case_insensitive():
    p = holder(DISPLAY_NAME="VARCHAR")
    p["display_name"] = "written lowercase"
    assert p["DISPLAY_NAME"] == "written lowercase"


def test_values_are_stored_under_the_canonical_uppercase_code():
    """The wire must carry the real code, whatever spelling the caller used."""
    p = holder(DISPLAY_NAME="VARCHAR")
    p.display_name = "x"
    assert set(p.all()) == {"DISPLAY_NAME"}


def test_unknown_property_raises_instead_of_silently_doing_nothing():
    p = holder(DISPLAY_NAME="VARCHAR")
    with pytest.raises(KeyError, match="NOPE"):
        p["NOPE"] = 1


def test_unknown_property_read_is_none():
    assert holder(A="VARCHAR")["MISSING"] is None


def test_all_and_all_nonempty():
    p = holder(A="VARCHAR", B="VARCHAR")
    p["A"] = 1
    assert p.all() == {"A": 1, "B": None}
    assert p.all_nonempty() == {"A": 1}


def test_get_and_set_helpers():
    p = holder(A="VARCHAR", B="VARCHAR")
    p.set({"a": 1, "B": 2})
    assert p.get("A") == 1
    assert p.get(["a", "b"]) == {"a": 1, "b": 2}
    assert p() == {"A": 1, "B": 2}


def test_callable_form_gets_and_sets():
    p = holder(A="VARCHAR")
    p("a", 5)
    assert p("A") == 5


def test_vocabulary_value_is_uppercased_and_checked():
    p = PropertyHolder(
        None,
        {
            "KIND": PropertyTypeInfo(
                code="KIND", data_type="CONTROLLEDVOCABULARY", terms=["RED", "BLUE"]
            )
        },
    )
    p["kind"] = "red"
    assert p["KIND"] == "RED"
    with pytest.raises(LLPybisError, match="must be one of"):
        p["KIND"] = "GREEN"


def test_single_valued_property_rejects_a_list():
    p = holder(A="VARCHAR")
    with pytest.raises(LLPybisError, match="not a multi-value"):
        p["A"] = [1, 2]


def test_multi_value_property_wraps_a_scalar():
    p = PropertyHolder(
        None, {"M": PropertyTypeInfo(code="M", data_type="VARCHAR", multi_value=True)}
    )
    p["M"] = "one"
    assert p["M"] == ["one"]


def test_trailing_underscore_returns_the_type():
    p = PropertyHolder(
        None, {"WHEN": PropertyTypeInfo(code="WHEN", label="When", data_type="TIMESTAMP")}
    )
    assert p.when_ == {"When": "TIMESTAMP", "syntax": "YYYY-MM-DD HH:MIN:SS"}


# -- attributes ---------------------------------------------------------------


def test_attr_holder_records_relationship_edits():
    a = AttrHolder(None, "sample")
    a.set_parents(["/S/A"])
    a.add_children(["/S/B"])
    a.del_children(["/S/C"])

    edits = a.pending_edits()
    assert edits["parents"]["set"] == ["/S/A"]
    assert edits["children"]["add"] == ["/S/B"]
    assert edits["children"]["remove"] == ["/S/C"]


def test_setting_a_relationship_clears_pending_add_and_remove():
    a = AttrHolder(None, "sample")
    a.add_parents(["/S/A"])
    a.set_parents(["/S/B"])
    assert a.pending_edits()["parents"] == {"set": ["/S/B"], "add": [], "remove": []}


def test_singular_relationship_aliases_exist():
    a = AttrHolder(None, "sample")
    a.add_parent("/S/A")
    assert a.pending_edits()["parents"]["add"] == ["/S/A"]


def test_attr_holder_exposes_loaded_data():
    a = AttrHolder(None, "sample")
    a({"code": "S1", "permId": "X"})
    assert a.code == "S1"
    assert a.all()["permId"] == "X"
    with pytest.raises(AttributeError):
        a.nope


# -- the object base ----------------------------------------------------------


class _Sample(OpenBisObject):
    entity = "sample"


def test_object_delegates_attributes_and_properties():
    s = _Sample(None, data={"code": "S1", "properties": {"DISPLAY_NAME": "n"}})
    assert s.code == "S1"
    assert s.p["display_name"] == "n"
    assert not s.is_new


def test_new_object_is_marked_new():
    s = _Sample(None)
    assert s.is_new
    s.mark_to_be_deleted()
    assert s.is_marked_to_be_deleted()
