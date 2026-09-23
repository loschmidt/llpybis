"""Builds the regular ``get_x`` / ``get_xs`` pairs from :mod:`llpybis.compat.registry`.

Each pair is the same code with a different criteria class, fetch-options class and facade method,
so they are attached from one implementation rather than written out entity by entity. Anything
irregular is written by hand on :class:`llpybis.compat.facade.Openbis`, which takes precedence:
these are only installed for names the class does not already define.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from .._generated import dto
from ..errors import LLPybisError
from .registry import ALIASES, FAMILIES, EntityFamily
from .things import Things


def _search(
    client: Any,
    family: EntityFamily,
    code: Any,
    start_with: int | None,
    count: int | None,
    **filters: Any,
) -> Things[Any]:
    criteria = getattr(dto, family.criteria)()
    if code is not None:
        _apply_identifier(criteria, family, code)
    for name, value in filters.items():
        if value is None:
            continue
        _apply_filter(criteria, name, value)

    fetch_options = getattr(dto, family.fetch_options)()
    if family.with_property_assignments and hasattr(fetch_options, "withPropertyAssignments"):
        fetch_options.withPropertyAssignments().withPropertyType()
    if start_with is not None and hasattr(fetch_options, "setFrom"):
        fetch_options.setFrom(start_with)
    if count is not None and hasattr(fetch_options, "setCount"):
        fetch_options.setCount(count)

    result = getattr(client.v3, family.search_method)(criteria, fetch_options)
    return Things(
        client,
        family.singular,
        objects=[_wrap(client, family, o) for o in result.getObjects() or []],
        identifier_name=family.identifier,
        totalCount=result.getTotalCount(),
        start_with=start_with,
        count=count,
    )


def _wrap(client: Any, family: EntityFamily, data: Any) -> Any:
    """A DTO becomes the family's compat object, so it carries save()/delete()."""
    from .simple_entities import CLASSES

    cls = CLASSES.get(family.singular)
    if cls is None:
        return data
    entity = cls(client)
    entity._set_data(data)
    return entity


def _apply_identifier(criteria: Any, family: EntityFamily, value: Any) -> None:
    """Match the single-item identifier, whatever the entity calls it."""
    # Some entities are addressed by an id *object*: withId().thatEquals(RoleAssignmentTechId(...)).
    if family.id_class is not None and hasattr(criteria, "withId"):
        criteria.withId().thatEquals(_as_id(family.id_class, value))
        return
    text = str(value)
    if family.criterion_builder is not None:
        getattr(criteria, family.criterion_builder)().thatEquals(text)
        return
    if family.identifier == "userId" and hasattr(criteria, "withUserId"):
        criteria.withUserId().thatEquals(text)
    elif family.identifier == "permId" and hasattr(criteria, "withPermId"):
        criteria.withPermId().thatEquals(text)
    elif hasattr(criteria, "withCode"):
        criteria.withCode().thatEquals(text)
    else:
        # Never fall through silently: criteria with no condition make the server return a 500.
        raise LLPybisError(
            f"{family.singular} cannot be looked up by {family.identifier}; "
            f"{type(criteria).__name__} offers no matching criterion"
        )


def _as_id(id_class: str, value: Any) -> Any:
    """Wrap a raw key in its id DTO, unless it already is one."""
    if hasattr(value, "JSON_TYPE"):
        return value
    factory = getattr(dto, id_class)
    field = "techId" if id_class.endswith("TechId") else "permId"
    raw: Any = value
    if field == "techId":
        raw = int(str(value))
    return factory(**{field: raw})


def _apply_filter(criteria: Any, name: str, value: Any) -> None:
    builder = "with" + name[:1].upper() + name[1:]
    method = getattr(criteria, builder, None)
    if method is None:
        raise LLPybisError(f"Unsupported filter '{name}' for {type(criteria).__name__}")
    target = method()
    if hasattr(target, "thatEquals"):
        target.thatEquals(str(value))
    elif hasattr(target, "withCode"):
        target.withCode().thatEquals(str(value))


def _make_plural(family: EntityFamily) -> Callable[..., Things[Any]]:
    def get_many(
        self: Any,
        code: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        **filters: Any,
    ) -> Things[Any]:
        return _search(self, family, code, start_with, count, **filters)

    get_many.__name__ = f"get_{family.plural}"
    get_many.__doc__ = (
        f"All {family.plural} matching the given filters, as ``Things``.\n\n"
        f":param code: match this {family.identifier}; omit for all {family.plural}.\n"
        f":param start_with: index of the first result, for paging.\n"
        f":param count: maximum number of results.\n"
        f":param filters: further criteria, named after the search builders on\n"
        f"    ``{family.criteria}`` — ``registrator=\"admin\"`` uses\n"
        f"    ``withRegistrator()``. An unsupported name raises ``LLPybisError``\n"
        f"    naming the criteria class, so the valid set is discoverable.\n"
    )
    return get_many


def _make_singular(family: EntityFamily) -> Callable[..., Any]:
    def get_one(self: Any, code: Any, only_data: bool = False, **kwargs: Any) -> Any:
        found = _search(self, family, code, None, None)
        if len(found) == 0:
            raise LLPybisError(f"No such {family.singular}: {code}")
        item = found[0]
        return item.data if only_data and hasattr(item, "data") else item

    get_one.__name__ = f"get_{family.singular}"
    get_one.__doc__ = (
        f"One {family.singular}, by {family.identifier}.\n\n"
        f":param code: the {family.singular}'s {family.identifier}.\n"
        f":param only_data: return the raw DTO instead of the wrapper.\n"
        f":raises LLPybisError: if no {family.singular} matches.\n"
    )
    return get_one


def _make_constructor(family: EntityFamily) -> Callable[..., Any]:
    def new_entity(self: Any, code: Any = None, **kwargs: Any) -> Any:
        from .simple_entities import CLASSES

        entity = CLASSES[family.singular](self)
        if code is not None:
            setattr(entity, family.identifier if family.identifier != "id" else "code", code)
        for key, value in kwargs.items():
            setattr(entity, key, value)
        return entity

    name = family.new_name or f"new_{family.singular}"
    new_entity.__name__ = name
    new_entity.__doc__ = (
        f"An unsaved {family.singular}; call ``save()`` to create it.\n\n"
        f":param code: its {family.identifier}.\n"
        f":param kwargs: any other attribute of the {family.singular}, set before\n"
        f"    saving — the fields of ``{family.creation}``, minus the ``set``\n"
        f"    prefix and lowercased: ``setDescription`` is ``description=...``.\n"
    )
    return new_entity


def install(cls: type) -> list[str]:
    """Attach the regular getters to ``cls``, leaving hand-written ones alone.

    Returns the names installed, so a test can assert the surface is complete.
    """
    installed: list[str] = []
    for family in FAMILIES:
        for name, factory in (
            (f"get_{family.plural}", _make_plural),
            (f"get_{family.singular}", _make_singular),
        ):
            # A hand-written method always wins: some entities need more than the common shape.
            if name in vars(cls):
                continue
            setattr(cls, name, factory(family))
            installed.append(name)

    for family in FAMILIES:
        if family.creation is None:
            continue
        name = family.new_name or f"new_{family.singular}"
        if name not in vars(cls):
            setattr(cls, name, _make_constructor(family))
            installed.append(name)

    for alias, target in ALIASES.items():
        if alias not in vars(cls) and hasattr(cls, target):
            setattr(cls, alias, getattr(cls, target))
            installed.append(alias)
    return installed


def family_names() -> Sequence[str]:
    """Every getter name the registry is expected to provide."""
    names: list[str] = []
    for family in FAMILIES:
        names.append(f"get_{family.singular}")
        names.append(f"get_{family.plural}")
        if family.creation is not None:
            names.append(family.new_name or f"new_{family.singular}")
    names.extend(ALIASES)
    return names
