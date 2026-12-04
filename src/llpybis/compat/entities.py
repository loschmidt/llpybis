"""Entity classes: ``Sample``, ``Experiment``, ``Project``, ``Space``, ``DataSet``.

Each subclasses its generated DTO and maps the pybis surface onto the V3 creation/update DTOs. Two pybis behaviours are
deliberately not reproduced:

* an update sends only the properties that actually changed — pybis re-submits every property via
  ``_all_props()``, which can turn a single value into a two-element list;
* ``metaData`` is always sent — pybis strips it unless the server version looks like a SNAPSHOT.

The navigation and convenience methods (``Space.get_sample``, ``Experiment.add_samples``,
``get_eln_url``, ``DataSet.status``, ``zipit``, …) are adapted from pybis ``space.py``,
``project.py``, ``experiment.py``, ``sample.py`` and ``dataset.py``
(``api-openbis-python3-pybis/src/python/pybis/``) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763`` (Copyright ETH Zürich, Scientific IT Services;
Apache License, Version 2.0).
Modified: built on the generated DTOs; ``get_projects`` returns the owning project, where pybis's
version calls ``get_project`` with arguments it does not accept.
"""

from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Sequence
from urllib.parse import quote

from .._generated import dto
from ..dto_base import DtoBase, is_code, is_perm_id, text_of
from ..errors import LLPybisError
from . import search
from .base import OpenBisObject, _as_id, assign, check_identifier
from .registration import install, unbind
from .relationships import build_relationship_updates
from .things import Things
from .fast_download import FastDownload
from .uploads import data_store_codes, dss_data_store, upload_to_session_workspace

if TYPE_CHECKING:
    from .facade import Openbis


#: a sample's relations, fetched when named in ``attrs`` and always by ``get_sample``
RELATIONS = ("parents", "children", "components", "container")
#: the same for a data set, which can sit in several containers
DATASET_RELATIONS = ("parents", "children", "components", "containers")

#: ``DataSet.get_dataset_files().df`` columns, as pybis has them
FILE_COLUMNS = (
    "dataSetPermId", "dataStore", "downloadUrl", "path", "directory", "fileLength",
    "checksumCRC32", "checksum", "checksumType",
)
#: the V1 DSS ``FileInfoDssDTO`` fields ``get_file_list`` returns
V1_FILE_COLUMNS = ("pathInDataSet", "pathInListing", "isDirectory", "fileSize", "crc32Checksum")

_NO_MOUNT = "mounting the data store over SSHFS is not supported; use download() instead"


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

    #: pybis aliases pointing at one of this class's installed methods (``get_object`` ->
    #: ``get_samples``); installed by ``register()`` alongside the real names.
    aliases: ClassVar[dict[str, str]] = {}

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls.relationship_attrs = frozenset(cls.relationship_fields)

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

        type_code = text_of(attrs.get("type"))
        if type_code and hasattr(creation, "setTypeId"):
            creation.setTypeId(dto.EntityTypePermId(permId=type_code))
        assign(creation, self._qualified_attrs())
        properties = self.p.all_nonempty()
        if properties:
            creation.setProperties(properties)
        if attrs.get("metaData"):
            creation.setMetaData(attrs["metaData"])
        self._apply_creation_relationships(creation)
        return creation

    def _written_attrs(self) -> dict[str, Any]:
        """Attributes the caller set, minus those sent their own way (``metaData``, ``type``)."""
        fields = self.__dict__
        written = {
            name: fields.get(name)
            for name in sorted(self._changed_attrs())
            if name not in ("metaData", "type")
        }
        space = text_of(written.get("space"))
        project = text_of(written.get("project"))
        if is_code(project):
            written["project"] = project = _qualified(project, "project", space)
        experiment = text_of(written.get("experiment"))
        if is_code(experiment):
            written["experiment"] = _qualified(experiment, "experiment", project)
        return written

    def _qualified_attrs(self) -> dict[str, Any]:
        """``_written_attrs`` with a bare project/experiment code turned into an id.

        Users know codes, not permIds: ``project="P"`` with ``space="S"`` means ``/S/P``, and
        ``experiment="E"`` in that project ``/S/P/E``. A code whose parent is unknown is looked
        up on the server and must match exactly one entity.
        """
        attrs = self._written_attrs()
        fields = self.a.all()
        space = text_of(attrs.get("space") or fields.get("space"))
        if _is_bare_code(attrs.get("project")):
            parent = f"/{space}" if space else None
            attrs["project"] = self._resolve_code("project", attrs["project"], parent)
        if _is_bare_code(attrs.get("experiment")):
            project = attrs.get("project") or fields.get("project")
            if isinstance(project, DtoBase):
                # a ProjectIdentifier, or a Project entity carrying one
                project = text_of(project.__dict__.get("identifier"))
            if not isinstance(project, str) or not project.startswith("/"):
                project = None
            attrs["experiment"] = self._resolve_code("experiment", attrs["experiment"], project)
        return attrs

    def _resolve_code(self, entity: str, code: str, parent: str | None) -> Any:
        """``code`` under ``parent`` (``/SPACE`` or ``/SPACE/PROJECT``), else found by search."""
        code = code.upper()
        cls = entity.capitalize()
        if parent:
            return getattr(dto, f"{cls}Identifier")(identifier=f"{parent.upper()}/{code}")
        client = self._client()
        found = client.get_projects(code=code) if entity == "project" \
            else client.get_experiments(code=code)
        if len(found) != 1:
            matches = ", ".join(str(item.identifier) for item in found) or "nothing"
            raise LLPybisError(
                f"{cls} code «{code}» matches {matches}; give the space too, "
                f"or the full /SPACE/PROJECT{'/EXPERIMENT' if entity == 'experiment' else ''} "
                f"identifier"
            )
        return getattr(dto, f"{cls}PermId")(permId=text_of(found[0].permId))

    def _apply_creation_relationships(self, creation: Any) -> None:
        for field, edits in self.a.pending_edits().items():
            setter = self.relationship_fields.get(field)
            if setter is None:
                continue
            wanted = edits["set"] or edits["add"]
            if not wanted:
                continue
            ids = [self._to_id(item, field) for item in wanted]
            method = getattr(creation, f"set{setter[0].upper()}{setter[1:]}", None)
            if method is not None:
                # `containerId` takes one id; the plural fields take a list.
                method(ids if setter.endswith("Ids") else ids[-1])

    # -- update ----------------------------------------------------------------

    def _build_update(self) -> Any:
        update = getattr(dto, self.update_cls)()
        self._set_update_id(update)

        changed = self.p.changed()
        if changed:
            update.setProperties(changed)
        assign(update, self._qualified_attrs(), skip_none=False)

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

    def _set_update_id(self, update: Any, perm_id: Any = None) -> None:
        perm_id = self.permId if perm_id is None else perm_id
        if perm_id is None:
            raise LLPybisError(f"Cannot update a {self.entity} without a permId")
        id_obj = getattr(dto, self.perm_id_cls)(permId=text_of(perm_id))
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
            if not name.endswith("Ids"):
                # A single-valued field (`containerId`) is a FieldUpdateValue, not a list update.
                if edits["set"] or edits["add"]:
                    holder.setValue(
                        self._to_id((edits["set"] or edits["add"])[-1], field)
                    )
                elif edits["remove"]:
                    holder.setValue(None)
                continue
            if edits["set"]:
                holder.set([self._to_id(i, field) for i in edits["set"]])
            if edits["add"]:
                holder.add([self._to_id(i, field) for i in edits["add"]])
            if edits["remove"]:
                holder.remove([self._to_id(i, field) for i in edits["remove"]])

    def _to_id(self, item: Any, field: str | None = None) -> Any:
        """Accept a permId, an identifier, an id DTO or another entity.

        Anything else is refused, except tag codes, which are what a tag is addressed by.
        """
        if isinstance(item, DtoBase):
            if item._is_id():
                return item
            return getattr(dto, self.perm_id_cls)(permId=text_of(item.__dict__.get("permId")))
        text = str(item)
        if text.startswith("/"):
            return _identifier_dto(self.entity, text)
        if field != "tags" and not is_perm_id(text):
            raise LLPybisError(f"«{text}» is neither an identifier nor a permId")
        return getattr(dto, self.perm_id_cls)(permId=text)

    # -- persistence -----------------------------------------------------------

    def save(self) -> "_Entity":
        api = self._api()
        if self.is_new:
            annotations = self.a.pending_annotations()
            perm_ids = getattr(api, self.create_method)([self._build_creation()])
            perm_id = perm_ids[0]
            if annotations:
                self._annotate_created(api, perm_id, annotations)
        else:
            getattr(api, self.update_method)([self._build_update()])
            perm_id = self.permId
        self.a.clear_edits()
        self.p.mark_clean()
        self.__dict__["_dirty"] = set()
        self._reload(perm_id)
        return self

    def _annotate_created(self, api: Any, perm_id: Any, annotations: dict[Any, Any]) -> None:
        """Write the annotations recorded on a new entity: creations cannot carry them, so a
        follow-up update does (openBIS ``SampleCreation`` has no ``relationships``)."""
        update = getattr(dto, self.update_cls)()
        if not hasattr(update, "setRelationships"):
            return
        self._set_update_id(update, perm_id)
        update.setRelationships(build_relationship_updates(annotations))
        getattr(api, self.update_method)([update])

    #: relation -> the search keyword finding it from the other side (parents are the samples
    #: having this one as a child); relations without one are re-read from this entity.
    relation_searches: ClassVar[dict[str, str]] = {}

    def _relation(self, field: str) -> Any:
        """A relation, as fetched — or, when it was not, read from the server, as pybis does."""
        fetched = self.__dict__.get(field)
        client = self.openbis
        if fetched is not None or self.is_new or client is None:
            return Things(client, self.entity, objects=_objects(fetched))
        plural = "datasets" if self.entity == "dataSet" else f"{self.entity}s"
        keyword = self.relation_searches.get(field)
        if keyword is not None:
            found: Things[Any] = getattr(client, f"get_{plural}")(**{keyword: self})
            return found
        fresh = getattr(client, f"get_{'dataset' if self.entity == 'dataSet' else self.entity}")(
            text_of(self.permId)
        )
        value = fresh.__dict__.get(field) if fresh is not None else None
        return Things(client, self.entity, objects=_objects(value))

    def set_properties(self, properties: dict[str, Any]) -> None:
        """Set several properties at once; equivalent to assigning each ``p[code]``."""
        for key, value in properties.items():
            self.p[key] = value

    def _eln_url(self, kind: str, view: str, data: Any, key: Any = None) -> str:
        """A page in the legacy ELN-LIMS web UI, linked the way pybis builds it."""
        query = quote(str({"type": kind, "id": text_of(key if key is not None else self.permId)}))
        base = self._client().transport.base_url
        return f"{base}/webapp/eln-lims/?menuUniqueId={query}&viewName={view}&viewData={data}"

    def _project_things(self) -> Things[Any]:
        """The project this entity belongs to, as a one-element ``Things``."""
        client = self._client()
        project = self.__dict__.get("project")
        if project is not None and getattr(project, "permId", None) is not None:
            return client.get_projects(permId=text_of(project.permId))  # type: ignore[no-any-return]
        parts = str(text_of(self.__dict__.get("identifier")) or "").strip("/").split("/")
        if len(parts) >= 3:
            return client.get_projects(space=parts[0], code=parts[1])  # type: ignore[no-any-return]
        return Things(client, "project")

    def _reload(self, perm_id: Any) -> None:
        getter = getattr(self._client(), f"get_{self.entity}", None)
        if getter is None:
            return
        fresh = getter(text_of(perm_id))
        if fresh is not None:
            self._set_data(fresh)

    def delete(self, reason: str, permanently: bool = False) -> None:
        api = self._api()
        options = getattr(dto, self.deletion_options_cls)()
        options.setReason(reason)
        deletion_ids = getattr(api, self.delete_method)(
            [getattr(dto, self.perm_id_cls)(permId=text_of(self.permId))], options
        )
        if permanently and deletion_ids is not None:
            ids = deletion_ids if isinstance(deletion_ids, list) else [deletion_ids]
            api.confirmDeletions(ids)

    # -- registration ------------------------------------------------------------

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        """pybis method name -> ``staticmethod``, installed onto ``Openbis`` by ``register()``.

        Unlike :class:`llpybis.compat.simple_entities.Entity`, there is no generic shape here to
        default to: each class's search criteria, fetch options and constructor are different
        enough that every one of ``get_x``/``get_xs``/``new_x`` is declared by hand as a
        ``staticmethod`` on the class itself, taking the ``Openbis`` client as its first
        argument — none of them need ``cls``.
        """
        raise NotImplementedError(f"{cls.__name__} must declare its own facade_methods()")

    @classmethod
    def register(cls, openbis_cls: type) -> list[str]:
        """Install this class's facade methods onto ``Openbis``.

        A hand-written method on ``Openbis`` (or a mixin it inherits) always wins.
        """
        methods = {name: unbind(method) for name, method in cls.facade_methods().items()}
        return install(openbis_cls, methods, cls.aliases)


class Sample(_Entity, dto.Sample):
    """A sample (ELN: object).

    Properties are accessed through ``p`` (or ``props``): ``sample.p["VOLUME"] = 10``, matched
    case-insensitively and sent uppercase. Attributes and relationships live on ``a`` (``attrs``)
    and are also reachable directly — ``sample.space``, ``sample.add_parent(other)``.

    Changes are held locally until ``save()``.
    """

    type_getter = "get_sample_type"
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

    relation_searches = {"parents": "withChildren", "children": "withParents"}

    aliases = {"get_objects": "get_samples", "get_object": "get_sample", "new_object": "new_sample"}

    def get_datasets(self, **kwargs: Any) -> Any:
        return self._client().get_datasets(sample=self.permId, **kwargs)

    def get_projects(self, **kwargs: Any) -> Any:
        """The sample's project, as ``Things``; empty for a space-level sample."""
        return self._project_things()

    def get_eln_url(self) -> str:
        """This object's page in the legacy ELN-LIMS web UI."""
        base = self._client().transport.base_url
        return (
            f"{base}/webapp/eln-lims/?menuUniqueId=null"
            f"&viewName=showViewSamplePageFromPermId&viewData={self.permId}"
        )

    @staticmethod
    def search(  # noqa: PLR0913 - each is one pybis search dimension
        client: Openbis,
        identifier: Any = None,
        code: Any = None,
        permId: Any = None,
        space: Any = None,
        project: Any = None,
        experiment: Any = None,
        collection: Any = None,
        type: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        withParents: Any = None,
        withChildren: Any = None,
        tags: Any = None,
        attrs: Sequence[str] | None = None,
        props: Sequence[str] | None = None,
        where: dict[str, Any] | None = None,
        **properties: Any,
    ) -> Things[Sample]:
        """Search samples (ELN: objects), returning ``Things[Sample]``.

        Every argument narrows the search; with none, everything matches. Iterate the
        result, index it, or read ``.df`` for a DataFrame.

        :param identifier: code, ``/SPACE/PROJ/CODE`` identifier, or permId — whichever
            it looks like. A bare code also matches a *contained* sample, whose
            identifier is ``/SPACE/PROJECT/CONTAINER:CODE``.
        :param code: same as ``identifier``; pybis accepts either name.
        :param permId: match the permanent id exactly.
        :param space: space code, or a ``Space``.
        :param project: ``/SPACE/PROJECT`` identifier, code, or a ``Project``.
        :param experiment: experiment identifier, code, or an ``Experiment``.
        :param collection: ELN spelling of ``experiment``.
        :param type: sample-type code (``"PROCESS"``) or a type object.
        :param withParents: match samples having this parent (code, identifier or entity).
        :param withChildren: match samples having this child.
        :param tags: one tag code or a list; matches samples carrying any of them.
        :param where: ``{property_code: value}`` filter. Surplus keyword arguments mean
            the same, so ``get_samples(volume=10)`` equals
            ``get_samples(where={"volume": 10})``.
        :param attrs: extra attribute columns for ``.df``. Naming ``parents``,
            ``children``, ``components`` or ``container`` *also* fetches that relation,
            which is otherwise left unfetched.
        :param props: property codes to add as ``.df`` columns. Properties are always
            fetched; this only selects columns.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.

        ``get_objects`` is the same method under the ELN spelling.
        """
        criteria = search.build_sample_criteria(
            code=code if code is not None else identifier,
            permId=permId,
            type=type,
            space=space,
            project=project,
            experiment=experiment if experiment is not None else collection,
            tags=tags,
            withParents=withParents,
            withChildren=withChildren,
            properties={**(where or {}), **properties},
        )
        fetch_options = _sample_fetch_options(attrs, props, start_with, count)
        result = client.v3.searchSamples(criteria, fetch_options)
        return client.things("sample", result, attrs, props, start_with, count)

    @staticmethod
    def get_one(
        client: Openbis,
        sample_ident: Any,
        only_data: bool = False,
        withAttachments: bool = False,
        props: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> Any:
        """One sample, by code, identifier or permId.

        :param sample_ident: code, ``/SPACE/PROJ/CODE`` identifier, or permId.
        :param only_data: accepted for pybis; the ``Sample`` is already the DTO.
        :param withAttachments: also fetch the sample's attachments.
        :param props: property codes to expose as ``.df`` columns.
        :raises LLPybisError: if no sample matches.

        ``get_object`` is the ELN spelling.
        """
        # As pybis: a single sample always comes with its relations.
        found = client.get_samples(
            **_single_lookup(sample_ident, by_identifier=True), props=props, count=1,
            attrs=list(RELATIONS),
        )
        return _single(found, only_data, "sample", sample_ident)

    @staticmethod
    def new(
        client: Openbis, type: Any, project: Any = None, props: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Sample:
        """An unsaved sample of ``type``; ``save()`` creates it on the server.

        :param type: sample-type code (``"PROCESS"``) or a type object. Required,
            because the type determines which properties are allowed.
        :param project: ``/SPACE/PROJECT`` identifier, code, or a ``Project``.
        :param props: ``{code: value}`` set before saving; codes are matched
            case-insensitively.

        Further attributes go as keyword arguments: ``code``, ``space``, ``experiment``
        (or ``collection``), ``parents``, ``children``, ``container``, ``tags``. Omit
        ``code`` when the type generates one.

        ``new_object`` is the ELN spelling.
        """
        return Sample(client, type_=client.get_sample_type(text_of(type)), props=props,
                      project=project, **kwargs)

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {"get_samples": cls.search, "get_sample": cls.get_one, "new_sample": cls.new}


#: pybis calls a sample an "object" in ELN terminology
Object = Sample


class Experiment(_Entity, dto.Experiment):
    """An experiment (ELN: collection). Same property and attribute access as :class:`Sample`."""

    type_getter = "get_experiment_type"
    entity = "experiment"
    creation_cls = "ExperimentCreation"
    update_cls = "ExperimentUpdate"
    perm_id_cls = "ExperimentPermId"
    create_method = "createExperiments"
    update_method = "updateExperiments"
    delete_method = "deleteExperiments"
    deletion_options_cls = "ExperimentDeletionOptions"
    relationship_fields = {"tags": "tagIds"}

    aliases = {
        "get_collections": "get_experiments", "get_collection": "get_experiment",
        "new_collection": "new_experiment",
    }

    def get_samples(self, **kwargs: Any) -> Any:
        return self._client().get_samples(experiment=self.identifier, **kwargs)

    get_objects = get_samples

    def get_datasets(self, **kwargs: Any) -> Any:
        if self.permId is None:
            return None
        return self._client().get_datasets(experiment=self.permId, **kwargs)

    def get_projects(self, **kwargs: Any) -> Any:
        """The experiment's project, as ``Things``."""
        return self._project_things()

    def add_samples(self, *samples: Any) -> None:
        """Move samples into this saved experiment; each is saved straight away.

        :raises LLPybisError: if a sample already belongs to an experiment.
        """
        for sample in samples:
            obj = self._client().get_sample(sample) if isinstance(sample, str) else sample
            if obj.experiment is not None:
                raise LLPybisError(
                    f"sample {obj.code} already belongs to experiment {text_of(obj.experiment)}"
                )
            if self.is_new:
                raise LLPybisError(
                    "You need to save this experiment first before you can assign any samples to it"
                )
            obj.experiment = self.identifier
            obj.save()

    def del_samples(self, samples: Any) -> None:
        raise NotImplementedError("del_samples: not implemented in pybis either")

    def get_eln_url(self) -> str:
        return self._eln_url(
            "EXPERIMENT", "showExperimentPageFromIdentifier", f'["{self.identifier}",false]'
        )

    @staticmethod
    def search(
        client: Openbis,
        code: Any = None,
        permId: Any = None,
        type: Any = None,
        space: Any = None,
        project: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        tags: Any = None,
        attrs: Sequence[str] | None = None,
        props: Sequence[str] | None = None,
        where: dict[str, Any] | None = None,
        **properties: Any,
    ) -> Things[Experiment]:
        """Search experiments (ELN: collections), returning ``Things[Experiment]``.

        :param code: experiment code or identifier.
        :param permId: match the permanent id exactly.
        :param type: experiment-type code or a type object.
        :param space: space code, or a ``Space``.
        :param project: ``/SPACE/PROJECT`` identifier, code, or a ``Project``.
        :param tags: one tag code or a list.
        :param where: ``{property_code: value}`` filter; surplus keyword arguments mean
            the same.

        :param attrs: extra attribute columns for ``.df``.
        :param props: property codes to add as ``.df`` columns. Properties are always
            fetched; this only selects columns.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.

        ``get_collections`` is the ELN spelling.
        """
        criteria = search.build_experiment_criteria(
            code=code, permId=permId, type=type, space=space, project=project, tags=tags,
            properties={**(where or {}), **properties},
        )
        fetch_options = dto.ExperimentFetchOptions()
        fetch_options.withType()
        fetch_options.withProject().withSpace()
        fetch_options.withProperties()
        fetch_options.withRegistrator()
        _paginate(fetch_options, start_with, count)
        result = client.v3.searchExperiments(criteria, fetch_options)
        return client.things("experiment", result, attrs, props, start_with, count)

    @staticmethod
    def get_one(
        client: Openbis, code: Any, withAttachments: bool = False, only_data: bool = False,
        **kwargs: Any,
    ) -> Any:
        """One experiment by code, identifier or permId.

        :param code: code, ``/SPACE/PROJ/CODE`` identifier, or permId.
        :param withAttachments: also fetch its attachments.
        :param only_data: accepted for pybis; the entity is already the DTO.
        :raises LLPybisError: if nothing matches.

        ``get_collection`` is the ELN spelling.
        """
        found = client.get_experiments(**_single_lookup(code), count=1)
        return _single(found, only_data, "experiment", code)

    @staticmethod
    def new(
        client: Openbis, type: Any, code: Any, project: Any, props: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Experiment:
        """An unsaved experiment of ``type`` in ``project``; ``save()`` creates it.

        :param type: experiment-type code or a type object.
        :param code: the experiment's code.
        :param project: ``/SPACE/PROJECT`` identifier, code, or a ``Project``.
        :param props: ``{code: value}`` set before saving.

        ``new_collection`` is the ELN spelling.
        """
        return Experiment(
            client, type_=client.get_experiment_type(text_of(type)), props=props,
            code=code, project=project, **kwargs,
        )

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {
            "get_experiments": cls.search, "get_experiment": cls.get_one,
            "new_experiment": cls.new,
        }


#: ELN terminology
Collection = Experiment


class Project(_Entity, dto.Project):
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
        return self._client().get_experiments(project=self.identifier, **kwargs)

    get_collections = get_experiments

    def get_samples(self, **kwargs: Any) -> Any:
        return self._client().get_samples(project=self.identifier, **kwargs)

    get_objects = get_samples

    def get_sample(self, sample_code: Any) -> Any:
        """A sample by identifier or permId, or by its code within this project."""
        if _is_identifier_or_perm_id(sample_code):
            return self._client().get_sample(sample_code)
        return self._client().get_sample(f"{self.identifier}/{text_of(sample_code)}")

    def get_datasets(self, **kwargs: Any) -> Any:
        return self._client().get_datasets(project=self.permId, **kwargs)

    def get_eln_url(self) -> str:
        return self._eln_url("PROJECT", "showProjectPageFromPermId", text_of(self.permId))

    @staticmethod
    def search(
        client: Openbis,
        space: Any = None,
        code: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        permId: Any = None,
    ) -> Things[Project]:
        """Search projects, returning ``Things[Project]``.

        :param space: space code, or a ``Space``; omit to search everywhere.
        :param code: project code.
        :param permId: match the permanent id exactly.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.
        """
        criteria = search.build_project_criteria(code=code, permId=permId, space=space)
        fetch_options = dto.ProjectFetchOptions()
        fetch_options.withSpace()
        fetch_options.withRegistrator()
        _paginate(fetch_options, start_with, count)
        result = client.v3.searchProjects(criteria, fetch_options)
        return client.things("project", result, None, None, start_with, count)

    @staticmethod
    def get_one(client: Openbis, projectId: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One project.

        :param projectId: ``/SPACE/CODE`` identifier, a permId, or a bare code.
        :param only_data: accepted for pybis; the entity is already the DTO.
        :raises LLPybisError: if nothing matches.
        """
        text = text_of(projectId)
        if isinstance(text, str) and text.startswith("/"):
            parts = [p for p in text.split("/") if p]
            found = client.get_projects(space=parts[0], code=parts[-1])
        elif is_perm_id(text):
            found = client.get_projects(permId=text)
        else:
            found = client.get_projects(code=text)
        return _single(found, only_data, "project", projectId)

    @staticmethod
    def new(
        client: Openbis, space: Any, code: Any, description: str | None = None, **kwargs: Any
    ) -> Project:
        """An unsaved project; ``save()`` creates it.

        :param space: space code, or a ``Space``.
        :param code: the project's code.
        :param description: free-text description.
        """
        return Project(client, code=code, space=space, description=description, **kwargs)

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {"get_projects": cls.search, "get_project": cls.get_one, "new_project": cls.new}


class Space(_Entity, dto.Space):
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
        return self._client().get_projects(space=self.code, **kwargs)

    def get_samples(self, **kwargs: Any) -> Any:
        return self._client().get_samples(space=self.code, **kwargs)

    get_objects = get_samples

    def get_sample(self, sample_code: Any, project_code: Any = None) -> Any:
        """A sample by identifier or permId, or by code in this space (and ``project_code``)."""
        if _is_identifier_or_perm_id(sample_code):
            return self._client().get_sample(sample_code)
        project = f"/{text_of(project_code)}" if project_code is not None else ""
        return self._client().get_sample(f"/{self.code}{project}/{text_of(sample_code)}")

    def get_project(self, project_code: Any) -> Any:
        """A project by identifier, or by its code in this space."""
        if "/" in str(text_of(project_code)):
            return self._client().get_project(project_code)
        projects = self._client().get_projects(code=project_code, space=self.code)
        if len(projects) == 0:
            raise LLPybisError(f"No project named {project_code} in space {self.code}")
        return projects[0]

    def new_project(self, code: Any, description: str | None = None, **kwargs: Any) -> Any:
        return self._client().new_project(self.code, code, description, **kwargs)

    def get_experiments(self, **kwargs: Any) -> Any:
        return self._client().get_experiments(space=self.code, **kwargs)

    def get_experiment(self, experiment_code: Any) -> Any:
        """An experiment by identifier, or by its code in this space."""
        if "/" in str(text_of(experiment_code)):
            return self._client().get_experiment(experiment_code)
        experiments = self._client().get_experiments(code=experiment_code, space=self.code)
        if len(experiments) == 0:
            raise LLPybisError(f"No experiment named {experiment_code} in space {self.code}")
        return experiments[0]

    def new_sample(self, **kwargs: Any) -> Any:
        return self._client().new_sample(space=self, **kwargs)

    def get_eln_url(self) -> str:
        return self._eln_url("SPACE", "showSpacePage", self.code, key=self.code)

    @staticmethod
    def search(
        client: Openbis, code: Any = None, start_with: int | None = None,
        count: int | None = None, **kwargs: Any,
    ) -> Things[Space]:
        """Search spaces, returning ``Things[Space]``.

        :param code: space code; omit for all spaces.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.
        """
        criteria = dto.SpaceSearchCriteria()
        if code is not None:
            criteria.withCode().thatEquals(text_of(code))
        fetch_options = dto.SpaceFetchOptions()
        fetch_options.withRegistrator()
        _paginate(fetch_options, start_with, count)
        result = client.v3.searchSpaces(criteria, fetch_options)
        return client.things("space", result, None, None, start_with, count)

    @staticmethod
    def get_one(client: Openbis, code: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One space by code.

        :param code: the space code.
        :param only_data: accepted for pybis; the entity is already the DTO.
        :raises LLPybisError: if the space does not exist.
        """
        found = client.get_spaces(code=text_of(code))
        return _single(found, only_data, "space", code)

    @staticmethod
    def new(client: Openbis, **kwargs: Any) -> Space:
        """An unsaved space; ``save()`` creates it.

        Takes ``code`` and optionally ``description`` as keyword arguments.
        """
        return Space(client, **kwargs)

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {"get_spaces": cls.search, "get_space": cls.get_one, "new_space": cls.new}


class DataSet(_Entity, dto.DataSet):
    """A data set. Content queued by ``new_dataset`` is uploaded once the data set exists."""

    type_getter = "get_dataset_type"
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
        "container": "containerIds",
        "tags": "tagIds",
    }

    relation_searches = {"parents": "withChildren", "children": "withParents"}

    def _relation(self, field: str) -> Any:
        return super()._relation("containers" if field == "container" else field)

    def _set_update_id(self, update: Any) -> None:
        update.setDataSetId(dto.DataSetPermId(permId=text_of(self.permId)))

    def save(self) -> "DataSet":
        """Create or update, as pybis does.

        A new ``PHYSICAL`` data set uploads its files to the DSS session workspace and registers
        them with ``createUploadedDataSet``, unless ``afs=True`` put it in the AFS file store.
        A ``CONTAINER`` or ``LINK`` one holds no files and is created on the AS.
        """
        if not self.is_new:
            super().save()
            return self
        fields = self.__dict__
        if fields.get("sample") is None and fields.get("experiment") is None:
            raise LLPybisError("A DataSet must be either connected to a Sample or an Experiment")
        kind = text_of(fields.get("dataSetKind")) or "PHYSICAL"
        files = fields.get("_pending_files") or []
        if kind == "PHYSICAL" and not fields.get("afsData"):
            return self._create_uploaded(files)
        if kind != "PHYSICAL":
            if files:
                raise LLPybisError("DataSets of kind CONTAINER or LINK cannot contain data")
            if fields.get("code") is None:
                self.autoGeneratedCode = True
            self.dataStore = dss_data_store(self._client())
        super().save()
        self._upload_pending()
        return self

    def _create_uploaded(self, files: list[Path]) -> "DataSet":
        missing = self.p.mandatory_missing()
        if missing:
            raise LLPybisError(
                f"Mandatory propert{'y' if len(missing) == 1 else 'ies'} "
                f"{', '.join(missing)} must not be empty"
            )
        client = self._client()
        upload_id = upload_to_session_workspace(client, files)
        type_code = str(text_of(self.__dict__.get("type")))
        if type_code.startswith("$"):
            type_code = type_code[1:]
        parents = self.a.pending_edits().get("parents") or {"set": [], "add": []}
        creation = dto.UploadedDataSetCreation(
            typeId=dto.EntityTypePermId(permId=type_code, entityKind=dto.EntityKind.DATA_SET),
            properties=self.p.all_nonempty(),
            parentIds=[self._to_id(p) for p in parents["set"] + parents["add"]],
            uploadId=upload_id,
        )
        fields = self.__dict__
        if fields.get("experiment") is not None:
            creation.setExperimentId(_as_id("experiment", fields["experiment"]))
        if fields.get("sample") is not None:
            creation.setSampleId(_as_id("sample", fields["sample"]))
        perm_id = client.dss.createUploadedDataSet(creation)
        self.a.clear_edits()
        self.p.mark_clean()
        fields["_dirty"] = set()
        fields.pop("_pending_files", None)
        self._reload(perm_id)
        return self

    def _upload_pending(self) -> None:
        """Write the files ``new_dataset`` was given, now that there is an owner to attach to."""
        pending = self.__dict__.pop("_pending_files", None)
        if not pending:
            return
        owner = text_of(self.permId)
        afs = self._client().afs
        for path in pending:
            if path.is_dir():
                for child in sorted(p for p in path.rglob("*") if p.is_file()):
                    afs.write(owner, str(child.relative_to(path.parent)), child.read_bytes())
            else:
                afs.write(owner, path.name, path.read_bytes())

    # -- files (DSS) -----------------------------------------------------------
    #
    # This section through "archiving", and _file_row/_v1_file_row/_is_under below, are adapted
    # from pybis api-openbis-python3-pybis/src/python/pybis/dataset.py (DataSet), openBIS
    # repository https://sissource.ethz.ch/sispub/openbis, commit
    # f9a29a8fcf72b93c127aa6d04357fe260b0b1763.
    # Copyright ETH 2018 - 2024 Zürich, Scientific IT Services; Apache License, Version 2.0
    # (http://www.apache.org/licenses/LICENSE-2.0).
    # Modified: built on the generated DTOs; AFS-backed data sets are refused; get_file_list is
    # rebuilt from searchFiles instead of the V1 listFilesForDataSet; get_files applies
    # start_folder; download always uses fast download, LINK download and symlinks are not ported.

    def _dss_perm_id(self) -> str:
        """The permId of this stored, DSS-backed data set; AFS content is read through ``o.afs``."""
        if self.is_new:
            raise LLPybisError("The data set has no files on the server until it is saved")
        perm_id = str(text_of(self.permId))
        store = text_of(self.__dict__.get("dataStore"))
        if store is not None and store in data_store_codes(self._client(), dto.DataStoreKind.AFS):
            raise LLPybisError(
                f"Data set {perm_id} keeps its files in AFS; use o.afs.list({perm_id!r}, '/') "
                "and o.afs.read(...)"
            )
        return perm_id

    def get_dataset_files(
        self, start_with: int | None = None, count: int | None = None, **properties: Any
    ) -> Things[Any]:
        """Files and directories of the data set, as ``DataSetFile`` objects.

        ``.df`` has pybis's columns; ``checksumCRC32`` is unsigned there, as in pybis.
        """
        client = self._client()
        result = client.search_files(self._dss_perm_id(), start_with=start_with, count=count)
        return Things(
            client, "dataSetFile", objects=result.getObjects() or [], identifier_name="path",
            start_with=start_with, count=count, totalCount=result.getTotalCount(),
            attrs=FILE_COLUMNS, row=_file_row,
        )

    @property
    def file_list(self) -> list[str]:
        """Paths of the data set's files, directories excluded; the queued files while unsaved."""
        if self.is_new:
            return [str(path) for path in self.__dict__.get("_pending_files") or []]
        return [f.getPath() for f in self.get_dataset_files() if not f.getDirectory()]

    def get_files(self, start_folder: str = "/") -> Any:
        """A DataFrame of the entries under ``start_folder`` (needs pandas)."""
        folder = start_folder.strip("/")
        files = [f for f in self.get_dataset_files() if _is_under(f.getPath(), folder)]
        return Things(
            self._client(), "dataSetFile", objects=files, identifier_name="path",
            attrs=V1_FILE_COLUMNS, row=lambda f: _v1_file_row(f, ""),
        ).df[["isDirectory", "pathInDataSet", "fileSize", "crc32Checksum"]]

    def get_file_list(self, recursive: bool = True, start_folder: str = "/") -> list[dict[str, Any]]:
        """The entries under ``start_folder`` in the shape of the V1 DSS ``FileInfoDssDTO``.

        Deprecated in pybis in favour of :meth:`get_files`. Without ``recursive`` only the
        folder's direct entries are listed.
        """
        folder = start_folder.strip("/")
        rows = []
        for f in self.get_dataset_files():
            path = f.getPath()
            if path == folder or not _is_under(path, folder):
                continue
            row = _v1_file_row(f, folder)
            if recursive or "/" not in row["pathInListing"]:
                rows.append(row)
        return rows

    @property
    def file_links(self) -> dict[str, str] | str:
        """Absolute download URL of every file. Each carries the session token: do not share."""
        if self.is_new:
            return ""
        client = self._client()
        token = client.require_token()
        base = client.dss_transport.url_for("")
        return {
            path: f"{base}{link}?sessionID={token}" for path, link in self._file_paths().items()
        }

    @property
    def rel_file_links(self) -> dict[str, str] | str:
        """Server-relative link of every file, usable as ``<img src>`` in an XML property."""
        if self.is_new:
            return ""
        return self._file_paths()

    def _file_paths(self) -> dict[str, str]:
        perm_id = self._dss_perm_id()
        return {
            path: f"/datastore_server/{perm_id}/{quote(path, safe='')}" for path in self.file_list
        }

    @property
    def download_path(self) -> str:
        """Where the last :meth:`download` put the files."""
        return str(self.__dict__.get("_download_path", ""))

    def download(  # noqa: PLR0913 - pybis's signature
        self,
        files: str | Sequence[str] | None = None,
        destination: str | os.PathLike[str] | None = None,
        create_default_folders: bool = True,
        wait_until_finished: bool = True,
        workers: int = 10,
        linked_dataset_fileservice_url: str | None = None,
        content_copy_index: int = 0,
    ) -> str:
        """Download files (all by default) with the DSS fast-download protocol.

        They land in ``<destination>/<permId>/original/...``; ``create_default_folders=False``
        writes straight into ``destination`` without the ``original/DEFAULT`` prefix.
        ``destination`` defaults to ``o.download_prefix``. Without ``wait_until_finished`` the
        transfer continues in the background and a failure is only logged. ``workers`` is
        accepted for pybis; the server decides the number of parallel streams.
        """
        kind = self.__dict__.get("kind") or "PHYSICAL"
        if kind == "LINK":
            raise NotImplementedError(
                "download: LINK data sets need the external linked-data file service, "
                "which is not supported"
            )
        if kind not in ("PHYSICAL", "CONTAINER"):
            raise LLPybisError(f"Can't download data set of kind {kind}.")
        perm_id = self._dss_perm_id()
        client = self._client()
        if files is None:
            files = self.file_list
        elif isinstance(files, str):
            files = [files]
        target = Path(destination if destination is not None else client.download_prefix)
        if create_default_folders:
            target = target / perm_id
        self.__dict__["_download_path"] = str(target)
        FastDownload(client, perm_id, files, target, create_default_folders).download(
            wait_until_finished
        )
        return str(target)

    @property
    def folder(self) -> Any:
        """The ``folder`` given to ``new_dataset``."""
        return self.__dict__.get("_folder")

    def get_eln_url(self) -> str:
        return self._eln_url("DATASET", "showViewDataSetPageFromPermId", text_of(self.permId))

    @property
    def status(self) -> Any:
        """The physical data's archiving status, fetched afresh; ``None`` for a non-physical set."""
        perm_id = text_of(self.permId)
        fetch_options = dto.DataSetFetchOptions()
        fetch_options.withPhysicalData()
        found = self._api().getDataSets([dto.DataSetPermId(permId=perm_id)], fetch_options)
        physical = getattr(found.get(perm_id), "physicalData", None)
        self.__dict__["physicalData"] = physical
        return physical.getStatus() if physical is not None else None

    def upload_files_v3(
        self,
        files: Any,
        datastore_url: str | None = None,
        folder: str | None = None,
        wait_until_finished: bool = False,
    ) -> str:
        """Upload files to the DSS session workspace and return the upload id naming them.

        ``datastore_url`` is accepted for pybis; uploads go to the DSS host ``o.dss`` uses. The
        upload always completes before returning.
        """
        if files is None:
            raise LLPybisError("Please provide a filename.")
        paths = [Path(files)] if isinstance(files, (str, os.PathLike)) else [Path(f) for f in files]
        return upload_to_session_workspace(self._client(), paths, folder)

    def upload_files_v1(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError(
            "upload_files_v1: it feeds pybis's V1 dataset-uploader ingestion plugin; save() and "
            "upload_files_v3 use the V3 session-workspace upload"
        )

    def zipit(self, file_or_folder: str, zipf: zipfile.ZipFile) -> None:
        """Add a file, or a directory with everything in it, at the root of ``zipf``."""
        if os.path.isfile(file_or_folder):
            zipf.write(file_or_folder, os.path.basename(os.path.realpath(file_or_folder)))
        elif os.path.isdir(file_or_folder):
            head = os.path.dirname(os.path.realpath(file_or_folder))
            for dirpath, _dirnames, filenames in os.walk(file_or_folder):
                realpath = os.path.realpath(dirpath)
                for filename in filenames:
                    zipf.write(
                        os.path.join(dirpath, filename),
                        os.path.join(realpath[len(head) + 1:], filename),
                    )

    def symlink(self, *args: Any, **kwargs: Any) -> str:
        raise NotImplementedError(f"symlink: {_NO_MOUNT}")

    def is_symlink(self, *args: Any, **kwargs: Any) -> bool:
        raise NotImplementedError(f"is_symlink: {_NO_MOUNT}")

    def is_physical(self, *args: Any, **kwargs: Any) -> bool:
        raise NotImplementedError(f"is_physical: {_NO_MOUNT}")

    # -- archiving -------------------------------------------------------------

    def archive(self, remove_from_data_store: bool = True) -> None:
        """Archive now; ``remove_from_data_store=False`` keeps an online copy."""
        self._client().archive_datasets(
            text_of(self.permId), remove_from_data_store=remove_from_data_store
        )

    def unarchive(self) -> None:
        self._client().unarchive_datasets(text_of(self.permId))

    def request_archiving(self) -> "DataSet":
        """Flag for the archiver to pick up later, then refresh this object."""
        return self._flag_archiving("request_archiving")

    def revoke_request_archiving(self) -> "DataSet":
        return self._flag_archiving("revoke_request_archiving")

    def request_unarchiving(self) -> "DataSet":
        return self._flag_archiving("request_unarchiving")

    def revoke_request_unarchiving(self) -> "DataSet":
        return self._flag_archiving("revoke_request_unarchiving")

    def _flag_archiving(self, method: str) -> "DataSet":
        perm_id = text_of(self.permId)
        getattr(self._client(), method)(perm_id)
        self._reload(perm_id)
        return self

    @staticmethod
    def search(  # noqa: PLR0913 - each is one pybis search dimension
        client: Openbis,
        permId: Any = None,
        code: Any = None,
        type: Any = None,
        withParents: Any = None,
        withChildren: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        kind: Any = None,
        status: Any = None,
        sample: Any = None,
        experiment: Any = None,
        collection: Any = None,
        project: Any = None,
        space: Any = None,
        tags: Any = None,
        attrs: Sequence[str] | None = None,
        props: Sequence[str] | None = None,
        where: dict[str, Any] | None = None,
        **properties: Any,
    ) -> Things[DataSet]:
        """Search data sets, returning ``Things[DataSet]``.

        :param code: data-set code or permId.
        :param type: data-set-type code or a type object.
        :param sample: owning sample — code, identifier, permId or a ``Sample``.
        :param experiment: owning experiment.
        :param project: ``/SPACE/PROJECT`` identifier, code, or a ``Project``.
        :param space: space code, or a ``Space``.
        :param tags: one tag code or a list.
        :param status: archiving status, e.g. ``"AVAILABLE"`` or ``"ARCHIVED"``.
        :param where: ``{property_code: value}`` filter; surplus keyword arguments mean
            the same.

        :param attrs: extra attribute columns for ``.df``.
        :param props: property codes to add as ``.df`` columns. Properties are always
            fetched; this only selects columns.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.
        """
        if kind is not None:
            # DataSetSearchCriteria has no kind criterion; ignoring it would widen the search.
            raise LLPybisError("get_datasets(kind=...) is not supported: openBIS cannot search by it")
        criteria = search.build_dataset_criteria(
            code=code, permId=permId, type=type, space=space, project=project,
            experiment=experiment if experiment is not None else collection,
            sample=sample, tags=tags, status=status,
            withParents=withParents, withChildren=withChildren,
            properties={**(where or {}), **properties},
        )
        fetch_options = dto.DataSetFetchOptions()
        fetch_options.withType()
        fetch_options.withProperties()
        fetch_options.withSample()
        fetch_options.withExperiment()
        fetch_options.withDataStore()
        _fetch_relations(fetch_options, DATASET_RELATIONS, attrs)
        _paginate(fetch_options, start_with, count)
        result = client.v3.searchDataSets(criteria, fetch_options)
        return client.things("dataSet", result, attrs, props, start_with, count)

    @staticmethod
    def get_one(client: Openbis, permIds: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One data set by permId.

        :param permIds: the data set's permanent id.
        :param only_data: accepted for pybis; the entity is already the DTO.
        :raises LLPybisError: if nothing matches.
        """
        found = client.get_datasets(
            permId=text_of(permIds), count=1, attrs=list(DATASET_RELATIONS)
        )
        return _single(found, only_data, "dataSet", permIds)

    @staticmethod
    def new(
        client: Openbis,
        type: Any = None,
        kind: str = "PHYSICAL",
        files: Any = None,
        file: Any = None,
        props: dict[str, Any] | None = None,
        folder: Any = None,
        afs: bool = False,
        **kwargs: Any,
    ) -> DataSet:
        """An unsaved data set; ``save()`` creates it and uploads any files.

        :param type: data-set-type code or a type object.
        :param kind: ``"PHYSICAL"`` (default), ``"CONTAINER"`` or ``"LINK"``. A
            ``CONTAINER`` holds no files of its own.
        :param file: one path to upload.
        :param files: several paths to upload.
        :param folder: a directory whose contents are uploaded.
        :param props: ``{code: value}`` set before saving.
        :param afs: store the files in the AFS file store instead of uploading them to the
            DSS, as pybis does.
        :raises LLPybisError: without a ``type``, or if ``kind="CONTAINER"`` is given files.

        Owner and other attributes go as keyword arguments: ``sample``, ``experiment``,
        ``parents``, ``code``.
        """
        if type is None:
            raise LLPybisError("Please provide a dataSet type")
        if kind == "CONTAINER" and (files or file):
            raise LLPybisError("A CONTAINER data set holds no files")

        paths = [Path(p) for p in (files or ([file] if file else []))]
        if folder is not None:
            paths.append(Path(folder))

        entity = DataSet(client, type_=client.get_dataset_type(text_of(type)), props=props,
                         **kwargs)
        entity.a.dataSetKind = kind
        entity.a.afsData = afs
        entity.__dict__["_pending_files"] = paths
        entity.__dict__["_folder"] = folder
        return entity

    @classmethod
    def facade_methods(cls) -> dict[str, Any]:
        return {
            "get_datasets": cls.search, "get_dataset": cls.get_one, "new_dataset": cls.new,
        }


def _qualified(code: str, level: str, scope: Any) -> str:
    """The identifier of a bare project or experiment ``code``.

    ``scope`` is the enclosing space code (project) or project identifier (experiment).
    """
    if not isinstance(scope, str) or not scope:
        raise LLPybisError(
            f"{level.capitalize()} «{code}» is a bare code: give «"
            f"{'space' if level == 'project' else 'project'}», or the full identifier"
        )
    if level == "project":
        return f"/{scope}/{code}"
    if not scope.startswith("/"):
        raise LLPybisError(f"Experiment «{code}» needs a /SPACE/PROJECT identifier for «project»")
    return f"{scope}/{code}"


def _identifier_dto(entity: str, text: str) -> Any:
    mapping = {
        "sample": "SampleIdentifier",
        "experiment": "ExperimentIdentifier",
        "project": "ProjectIdentifier",
    }
    cls = mapping.get(entity)
    if cls:
        check_identifier(entity, text)
    return getattr(dto, cls)(identifier=text) if cls else text


def _is_bare_code(value: Any) -> bool:
    """A string that is neither a ``/...`` identifier nor a permId - just a code."""
    return (
        isinstance(value, str) and bool(value) and not value.startswith("/")
        and not search._PERM_ID.match(value)
    )


def _single(found: Things[Any], only_data: bool, entity: str, wanted: Any) -> Any:
    """The one match; ``only_data`` is accepted for pybis, the entity *is* the data."""
    if len(found) == 0:
        raise LLPybisError(f"No such {entity}: {wanted}")
    return found[0]


def _single_lookup(value: Any, by_identifier: bool = False) -> dict[str, Any]:
    """pybis accepts a code, an identifier or a permId in the same argument.

    ``by_identifier`` keeps a ``/SPACE/PROJECT/CODE`` whole, for searches that can match it;
    otherwise only its code is matched.
    """
    text = text_of(value)
    if not isinstance(text, str):
        return {"code": text}
    if text.startswith("/"):
        return {"code": text if by_identifier else text.rsplit("/", 1)[-1].split(":")[-1]}
    if is_perm_id(text):
        return {"permId": text}
    return {"code": text}


def _paginate(fetch_options: Any, start_with: int | None, count: int | None) -> None:
    if start_with is not None:
        fetch_options.setFrom(start_with)
    if count is not None:
        fetch_options.setCount(count)


def _sample_fetch_options(
    attrs: Sequence[str] | None, props: Sequence[str] | None,
    start_with: int | None, count: int | None,
) -> Any:
    fetch_options = dto.SampleFetchOptions()
    fetch_options.withType()
    fetch_options.withSpace()
    fetch_options.withProject()
    fetch_options.withExperiment()
    fetch_options.withProperties()
    fetch_options.withRegistrator()
    fetch_options.withModifier()
    fetch_options.withTags()
    _fetch_relations(fetch_options, RELATIONS, attrs)
    _paginate(fetch_options, start_with, count)
    return fetch_options


def _fetch_relations(
    fetch_options: Any, relations: Sequence[str], attrs: Sequence[str] | None
) -> None:
    """Fetch the relations named in ``attrs``; the rest are read on demand."""
    for relation in relations:
        if relation in (attrs or ()):
            getattr(fetch_options, f"with{relation[0].upper()}{relation[1:]}")()


def _objects(value: Any) -> list[Any]:
    """A relation field as a list: a container is one entity, the others lists."""
    if value is None:
        return []
    return [value] if isinstance(value, DtoBase) else list(value)


def _file_row(f: Any) -> dict[str, Any]:
    store = f.__dict__.get("dataStore")
    return {
        "dataSetPermId": text_of(f.__dict__.get("dataSetPermId")),
        "dataStore": store.getCode() if store is not None else None,
        "downloadUrl": store.getDownloadUrl() if store is not None else None,
        "path": f.getPath(),
        "directory": f.getDirectory(),
        "fileLength": f.getFileLength(),
        "checksumCRC32": (f.getChecksumCRC32() or 0) & 0xFFFFFFFF,
        "checksum": f.getChecksum(),
        "checksumType": f.__dict__.get("checksumType"),
    }


def _v1_file_row(f: Any, folder: str) -> dict[str, Any]:
    path = f.getPath()
    return {
        "pathInDataSet": path,
        "pathInListing": path[len(folder) + 1:] if folder else path,
        "isDirectory": f.getDirectory(),
        "fileSize": f.getFileLength(),
        "crc32Checksum": (f.getChecksumCRC32() or 0) & 0xFFFFFFFF,
    }


def _is_under(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or inside it; ``""`` is the data set's root."""
    return not folder or path == folder or path.startswith(folder + "/")


def _is_identifier_or_perm_id(value: Any) -> bool:
    """pybis's test for "an address, not a bare code": a ``/`` path or a ``digits-digits``
    permId."""
    text = text_of(value)
    return isinstance(text, str) and ("/" in text or re.fullmatch(r"\d+-\d+", text) is not None)
