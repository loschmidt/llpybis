"""Wrappers for entity types — ``SampleType``, ``ExperimentType``, ``DataSetType``.

A type getter used to hand back a raw generated DTO, which carries ``getCode()`` but none of the
pybis surface: ``.code``, ``.save()``, ``.delete()`` or the property-assignment editing that
schema definitions rely on. These wrappers supply that, reusing the same attribute and property
holders as the other entities.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .._generated import dto
from ..errors import LLPybisError
from .base import OpenBisObject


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

    def _api(self) -> Any:
        client = self.__dict__["openbis"]
        if client is None:
            raise LLPybisError(f"{type(self).__name__} is not attached to an Openbis connection")
        return getattr(client, "v3", client)

    # -- persistence -----------------------------------------------------------

    def save(self) -> "EntityType":
        attrs = self.a.all()
        if self.is_new:
            creation = getattr(dto, self.creation_cls)()
            _assign(creation, attrs)
            getattr(self._api(), self.create_method)([creation])
        else:
            update = getattr(dto, self.update_cls)()
            update.setTypeId(dto.EntityTypePermId(permId=str(attrs.get("code"))))
            _assign(update, {k: v for k, v in attrs.items() if k not in ("code", "permId")})
            getattr(self._api(), self.update_method)([update])
        self._reload()
        return self

    def delete(self, reason: str, permanently: bool = False) -> None:
        options = getattr(dto, self.deletion_options_cls)()
        options.setReason(reason)
        getattr(self._api(), self.delete_method)(
            [dto.EntityTypePermId(permId=str(self.code))], options
        )

    def _reload(self) -> None:
        client = self.__dict__["openbis"]
        try:
            fresh = getattr(client, self.getter)(self.code)
        except LLPybisError:
            return
        data = getattr(fresh, "data", fresh)
        if data is not None:
            self._set_data(data)

    # -- property assignments --------------------------------------------------

    @property
    def property_assignments(self) -> list[Any]:
        return list(self.a.all().get("propertyAssignments") or [])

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


class SampleType(EntityType):
    entity = "sampleType"
    creation_cls = "SampleTypeCreation"
    update_cls = "SampleTypeUpdate"
    create_method = "createSampleTypes"
    update_method = "updateSampleTypes"
    delete_method = "deleteSampleTypes"
    deletion_options_cls = "SampleTypeDeletionOptions"
    getter = "get_sample_type"


#: ELN terminology
ObjectType = SampleType


class ExperimentType(EntityType):
    entity = "experimentType"
    creation_cls = "ExperimentTypeCreation"
    update_cls = "ExperimentTypeUpdate"
    create_method = "createExperimentTypes"
    update_method = "updateExperimentTypes"
    delete_method = "deleteExperimentTypes"
    deletion_options_cls = "ExperimentTypeDeletionOptions"
    getter = "get_experiment_type"


CollectionType = ExperimentType


class DataSetType(EntityType):
    entity = "dataSetType"
    creation_cls = "DataSetTypeCreation"
    update_cls = "DataSetTypeUpdate"
    create_method = "createDataSetTypes"
    update_method = "updateDataSetTypes"
    delete_method = "deleteDataSetTypes"
    deletion_options_cls = "DataSetTypeDeletionOptions"
    getter = "get_dataset_type"


#: kind -> wrapper, for the facade's type getters
CLASSES: dict[str, type[EntityType]] = {
    "sample": SampleType,
    "experiment": ExperimentType,
    "dataSet": DataSetType,
}


def _assign(target: Any, attrs: dict[str, Any]) -> None:
    for name, value in attrs.items():
        if value is None or name.startswith("_"):
            continue
        setter = getattr(target, f"set{name[:1].upper()}{name[1:]}", None)
        if setter is not None:
            setter(value)


def _assignment_id(code: Any) -> Any:
    """A property assignment is removed by its property-type id."""
    if hasattr(code, "JSON_TYPE"):
        return code
    return dto.PropertyTypePermId(permId=str(code))
