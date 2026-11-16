"""``OpenBisObject`` — the pybis surface, mixed into the generated DTOs.

A compat class is its DTO: ``class Sample(_Entity, dto.Sample)``. A response is rebuilt straight
into it (the compat client's ``dto_class_for`` picks the subclass), so the typed V3 fields and the
pybis API are one object. pybis state — the client, pending relationship edits, which attributes
changed — lives in ``_``-prefixed attributes, which the serializer never sends.

Attribute access is the DTO's own: ``sample.permId`` is a ``SamplePermId`` (equal to its string),
``sample.space`` a ``Space``. Assigning a relationship field records an edit instead of replacing
the fetched data; ``save()`` sends it.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from .._generated import dto
from ..dto_base import DtoBase, is_id, text_of
from ..errors import LLPybisError
from ..typeinfo import fields_for
from .attributes import AttrHolder
from .properties import PropertyHolder, PropertyTypeInfo


class OpenBisObject(DtoBase):
    """Base for ``Sample``, ``Experiment``, ``Project``, ``Space``, ``DataSet`` and friends.

    Deserialized objects are built without ``__init__``, so every piece of state is created on
    first use.
    """

    #: pybis entity name, e.g. ``sample``; set by each subclass
    entity: ClassVar[str] = ""
    #: fields whose assignment is recorded as a relationship edit rather than written
    relationship_attrs: ClassVar[frozenset[str]] = frozenset()
    #: generated creation/update DTO names; their fields are what may be assigned
    creation_cls: ClassVar[str | None] = None
    update_cls: ClassVar[str | None] = None
    #: attribute -> id DTO, for fields that take an id object (``vocabularyCode``)
    id_fields: ClassVar[dict[str, str]] = {}
    #: the client method returning this entity's full type, property assignments included
    type_getter: ClassVar[str | None] = None

    def __init__(
        self,
        openbis_obj: Any = None,
        type_: Any = None,
        data: Any = None,
        props: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        state = self.__dict__
        # The generated __init__ assigns every field; those writes are defaults, not edits.
        state["_loading"] = True
        super().__init__()
        del state["_loading"]
        state["_openbis"] = openbis_obj
        state["_is_new"] = data is None
        if type_ is not None:
            state["type"] = type_

        if data is not None:
            self._set_data(data)
        for key, value in kwargs.items():
            setattr(self, key, value)
        if props:
            for key, value in props.items():
                self.p[key] = value

    # -- state -----------------------------------------------------------------

    @property
    def openbis(self) -> Any:
        """The client this object was loaded through or created with."""
        return self.__dict__.get("_openbis")

    @property
    def a(self) -> AttrHolder:
        holder = self.__dict__.get("_a")
        if holder is None:
            holder = self.__dict__["_a"] = AttrHolder(self)
        return holder

    attrs = a

    @property
    def p(self) -> PropertyHolder:
        holder = self.__dict__.get("_p")
        if holder is None:
            values = self.__dict__.get("properties")
            if values is None:
                values = self.__dict__["properties"] = {}
            holder = PropertyHolder(values, _property_types(self._full_type()))
            self.__dict__["_p"] = holder
        return holder

    def _full_type(self) -> Any:
        """The entity type with its property assignments, which ``p`` validates against.

        A search returns the type without them, so — as pybis does for every sample — the full
        type is read through the client's type cache; here only once ``p`` is first used.
        """
        type_ = self.__dict__.get("type")
        if not isinstance(type_, DtoBase) or type_.__dict__.get("propertyAssignments") is not None:
            return type_
        getter = getattr(self.openbis, type(self).type_getter or "", None)
        if getter is None:
            return type_
        try:
            return getter(text_of(type_))
        except LLPybisError:
            return type_

    props = p

    @property
    def data(self) -> Any:
        """The object itself: there is no separate DTO behind it."""
        return self

    @property
    def is_new(self) -> bool:
        return bool(self.__dict__.get("_is_new", False))

    def _is_modified(self) -> bool:
        holder = self.__dict__.get("_p")
        attrs = self.__dict__.get("_a")
        return bool(
            self.__dict__.get("_dirty")
            or (holder is not None and holder.changed())
            or (attrs is not None and (attrs.pending_edits() or attrs.pending_annotations()))
        )

    def _changed_attrs(self) -> set[str]:
        """Attributes written since the object was loaded or last saved."""
        state = self.__dict__
        dirty: set[str] = state.setdefault("_dirty", set())
        # `obj.metaData[key] = value` mutates in place and never reaches __setattr__.
        for name, before in state.get("_loaded_mutable", {}).items():
            if state.get(name) != before:
                dirty.add(name)
        return dirty

    def _on_load(self) -> None:
        """Make the freshly loaded fields the clean baseline.

        Run once the fields are in place, by ``_set_data`` and by deserialization.
        """
        state = self.__dict__
        state["_is_new"] = False
        state["_dirty"] = set()
        # Rebound on next use to the new properties dict and type.
        state.pop("_p", None)
        self._snapshot_mutable()

    def _snapshot_mutable(self) -> None:
        """Remember each writable container field as loaded, to detect in-place edits."""
        state = self.__dict__
        writable = type(self)._allowed_attrs() - type(self).relationship_attrs - {"properties", "props"}
        state["_loaded_mutable"] = {
            name: _copy_container(value)
            for name, value in state.items()
            if name in writable and isinstance(value, (dict, list, set))
        }

    def _set_data(self, data: Any) -> None:
        """Load a DTO or plain dict into this object, leaving it clean."""
        source = data._public() if isinstance(data, DtoBase) else dict(data or {})
        self.__dict__.update(source)
        if isinstance(data, DtoBase) and self.__dict__.get("_openbis") is None:
            self.__dict__["_openbis"] = data.__dict__.get("_openbis")
        self._on_load()

    def _client(self) -> Any:
        client = self.openbis
        if client is None:
            raise LLPybisError(f"{type(self).__name__} is not attached to an Openbis connection")
        return client

    def _api(self) -> Any:
        client = self._client()
        return getattr(client, "v3", client)

    # -- attribute plumbing ----------------------------------------------------

    def __getattr__(self, name: str) -> Any:
        # Only reached for names that are not fields: the relationship helpers on `a`
        # (sample.add_parents(...), sample.set_parent_metadata(...)).
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return getattr(self.a, name)
        except AttributeError:
            raise AttributeError(
                f"{type(self).__name__} has no attribute '{name}'"
            ) from None

    @classmethod
    def _allowed_attrs(cls) -> frozenset[str]:
        """What may be assigned: the entity's own fields and its creation/update DTO fields."""
        cached = _ALLOWED.get(cls)
        if cached is None:
            names = {info.attr for info in fields_for(cls).values()}
            for dto_name in (cls.creation_cls, cls.update_cls):
                if dto_name:
                    for info in fields_for(getattr(dto, dto_name)).values():
                        names.add(info.attr)
                        # spaceId -> space, parentIds -> parents
                        for suffix, plural in (("Ids", "s"), ("Id", "")):
                            if info.attr.endswith(suffix):
                                names.add(info.attr[: -len(suffix)] + plural)
            cached = frozenset(names | cls.relationship_attrs | set(cls.id_fields))
            _ALLOWED[cls] = cached
        return cached

    def __setattr__(self, name: str, value: Any) -> None:
        state = self.__dict__
        if name.startswith("_") or "_loading" in state:
            state[name] = value
            return
        name = _ALIASES.get(name, name)
        if name in ("props", "properties"):
            for key, val in (value or {}).items():
                self.p[key] = val
            return
        if name in type(self).relationship_attrs:
            self.a.set_relationship(name, value)
            return
        if isinstance(getattr(type(self), name, None), property):
            object.__setattr__(self, name, value)
            return
        allowed = type(self)._allowed_attrs()
        if name not in allowed:
            raise LLPybisError(
                f"No such attribute: «{name}» for {type(self).entity or type(self).__name__}. "
                f"Allowed attributes are: {', '.join(sorted(allowed))}"
            )
        state[name] = value
        self._changed_attrs().add(name)

    def __getitem__(self, name: str) -> Any:
        """pybis's ``.data`` was the raw JSON dict; reading a field by name keeps
        ``obj.data["code"]`` working."""
        try:
            return getattr(self, name)
        except AttributeError:
            raise KeyError(name) from None

    def __dir__(self) -> list[str]:
        return sorted(set(dir(type(self))) | set(self._public()) | set(dir(self.a)))

    def __repr__(self) -> str:
        state = self.__dict__
        ident = state.get("identifier") or state.get("permId") or state.get("code") or "(new)"
        return f"{type(self).__name__}({ident})"

    # -- deletion --------------------------------------------------------------

    def mark_to_be_deleted(self) -> None:
        self.__dict__["_to_be_deleted"] = True

    def unmark_to_be_deleted(self) -> None:
        self.__dict__["_to_be_deleted"] = False

    def is_marked_to_be_deleted(self) -> bool:
        return bool(self.__dict__.get("_to_be_deleted", False))

    def delete(self, reason: str, permanently: bool = False) -> None:
        raise NotImplementedError(
            f"{type(self).__name__}.delete is provided by the concrete entity class"
        )

    # -- persistence -----------------------------------------------------------

    def save(self) -> "OpenBisObject":
        raise NotImplementedError(
            f"{type(self).__name__}.save is provided by the concrete entity class"
        )


_ALLOWED: dict[type, frozenset[str]] = {}

#: pybis's ELN spellings, accepted on assignment
_ALIASES = {"collection": "experiment", "object": "sample"}

#: attribute -> (permId class, identifier class) for the ``set<Attr>Id`` setters
_ID_CLASSES: dict[str, tuple[str, str | None]] = {
    "type": ("EntityTypePermId", None),
    "space": ("SpacePermId", None),
    "project": ("ProjectPermId", "ProjectIdentifier"),
    "experiment": ("ExperimentPermId", "ExperimentIdentifier"),
    "sample": ("SamplePermId", "SampleIdentifier"),
    "dataStore": ("DataStorePermId", None),
    "leader": ("PersonPermId", None),
}


def assign(
    target: Any, attrs: dict[str, Any], id_fields: dict[str, str] | None = None,
    skip_none: bool = True,
) -> None:
    """Copy attributes onto a creation/update DTO via its setters.

    ``space`` goes to ``setSpaceId`` as an id DTO, ``code`` to ``setCode``. An attribute the DTO
    has no setter for raises: silently dropping it would report a save that did not happen.
    ``id_fields`` names fields taking an id object under a different name
    (``vocabularyCode`` -> ``setVocabularyId(VocabularyPermId(...))``).
    """
    id_fields = id_fields or {}
    for name, value in attrs.items():
        if name.startswith("_") or (value is None and skip_none):
            continue
        capital = name[:1].upper() + name[1:]
        if name in id_fields:
            # pybis's new_term() uppercases a *Code-suffixed key; others pass through unchanged.
            base = name[:-4] if name.endswith("Code") else name
            setter = getattr(target, f"set{base[:1].upper()}{base[1:]}Id", None)
            if setter is not None:
                text = text_of(value)
                setter(getattr(dto, id_fields[name])(
                    permId=text.upper() if name.endswith("Code") else text
                ))
                continue
        elif hasattr(target, f"set{capital}"):
            getattr(target, f"set{capital}")(value)
            continue
        elif hasattr(target, f"set{capital}Id"):
            getattr(target, f"set{capital}Id")(_as_id(name, value))
            continue
        raise LLPybisError(f"«{name}» cannot be set on a {type(target).__name__}")


def _copy_container(value: Any) -> Any:
    return type(value)(value)


def update_metadata(update: Any, before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Put changed and new keys, remove dropped ones. Whether anything changed."""
    metadata = update.getMetaData()
    changed = False
    for key, value in after.items():
        if before.get(key) != value:
            metadata.put(key, value)
            changed = True
    removed = [key for key in before if key not in after]
    if removed:
        metadata.remove(removed)
        changed = True
    return changed


#: generated permIds are ``<yyyyMMddHHmmssSSS>-<sequence>``
_PERM_ID = re.compile(r"\d{17}-\d+")


def is_perm_id(text: str) -> bool:
    return _PERM_ID.fullmatch(text) is not None


#: path segments an identifier has at each level; a sample may sit in a space, a project or neither
_IDENTIFIER_SEGMENTS = {"project": (2,), "experiment": (3,), "sample": (1, 2, 3)}


def check_identifier(level: str, text: str) -> None:
    """Raise unless ``text`` is a well-formed ``/…`` identifier of a ``level`` entity."""
    parts = text[1:].split("/")
    allowed = _IDENTIFIER_SEGMENTS.get(level)
    if allowed is not None and (len(parts) not in allowed or not all(parts)):
        raise LLPybisError(f"«{text}» is not a valid {level} identifier")


def _as_id(name: str, value: Any) -> Any:
    """An id DTO for ``set<Name>Id``: an id or entity as-is, a string by its shape."""
    if value is None or is_id(value):
        return value
    if isinstance(value, DtoBase):
        perm_id = value.__dict__.get("permId")
        if is_id(perm_id):
            return perm_id
    classes = _ID_CLASSES.get(name)
    if classes is None:
        raise LLPybisError(f"Give «{name}» as an id object or entity, not {value!r}")
    perm_id_cls, identifier_cls = classes
    text = text_of(value)
    if identifier_cls is not None and not text.startswith("/") and not is_perm_id(text):
        raise LLPybisError(f"«{text}» is neither an identifier nor a permId")
    if identifier_cls is not None and text.startswith("/"):
        check_identifier(name, text)
        return getattr(dto, identifier_cls)(identifier=text)
    return getattr(dto, perm_id_cls)(permId=text)


def _field(value: Any, name: str) -> Any:
    """One field of a DTO or plain dict, read without triggering a not-fetched getter."""
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, "__dict__", {}).get(name)


def _property_types(type_: Any) -> dict[str, PropertyTypeInfo]:
    """Property assignments of an entity type, as the holder wants them."""
    if type_ is None:
        return {}
    assignments = getattr(type_, "property_assignments", None)
    if assignments is None:
        assignments = _field(type_, "propertyAssignments")
    out: dict[str, PropertyTypeInfo] = {}
    for assignment in assignments or []:
        info = _assignment_to_info(assignment)
        if info is not None:
            out[info.code] = info
    return out


def _assignment_to_info(assignment: Any) -> PropertyTypeInfo | None:
    prop = _field(assignment, "propertyType")
    code = _field(prop, "code")
    if not code:
        return None
    terms = _field(prop, "terms")
    return PropertyTypeInfo(
        code=str(code).upper(),
        label=_field(prop, "label"),
        data_type=_field(prop, "dataType"),
        mandatory=bool(_field(assignment, "mandatory") or False),
        multi_value=bool(_field(prop, "multiValue") or False),
        terms=[str(t).upper() for t in terms] if terms else None,
    )
