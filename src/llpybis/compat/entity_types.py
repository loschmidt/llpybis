"""Entity types — ``SampleType``, ``ExperimentType``, ``DataSetType`` — and their
``PropertyAssignment``.

Each subclasses its generated DTO and adds the pybis surface: ``.save()``, ``.delete()`` and the
property-assignment editing that schema definitions rely on.

``get_validationPlugin``, ``get_next_sequence``/``get_next_code``, the semantic-annotation helpers,
``get_property_type`` and the two ``move_property_*`` stubs are adapted from pybis
``entity_type.py`` (``api-openbis-python3-pybis/src/python/pybis/``) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763`` (Copyright ETH Zürich, Scientific IT Services;
Apache License, Version 2.0).
Modified: built on the generated DTOs.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .._generated import dto
from ..dto_base import is_id
from ..errors import LLPybisError
from .base import OpenBisObject, update_metadata


class EntityType(OpenBisObject):
    """Base for the concrete entity-type wrappers."""

    #: generated DTO and facade names for this kind of type
    creation_cls: ClassVar[str] = ""
    update_cls: ClassVar[str] = ""
    create_method: ClassVar[str] = ""
    update_method: ClassVar[str] = ""
    delete_method: ClassVar[str] = ""
    deletion_options_cls: ClassVar[str] = ""
    getter: ClassVar[str] = ""
    #: pybis attribute names this kind of type lets you create and change
    editable: ClassVar[tuple[str, ...]] = ("description", "validationPlugin", "metaData")

    # -- persistence -----------------------------------------------------------

    def save(self) -> "EntityType":
        """Create the type, or send the attributes changed since it was loaded.

        Only changes are sent: a loaded type also carries read-only fields (registrator,
        modification date, property assignments), and ``metaData`` is updated key by key, so
        another client's keys are left alone.
        """
        rejected = self._changed_attrs() - set(self.editable) - ({"code"} if self.is_new else set())
        if rejected:
            raise LLPybisError(
                f"{', '.join(sorted(rejected))} cannot be changed on a {self.entity}; "
                f"editable: {', '.join(self.editable)}"
            )
        attrs = self.a.all()
        if self.is_new:
            creation = getattr(dto, self.creation_cls)()
            creation.setCode(attrs.get("code"))
            for name in self.editable:
                value = attrs.get(name)
                if value is not None:
                    _set_attribute(creation, name, value)
            getattr(self._api(), self.create_method)([creation])
        else:
            update = getattr(dto, self.update_cls)()
            update.setTypeId(dto.EntityTypePermId(permId=str(attrs.get("code"))))
            changed = False
            loaded = self.__dict__.get("_loaded", {})
            for name in self.editable:
                value, before = attrs.get(name), loaded.get(name)
                if name == "metaData":
                    changed |= update_metadata(update, before or {}, value or {})
                elif _comparable(value) != _comparable(before):
                    _set_attribute(update, name, value)
                    changed = True
            if changed:
                getattr(self._api(), self.update_method)([update])
        self.__dict__["_dirty"] = set()
        self._reload()
        return self

    def _on_load(self) -> None:
        """Snapshot the editable attributes, so ``save()`` sends only what changed since."""
        super()._on_load()
        state = self.__dict__
        if state.get("metaData") is None:
            # pybis callers assign into it — ``ot.metaData[key] = value`` — so it must exist.
            state["metaData"] = {}
            state.setdefault("_loaded_mutable", {})["metaData"] = {}
        state["_loaded"] = {
            name: dict(value) if isinstance(value, dict) else value
            for name, value in state.items()
            if name in self.editable
        }

    def delete(self, reason: str, permanently: bool = False) -> None:
        options = getattr(dto, self.deletion_options_cls)()
        options.setReason(reason)
        getattr(self._api(), self.delete_method)(
            [dto.EntityTypePermId(permId=str(self.code))], options
        )

    def _reload(self) -> None:
        """Re-read this type after a change, dropping the now-stale cached copy."""
        client = self._client()
        clear = getattr(client, "clear_cache", None)
        if clear is not None:
            clear(self.entity.removesuffix("Type"))
        try:
            fresh = getattr(client, self.getter)(self.__dict__.get("code"))
        except LLPybisError:
            return
        if fresh is not None and fresh is not self:
            self._set_data(fresh)

    # -- property assignments --------------------------------------------------

    @property
    def property_assignments(self) -> list[Any]:
        return list(self.__dict__.get("propertyAssignments") or [])

    def get_property_assignments(self) -> Any:
        """The type's property assignments, as ``Things[PropertyAssignment]``."""
        from .things import Things

        client = self.openbis
        objects = [
            a if isinstance(a, PropertyAssignment) else PropertyAssignment(client, data=a)
            for a in self.property_assignments
        ]
        return Things(
            openbis_obj=client,
            entity="propertyType",
            objects=objects,
            identifier_name="propertyType",
            start_with=1,
            count=len(objects),
            totalCount=len(objects),
            attrs=list(_ASSIGNMENT_ATTRS),
        )

    def codes(self) -> list[str]:
        """Property codes assigned to this type, as pybis exposes them."""
        codes = []
        for assignment in self.property_assignments:
            prop = getattr(assignment, "propertyType", None) or {}
            code = getattr(prop, "code", None) or (
                prop.get("code") if isinstance(prop, dict) else None
            )
            if code:
                codes.append(str(code))
        return codes

    def revoke_property(self, code: Any, force: bool = False) -> None:
        """Remove a property assignment from this type."""
        update = getattr(dto, self.update_cls)()
        update.setTypeId(dto.EntityTypePermId(permId=str(self.code)))
        assignments = update.getPropertyAssignments()
        if assignments is None:
            raise LLPybisError(f"{type(self).__name__} cannot edit property assignments")
        assignments.remove([_assignment_id(code)])
        if force and hasattr(assignments, "setForceRemovingAssignments"):
            assignments.setForceRemovingAssignments(True)
        getattr(self._api(), self.update_method)([update])
        self._reload()

    def move_property_to_top(self, property: Any) -> None:
        raise NotImplementedError("move_property_to_top: not implemented in pybis either")

    def move_property_after(self, property: Any, after_property: Any) -> None:
        raise NotImplementedError("move_property_after: not implemented in pybis either")

    def get_validationPlugin(self) -> Any:
        """The validation plugin, or ``None`` when the type has none."""
        plugin = self.__dict__.get("validationPlugin")
        if plugin is None:
            return None
        try:
            return self._client().get_plugin(getattr(plugin, "name", None) or plugin)
        except Exception:  # noqa: BLE001 - pybis answers None whatever went wrong
            return None

    def get_next_sequence(self) -> Any:
        """The next free sequence number for this type, from the ELN-LIMS AS service."""
        try:
            return self._client().execute_custom_as_service(
                "as-eln-lims-api",
                {"method": "getNextSequenceForType", "sampleTypeCode": self.code},
            )
        except Exception:  # noqa: BLE001 - pybis answers None whatever went wrong
            return None

    def get_next_code(self) -> str:
        """The code the next new entity of this type would get."""
        sequence = self.get_next_sequence()
        if not sequence:
            raise LLPybisError("Could not generate next code.")
        return f"{self.__dict__.get('generatedCodePrefix')}{sequence}"

    def assign_property(self, code: Any, **options: Any) -> None:
        """Add a property assignment to this type."""
        creation = dto.PropertyAssignmentCreation()
        creation.setPropertyTypeId(dto.PropertyTypePermId(permId=str(code)))
        for name, value in options.items():
            setter = getattr(creation, f"set{name[:1].upper()}{name[1:]}", None)
            if setter is not None:
                setter(value)

        update = getattr(dto, self.update_cls)()
        update.setTypeId(dto.EntityTypePermId(permId=str(self.code)))
        update.getPropertyAssignments().add([creation])
        getattr(self._api(), self.update_method)([update])
        self._reload()


class SampleType(EntityType, dto.SampleType):
    entity = "sampleType"
    creation_cls = "SampleTypeCreation"
    update_cls = "SampleTypeUpdate"
    create_method = "createSampleTypes"
    update_method = "updateSampleTypes"
    delete_method = "deleteSampleTypes"
    deletion_options_cls = "SampleTypeDeletionOptions"
    getter = "get_sample_type"
    editable = ("description", "validationPlugin", "metaData", "generatedCodePrefix",
                "autoGeneratedCode", "subcodeUnique", "listable", "showContainer", "showParents",
                "showParentMetadata")


    def add_semantic_annotation(self, **kwargs: Any) -> Any:
        """Create and save a semantic annotation on this sample type."""
        type_id = dto.EntityTypePermId(permId=str(self.code), entityKind=dto.EntityKind.SAMPLE)
        annotation = self._client().new_semantic_annotation(entityType=type_id, **kwargs)
        annotation.save()
        return annotation

    def get_semantic_annotations(self) -> Any:
        return self._client().search_semantic_annotations(entityType=self.code)


#: ELN terminology
ObjectType = SampleType


class ExperimentType(EntityType, dto.ExperimentType):
    entity = "experimentType"
    creation_cls = "ExperimentTypeCreation"
    update_cls = "ExperimentTypeUpdate"
    create_method = "createExperimentTypes"
    update_method = "updateExperimentTypes"
    delete_method = "deleteExperimentTypes"
    deletion_options_cls = "ExperimentTypeDeletionOptions"
    getter = "get_experiment_type"


CollectionType = ExperimentType


class DataSetType(EntityType, dto.DataSetType):
    entity = "dataSetType"
    creation_cls = "DataSetTypeCreation"
    update_cls = "DataSetTypeUpdate"
    create_method = "createDataSetTypes"
    update_method = "updateDataSetTypes"
    delete_method = "deleteDataSetTypes"
    deletion_options_cls = "DataSetTypeDeletionOptions"
    getter = "get_dataset_type"
    editable = ("description", "validationPlugin", "metaData", "mainDataSetPattern",
                "mainDataSetPath", "disallowDeletion")


def _set_attribute(target: Any, name: str, value: Any) -> None:
    """Set one pybis-named attribute on a creation or update DTO."""
    if name == "validationPlugin":
        target.setValidationPluginId(
            dto.PluginPermId(permId=_plugin_name(value)) if value is not None else None
        )
    elif name == "metaData":
        target.setMetaData(dict(value))
    else:
        getattr(target, f"set{name[:1].upper()}{name[1:]}")(value)


def _plugin_name(value: Any) -> str:
    """A plugin given as its name, a Plugin wrapper or DTO, or a plugin id."""
    if isinstance(value, str):
        return value
    for attr in ("name", "permId"):
        inner = getattr(value, attr, None)
        if inner is not None:
            return str(inner)
    return str(value)


def _comparable(value: Any) -> Any:
    """What a changed-check compares: a loaded plugin arrives as an object, a new one as a name."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return _plugin_name(value)


def _assignment_id(code: Any) -> Any:
    """A property assignment is removed by its property-type id."""
    if is_id(code):
        return code
    return dto.PropertyTypePermId(permId=str(code))


#: columns pybis exposes for a property assignment, in its order
_ASSIGNMENT_ATTRS = (
    "code", "dataType", "section", "ordinal", "mandatory",
    "initialValueForExistingEntities", "showInEditView", "showRawValueInForms",
    "registrator", "registrationDate", "plugin", "unique", "pattern", "patternType",
)


class PropertyAssignment(OpenBisObject, dto.PropertyAssignment):
    """One property assignment on an entity type.

    pybis lifts ``code`` and ``dataType`` out of the nested ``propertyType``; they are read-only
    views of it here.
    """

    entity = "propertyAssignment"

    @property
    def code(self) -> Any:
        return getattr(self.__dict__.get("propertyType"), "code", None)

    @property
    def dataType(self) -> Any:
        return getattr(self.__dict__.get("propertyType"), "dataType", None)

    def get_property_type(self) -> Any:
        return self._client().get_property_type(self.code)


#: every entity-type class that is also a generated DTO, for the facade's class map
ENTITY_TYPE_CLASSES: tuple[type[OpenBisObject], ...] = (
    SampleType, ExperimentType, DataSetType, PropertyAssignment,
)
