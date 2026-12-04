"""``Entity`` and the concrete pybis-compatible entities built on it.

``Sample`` and friends are hand-written in :mod:`llpybis.compat.entities` because their creations
carry properties, relationships and metadata. Everything here — a vocabulary, tag, person,
plugin, ... — is created and updated purely from attributes: ``Entity`` supplies
``save()``/``delete()`` from a handful of class attributes that name the generated
creation/update/deletion DTOs and the facade methods that send them, plus
``search()``/``get_one()``/``new()`` classmethods that ``register()`` installs onto ``Openbis``
as ``get_x``/``get_xs``/``new_x``.

A subclass only overrides what pybis actually makes irregular for it: ``Vocabulary.new()`` takes
``terms`` as a second required positional argument and creates them alongside the vocabulary;
``Tag``/``Person``/``Group`` add navigation methods (``tag.get_samples()``); ``GroupAssignment``
has no single-code identity at all, so it replaces ``facade_methods()`` outright; and
``VocabularyTerm``/``PropertyType`` mark a field or two as taking an id object rather than a
plain value on the wire.

``assign_role``/``revoke_role``, ``PersonalAccessToken.renew``, ``TypeGroup.get_assignments`` and
the ``VocabularyTerm`` ordering helpers are adapted from pybis ``person.py``, ``group.py``,
``pybis.py``, ``type_group.py`` and ``vocabulary.py``
(``api-openbis-python3-pybis/src/python/pybis/``) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763`` (Copyright ETH Zürich, Scientific IT Services;
Apache License, Version 2.0).
Modified: roles are matched on the fetched assignments instead of a DataFrame query, and an
unmatched role counts as already revoked; ``renew`` creates the token through
``get_or_create_personal_access_token``, pybis's version calls a method it does not have.
"""

from __future__ import annotations

import inspect
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from .._generated import dto
from ..dto_base import is_id, text_of
from ..errors import LLPybisError, EntityNotFoundError
from .base import OpenBisObject, assign, update_metadata
from .registration import install, unbind
from .things import Things

logger = logging.getLogger(__name__)

#: how ``Entity.register`` restamps the return type of an installed copy of
#: get_one/search/new — shared across every subclass, so declaring a generic
#: ``Any``/``Things[Any]`` return until the copy installed for one particular class is retyped to
#: it (``_ONE``/``new`` -> the class itself, ``_MANY`` -> ``Things`` of it). Without this every
#: registry-generic getter would collapse to the same generic type in the stub.
_ONE, _MANY = "one", "many"


def _retyped(method: Any, cls: type, kind: str) -> Any:
    """``unbind(method)``, with its return annotation restamped to this particular class."""
    bound = unbind(method)
    signature = inspect.signature(bound)
    bound.__signature__ = signature.replace(
        return_annotation=Things[cls] if kind == _MANY else cls  # type: ignore[valid-type]
    )
    return bound


class Entity(OpenBisObject):
    """Base for pybis-compatible entities created/updated/deleted purely from attributes.

    Every field below is a fact about one openBIS entity kind — the generated criteria, fetch
    options, creation/update/deletion DTOs and the facade methods that send them — read by
    ``save()``/``delete()`` and by the classmethods that install ``get_x``/``get_xs``/``new_x``
    onto ``Openbis``. A concrete subclass sets the ones that apply to it and leaves the rest at
    their default (``None``/empty), which routes around the missing capability instead of
    guessing (e.g. a role assignment has no ``update_method``: openBIS only lets you create and
    delete one).
    """

    #: pybis entity name, e.g. ``"vocabulary"`` -> ``get_vocabulary``/``get_vocabularies``.
    entity: ClassVar[str] = ""
    #: pybis plural, when it is not simply ``entity + "s"`` (openBIS has no rule for this).
    plural: ClassVar[str] = ""
    #: attribute a single-item lookup matches on.
    lookup_attr: ClassVar[str] = "code"
    #: builder used for the single-item lookup when it is not withCode/withPermId/withUserId.
    criterion_builder: ClassVar[str | None] = None
    #: for entities matched by an id *object* rather than a string search criterion.
    id_class: ClassVar[str | None] = None
    #: entity types are only useful with their property assignments resolved.
    with_property_assignments: ClassVar[bool] = False
    #: further ``with*()`` fetch-option calls always made for this entity — e.g. a property
    #: type's ``vocabulary`` (needed to answer ``property_type.vocabulary``), ``sampleType`` and
    #: ``registrator``, all fetched unconditionally by pybis.
    fetch_relations: ClassVar[tuple[str, ...]] = ()

    #: generated search-criteria / fetch-options classes and the ``o.v3`` search method.
    criteria_cls: ClassVar[str] = ""
    fetch_options_cls: ClassVar[str] = ""
    search_method: ClassVar[str] = ""

    #: generated creation/update DTOs and the facade methods that send them; ``None`` where
    #: openBIS does not support the operation for this entity.
    creation_cls: ClassVar[str | None] = None
    update_cls: ClassVar[str | None] = None
    create_method: ClassVar[str | None] = None
    update_method: ClassVar[str | None] = None
    delete_method: ClassVar[str | None] = None
    deletion_options_cls: ClassVar[str | None] = None

    #: pybis constructor name, when it is not ``new_<entity>`` (``new_group``, ``new_term``).
    new_name: ClassVar[str | None] = None
    #: id DTO addressing the entity in an update or delete; too varied to derive from the name.
    write_id_class: ClassVar[str | None] = None
    #: setter naming the target of an update (``setVocabularyTermId``, ``setAuthorizationGroupId``).
    update_id_setter: ClassVar[str | None] = None
    #: attribute name -> id DTO class, for creation/update fields that take an id object rather
    #: than a plain value (``vocabularyCode`` -> ``VocabularyPermId``). The setter is
    #: ``set<Attr>Id`` with the attribute capitalized and any trailing ``Code`` dropped.
    id_fields: ClassVar[dict[str, str]] = {}

    #: pybis aliases pointing at one of this class's installed methods (``get_user`` ->
    #: ``get_person``); installed by ``register()`` alongside the real names.
    aliases: ClassVar[dict[str, str]] = {}

    def __init__(self, openbis_obj: Any = None, data: Any = None, **kwargs: Any) -> None:
        super().__init__(openbis_obj, data=data, **kwargs)

    # -- persistence -----------------------------------------------------------

    def save(self) -> "Entity":
        cls = type(self)
        if self.is_new:
            if cls.create_method is None or cls.creation_cls is None:
                raise LLPybisError(f"openBIS cannot create a {cls.entity}")
            creation = getattr(dto, cls.creation_cls)()
            assign(creation, self._written(), cls.id_fields)
            getattr(self._api(), cls.create_method)([creation])
        else:
            if cls.update_method is None or cls.update_cls is None:
                raise LLPybisError(
                    f"openBIS has no update for a {cls.entity}; delete and recreate it"
                )
            update = getattr(dto, cls.update_cls)()
            _set_update_id(update, cls, self._key())
            written = self._written()
            if "metaData" in written:
                update_metadata(
                    update, self.__dict__.get("_loaded_mutable", {}).get("metaData") or {}, written.pop("metaData") or {}
                )
            assign(update, written, cls.id_fields, skip_none=False)
            getattr(self._api(), cls.update_method)([update])

        self.__dict__["_dirty"] = set()
        self._reload()
        return self

    def _written(self) -> dict[str, Any]:
        """The attributes set since load, as the save sends them."""
        return {name: self.__dict__.get(name) for name in sorted(self._changed_attrs())}

    def delete(self, reason: str, permanently: bool = False) -> None:
        cls = type(self)
        if cls.delete_method is None:
            raise LLPybisError(f"openBIS cannot delete a {cls.entity}")
        args: list[Any] = [[_id_for(cls, self._key())]]
        if cls.deletion_options_cls is not None:
            options = getattr(dto, cls.deletion_options_cls)()
            options.setReason(reason)
            args.append(options)
        getattr(self._api(), cls.delete_method)(*args)

    def _key(self) -> Any:
        """The value addressing this entity on the wire.

        permId wins over code: a tag's permId is ``/owner/CODE`` and the server rejects the bare
        code. A brand-new entity has no permId yet, so code is the fallback.
        """
        attrs = self.a.all()
        for name in ("permId", type(self).lookup_attr, "code", "userId", "name"):
            value = attrs.get(name)
            if value is not None:
                return value
        raise LLPybisError(f"{type(self).__name__} has no identifier to address it by")

    def _reload(self) -> None:
        getter = getattr(self._client(), f"get_{type(self).entity}", None)
        if getter is None:
            return
        try:
            fresh = getter(text_of(self._key()))
        except LLPybisError:
            return
        if fresh is not None:
            self._set_data(fresh)

    # -- class-level: search / lookup / construction ----------------------------

    @classmethod
    def search(
        cls,
        client: Any,
        code: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        **filters: Any,
    ) -> Things[Any]:
        """All entities of this kind matching the given filters, as ``Things``.

        :param code: match this entity's identifier; omit for all of them.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.
        :param filters: further criteria, named after the search builders on the generated
            criteria class — ``registrator="admin"`` uses ``withRegistrator()``. An unsupported
            name raises ``LLPybisError`` naming the criteria class, so the valid set is
            discoverable.
        """
        criteria = getattr(dto, cls.criteria_cls)()
        if code is not None:
            _apply_identifier(criteria, cls, code)
        for name, value in filters.items():
            if value is None:
                continue
            _apply_filter(criteria, name, value)

        fetch_options = getattr(dto, cls.fetch_options_cls)()
        if cls.with_property_assignments and hasattr(fetch_options, "withPropertyAssignments"):
            fetch_options.withPropertyAssignments().withPropertyType()
        for relation in cls.fetch_relations:
            getattr(fetch_options, f"with{relation[:1].upper()}{relation[1:]}")()
        if start_with is not None and hasattr(fetch_options, "setFrom"):
            fetch_options.setFrom(start_with)
        if count is not None and hasattr(fetch_options, "setCount"):
            fetch_options.setCount(count)

        result = getattr(client.v3, cls.search_method)(criteria, fetch_options)
        return Things(
            client,
            cls.entity,
            objects=list(result.getObjects() or []),
            identifier_name=cls.lookup_attr,
            totalCount=result.getTotalCount(),
            start_with=start_with,
            count=count,
        )

    @classmethod
    def get_one(cls, client: Any, code: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One entity of this kind, by its identifier.

        :param code: the entity's identifier (usually its code).
        :param only_data: accepted for pybis; the entity is already the DTO.
        :raises EntityNotFoundError: if no entity matches.
        """
        found = cls.search(client, code, None, None)
        if len(found) == 0:
            raise EntityNotFoundError(f"No such {cls.entity}: {code}")
        return found[0]

    @classmethod
    def new(cls, client: Any, code: Any = None, **kwargs: Any) -> Entity:
        """An unsaved entity; call ``save()`` to create it.

        The generic shape: ``code`` plus any other attribute as a keyword, set before saving —
        the fields of the creation DTO, minus the ``set`` prefix and lowercased
        (``setDescription`` is ``description=...``). Overridden where pybis's own constructor
        takes more than ``code`` positionally (``Vocabulary.new``, ``VocabularyTerm.new``, ...).

        :param code: this entity's identifier.
        :param kwargs: any other attribute, set before saving.
        """
        entity = cls(client)
        if code is not None:
            setattr(entity, cls.lookup_attr if cls.lookup_attr != "id" else "code", code)
        for key, value in kwargs.items():
            setattr(entity, key, value)
        return entity

    # -- registration ------------------------------------------------------------

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        """pybis method name -> bound callable, installed onto ``Openbis`` by ``register()``.

        The default is the regular ``get_x``/``get_xs``/``new_x`` triple, bound to this class's
        ``get_one``/``search``/``new``. A subclass with no single-code identity at all
        (``GroupAssignment``) overrides this entirely instead of forcing its shape through the
        generic three.
        """
        plural = cls.plural or f"{cls.entity}s"
        methods: dict[str, Any] = {
            f"get_{cls.entity}": cls.get_one,
            f"get_{plural}": cls.search,
        }
        if cls.creation_cls is not None:
            methods[cls.new_name or f"new_{cls.entity}"] = cls.new
        return methods

    @classmethod
    def register(cls, openbis_cls: type) -> list[str]:
        """Install this class's facade methods onto ``Openbis``.

        A hand-written method on ``Openbis`` (or a mixin it inherits) always wins — some
        entities need more than this class provides, e.g. ``get_samples``.
        """
        get_one_func: Any = Entity.get_one
        search_func: Any = Entity.search
        own_new_func: Any = cls.new
        methods: dict[str, Any] = {}
        for name, method in cls.facade_methods().items():
            kind = None
            if inspect.ismethod(method):
                func = method.__func__
                if func is get_one_func.__func__ or func is own_new_func.__func__:
                    kind = _ONE
                elif func is search_func.__func__:
                    kind = _MANY
            methods[name] = _retyped(method, cls, kind) if kind else unbind(method)
        return install(openbis_cls, methods, cls.aliases)


# -- shared write-side helpers --------------------------------------------------


def _set_update_id(update: Any, cls: type[Entity], key: Any) -> None:
    if cls.update_id_setter is None:
        raise LLPybisError(f"no update-id setter declared for {cls.entity}")
    getattr(update, cls.update_id_setter)(_id_for(cls, key))


def _id_for(cls: type[Entity], key: Any) -> Any:
    """The id DTO addressing one entity of this class.

    Which class that is varies too much to derive from the name (TagPermId, TypeGroupId,
    VocabularyTermPermId), so it is declared on the class.
    """
    if is_id(key):
        return key
    name = cls.write_id_class or cls.id_class
    if name is None:
        raise LLPybisError(f"no id class declared for {cls.entity}")
    factory = getattr(dto, name)
    field = "techId" if name.endswith("TechId") else "permId"
    return factory(**{field: int(str(key)) if field == "techId" else str(key)})


def _apply_identifier(criteria: Any, cls: type[Entity], value: Any) -> None:
    """Match the single-item identifier, whatever the entity calls it."""
    # Some entities are addressed by an id *object*: withId().thatEquals(RoleAssignmentTechId(...)).
    if cls.id_class is not None and hasattr(criteria, "withId"):
        criteria.withId().thatEquals(_as_id(cls.id_class, value))
        return
    text = str(value)
    if cls.criterion_builder is not None:
        getattr(criteria, cls.criterion_builder)().thatEquals(text)
        return
    if cls.lookup_attr == "userId" and hasattr(criteria, "withUserId"):
        criteria.withUserId().thatEquals(text)
    elif cls.lookup_attr == "permId" and hasattr(criteria, "withPermId"):
        criteria.withPermId().thatEquals(text)
    elif hasattr(criteria, "withCode"):
        criteria.withCode().thatEquals(text)
    else:
        # Never fall through silently: criteria with no condition make the server return a 500.
        raise LLPybisError(
            f"{cls.entity} cannot be looked up by {cls.lookup_attr}; "
            f"{type(criteria).__name__} offers no matching criterion"
        )


def _as_id(id_class: str, value: Any) -> Any:
    """Wrap a raw key in its id DTO, unless it already is one."""
    if is_id(value):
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


def navigation(getter: str, keyword: str) -> Any:
    """``tag.get_samples()`` -> ``client.get_samples(tags=[code])``."""

    def navigate(self: Entity, **kwargs: Any) -> Any:
        client = self._client()
        key = text_of(self._key())
        # The plural keywords take a list; the singular ones take the value itself.
        value = [key] if keyword in ("tags",) else key
        return getattr(client, getter)(**{keyword: value}, **kwargs)

    navigate.__doc__ = f"The {getter.removeprefix('get_')} of this entity."
    return navigate


# -- concrete entities -----------------------------------------------------------


class VocabularyTerm(Entity, dto.VocabularyTerm):
    """pybis-compatible vocabulary term."""

    entity = "term"
    criteria_cls, fetch_options_cls = "VocabularyTermSearchCriteria", "VocabularyTermFetchOptions"
    search_method = "searchVocabularyTerms"
    creation_cls, update_cls = "VocabularyTermCreation", "VocabularyTermUpdate"
    create_method, update_method = "createVocabularyTerms", "updateVocabularyTerms"
    delete_method, deletion_options_cls = "deleteVocabularyTerms", "VocabularyTermDeletionOptions"
    write_id_class, update_id_setter = "VocabularyTermPermId", "setVocabularyTermId"
    id_fields = {"vocabularyCode": "VocabularyPermId"}

    @classmethod
    def new(  # type: ignore[override]
        cls,
        client: Any,
        code: str,
        vocabularyCode: str,
        label: str | None = None,
        description: str | None = None,
    ) -> "VocabularyTerm":
        """An unsaved vocabulary term; ``save()`` creates it.

        :param code: the term code.
        :param vocabularyCode: code of the vocabulary it belongs to.
        :param label: displayed label.
        :param description: free-text description.
        """
        entity = cls(client)
        entity.a.code = code
        entity.vocabularyCode = vocabularyCode.upper()
        entity.label = label
        entity.description = description
        entity.managedInternally = False
        return entity

    @property
    def vocabularyCode(self) -> Any:
        """Code of the vocabulary the term belongs to."""
        given = self.__dict__.get("vocabularyCode")
        if given is not None:
            return given
        return getattr(self.__dict__.get("permId"), "vocabularyCode", None)

    @vocabularyCode.setter
    def vocabularyCode(self, value: Any) -> None:
        self.__dict__["vocabularyCode"] = value
        self._changed_attrs().add("vocabularyCode")

    def vocabularyTermId(self) -> Any:
        """The id addressing the term in an update; its vocabulary's id while it is new."""
        if self.is_new:
            return dto.VocabularyPermId(permId=self.vocabularyCode)
        return self.__dict__.get("permId")

    def move_to_top(self) -> None:
        """Put the term first in its vocabulary on the next ``save()``."""
        # An update whose previousTermId is set to null moves the term to the top.
        self.previousTermId: Any = None

    def move_after_term(self, term: Any) -> None:
        """Put the term right after ``term`` (a code or term) on the next ``save()``."""
        code = getattr(term, "code", None) or text_of(term)
        self.previousTermId = dto.VocabularyTermPermId(
            code=str(code).upper(), vocabularyCode=self.vocabularyCode
        )


class Plugin(Entity, dto.Plugin):
    """pybis-compatible plugin."""

    entity = "plugin"
    lookup_attr = "name"
    criterion_builder = "withName"  # PluginSearchCriteria has no withCode.
    criteria_cls, fetch_options_cls = "PluginSearchCriteria", "PluginFetchOptions"
    search_method = "searchPlugins"
    creation_cls, update_cls = "PluginCreation", "PluginUpdate"
    create_method, update_method = "createPlugins", "updatePlugins"
    delete_method, deletion_options_cls = "deletePlugins", "PluginDeletionOptions"
    write_id_class, update_id_setter = "PluginPermId", "setPluginId"

    @classmethod
    def new(  # type: ignore[override]
        cls, client: Any, name: str, pluginType: str, **kwargs: Any
    ) -> "Plugin":
        """An unsaved plugin; ``save()`` creates it.

        :param name: the plugin's name.
        :param pluginType: ``DYNAMIC_PROPERTY``, ``MANAGED_PROPERTY`` or ``ENTITY_VALIDATION``.
        :param kwargs: further attributes — ``entityKind`` (``EXPERIMENT``/``SAMPLE``/
            ``DATA_SET``), ``script``, ``description``, ``available``.
        """
        entity = cls(client)
        entity.name = name
        entity.pluginType = dto.PluginType(pluginType)
        for key, value in kwargs.items():
            setattr(entity, key, value)
        return entity


class PropertyType(Entity, dto.PropertyType):
    """pybis-compatible property type."""

    entity = "property_type"
    criteria_cls, fetch_options_cls = "PropertyTypeSearchCriteria", "PropertyTypeFetchOptions"
    search_method = "searchPropertyTypes"
    creation_cls, update_cls = "PropertyTypeCreation", "PropertyTypeUpdate"
    create_method, update_method = "createPropertyTypes", "updatePropertyTypes"
    delete_method, deletion_options_cls = "deletePropertyTypes", "PropertyTypeDeletionOptions"
    write_id_class, update_id_setter = "PropertyTypePermId", "setTypeId"
    id_fields = {"vocabulary": "VocabularyPermId", "sampleType": "EntityTypePermId"}
    #: pybis fetches all four unconditionally; without them a CONTROLLEDVOCABULARY property
    #: type comes back with no ``.vocabulary``, even though the server has one assigned.
    fetch_relations = ("vocabulary", "sampleType", "registrator", "semanticAnnotations")

    @classmethod
    def new(  # type: ignore[override]
        cls,
        client: Any,
        code: str,
        label: str,
        description: str,
        dataType: str,
        managedInternally: bool = False,
        vocabulary: Any = None,
        sampleType: Any = None,
        schema: str | None = None,
        transformation: str | None = None,
        metaData: dict[str, Any] | None = None,
        multiValue: bool = False,
    ) -> "PropertyType":
        """An unsaved property type; ``save()`` creates it.

        :param code: the property code.
        :param label: displayed label.
        :param description: free-text description.
        :param dataType: e.g. ``VARCHAR``, ``INTEGER``, ``CONTROLLEDVOCABULARY``, ``SAMPLE``.
        :param managedInternally: must be ``True`` if ``code`` starts with ``$``.
        :param vocabulary: vocabulary code, required when ``dataType`` is
            ``CONTROLLEDVOCABULARY``.
        :param sampleType: sample type code, required when ``dataType`` is ``SAMPLE``.
        :param schema: XML schema, for ``dataType="XML"``.
        :param transformation: XSLT transformation, for ``dataType="XML"``.
        :param metaData: e.g. ``{"custom_widget": "Word Processor"}`` for rich text.
        :param multiValue: allow more than one value per entity.
        """
        if hasattr(vocabulary, "code"):
            vocabulary = vocabulary.code
        entity = cls(client)
        entity.a.code = code
        entity.label = label
        entity.description = description
        entity.dataType = dto.DataType(dataType)
        entity.managedInternally = managedInternally
        entity.vocabulary = vocabulary
        entity.sampleType = sampleType
        entity.schema = schema
        entity.transformation = transformation
        entity.metaData = metaData
        entity.multiValue = multiValue
        return entity


class Vocabulary(Entity, dto.Vocabulary):
    """A vocabulary, created with its terms in one call, as pybis does.

    ``terms`` is a list of dicts (``{"code": ..., "label": ..., "description": ...}``), sent
    alongside the vocabulary itself on creation rather than as separate ``VocabularyTerm``
    requests.
    """

    entity = "vocabulary"
    plural = "vocabularies"
    criteria_cls, fetch_options_cls = "VocabularySearchCriteria", "VocabularyFetchOptions"
    search_method = "searchVocabularies"
    creation_cls, update_cls = "VocabularyCreation", "VocabularyUpdate"
    create_method, update_method = "createVocabularies", "updateVocabularies"
    delete_method, deletion_options_cls = "deleteVocabularies", "VocabularyDeletionOptions"
    write_id_class, update_id_setter = "VocabularyPermId", "setVocabularyId"

    get_terms = navigation("get_terms", "vocabulary")

    def __init__(
        self, openbis_obj: Any = None, data: Any = None, terms: Any = None, **kwargs: Any
    ) -> None:
        super().__init__(openbis_obj, data=data, **kwargs)
        self.__dict__["_terms"] = list(terms) if terms else []

    def __setattr__(self, name: str, value: Any) -> None:
        # `terms` is also the DTO field the server fills; only a caller's write means "create
        # these alongside the vocabulary".
        if name == "terms" and "_loading" not in self.__dict__:
            self.__dict__["_terms"] = list(value) if value else []
            return
        super().__setattr__(name, value)

    @classmethod
    def new(  # type: ignore[override]
        cls,
        client: Any,
        code: str,
        terms: list[dict[str, Any]],
        managedInternally: bool = False,
        chosenFromList: bool = True,
        **kwargs: Any,
    ) -> "Vocabulary":
        """An unsaved vocabulary, with its terms created alongside it; ``save()`` creates it.

        :param code: the vocabulary code.
        :param terms: term dicts (``{"code": ..., "label": ..., "description": ...}``),
            created together with the vocabulary.
        :param managedInternally: mark the vocabulary as managed by the system.
        :param chosenFromList: show a dropdown rather than free entry in the UI.
        :param kwargs: any other attribute of the vocabulary (e.g. ``description``).
        """
        entity = cls(client, terms=terms)
        entity.a.code = code
        entity.managedInternally = managedInternally
        entity.chosenFromList = chosenFromList
        for key, value in kwargs.items():
            setattr(entity, key, value)
        return entity

    def save(self) -> "Vocabulary":
        cls = type(self)
        if self.is_new and self.__dict__.get("_terms"):
            if cls.create_method is None or cls.creation_cls is None:
                raise LLPybisError(f"openBIS cannot create a {cls.entity}")
            creation = getattr(dto, cls.creation_cls)()
            assign(creation, self._written(), cls.id_fields)
            creation.setTerms([_term_creation(term) for term in self.__dict__["_terms"]])
            getattr(self._api(), cls.create_method)([creation])
            self.__dict__["_dirty"] = set()
            self._reload()
            return self
        return super().save()  # type: ignore[return-value]


def _term_creation(term: Any) -> Any:
    creation = dto.VocabularyTermCreation()
    for key, value in (term.items() if isinstance(term, dict) else vars(term).items()):
        setter = getattr(creation, f"set{key[:1].upper()}{key[1:]}", None)
        if setter is not None:
            setter(value)
    return creation


class _RoleHolder:
    """``assign_role``/``revoke_role`` on a person or group, which ``Openbis`` does the work of."""

    #: the keyword ``Openbis.assign_role`` takes this holder under
    role_keyword: ClassVar[str] = ""

    if TYPE_CHECKING:
        def _client(self) -> Any: ...
        def get_roles(self, **kwargs: Any) -> Any: ...

    def assign_role(self, role: str, **kwargs: Any) -> None:
        """Grant a role; ``space=`` or ``project=`` scope it, otherwise it is instance-wide."""
        try:
            self._client().assign_role(role=role, **{self.role_keyword: self}, **kwargs)
            logger.info("Role %s successfully assigned to %s %s", role, self.role_keyword, self)
        except LLPybisError as exc:
            if "exists" not in str(exc):
                raise
            logger.info("Role %s already assigned to %s %s", role, self.role_keyword, self)

    def revoke_role(
        self, role: Any, space: Any = None, project: Any = None,
        reason: str = "no reason specified",
    ) -> None:
        """Revoke a role, given as a role assignment tech id or as role plus its scope."""
        if isinstance(role, int):
            self._client().get_role_assignment(role).delete(reason)
            return
        wanted = (str(role).upper(), _scope_code(space), _scope_code(project))
        for assignment in self.get_roles():
            fields = assignment.__dict__
            found = (
                str(getattr(fields.get("role"), "value", fields.get("role"))).upper(),
                _scope_code(fields.get("space")),
                _scope_code(fields.get("project")),
            )
            if found == wanted:
                assignment.delete(reason)
                logger.info("Role %s successfully revoked from %s %s", role, self.role_keyword, self)
                return
        logger.info("Role %s has already been revoked from %s %s", role, self.role_keyword, self)


def _scope_code(value: Any) -> str:
    """A space or project, as the upper-case code roles are matched by; ``""`` for none."""
    if value is None:
        return ""
    code = value if isinstance(value, str) else getattr(value, "code", None) or text_of(value)
    return str(code).upper()


class Person(_RoleHolder, Entity, dto.Person):
    """pybis-compatible person."""

    entity = "person"
    lookup_attr = "userId"
    criteria_cls, fetch_options_cls = "PersonSearchCriteria", "PersonFetchOptions"
    search_method = "searchPersons"
    creation_cls, update_cls = "PersonCreation", "PersonUpdate"
    create_method, update_method = "createPersons", "updatePersons"
    write_id_class, update_id_setter = "PersonPermId", "setUserId"
    role_keyword = "person"

    get_roles = navigation("get_role_assignments", "user")
    get_groups = navigation("get_groups", "user")

    aliases = {"get_user": "get_person", "get_users": "get_persons"}


class Group(_RoleHolder, Entity, dto.AuthorizationGroup):
    """pybis-compatible authorization group."""

    entity = "group"
    criteria_cls = "AuthorizationGroupSearchCriteria"
    fetch_options_cls = "AuthorizationGroupFetchOptions"
    search_method = "searchAuthorizationGroups"
    creation_cls, update_cls = "AuthorizationGroupCreation", "AuthorizationGroupUpdate"
    create_method, update_method = "createAuthorizationGroups", "updateAuthorizationGroups"
    delete_method = "deleteAuthorizationGroups"
    deletion_options_cls = "AuthorizationGroupDeletionOptions"
    write_id_class, update_id_setter = "AuthorizationGroupPermId", "setAuthorizationGroupId"
    role_keyword = "group"

    get_persons = navigation("get_persons", "userId")
    get_roles = navigation("get_role_assignments", "authorizationGroup")


class RoleAssignment(Entity, dto.RoleAssignment):
    """pybis-compatible role assignment."""

    entity = "role_assignment"
    lookup_attr = "id"
    id_class = "RoleAssignmentTechId"
    criteria_cls, fetch_options_cls = "RoleAssignmentSearchCriteria", "RoleAssignmentFetchOptions"
    search_method = "searchRoleAssignments"
    fetch_relations = ("space", "project")
    # openBIS has no update for a role assignment: it is created and deleted.
    creation_cls = "RoleAssignmentCreation"
    create_method, delete_method = "createRoleAssignments", "deleteRoleAssignments"
    deletion_options_cls = "RoleAssignmentDeletionOptions"
    write_id_class = "RoleAssignmentTechId"


class Tag(Entity, dto.Tag):
    """pybis-compatible tag."""

    entity = "tag"
    criteria_cls, fetch_options_cls = "TagSearchCriteria", "TagFetchOptions"
    search_method = "searchTags"
    creation_cls, update_cls = "TagCreation", "TagUpdate"
    create_method, update_method = "createTags", "updateTags"
    delete_method, deletion_options_cls = "deleteTags", "TagDeletionOptions"
    write_id_class, update_id_setter = "TagPermId", "setTagId"

    get_samples = navigation("get_samples", "tags")
    get_experiments = navigation("get_experiments", "tags")
    get_owner = navigation("get_person", "owner")


class SemanticAnnotation(Entity, dto.SemanticAnnotation):
    """pybis-compatible semantic annotation."""

    entity = "semantic_annotation"
    lookup_attr = "permId"
    criteria_cls = "SemanticAnnotationSearchCriteria"
    fetch_options_cls = "SemanticAnnotationFetchOptions"
    search_method = "searchSemanticAnnotations"
    creation_cls, update_cls = "SemanticAnnotationCreation", "SemanticAnnotationUpdate"
    create_method, update_method = "createSemanticAnnotations", "updateSemanticAnnotations"
    delete_method = "deleteSemanticAnnotations"
    deletion_options_cls = "SemanticAnnotationDeletionOptions"
    write_id_class, update_id_setter = "SemanticAnnotationPermId", "setSemanticAnnotationId"


class Datastore(Entity, dto.DataStore):
    """pybis-compatible data store."""

    entity = "datastore"
    criteria_cls, fetch_options_cls = "DataStoreSearchCriteria", "DataStoreFetchOptions"
    search_method = "searchDataStores"


class Deletion(Entity, dto.Deletion):
    """pybis-compatible deletion."""

    entity = "deletion"
    lookup_attr = "id"
    id_class = "DeletionTechId"
    criteria_cls, fetch_options_cls = "DeletionSearchCriteria", "DeletionFetchOptions"
    search_method = "searchDeletions"


class ExternalDataManagementSystem(Entity, dto.ExternalDms):
    """pybis-compatible external data management system."""

    entity = "external_data_management_system"
    # Renamed: ExternalDmsSearchCriteria exists in both the dataset and externaldms packages.
    criteria_cls = "ExternaldmsExternalDmsSearchCriteria"
    fetch_options_cls = "ExternalDmsFetchOptions"
    search_method = "searchExternalDataManagementSystems"
    creation_cls, update_cls = "ExternalDmsCreation", "ExternalDmsUpdate"
    create_method = "createExternalDataManagementSystems"
    update_method = "updateExternalDataManagementSystems"
    delete_method = "deleteExternalDataManagementSystems"
    deletion_options_cls = "ExternalDmsDeletionOptions"
    write_id_class, update_id_setter = "ExternalDmsPermId", "setExternalDmsId"

    aliases = {"get_externalDms": "get_external_data_management_system"}

    @property
    def openbis(self) -> Any:  # type: ignore[override]
        """The DTO field (whether the system is an openBIS instance), not the client."""
        return self.__dict__.get("openbis")


class PersonalAccessToken(Entity, dto.PersonalAccessToken):
    """pybis-compatible personal access token."""

    entity = "personal_access_token"
    lookup_attr = "permId"
    id_class = "PersonalAccessTokenPermId"
    criteria_cls = "PersonalAccessTokenSearchCriteria"
    fetch_options_cls = "PersonalAccessTokenFetchOptions"
    search_method = "searchPersonalAccessTokens"

    def renew(self, validFrom: datetime | None = None, validTo: datetime | None = None) -> Any:
        """A new token with this one's session name and validity length, starting ``validFrom``
        (default: now). One is created even if a valid token already exists."""
        start = validFrom or datetime.now()
        if validTo is None:
            fields = self.__dict__
            length = abs(fields["validFromDate"] - fields["validToDate"]).days
            validTo = start + timedelta(days=length)
        return self._client().get_or_create_personal_access_token(
            sessionName=self.__dict__.get("sessionName"), validFrom=start, validTo=validTo,
            force=True,
        )


class TypeGroup(Entity, dto.TypeGroup):
    """pybis-compatible type group."""

    entity = "type_group"
    criteria_cls, fetch_options_cls = "TypeGroupSearchCriteria", "TypeGroupFetchOptions"
    search_method = "searchTypeGroups"
    creation_cls, update_cls = "TypeGroupCreation", "TypeGroupUpdate"
    create_method, update_method = "createTypeGroups", "updateTypeGroups"
    delete_method, deletion_options_cls = "deleteTypeGroups", "TypeGroupDeletionOptions"
    write_id_class, update_id_setter = "TypeGroupId", "setTypeGroupId"

    def get_assignments(self) -> Any:
        """The sample types assigned to this group, as ``Things``."""
        return self._client().search_type_group_assignments(type_group=self.code)


class GroupAssignment(Entity, dto.TypeGroupAssignment):
    """A type group's assignment to a sample type.

    Not a real pybis entity: openBIS addresses one by a *pair* of codes (type group, sample
    type), not a single identifier, so ``facade_methods()`` is declared outright rather than
    forced through the generic ``get_x``/``get_xs``/``new_x`` shape.
    """

    entity = "type_group_assignment"

    @staticmethod
    def _id(type_group: Any, sample_type: Any) -> Any:
        return dto.TypeGroupAssignmentId(
            typeGroupId=dto.TypeGroupId(permId=text_of(type_group)),
            # The server matches assignment ids by value, entity kind included.
            sampleTypeId=dto.EntityTypePermId(
                permId=text_of(sample_type), entityKind=dto.EntityKind.SAMPLE
            ),
        )

    @staticmethod
    def _fetch_options() -> Any:
        fetch_options = dto.TypeGroupAssignmentFetchOptions()
        fetch_options.withTypeGroup()
        fetch_options.withSampleType()
        fetch_options.withRegistrator()
        return fetch_options

    @staticmethod
    def new(client: Any, type_group_name: Any, sample_type_code: Any) -> Any:  # type: ignore[override]
        """Assign a sample type to a type group.

        :param type_group_name: code of the type group.
        :param sample_type_code: code of the sample type.
        :returns: the ids of the created assignments.
        """
        creation = dto.TypeGroupAssignmentCreation()
        creation.setTypeGroupId(dto.TypeGroupId(permId=text_of(type_group_name)))
        creation.setSampleTypeId(
            dto.EntityTypePermId(
                permId=text_of(sample_type_code), entityKind=dto.EntityKind.SAMPLE
            )
        )
        return client.v3.createTypeGroupAssignments([creation])

    @staticmethod
    def get_one(client: Any, type_group: Any, sample_type: Any) -> Any:  # type: ignore[override]
        """The assignment binding ``type_group`` to ``sample_type``.

        :returns: a map from assignment id to assignment; empty if the sample type is not in
            the group.
        """
        return client.v3.getTypeGroupAssignments(
            [GroupAssignment._id(type_group, sample_type)], GroupAssignment._fetch_options()
        )

    @staticmethod
    def search(client: Any, type_group: str = "*", sample_type: str = "*") -> Any:  # type: ignore[override]
        """Type-group-to-sample-type assignments.

        :param type_group: type-group code; ``"*"`` (the default) for any.
        :param sample_type: sample-type code; ``"*"`` for any.
        :returns: ``Things[GroupAssignment]``, each carrying ``typeGroup``, ``sampleType`` and
            ``registrator``.
        """
        criteria = dto.TypeGroupAssignmentSearchCriteria()
        if type_group != "*":
            criteria.withTypeGroup().withCode().thatEquals(type_group)
        if sample_type != "*":
            criteria.withSampleType().withCode().thatEquals(sample_type)
        result = client.v3.searchTypeGroupAssignments(criteria, GroupAssignment._fetch_options())
        return Things(
            client,
            GroupAssignment.entity,
            objects=list(result.getObjects() or []),
            identifier_name="typeGroup",
            totalCount=result.getTotalCount(),
        )

    @staticmethod
    def delete(client: Any, type_group: Any, sample_type: Any) -> None:  # type: ignore[override]
        """Remove a sample type from a type group, leaving both in place."""
        options = dto.TypeGroupAssignmentDeletionOptions()
        options.setReason("deleted via llpybis")
        client.v3.deleteTypeGroupAssignments(
            [GroupAssignment._id(type_group, sample_type)], options
        )

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {
            "new_type_group_assignment": cls.new,
            "get_type_group_assignment": cls.get_one,
            "search_type_group_assignments": cls.search,
            "delete_type_group_assignment": cls.delete,
        }



#: every entity class, in declaration order — the single source ``register()``/tests iterate.
ENTITY_CLASSES: tuple[type[Entity], ...] = (
    Vocabulary,
    VocabularyTerm,
    PropertyType,
    Plugin,
    Person,
    Group,
    RoleAssignment,
    Tag,
    SemanticAnnotation,
    Datastore,
    Deletion,
    ExternalDataManagementSystem,
    PersonalAccessToken,
    TypeGroup,
    GroupAssignment,
)

#: entity name -> class, for code that looks one up directly (``CLASSES["tag"]``).
CLASSES: dict[str, type[Entity]] = {cls.entity: cls for cls in ENTITY_CLASSES}
