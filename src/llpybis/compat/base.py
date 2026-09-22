"""``OpenBisObject`` — the pybis-compatible entity base.

An entity delegates attribute access to :class:`AttrHolder` (``.a``) and property access to
:class:`PropertyHolder` (``.p`` / ``.props``), and knows how to save itself through the generated
V3 API.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..dto_base import DtoBase
from ..errors import LLPybisError
from .attributes import AttrHolder
from .properties import PropertyHolder, PropertyTypeInfo


def _as_text(value: Any) -> Any:
    """An id DTO rendered as its bare value; anything else untouched."""
    return str(value) if isinstance(value, DtoBase) else value


class OpenBisObject:
    """Base for ``Sample``, ``Experiment``, ``Project``, ``Space``, ``DataSet`` and friends."""

    #: pybis entity name, e.g. ``sample``; set by each subclass
    entity: ClassVar[str] = ""

    def __init__(
        self,
        openbis_obj: Any,
        type_: Any = None,
        data: Any = None,
        props: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self.__dict__["openbis"] = openbis_obj
        self.__dict__["_type"] = type_
        self.__dict__["_is_new"] = data is None
        self.__dict__["_to_be_deleted"] = False
        self.__dict__["a"] = AttrHolder(openbis_obj, self.entity, type_)
        self.__dict__["p"] = PropertyHolder(openbis_obj, _property_types(type_))

        if data is not None:
            self._set_data(data)
        for key, value in kwargs.items():
            setattr(self, key, value)
        if props:
            for key, value in props.items():
                self.p[key] = value

    # -- data ------------------------------------------------------------------

    def _set_data(self, data: Any) -> None:
        """Load a V3 DTO (or plain dict) into this entity."""
        self.__dict__["_data"] = data
        self.__dict__["_is_new"] = False
        attrs = _to_dict(data)
        self.a(attrs)
        for code, value in (attrs.get("properties") or {}).items():
            self.p._set_raw(code, value)

    @property
    def data(self) -> Any:
        return self.__dict__.get("_data")

    @property
    def attrs(self) -> AttrHolder:
        holder: AttrHolder = self.__dict__["a"]
        return holder

    @property
    def props(self) -> PropertyHolder:
        holder: PropertyHolder = self.__dict__["p"]
        return holder

    @property
    def is_new(self) -> bool:
        flag: bool = self.__dict__["_is_new"]
        return flag

    @property
    def permId(self) -> Any:
        """The permId as a string, as pybis exposes it.

        A create returns an id DTO rather than a bare value, and callers pass this straight
        into the next request — nesting it inside another id makes the server answer 500.
        """
        return _as_text(self.__dict__["a"].all().get("permId"))

    @property
    def identifier(self) -> Any:
        return _as_text(self.__dict__["a"].all().get("identifier"))

    @property
    def code(self) -> Any:
        return self.__dict__["a"].all().get("code")

    @property
    def type(self) -> Any:
        return self.__dict__["_type"] or self.__dict__["a"].all().get("type")

    # -- attribute plumbing ----------------------------------------------------

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return getattr(self.__dict__["a"], name)
        except AttributeError:
            pass
        # A wrapper stands in for the DTO it wraps, so the generated getters keep working:
        # get_deletions()[0].getId() should not break just because the result is wrapped.
        if name.startswith("get") and len(name) > 3:
            field = name[3].lower() + name[4:]
            attrs = self.__dict__["a"].all()
            if field in attrs:
                return lambda: attrs[field]
        raise AttributeError(
            f"{type(self).__name__} has no attribute '{name}'"
        ) from None

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_") or name in ("openbis", "a", "p"):
            self.__dict__[name] = value
            return
        if name in ("props", "properties"):
            for key, val in (value or {}).items():
                self.p[key] = val
            return
        setattr(self.__dict__["a"], name, value)

    def __dir__(self) -> list[str]:
        return sorted(set(dir(type(self))) | set(self.__dict__["a"].all()))

    def __repr__(self) -> str:
        ident = self.identifier or self.permId or self.code or "(new)"
        return f"{type(self).__name__}({ident})"

    # -- deletion --------------------------------------------------------------

    def mark_to_be_deleted(self) -> None:
        self.__dict__["_to_be_deleted"] = True

    def unmark_to_be_deleted(self) -> None:
        self.__dict__["_to_be_deleted"] = False

    def is_marked_to_be_deleted(self) -> bool:
        flag: bool = self.__dict__["_to_be_deleted"]
        return flag

    def delete(self, reason: str, permanently: bool = False) -> None:
        raise NotImplementedError(
            f"{type(self).__name__}.delete is provided by the concrete entity class"
        )

    # -- persistence -----------------------------------------------------------

    def save(self) -> "OpenBisObject":
        raise NotImplementedError(
            f"{type(self).__name__}.save is provided by the concrete entity class"
        )


def _to_dict(data: Any) -> dict[str, Any]:
    """Accept either a generated DTO or a plain dict."""
    if data is None:
        return {}
    if isinstance(data, dict):
        return data
    return {k: v for k, v in vars(data).items() if not k.startswith("_")}


def _property_types(type_: Any) -> dict[str, PropertyTypeInfo]:
    """Property assignments of an entity type, as the holder wants them."""
    if type_ is None:
        return {}
    assignments = getattr(type_, "property_assignments", None)
    if assignments is None:
        assignments = _to_dict(getattr(type_, "data", None)).get("propertyAssignments")
    out: dict[str, PropertyTypeInfo] = {}
    for assignment in assignments or []:
        info = _assignment_to_info(assignment)
        if info is not None:
            out[info.code] = info
    return out


def _assignment_to_info(assignment: Any) -> PropertyTypeInfo | None:
    raw = assignment if isinstance(assignment, dict) else _to_dict(assignment)
    prop = raw.get("propertyType")
    prop_dict = prop if isinstance(prop, dict) else _to_dict(prop)
    code = prop_dict.get("code")
    if not code:
        return None
    terms = prop_dict.get("terms")
    return PropertyTypeInfo(
        code=str(code).upper(),
        label=prop_dict.get("label"),
        data_type=prop_dict.get("dataType"),
        mandatory=bool(raw.get("mandatory", False)),
        multi_value=bool(prop_dict.get("multiValue", False)),
        terms=[str(t).upper() for t in terms] if terms else None,
    )
