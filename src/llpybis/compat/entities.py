"""Entity classes: ``Sample``, ``Experiment``, ``Project``, ``Space``, ``DataSet``.

Each maps its pybis surface onto the generated V3 creation/update DTOs. Two pybis behaviours are
deliberately not reproduced:

* an update sends only the properties that actually changed — pybis re-submits every property via
  ``_all_props()``, which can turn a single value into a two-element list;
* ``metaData`` is always sent — pybis strips it unless the server version looks like a SNAPSHOT.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .._generated import dto
from ..errors import LLPybisError
from .base import OpenBisObject
from .relationships import build_relationship_updates


class _Entity(OpenBisObject):
    """Shared create/update plumbing for the concrete entity types."""

    #: generated DTO names for this entity
    creation_cls: ClassVar[str] = ""
    update_cls: ClassVar[str] = ""
    perm_id_cls: ClassVar[str] = ""
    create_method: ClassVar[str] = ""
    update_method: ClassVar[str] = ""
    delete_method: ClassVar[str] = ""
    deletion_options_cls: ClassVar[str] = ""

    #: relationship name -> the update field it maps to
    relationship_fields: ClassVar[dict[str, str]] = {}

    def _v3(self) -> Any:
        client = self.__dict__["openbis"]
        if client is None:
            raise LLPybisError(f"{type(self).__name__} is not attached to an Openbis connection")
        return getattr(client, "v3", client)

    # -- create ----------------------------------------------------------------

    def _build_creation(self) -> Any:
        creation = getattr(dto, self.creation_cls)()
        attrs = self.a.all()

        missing = self.p.mandatory_missing()
        if missing:
            raise LLPybisError(
                f"Mandatory propert{'y' if len(missing) == 1 else 'ies'} "
                f"{', '.join(missing)} must not be empty"
            )

        self._apply_attributes(creation, attrs)
        properties = self.p.all_nonempty()
        if properties:
            creation.setProperties(properties)
        if attrs.get("metaData"):
            creation.setMetaData(attrs["metaData"])
        self._apply_creation_relationships(creation)
        return creation

    def _apply_attributes(self, target: Any, attrs: dict[str, Any]) -> None:
        """Map plain attributes onto the DTO, resolving identifiers to id objects."""
        if attrs.get("code") is not None and hasattr(target, "setCode"):
            target.setCode(attrs["code"])
        type_code = _code_of(self.__dict__.get("_type") or attrs.get("type"))
        if type_code and hasattr(target, "setTypeId"):
            target.setTypeId(dto.EntityTypePermId(permId=type_code))
        if attrs.get("space") is not None and hasattr(target, "setSpaceId"):
            target.setSpaceId(dto.SpacePermId(permId=_code_of(attrs["space"])))
        if attrs.get("project") is not None and hasattr(target, "setProjectId"):
            target.setProjectId(dto.ProjectIdentifier(identifier=_code_of(attrs["project"])))
        if attrs.get("experiment") is not None and hasattr(target, "setExperimentId"):
            target.setExperimentId(
                dto.ExperimentIdentifier(identifier=_code_of(attrs["experiment"]))
            )

    def _apply_creation_relationships(self, creation: Any) -> None:
        for field, edits in self.a.pending_edits().items():
            setter = self.relationship_fields.get(field)
            if setter is None:
                continue
            wanted = edits["set"] or edits["add"]
            if not wanted:
                continue
            ids = [self._to_id(item) for item in wanted]
            method = getattr(creation, f"set{setter[0].upper()}{setter[1:]}", None)
            if method is not None:
                method(ids)

    # -- update ----------------------------------------------------------------

    def _build_update(self) -> Any:
        update = getattr(dto, self.update_cls)()
        self._set_update_id(update)

        changed = self.p.changed()
        if changed:
            update.setProperties(changed)

        attrs = self.a.all()
        if attrs.get("metaData"):
            # Always sent: pybis drops metaData unless the server reports a SNAPSHOT version,
            # so save() there reports success against a release while writing nothing.
            meta = dto.ListUpdateMapValues()
            for key, value in attrs["metaData"].items():
                meta.put(key, value)
            update.setMetaData(meta)

        self._apply_update_relationships(update)

        annotations = self.a.pending_annotations()
        if annotations and hasattr(update, "setRelationships"):
            update.setRelationships(build_relationship_updates(annotations))
        return update

    def _set_update_id(self, update: Any) -> None:
        perm_id = self.permId
        if perm_id is None:
            raise LLPybisError(f"Cannot update a {self.entity} without a permId")
        id_obj = getattr(dto, self.perm_id_cls)(permId=_code_of(perm_id))
        setter = f"set{self.entity[0].upper()}{self.entity[1:]}Id"
        getattr(update, setter)(id_obj)

    def _apply_update_relationships(self, update: Any) -> None:
        for field, edits in self.a.pending_edits().items():
            name = self.relationship_fields.get(field)
            if name is None:
                continue
            getter = getattr(update, f"get{name[0].upper()}{name[1:]}", None)
            if getter is None:
                continue
            holder = getter()
            if holder is None:
                continue
            if edits["set"]:
                holder.set([self._to_id(i) for i in edits["set"]])
            if edits["add"]:
                holder.add([self._to_id(i) for i in edits["add"]])
            if edits["remove"]:
                holder.remove([self._to_id(i) for i in edits["remove"]])

    def _to_id(self, item: Any) -> Any:
        """Accept a permId, an identifier, an id DTO or another entity."""
        if hasattr(item, "JSON_TYPE"):
            return item
        if isinstance(item, OpenBisObject):
            return getattr(dto, self.perm_id_cls)(permId=_code_of(item.permId))
        text = str(item)
        if text.startswith("/"):
            return _identifier_dto(self.entity, text)
        return getattr(dto, self.perm_id_cls)(permId=text)

    # -- persistence -----------------------------------------------------------

    def save(self) -> "_Entity":
        api = self._v3()
        if self.is_new:
            perm_ids = getattr(api, self.create_method)([self._build_creation()])
            perm_id = perm_ids[0]
        else:
            getattr(api, self.update_method)([self._build_update()])
            perm_id = self.permId
        self.a.clear_edits()
        self.p.mark_clean()
        self._reload(perm_id)
        return self

    def _reload(self, perm_id: Any) -> None:
        client = self.__dict__["openbis"]
        getter = getattr(client, f"get_{self.entity}", None)
        if getter is None:
            return
        fresh = getter(_code_of(perm_id))
        if fresh is not None and fresh.data is not None:
            self._set_data(fresh.data)

    def delete(self, reason: str, permanently: bool = False) -> None:
        api = self._v3()
        options = getattr(dto, self.deletion_options_cls)()
        options.setReason(reason)
        deletion_ids = getattr(api, self.delete_method)(
            [getattr(dto, self.perm_id_cls)(permId=_code_of(self.permId))], options
        )
        if permanently and deletion_ids is not None:
            ids = deletion_ids if isinstance(deletion_ids, list) else [deletion_ids]
            api.confirmDeletions(ids)


class Sample(_Entity):
    """A sample (ELN: object).

    Properties are accessed through ``p`` (or ``props``): ``sample.p["VOLUME"] = 10``, matched
    case-insensitively and sent uppercase. Attributes and relationships live on ``a`` (``attrs``)
    and are also reachable directly — ``sample.space``, ``sample.add_parent(other)``.

    Changes are held locally until ``save()``.
    """

    entity = "sample"
    creation_cls = "SampleCreation"
    update_cls = "SampleUpdate"
    perm_id_cls = "SamplePermId"
    create_method = "createSamples"
    update_method = "updateSamples"
    delete_method = "deleteSamples"
    deletion_options_cls = "SampleDeletionOptions"
    relationship_fields = {
        "parents": "parentIds",
        "children": "childIds",
        "components": "componentIds",
        "container": "containerId",
        "tags": "tagIds",
    }

    def set_properties(self, properties: dict[str, Any]) -> None:
        """Set several properties at once; equivalent to assigning each ``p[code]``."""
        for key, value in properties.items():
            self.p[key] = value

    def get_datasets(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_datasets(sample=self.permId, **kwargs)

    def get_eln_url(self) -> str:
        """This object's page in the legacy ELN-LIMS web UI."""
        base = self.__dict__["openbis"].transport.base_url
        return (
            f"{base}/webapp/eln-lims/?menuUniqueId=null"
            f"&viewName=showViewSamplePageFromPermId&viewData={self.permId}"
        )


#: pybis calls a sample an "object" in ELN terminology
Object = Sample


class Experiment(_Entity):
    """An experiment (ELN: collection). Same property and attribute access as :class:`Sample`."""

    entity = "experiment"
    creation_cls = "ExperimentCreation"
    update_cls = "ExperimentUpdate"
    perm_id_cls = "ExperimentPermId"
    create_method = "createExperiments"
    update_method = "updateExperiments"
    delete_method = "deleteExperiments"
    deletion_options_cls = "ExperimentDeletionOptions"
    relationship_fields = {"tags": "tagIds"}

    def get_samples(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_samples(experiment=self.identifier, **kwargs)

    get_objects = get_samples


#: ELN terminology
Collection = Experiment


class Project(_Entity):
    """A project: the container for experiments, inside a space."""

    entity = "project"
    creation_cls = "ProjectCreation"
    update_cls = "ProjectUpdate"
    perm_id_cls = "ProjectPermId"
    create_method = "createProjects"
    update_method = "updateProjects"
    delete_method = "deleteProjects"
    deletion_options_cls = "ProjectDeletionOptions"

    def get_experiments(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_experiments(project=self.identifier, **kwargs)

    get_collections = get_experiments

    def get_samples(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_samples(project=self.identifier, **kwargs)

    get_objects = get_samples


class Space(_Entity):
    """A space: the top-level container, and the unit authorization is granted on."""

    entity = "space"
    creation_cls = "SpaceCreation"
    update_cls = "SpaceUpdate"
    perm_id_cls = "SpacePermId"
    create_method = "createSpaces"
    update_method = "updateSpaces"
    delete_method = "deleteSpaces"
    deletion_options_cls = "SpaceDeletionOptions"

    def get_projects(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_projects(space=self.code, **kwargs)

    def get_samples(self, **kwargs: Any) -> Any:
        return self.__dict__["openbis"].get_samples(space=self.code, **kwargs)

    get_objects = get_samples


class DataSet(_Entity):
    """A data set. Content queued by ``new_dataset`` is uploaded once the data set exists."""

    entity = "dataSet"
    creation_cls = "DataSetCreation"
    update_cls = "DataSetUpdate"
    perm_id_cls = "DataSetPermId"
    create_method = "createDataSets"
    update_method = "updateDataSets"
    delete_method = "deleteDataSets"
    deletion_options_cls = "DataSetDeletionOptions"
    relationship_fields = {
        "parents": "parentIds",
        "children": "childIds",
        "components": "componentIds",
        "container": "containerId",
        "tags": "tagIds",
    }

    def _set_update_id(self, update: Any) -> None:
        update.setDataSetId(dto.DataSetPermId(permId=_code_of(self.permId)))

    def save(self) -> "DataSet":
        was_new = self.is_new
        super().save()
        if was_new:
            self._upload_pending()
        return self

    def _upload_pending(self) -> None:
        """Write the files ``new_dataset`` was given, now that there is an owner to attach to."""
        pending = self.__dict__.pop("_pending_files", None)
        if not pending:
            return
        owner = _code_of(self.permId)
        afs = self.__dict__["openbis"].afs
        for path in pending:
            if path.is_dir():
                for child in sorted(p for p in path.rglob("*") if p.is_file()):
                    afs.write(owner, str(child.relative_to(path.parent)), child.read_bytes())
            else:
                afs.write(owner, path.name, path.read_bytes())


def _code_of(value: Any) -> Any:
    """Unwrap an id DTO, entity or plain value down to its string form."""
    if value is None or isinstance(value, str):
        return value
    for attr in ("permId", "identifier", "code"):
        inner = getattr(value, attr, None)
        if inner is None:
            continue
        return _code_of(inner) if not isinstance(inner, str) else inner
    if isinstance(value, dict):
        for attr in ("permId", "identifier", "code"):
            if value.get(attr):
                return value[attr]
    return value


def _identifier_dto(entity: str, text: str) -> Any:
    mapping = {
        "sample": "SampleIdentifier",
        "experiment": "ExperimentIdentifier",
        "project": "ProjectIdentifier",
    }
    cls = mapping.get(entity)
    return getattr(dto, cls)(identifier=text) if cls else text
