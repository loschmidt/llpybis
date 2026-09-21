"""Wrappers for the entities whose write side is the same shape for every family.

``Sample`` and friends are hand-written in :mod:`llpybis.compat.entities` because their creations
carry properties, relationships and metadata. A vocabulary, tag, person or plugin needs none of
that: create it from attributes, update the attributes that changed, delete it with a reason. So
one class serves all of them, parameterised by the entity family.

The getters return these instead of raw DTOs, which is what gives ``get_vocabulary(...).save()``
and ``.delete(reason)`` the behaviour pybis callers expect.
"""

from __future__ import annotations

from typing import Any

from .._generated import dto
from ..errors import LLPybisError
from .base import OpenBisObject
from .registry import FAMILIES, EntityFamily


class SimpleEntity(OpenBisObject):
    """An entity created and updated purely from its attributes."""

    #: set on each generated subclass
    family: EntityFamily

    def __init__(self, openbis_obj: Any, data: Any = None, **kwargs: Any) -> None:
        self.__dict__["_dirty"] = set()
        super().__init__(openbis_obj, data=data, **kwargs)

    def __setattr__(self, name: str, value: Any) -> None:
        if not name.startswith("_") and name not in ("openbis", "a", "p"):
            self.__dict__["_dirty"].add(name)
        super().__setattr__(name, value)

    # -- persistence -----------------------------------------------------------

    def _api(self) -> Any:
        client = self.__dict__["openbis"]
        if client is None:
            raise LLPybisError(f"{type(self).__name__} is not attached to an Openbis connection")
        return getattr(client, "v3", client)

    def save(self) -> "SimpleEntity":
        family = self.family
        if self.is_new:
            if family.create_method is None or family.creation is None:
                raise LLPybisError(f"openBIS cannot create a {family.singular}")
            creation = getattr(dto, family.creation)()
            _assign(creation, self.a.all())
            getattr(self._api(), family.create_method)([creation])
        else:
            if family.update_method is None or family.update is None:
                raise LLPybisError(
                    f"openBIS has no update for a {family.singular}; delete and recreate it"
                )
            update = getattr(dto, family.update)()
            _set_update_id(update, family, self._key())
            _assign(update, {k: self.a.all().get(k) for k in self.__dict__["_dirty"]})
            getattr(self._api(), family.update_method)([update])

        self.__dict__["_dirty"] = set()
        self._reload()
        return self

    def delete(self, reason: str, permanently: bool = False) -> None:
        family = self.family
        if family.delete_method is None:
            raise LLPybisError(f"openBIS cannot delete a {family.singular}")
        args: list[Any] = [[_id_for(family, self._key())]]
        if family.deletion_options is not None:
            options = getattr(dto, family.deletion_options)()
            options.setReason(reason)
            args.append(options)
        getattr(self._api(), family.delete_method)(*args)

    def _key(self) -> Any:
        """The value addressing this entity on the wire.

        permId wins over code: a tag's permId is ``/owner/CODE`` and the server rejects the bare
        code. A brand-new entity has no permId yet, so code is the fallback.
        """
        attrs = self.a.all()
        for name in ("permId", self.family.identifier, "code", "userId", "name"):
            value = attrs.get(name)
            if value is not None:
                return value
        raise LLPybisError(f"{type(self).__name__} has no identifier to address it by")

    def _reload(self) -> None:
        client = self.__dict__["openbis"]
        getter = getattr(client, f"get_{self.family.singular}", None)
        if getter is None:
            return
        try:
            fresh = getter(_plain(self._key()))
        except LLPybisError:
            return
        data = getattr(fresh, "data", fresh)
        if data is not None:
            self._set_data(data)


def _assign(target: Any, attrs: dict[str, Any]) -> None:
    """Copy attributes onto a creation/update DTO via its setters."""
    for name, value in attrs.items():
        if value is None or name.startswith("_"):
            continue
        setter = getattr(target, f"set{name[:1].upper()}{name[1:]}", None)
        if setter is not None:
            setter(value)


def _set_update_id(update: Any, family: EntityFamily, key: Any) -> None:
    if family.update_id_setter is None:
        raise LLPybisError(f"no update-id setter declared for {family.singular}")
    getattr(update, family.update_id_setter)(_id_for(family, key))


def _id_for(family: EntityFamily, key: Any) -> Any:
    """The id DTO addressing one entity of this family.

    Which class that is varies too much to derive from the name (TagPermId, TypeGroupTechId,
    VocabularyTermPermId), so the registry declares it.
    """
    if hasattr(key, "JSON_TYPE"):
        return key
    name = family.write_id_class or family.id_class
    if name is None:
        raise LLPybisError(f"no id class declared for {family.singular}")
    factory = getattr(dto, name)
    field = "techId" if name.endswith("TechId") else "permId"
    return factory(**{field: int(str(key)) if field == "techId" else str(key)})


def _plain(value: Any) -> Any:
    for attr in ("permId", "techId", "code", "userId"):
        inner = getattr(value, attr, None)
        if inner is not None:
            return inner
    return value


def _make_navigation(getter: str, keyword: str) -> Any:
    """``tag.get_samples()`` -> ``client.get_samples(tags=[code])``."""

    def navigate(self: SimpleEntity, **kwargs: Any) -> Any:
        client = self.__dict__["openbis"]
        if client is None:
            raise LLPybisError(f"{type(self).__name__} is not attached to an Openbis connection")
        key = _plain(self._key())
        # The plural keywords take a list; the singular ones take the value itself.
        value = [key] if keyword in ("tags",) else key
        return getattr(client, getter)(**{keyword: value}, **kwargs)

    return navigate


def build_class(family: EntityFamily) -> type[SimpleEntity]:
    """A wrapper class for one family, named as pybis names it."""
    name = "".join(part.title() for part in family.singular.split("_"))
    members: dict[str, Any] = {
        "entity": family.singular,
        "family": family,
        "__doc__": f"pybis-compatible {family.singular}.",
    }
    for method, getter, keyword in family.navigations:
        navigate = _make_navigation(getter, keyword)
        navigate.__name__ = method
        navigate.__doc__ = f"The {getter.removeprefix('get_')} of this {family.singular}."
        members[method] = navigate
    return type(name, (SimpleEntity,), members)


#: family singular -> wrapper class, built once at import.
CLASSES: dict[str, type[SimpleEntity]] = {f.singular: build_class(f) for f in FAMILIES}
