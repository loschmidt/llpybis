"""pybis-compatible attribute and relationship access (``sample.a``).

pybis exposes the same set/add/del triple for each relationship kind (parents, children,
containers, components, tags, users). They differ only in the field they touch, so they are
generated from one table here rather than written out thirty times.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from ..errors import LLPybisError

#: relationship name -> the identifier kind its members are resolved to
RELATIONSHIPS: dict[str, str] = {
    "parents": "sample",
    "children": "sample",
    "container": "sample",
    "components": "sample",
    "tags": "tag",
    "users": "person",
    "attachments": "attachment",
}

#: attributes every entity carries, used to decide what `.a` answers
COMMON_ATTRIBUTES = (
    "code",
    "permId",
    "identifier",
    "type",
    "space",
    "project",
    "experiment",
    "registrator",
    "registrationDate",
    "modifier",
    "modificationDate",
    "frozen",
)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _relation_key(related: Any) -> str:
    """Stable key for a related entity, however it was referred to.

    A relationship map is keyed by the related sample, which may arrive as a permId string, an
    identifier, a generated id DTO or an entity object; all of these must address the same edge.
    """
    if isinstance(related, str):
        return related
    for attr in ("permId", "identifier", "code"):
        value = getattr(related, attr, None)
        if value is None:
            continue
        # A permId DTO nests the string one level down.
        inner = getattr(value, "permId", None) or getattr(value, "identifier", None)
        return str(inner if inner is not None else value)
    if isinstance(related, dict):
        for attr in ("permId", "identifier", "code"):
            if related.get(attr):
                return str(related[attr])
    return str(related)


class AttrHolder:
    """``entity.a`` — attributes and relationships of one entity.

    Holds a plain dict of attribute values plus pending relationship edits, which the owning
    entity turns into a V3 creation or update when it is saved.
    """

    def __init__(self, openbis_obj: Any, entity: str, type_: Any = None) -> None:
        self.__dict__["_openbis"] = openbis_obj
        self.__dict__["_entity"] = entity
        self.__dict__["_type"] = type_
        self.__dict__["_data"] = {}
        # Relationship edits are recorded rather than applied, so a save can express them as the
        # set/add/remove actions the V3 API expects.
        self.__dict__["_edits"] = {}
        # Per-edge annotation edits, keyed by the related entity: {related: {side: {...}}}.
        self.__dict__["_annotations"] = {}

    # -- raw access ------------------------------------------------------------

    def __call__(self, data: dict[str, Any]) -> None:
        """Load server data into the holder."""
        self.__dict__["_data"] = dict(data or {})

    @property
    def _data_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = self.__dict__["_data"]
        return d

    def all(self) -> dict[str, Any]:
        return dict(self.__dict__["_data"])

    def get_type(self) -> Any:
        return self.__dict__["_type"] or self.__dict__["_data"].get("type")

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        data = self.__dict__["_data"]
        if name in data:
            return data[name]
        raise AttributeError(
            f"{self.__dict__['_entity']} has no attribute '{name}'"
        )

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            self.__dict__[name] = value
            return
        self.__dict__["_data"][name] = value

    def __dir__(self) -> list[str]:
        return sorted(set(self.__dict__["_data"]) | set(RELATIONSHIPS))

    def __repr__(self) -> str:
        rows = {k: v for k, v in self.__dict__["_data"].items() if v is not None}
        if not rows:
            return f"<{self.__dict__['_entity']}: no attributes>"
        width = max(len(k) for k in rows)
        return "\n".join(f"{k.ljust(width)}  {v!r}" for k, v in sorted(rows.items()))

    # -- relationships ---------------------------------------------------------

    def _edit(self, field: str) -> dict[str, list[Any]]:
        edits: dict[str, dict[str, list[Any]]] = self.__dict__["_edits"]
        return edits.setdefault(field, {"set": [], "add": [], "remove": []})

    def pending_edits(self) -> dict[str, dict[str, list[Any]]]:
        """Recorded relationship changes, for the owning entity's save."""
        edits: dict[str, dict[str, list[Any]]] = self.__dict__["_edits"]
        return {f: e for f, e in edits.items() if any(e.values())}

    def clear_edits(self) -> None:
        self.__dict__["_edits"] = {}
        self.clear_annotations()

    # -- relationship annotations ---------------------------------------------
    # openBIS stores annotations on the parent<->child *edge*, not on either sample: one
    # RelationshipUpdate per related entity, carrying a `parentAnnotations` and a
    # `childAnnotations` map that label the two ends of that single edge. The server decides
    # which sample is the parent, so these are addressed per edge rather than per direction.

    def _annotation_edit(self, related: Any, side: str) -> dict[str, Any]:
        key = _relation_key(related)
        edges: dict[Any, dict[str, dict[str, Any]]] = self.__dict__["_annotations"]
        edge = edges.setdefault(key, {})
        return edge.setdefault(side, {"add": {}, "remove": [], "set": None})

    def set_parent_metadata(self, parent: Any, annotations: dict[str, str]) -> None:
        """Replace the parent-side annotations on the edge to ``parent``."""
        self._annotation_edit(parent, "parent")["set"] = dict(annotations)

    def set_child_metadata(self, child: Any, annotations: dict[str, str]) -> None:
        """Replace the child-side annotations on the edge to ``child``."""
        self._annotation_edit(child, "child")["set"] = dict(annotations)

    def add_parent_metadata(self, parent: Any, annotations: dict[str, str]) -> None:
        """Merge keys into the parent-side annotations, leaving others untouched."""
        self._annotation_edit(parent, "parent")["add"].update(annotations)

    def add_child_metadata(self, child: Any, annotations: dict[str, str]) -> None:
        """Merge keys into the child-side annotations, leaving others untouched."""
        self._annotation_edit(child, "child")["add"].update(annotations)

    def del_parent_metadata(self, parent: Any, keys: Iterable[str] | str) -> None:
        self._annotation_edit(parent, "parent")["remove"].extend(_as_list(keys))

    def del_child_metadata(self, child: Any, keys: Iterable[str] | str) -> None:
        self._annotation_edit(child, "child")["remove"].extend(_as_list(keys))

    def get_parent_metadata(self, parent: Any) -> dict[str, str]:
        """Parent-side annotations as last read from the server."""
        return self._stored_annotations("parentsRelationships", parent, "parentAnnotations")

    def get_child_metadata(self, child: Any) -> dict[str, str]:
        """Child-side annotations as last read from the server."""
        return self._stored_annotations("childrenRelationships", child, "childAnnotations")

    def _stored_annotations(self, field: str, related: Any, side: str) -> dict[str, str]:
        relationships = self.__dict__["_data"].get(field) or {}
        wanted = _relation_key(related)
        for key, relationship in relationships.items():
            if _relation_key(key) != wanted:
                continue
            rel = relationship if isinstance(relationship, dict) else vars(relationship)
            return dict(rel.get(side) or {})
        return {}

    def pending_annotations(self) -> dict[Any, dict[str, dict[str, Any]]]:
        """Recorded annotation changes, for the owning entity's save."""
        edges: dict[Any, dict[str, dict[str, Any]]] = self.__dict__["_annotations"]
        return {
            related: {
                side: edit
                for side, edit in sides.items()
                if edit["add"] or edit["remove"] or edit["set"] is not None
            }
            for related, sides in edges.items()
            if any(e["add"] or e["remove"] or e["set"] is not None for e in sides.values())
        }

    def clear_annotations(self) -> None:
        self.__dict__["_annotations"] = {}

    def get_relationship(self, field: str) -> list[Any]:
        if field not in RELATIONSHIPS:
            raise LLPybisError(f"Unknown relationship '{field}'")
        return _as_list(self.__dict__["_data"].get(field))

    def set_relationship(self, field: str, items: Any) -> None:
        edit = self._edit(field)
        edit["set"] = _as_list(items)
        edit["add"].clear()
        edit["remove"].clear()

    def add_relationship(self, field: str, items: Any) -> None:
        self._edit(field)["add"].extend(_as_list(items))

    def del_relationship(self, field: str, items: Any) -> None:
        self._edit(field)["remove"].extend(_as_list(items))


def _bind(field: str) -> tuple[Callable[..., Any], ...]:
    """Build the get/set/add/del quadruple for one relationship."""

    def getter(self: AttrHolder, **kwargs: Any) -> list[Any]:
        return self.get_relationship(field)

    def setter(self: AttrHolder, items: Any) -> None:
        self.set_relationship(field, items)

    def adder(self: AttrHolder, items: Any) -> None:
        self.add_relationship(field, items)

    def deleter(self: AttrHolder, items: Any) -> None:
        self.del_relationship(field, items)

    return getter, setter, adder, deleter


def _install_relationship_methods() -> None:
    """Attach get_/set_/add_/del_ methods for every relationship, as pybis exposes them."""
    singular = {"parents": "parent", "children": "child", "components": "component",
                "containers": "container", "tags": "tag", "users": "user",
                "attachments": "attachment"}
    for field in RELATIONSHIPS:
        plural = "containers" if field == "container" else field
        getter, setter, adder, deleter = _bind(field)
        one = singular.get(plural, plural.rstrip("s"))
        getter.__name__ = f"get_{plural}"
        setter.__name__ = f"set_{plural}"
        adder.__name__ = f"add_{plural}"
        deleter.__name__ = f"del_{plural}"
        # One docstring per shape: these are the same four methods for every relationship,
        # so describing them here is what `help()` and an IDE hover show for all of them.
        getter.__doc__ = f"The entity's {plural}. Returns the current list."
        setter.__doc__ = (
            f"Replace the {plural} outright. Takes codes, identifiers, permIds, "
            f"entities or id DTOs."
        )
        adder.__doc__ = (
            f"Add to the {plural}, leaving existing entries alone. Accepts one item or "
            f"a list. Takes effect on save()."
        )
        deleter.__doc__ = (
            f"Remove from the {plural}. Accepts one item or a list; removing something "
            f"that is not there is not an error. Takes effect on save()."
        )
        setattr(AttrHolder, f"get_{plural}", getter)
        setattr(AttrHolder, f"set_{plural}", setter)
        setattr(AttrHolder, f"add_{plural}", adder)
        setattr(AttrHolder, f"del_{plural}", deleter)
        # pybis also exposes the singular add/del for some kinds (add_parent, del_child).
        setattr(AttrHolder, f"add_{one}", adder)
        setattr(AttrHolder, f"del_{one}", deleter)


_install_relationship_methods()
