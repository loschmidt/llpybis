"""The table-driven ``get_x`` / ``get_xs`` pairs.

pybis exposes the same getter pair per entity, differing only in criteria class, fetch options and
facade method, so they are described once in ``registry.py`` and attached from one implementation.
These tests guard the table against the generated API drifting away from it.
"""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis._generated.facade import GeneratedApplicationServerApi
from llpybis.compat import Openbis
from llpybis.compat.generated_getters import _apply_identifier, family_names
from llpybis.compat.registry import ALIASES, FAMILIES
from llpybis.errors import LLPybisError
from llpybis.serialization import serialize


def test_every_family_names_real_generated_classes():
    """A typo in the table would otherwise only surface on a live call."""
    for family in FAMILIES:
        assert hasattr(dto, family.criteria), f"{family.singular}: {family.criteria}"
        assert hasattr(dto, family.fetch_options), f"{family.singular}: {family.fetch_options}"
        assert hasattr(GeneratedApplicationServerApi, family.search_method), family.search_method
        if family.id_class is not None:
            assert hasattr(dto, family.id_class), family.id_class


def test_all_registry_getters_are_installed():
    for name in family_names():
        assert hasattr(Openbis, name), name


def test_aliases_point_at_their_target():
    for alias, target in ALIASES.items():
        assert getattr(Openbis, alias) is getattr(Openbis, target)


def test_hand_written_methods_win_over_the_table():
    """get_samples is irregular and stays hand-written."""
    assert "get_samples" in vars(Openbis)
    assert "get_experiments" in vars(Openbis)


@pytest.mark.parametrize("singular", [f.singular for f in FAMILIES])
def test_identifier_lookup_produces_a_criterion(singular: str):
    """Criteria with no condition make the server answer 500, so every family must add one."""
    family = next(f for f in FAMILIES if f.singular == singular)
    criteria = getattr(dto, family.criteria)()
    # A techId family needs a numeric key; everything else takes a code-like string.
    key = 1 if (family.id_class or "").endswith("TechId") else "X"
    _apply_identifier(criteria, family, key)

    wire = serialize(criteria)
    assert isinstance(wire, dict)
    assert wire.get("criteria"), f"{singular} produced no search criterion"


def test_id_object_families_wrap_the_key():
    """Role assignments and deletions are matched by an id object, not a string."""
    family = next(f for f in FAMILIES if f.singular == "role_assignment")
    criteria = getattr(dto, family.criteria)()
    _apply_identifier(criteria, family, 64)

    criterion = serialize(criteria)["criteria"][0]
    assert criterion["@type"].endswith("IdSearchCriteria")
    assert criterion["id"]["techId"] == 64


def test_unmatchable_identifier_raises_instead_of_searching_for_everything():
    family = next(f for f in FAMILIES if f.singular == "vocabulary")._replace(
        identifier="nonsense", id_class=None
    )

    class Bare:
        pass

    with pytest.raises(LLPybisError, match="cannot be looked up"):
        _apply_identifier(Bare(), family, "X")


def test_stub_is_up_to_date():
    """``facade.pyi`` must match what ``_stubgen`` would write.

    The table-driven getters are attached with setattr, so without the stub an IDE offers nothing
    for ``openbis.get_`` and a checker rejects every one of them. Regenerate with
    ``python -m llpybis.compat._stubgen`` (a wrapper around mypy's stubgen --inspect-mode).
    """
    from llpybis.compat import _stubgen

    current = _stubgen.stub_path().read_text(encoding="utf-8")
    assert current == _stubgen.render(), (
        "facade.pyi is stale - run `python -m llpybis.compat._stubgen`"
    )


def test_stub_declares_every_installed_getter():
    from llpybis.compat import _stubgen

    stub = _stubgen.stub_path().read_text(encoding="utf-8")
    for name in family_names():
        assert f"def {name}(" in stub or f"    {name} = " in stub, name


def test_write_side_names_real_generated_classes():
    """A wrong creation/update/id name would only surface on a live save."""
    for family in FAMILIES:
        for attr in (family.creation, family.update, family.deletion_options,
                     family.write_id_class):
            if attr is not None:
                assert hasattr(dto, attr), f"{family.singular}: {attr}"
        for method in (family.create_method, family.update_method, family.delete_method):
            if method is not None:
                assert hasattr(GeneratedApplicationServerApi, method), method
        if family.update and family.update_id_setter:
            update = getattr(dto, family.update)()
            assert hasattr(update, family.update_id_setter), (
                f"{family.singular}: {family.update}.{family.update_id_setter}"
            )


def test_constructors_exist_for_every_creatable_family():
    for family in FAMILIES:
        if family.creation is None:
            continue
        assert hasattr(Openbis, family.new_name or f"new_{family.singular}")


def test_getters_return_compat_objects_not_raw_dtos():
    """A raw DTO has no save()/delete(), which is what pybis callers expect."""
    from llpybis.compat.simple_entities import CLASSES

    for family in FAMILIES:
        cls = CLASSES[family.singular]
        assert hasattr(cls, "save") and hasattr(cls, "delete"), family.singular


def test_role_assignment_refuses_update_rather_than_guessing():
    """openBIS has no update for a role assignment; it is created and deleted."""
    from llpybis.compat.simple_entities import CLASSES

    entity = CLASSES["role_assignment"](None, data={"permId": "1"})
    with pytest.raises(LLPybisError, match="no update"):
        entity.save()


# -- documentation ------------------------------------------------------------


def test_every_public_method_is_documented():
    """A method with no docstring is undiscoverable: IDE hover and help() show nothing."""
    from llpybis.compat import Openbis

    undocumented = sorted(
        name
        for name in dir(Openbis)
        if not name.startswith("_")
        and callable(getattr(Openbis, name, None))
        and not (getattr(Openbis, name).__doc__ or "").strip()
    )
    assert undocumented == []


def test_documented_parameters_exist():
    """A `:param x:` naming an argument the method does not take is worse than no docs."""
    import inspect
    import re

    from llpybis.compat import Openbis

    wrong = {}
    for name in dir(Openbis):
        if name.startswith("_"):
            continue
        method = getattr(Openbis, name, None)
        if not callable(method):
            continue
        documented = set(re.findall(r":param (\w+):", getattr(method, "__doc__", "") or ""))
        if not documented:
            continue
        try:
            actual = set(inspect.signature(method).parameters) - {"self"}
        except (ValueError, TypeError):
            continue
        # A documented name may be absorbed by **kwargs, which is legitimate.
        if any(
            p.kind is inspect.Parameter.VAR_KEYWORD
            for p in inspect.signature(method).parameters.values()
        ):
            continue
        if documented - actual:
            wrong[name] = sorted(documented - actual)
    assert wrong == {}
