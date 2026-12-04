"""pybis-compatible attribute and relationship access (``sample.a``).

pybis exposes the same set/add/del triple for each relationship kind (parents, children,
containers, components, tags, users). They differ only in the field they touch, so they are
generated from one table here rather than written out thirty times.

``tags``, ``get_container`` and ``download_attachments`` are adapted from pybis ``attribute.py``
(``api-openbis-python3-pybis/src/python/pybis/``) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763`` (Copyright ETH Zürich, Scientific IT Services;
Apache License, Version 2.0).
Modified: built on the generated DTOs.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Callable, Iterable

from .._generated import dto
from ..dto_base import text_of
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


class AttrHolder:
    """``entity.a`` — attributes and relationships of one entity.

    A view over the owning object's own fields, plus the relationship and annotation edits that
    the owner turns into a V3 creation or update when it is saved.
    """

    def __init__(self, owner: Any) -> None:
        self.__dict__["_owner"] = owner
        # Relationship edits are recorded rather than applied, so a save can express them as the
        # set/add/remove actions the V3 API expects.
        self.__dict__["_edits"] = {}
        # Per-edge annotation edits, keyed by the related entity: {related: {side: {...}}}.
        self.__dict__["_annotations"] = {}

    # -- raw access ------------------------------------------------------------

    def _fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = self.__dict__["_owner"].__dict__
        return fields

    def all(self) -> dict[str, Any]:
        return {k: v for k, v in self._fields().items() if not k.startswith("_")}

    def get_type(self) -> Any:
        return self._fields().get("type")

    @property
    def tags(self) -> list[str] | None:
        """Codes of the entity's tags; ``None`` when they were not fetched."""
        tags = self._fields().get("tags")
        if tags is None:
            return None
        return [getattr(tag, "code", None) or text_of(tag) for tag in tags]

    def get_container(self, **kwargs: Any) -> Any:
        """The container this entity is a component of, fetched; ``None`` without one."""
        container = self._fields().get("container")
        if container is None:
            return None
        owner = self.__dict__["_owner"]
        entity = "dataset" if owner.entity == "dataSet" else owner.entity
        return getattr(owner._client(), f"get_{entity}")(text_of(container), **kwargs)

    def download_attachments(self, destination_folder: str | None = None) -> list[str]:
        """Write the attachments of a sample, experiment or project to ``destination_folder``
        (default: the working directory) and return the written paths."""
        owner = self.__dict__["_owner"]
        kind = owner.entity[:1].upper() + owner.entity[1:]
        fetch_options = getattr(dto, f"{kind}FetchOptions")()
        fetch_options.withAttachments().withContent()
        found = getattr(owner._api(), f"get{kind}s")(
            [getattr(dto, owner.perm_id_cls)(permId=text_of(owner.permId))], fetch_options
        )
        entity = next(iter(found.values()), None)
        folder = Path(destination_folder) if destination_folder is not None else Path.cwd()
        written = []
        for attachment in getattr(entity, "attachments", None) or []:
            target = folder / Path(str(attachment.fileName)).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_attachment_bytes(attachment.content))
            written.append(str(target))
        return written

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        fields = self._fields()
        if name in fields:
            return fields[name]
        raise AttributeError(
            f"{self.__dict__['_owner'].entity} has no attribute '{name}'"
        )

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            self.__dict__[name] = value
            return
        setattr(self.__dict__["_owner"], name, value)

    def __dir__(self) -> list[str]:
        return sorted(set(self.all()) | set(RELATIONSHIPS) | set(dir(type(self))))

    def __repr__(self) -> str:
        rows = {k: v for k, v in self.all().items() if v is not None}
        if not rows:
            return f"<{self.__dict__['_owner'].entity}: no attributes>"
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
        key = text_of(related)
        edges: dict[Any, dict[str, dict[str, Any]]] = self.__dict__["_annotations"]
        edge = edges.setdefault(key, {})
        return edge.setdefault(side, {"add": {}, "remove": [], "set": None})

    def set_parent_metadata(self, related: Any, annotations: dict[str, str]) -> None:
        """Replace the parent-side annotations on the edge to ``related``."""
        self._annotation_edit(related, "parent")["set"] = dict(annotations)

    def set_child_metadata(self, related: Any, annotations: dict[str, str]) -> None:
        """Replace the child-side annotations on the edge to ``related``."""
        self._annotation_edit(related, "child")["set"] = dict(annotations)

    def add_parent_metadata(self, related: Any, annotations: dict[str, str]) -> None:
        """Merge keys into the parent-side annotations, leaving others untouched."""
        self._annotation_edit(related, "parent")["add"].update(annotations)

    def add_child_metadata(self, related: Any, annotations: dict[str, str]) -> None:
        """Merge keys into the child-side annotations, leaving others untouched."""
        self._annotation_edit(related, "child")["add"].update(annotations)

    def del_parent_metadata(self, related: Any, keys: Iterable[str] | str) -> None:
        self._annotation_edit(related, "parent")["remove"].extend(_as_list(keys))

    def del_child_metadata(self, related: Any, keys: Iterable[str] | str) -> None:
        self._annotation_edit(related, "child")["remove"].extend(_as_list(keys))

    def get_parent_metadata(self, related: Any) -> dict[str, str]:
        """Parent-side annotations as last read from the server."""
        return self._stored_annotations("parentsRelationships", related, "parentAnnotations")

    def get_child_metadata(self, related: Any) -> dict[str, str]:
        """Child-side annotations as last read from the server."""
        return self._stored_annotations("childrenRelationships", related, "childAnnotations")

    def _stored_annotations(self, field: str, related: Any, side: str) -> dict[str, str]:
        relationships = self._fields().get(field) or {}
        wanted = text_of(related)
        for key, relationship in relationships.items():
            if text_of(key) != wanted:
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

    def get_relationship(self, field: str) -> Any:
        """The related entities; an entity that can look up an unfetched relation does."""
        if field not in RELATIONSHIPS:
            raise LLPybisError(f"Unknown relationship '{field}'")
        lookup = getattr(self.__dict__["_owner"], "_relation", None)
        if lookup is not None:
            return lookup(field)
        return _as_list(self._fields().get(field))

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

    def getter(self: AttrHolder, **kwargs: Any) -> Any:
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
        getter.__doc__ = (
            f"The entity's {plural}: as fetched, or read from the server when they were not "
            f"(name them in ``attrs`` to fetch them up front)."
        )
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


def _attachment_bytes(content: Any) -> bytes:
    """A ``byte[]`` arrives base64-encoded in JSON."""
    if isinstance(content, str):
        return base64.b64decode(content)
    return bytes(content or b"")
