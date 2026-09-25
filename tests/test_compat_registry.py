"""``Entity`` and the concrete pybis-compatible entity classes built on it.

Each entity class in ``simple_entities.py`` declares its own facts (creation DTO, search
criteria, facade methods, ...) and registers its own ``get_x``/``get_xs``/``new_x`` onto
``Openbis``. These tests guard the classes against the generated API drifting away from them, and
guard ``register()``'s bookkeeping — a hand-written method always wins, a classmethod is rebound
correctly, an id-object family wraps its key.
"""

from __future__ import annotations

from typing import Any

import pytest

from llpybis._generated import dto
from llpybis._generated.facade import GeneratedApplicationServerApi
from llpybis.client import ApplicationServerApi
from llpybis.compat import Openbis
from llpybis.compat.operations import OperationsMixin
from llpybis.compat.simple_entities import (
    CLASSES,
    ENTITY_CLASSES,
    Entity,
    GroupAssignment,
    TypeGroup,
    _apply_identifier,
)
from llpybis.errors import LLPybisError
from llpybis.serialization import parse_response, serialize, to_objects
from llpybis.transport import AS_PATH

#: entities with a single-code identity — GroupAssignment is excluded (composite key, no
#: criteria/fetch-options class of its own).
FAMILIES = tuple(cls for cls in ENTITY_CLASSES if cls is not GroupAssignment)


@pytest.mark.parametrize("cls", FAMILIES, ids=lambda c: c.entity)
def test_every_class_names_real_generated_classes(cls: type[Entity]):
    """A typo in a class attribute would otherwise only surface on a live call."""
    assert hasattr(dto, cls.criteria_cls), f"{cls.entity}: {cls.criteria_cls}"
    assert hasattr(dto, cls.fetch_options_cls), f"{cls.entity}: {cls.fetch_options_cls}"
    assert hasattr(GeneratedApplicationServerApi, cls.search_method), cls.search_method
    if cls.id_class is not None:
        assert hasattr(dto, cls.id_class), cls.id_class


def test_all_entity_getters_and_constructors_are_installed():
    for cls in ENTITY_CLASSES:
        for name in cls.facade_methods():
            assert hasattr(Openbis, name), name


def test_aliases_point_at_their_target():
    for cls in ENTITY_CLASSES:
        for alias, target in cls.aliases.items():
            assert getattr(Openbis, alias) is getattr(Openbis, target)


def test_hand_written_methods_win_over_the_class():
    """get_samples is irregular and stays hand-written on Openbis itself."""
    assert "get_samples" in vars(Openbis)
    assert "get_experiments" in vars(Openbis)


def test_group_assignment_methods_are_not_shadowed_by_a_mixin_default():
    """new_type_group_assignment etc. come from GroupAssignment.facade_methods(), not from a
    hand-written OperationsMixin method — this once regressed the other way (a hand-written
    mixin method silently lost to the generic table-driven constructor, see
    test_classmethods_are_rebound_to_the_calling_instance for the rebinding half of that fix).
    """
    for name in ("new_type_group_assignment", "get_type_group_assignment",
                 "search_type_group_assignments", "delete_type_group_assignment"):
        assert name not in vars(OperationsMixin), name
        assert hasattr(Openbis, name), name


def test_classmethods_are_rebound_to_the_calling_instance():
    """register() must not install a classmethod as-is: Vocabulary.new is already bound to
    Vocabulary, so setattr(Openbis, "new_vocabulary", Vocabulary.new) would call it with the
    Openbis instance landing in Vocabulary.new's *second* parameter (client), never becoming
    `self`. This regressed once and every registry-generic new_x call raised TypeError.
    """
    client = Openbis.__new__(Openbis)
    voc = client.new_vocabulary("MY_VOC", [])
    assert type(voc) is CLASSES["vocabulary"]
    assert voc.code == "MY_VOC"


def test_registry_getters_return_the_named_wrapper_class():
    """get_tag/get_tags etc. return real, importable classes - not raw DTOs or bare Any.

    ``register()`` sets this on ``__signature__`` (what stubgen reads), not ``__annotations__``.
    """
    import inspect

    for cls in FAMILIES:
        getter_sig = inspect.signature(getattr(Openbis, f"get_{cls.entity}"))
        assert getter_sig.return_annotation is cls
        if cls.creation_cls is not None:
            name = cls.new_name or f"new_{cls.entity}"
            ctor = getattr(Openbis, name)
            if name in vars(OperationsMixin):
                continue  # hand-written: typed explicitly in its own signature, checked by mypy.
            assert inspect.signature(ctor).return_annotation is cls


@pytest.mark.parametrize("cls", FAMILIES, ids=lambda c: c.entity)
def test_identifier_lookup_produces_a_criterion(cls: type[Entity]):
    """Criteria with no condition make the server answer 500, so every class must add one."""
    criteria = getattr(dto, cls.criteria_cls)()
    # A techId family needs a numeric key; everything else takes a code-like string.
    key = 1 if (cls.id_class or "").endswith("TechId") else "X"
    _apply_identifier(criteria, cls, key)

    wire = serialize(criteria)
    assert isinstance(wire, dict)
    assert wire.get("criteria"), f"{cls.entity} produced no search criterion"


def test_id_object_families_wrap_the_key():
    """Role assignments and deletions are matched by an id object, not a string."""
    from llpybis.compat.simple_entities import RoleAssignment

    criteria = dto.RoleAssignmentSearchCriteria()
    _apply_identifier(criteria, RoleAssignment, 64)

    criterion = serialize(criteria)["criteria"][0]
    assert criterion["@type"].endswith("IdSearchCriteria")
    assert criterion["id"]["techId"] == 64


def test_unmatchable_identifier_raises_instead_of_searching_for_everything():
    class Bare:
        pass

    class NonsenseIdentifier(Entity):
        entity = "vocabulary"
        lookup_attr = "nonsense"

    with pytest.raises(LLPybisError, match="cannot be looked up"):
        _apply_identifier(Bare(), NonsenseIdentifier, "X")


# -- GroupAssignment (irregular: composite key) ---------------------------------


class _WireTransport:
    """Answers with wire JSON, rebuilt the way the real transport rebuilds a response."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.client: Any = None
        self.calls: list[Any] = []

    def call(self, path: Any, method: Any, params: Any, as_objects: bool = True) -> Any:
        self.calls.append(method)
        return to_objects(parse_response(self.answer), self.client)


def _wire_client(answer: Any) -> Openbis:
    client = Openbis.__new__(Openbis)
    client.transport = _WireTransport(answer)
    client.transport.client = client
    client._transaction = None
    client.token = "tok"
    client.v3 = ApplicationServerApi(client, AS_PATH)
    return client


def test_search_type_group_assignments_returns_compat_objects():
    answer = {
        "@type": "as.dto.common.search.SearchResult",
        "objects": [{
            "@type": "as.dto.typegroup.TypeGroupAssignment",
            "typeGroup": {"@type": "as.dto.typegroup.TypeGroup", "code": "G"},
            "sampleType": {"@type": "as.dto.sample.SampleType", "code": "T"},
        }],
        "totalCount": 1,
    }
    client = _wire_client(answer)
    result = client.search_type_group_assignments("*", "T")

    (assignment,) = result
    assert isinstance(assignment, GroupAssignment)
    assert isinstance(assignment.typeGroup, TypeGroup)
    assert assignment.typeGroup.code == "G"
    assert assignment.openbis is client and assignment.typeGroup.openbis is client
    assert client.transport.calls == ["searchTypeGroupAssignments"]


def test_assignment_ids_carry_the_entity_kind():
    """Without entityKind the server matches no assignment: get finds nothing, delete is a no-op."""
    wire = serialize(GroupAssignment._id("G", "T"))
    assert wire["sampleTypeId"]["entityKind"] == "SAMPLE"
    assert wire["typeGroupId"]["permId"] == "G"


def test_group_assignment_facade_methods_are_all_installed():
    for name in GroupAssignment.facade_methods():
        assert hasattr(Openbis, name), name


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
    """Every name ``register_all()`` actually attached to ``Openbis`` has stub documentation.

    A name a hand-written method shadows (``new_sample_type``, ...) is excluded: it lives on a
    mixin, and ``stubgen --inspect-mode`` only emits members whose ``__module__`` is the
    inspected one, so mixin methods never appear in the facade stub regardless of this.
    """
    from llpybis.compat import _stubgen
    from llpybis.compat.facade import _INSTALLED_GETTERS

    stub = _stubgen.stub_path().read_text(encoding="utf-8")
    for name in _INSTALLED_GETTERS:
        assert f"def {name}(" in stub or f"    {name} = " in stub, name


def test_fetch_relations_name_real_with_methods():
    """A typo here would silently fetch nothing, not raise."""
    for cls in ENTITY_CLASSES:
        if not cls.fetch_options_cls:
            continue
        fetch_options = getattr(dto, cls.fetch_options_cls)()
        for relation in cls.fetch_relations:
            name = f"with{relation[:1].upper()}{relation[1:]}"
            assert hasattr(fetch_options, name), f"{cls.entity}: {name}"


def test_property_type_search_fetches_its_vocabulary():
    """CONTROLLEDVOCABULARY property types need .vocabulary resolved, like pybis always does."""
    from unittest.mock import MagicMock

    from llpybis.compat.simple_entities import PropertyType

    client = MagicMock()
    client.v3.searchPropertyTypes.return_value.getObjects.return_value = []
    client.v3.searchPropertyTypes.return_value.getTotalCount.return_value = 0

    PropertyType.search(client, code="RUN_STATE")

    _criteria, fetch_options = client.v3.searchPropertyTypes.call_args[0]
    assert fetch_options.getVocabulary() is not None
    assert fetch_options.getSampleType() is not None
    assert fetch_options.getRegistrator() is not None


def test_write_side_names_real_generated_classes():
    """A wrong creation/update/id name would only surface on a live save."""
    for cls in ENTITY_CLASSES:
        for attr in (cls.creation_cls, cls.update_cls, cls.deletion_options_cls,
                     cls.write_id_class):
            if attr is not None:
                assert hasattr(dto, attr), f"{cls.entity}: {attr}"
        for method in (cls.create_method, cls.update_method, cls.delete_method):
            if method is not None:
                assert hasattr(GeneratedApplicationServerApi, method), method
        if cls.update_cls and cls.update_id_setter:
            update = getattr(dto, cls.update_cls)()
            assert hasattr(update, cls.update_id_setter), (
                f"{cls.entity}: {cls.update_cls}.{cls.update_id_setter}"
            )


def test_constructors_exist_for_every_creatable_class():
    for cls in FAMILIES:
        if cls.creation_cls is None:
            continue
        assert hasattr(Openbis, cls.new_name or f"new_{cls.entity}")


def test_getters_return_compat_objects_not_raw_dtos():
    """A raw DTO has no save()/delete(), which is what pybis callers expect."""
    for cls in FAMILIES:
        assert hasattr(cls, "save") and hasattr(cls, "delete"), cls.entity


def test_role_assignment_refuses_update_rather_than_guessing():
    """openBIS has no update for a role assignment; it is created and deleted."""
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
