"""``Openbis`` — the pybis-compatible front door.

Subclasses the typed client, so the same object serves both spellings::

    o.get_samples(type="PROCESS")        # pybis
    o.v3.searchSamples(criteria, fo)     # generated V3 API

Entity types are cached: pybis re-fetches property types, vocabularies and their terms on every
sample call when its cache is off, which measured as 78% of all traffic during an import.
"""

from __future__ import annotations

from typing import Any, Sequence

from .._generated import dto
from ..client import Openbis as _TypedOpenbis
from ..errors import LLPybisError
from . import generated_getters, search
from .datasets import DataSetMixin, Transaction
from .operations import OperationsMixin, install_unsupported
from .tokens import TokenFileMixin
from .entities import DataSet, Experiment, Project, Sample, Space, _code_of
from .things import Things


class Openbis(DataSetMixin, OperationsMixin, TokenFileMixin, _TypedOpenbis):
    """Connection to openBIS exposing both the pybis surface and :attr:`v3`."""

    def __init__(
        self,
        *args: Any,
        use_cache: bool = True,
        allow_http_but_do_not_use_this_in_production_and_only_within_safe_networks: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        # Plain http is refused unless the caller opts in by name: the session token would
        # otherwise cross the network in the clear.
        if self.transport.base_url.startswith("http://") and not (
            allow_http_but_do_not_use_this_in_production_and_only_within_safe_networks
        ):
            raise LLPybisError("always use https!")
        self.use_cache = use_cache
        self._type_cache: dict[tuple[str, str], Any] = {}
        # pybis adopts a cached token here, so a script can skip login() entirely.
        if self.token is None:
            self._load_cached_token()

    # -- session ---------------------------------------------------------------

    def login(
        self, username: str | None = None, password: str | None = None, save_token: bool = False
    ) -> str:
        if username is None or password is None:
            raise LLPybisError("login() needs a username and a password")
        token = super().login(username, password)
        if save_token:
            self._save_token_to_disk()
        return token

    def is_token_valid(self, token: str | None = None) -> bool:
        if token is not None:
            self.token = token
        return self.is_session_active()

    def set_token(self, token: str, save_token: bool = False) -> None:
        self.token = token
        if save_token:
            self._save_token_to_disk()

    def logout(self) -> None:
        """Log out and drop any cached token, so it is not reused after being invalidated."""
        super().logout()
        self._delete_saved_token()

    def clear_cache(self, entity: str | None = None) -> None:
        if entity is None:
            self._type_cache.clear()
        else:
            for key in [k for k in self._type_cache if k[0] == entity]:
                del self._type_cache[key]

    # -- samples ---------------------------------------------------------------

    def get_samples(
        self,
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
        result = self.v3.searchSamples(criteria, fetch_options)
        return self._things("sample", result, attrs, props, start_with, count, Sample)

    get_objects = get_samples

    def get_sample(
        self,
        sample_ident: Any,
        only_data: bool = False,
        withAttachments: bool = False,
        props: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> Any:
        found = self.get_samples(
            **_single_lookup(sample_ident), props=props, count=1
        )
        return _single(found, only_data, "sample", sample_ident)

    get_object = get_sample

    def new_sample(
        self, type: Any, project: Any = None, props: dict[str, Any] | None = None, **kwargs: Any
    ) -> Sample:
        return Sample(self, type_=self.get_sample_type(_code_of(type)), props=props,
                      project=project, **kwargs)

    new_object = new_sample

    # -- experiments -----------------------------------------------------------

    def get_experiments(
        self,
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
        result = self.v3.searchExperiments(criteria, fetch_options)
        return self._things("experiment", result, attrs, props, start_with, count, Experiment)

    get_collections = get_experiments

    def get_experiment(
        self, code: Any, withAttachments: bool = False, only_data: bool = False, **kwargs: Any
    ) -> Any:
        found = self.get_experiments(**_single_lookup(code), count=1)
        return _single(found, only_data, "experiment", code)

    get_collection = get_experiment

    def new_experiment(
        self, type: Any, code: Any, project: Any, props: dict[str, Any] | None = None, **kwargs: Any
    ) -> Experiment:
        return Experiment(
            self, type_=self.get_experiment_type(_code_of(type)), props=props,
            code=code, project=project, **kwargs,
        )

    new_collection = new_experiment

    # -- projects, spaces ------------------------------------------------------

    def get_projects(
        self,
        space: Any = None,
        code: Any = None,
        start_with: int | None = None,
        count: int | None = None,
    ) -> Things[Project]:
        criteria = search.build_project_criteria(code=code, space=space)
        fetch_options = dto.ProjectFetchOptions()
        fetch_options.withSpace()
        fetch_options.withRegistrator()
        _paginate(fetch_options, start_with, count)
        result = self.v3.searchProjects(criteria, fetch_options)
        return self._things("project", result, None, None, start_with, count, Project)

    def get_project(self, projectId: Any, only_data: bool = False, **kwargs: Any) -> Any:
        text = _code_of(projectId)
        if isinstance(text, str) and text.startswith("/"):
            parts = [p for p in text.split("/") if p]
            found = self.get_projects(space=parts[0], code=parts[-1])
        else:
            found = self.get_projects(code=text)
        return _single(found, only_data, "project", projectId)

    def new_project(
        self, space: Any, code: Any, description: str | None = None, **kwargs: Any
    ) -> Project:
        return Project(self, code=code, space=space, description=description, **kwargs)

    def get_spaces(
        self, code: Any = None, start_with: int | None = None, count: int | None = None, **kwargs: Any
    ) -> Things[Space]:
        criteria = dto.SpaceSearchCriteria()
        if code is not None:
            criteria.withCode().thatEquals(_code_of(code))
        fetch_options = dto.SpaceFetchOptions()
        fetch_options.withRegistrator()
        _paginate(fetch_options, start_with, count)
        result = self.v3.searchSpaces(criteria, fetch_options)
        return self._things("space", result, None, None, start_with, count, Space)

    def get_space(self, code: Any, only_data: bool = False, **kwargs: Any) -> Any:
        found = self.get_spaces(code=_code_of(code))
        return _single(found, only_data, "space", code)

    def new_space(self, **kwargs: Any) -> Space:
        return Space(self, **kwargs)

    # -- datasets --------------------------------------------------------------

    def get_datasets(
        self,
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
        criteria = search.build_dataset_criteria(
            code=code, permId=permId, type=type, space=space, project=project,
            experiment=experiment if experiment is not None else collection,
            sample=sample, tags=tags, status=status,
            properties={**(where or {}), **properties},
        )
        fetch_options = dto.DataSetFetchOptions()
        fetch_options.withType()
        fetch_options.withProperties()
        fetch_options.withSample()
        fetch_options.withExperiment()
        _paginate(fetch_options, start_with, count)
        result = self.v3.searchDataSets(criteria, fetch_options)
        return self._things("dataSet", result, attrs, props, start_with, count, DataSet)

    def get_dataset(self, permIds: Any, only_data: bool = False, **kwargs: Any) -> Any:
        found = self.get_datasets(permId=_code_of(permIds), count=1)
        return _single(found, only_data, "dataSet", permIds)

    # -- types -----------------------------------------------------------------

    def get_sample_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        criteria = dto.SampleTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(_code_of(type))
        result = self.v3.searchSampleTypes(criteria, _type_fetch_options(dto.SampleTypeFetchOptions))
        return self._things("sampleType", result, None, None, start_with, count, None)

    get_object_types = get_sample_types

    def get_sample_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        return self._entity_type("sample", _code_of(type))

    get_object_type = get_sample_type

    def get_experiment_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        criteria = dto.ExperimentTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(_code_of(type))
        result = self.v3.searchExperimentTypes(
            criteria, _type_fetch_options(dto.ExperimentTypeFetchOptions)
        )
        return self._things("experimentType", result, None, None, start_with, count, None)

    get_collection_types = get_experiment_types

    def get_experiment_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        return self._entity_type("experiment", _code_of(type))

    get_collection_type = get_experiment_type

    def get_dataset_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        criteria = dto.DataSetTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(_code_of(type))
        result = self.v3.searchDataSetTypes(
            criteria, _type_fetch_options(dto.DataSetTypeFetchOptions)
        )
        return self._things("dataSetType", result, None, None, start_with, count, None)

    def get_dataset_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        return self._entity_type("dataSet", _code_of(type))

    def _entity_type(self, kind: str, code: str) -> Any:
        """Fetch an entity type with its property assignments, cached."""
        key = (kind, code)
        if self.use_cache and key in self._type_cache:
            return self._type_cache[key]

        criteria_cls, fetch_cls, method = {
            "sample": (dto.SampleTypeSearchCriteria, dto.SampleTypeFetchOptions, "searchSampleTypes"),
            "experiment": (
                dto.ExperimentTypeSearchCriteria,
                dto.ExperimentTypeFetchOptions,
                "searchExperimentTypes",
            ),
            "dataSet": (
                dto.DataSetTypeSearchCriteria,
                dto.DataSetTypeFetchOptions,
                "searchDataSetTypes",
            ),
        }[kind]

        criteria = criteria_cls()
        criteria.withCode().thatEquals(code)
        result = getattr(self.v3, method)(criteria, _type_fetch_options(fetch_cls))
        objects = result.getObjects() or []
        if not objects:
            raise LLPybisError(f"No such {kind} type: {code}")

        # Wrapped, so the type carries .code/.save()/.revoke_property() rather than being a
        # bare DTO with only getters.
        from .entity_types import CLASSES as TYPE_CLASSES

        wrapper = TYPE_CLASSES[kind](self)
        wrapper._set_data(objects[0])
        if self.use_cache:
            self._type_cache[key] = wrapper
        return wrapper

    # -- services --------------------------------------------------------------

    def new_transaction(self, *entities: Any) -> Transaction:
        """pybis's batching transaction, backed by the real two-phase commit."""
        return Transaction(self, *entities)

    def execute_custom_as_service(self, code: Any, parameters: dict[str, Any] | None = None) -> Any:
        service_id = dto.CustomASServiceCode(permId=_code_of(code))
        options = dto.CustomASServiceExecutionOptions()
        options.setParameters(parameters or {})
        return self.v3.executeCustomASService(service_id, options)

    # -- internals -------------------------------------------------------------

    def _things(
        self,
        entity: str,
        result: Any,
        attrs: Sequence[str] | None,
        props: Sequence[str] | None,
        start_with: int | None,
        count: int | None,
        wrapper: type | None,
    ) -> Things[Any]:
        raw = result.getObjects() or []
        objects: list[Any] = list(raw)
        if wrapper is not None:
            objects = [self._wrap(wrapper, item) for item in raw]
        return Things(
            self,
            entity,
            objects=objects,
            totalCount=result.getTotalCount(),
            start_with=start_with,
            count=count,
            attrs=attrs,
            props=props,
        )

    def _wrap(self, wrapper: type, data: Any) -> Any:
        entity = wrapper(self, type_=getattr(data, "type", None))
        entity._set_data(data)
        return entity


# The regular get_x/get_xs pairs come from the registry; a hand-written method above wins.
_INSTALLED_GETTERS = generated_getters.install(Openbis)

# pybis methods with no equivalent here raise with the reason, rather than being absent.
_UNSUPPORTED = install_unsupported(Openbis)


def _single(found: Things, only_data: bool, entity: str, wanted: Any) -> Any:
    if len(found) == 0:
        raise LLPybisError(f"No such {entity}: {wanted}")
    item = found[0]
    return item.data if only_data else item


def _single_lookup(value: Any) -> dict[str, Any]:
    """pybis accepts a code, an identifier or a permId in the same argument."""
    text = _code_of(value)
    if not isinstance(text, str):
        return {"code": text}
    if text.startswith("/"):
        return {"code": text.rsplit("/", 1)[-1].split(":")[-1]}
    if "-" in text and text[0].isdigit():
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
    for relation in ("parents", "children", "components", "container"):
        if relation in (attrs or ()):
            getattr(fetch_options, f"with{relation[0].upper()}{relation[1:]}")()
    _paginate(fetch_options, start_with, count)
    return fetch_options


def _type_fetch_options(factory: type) -> Any:
    """An entity type is only useful with its property assignments resolved."""
    fetch_options = factory()
    assignments = fetch_options.withPropertyAssignments()
    assignments.withPropertyType().withVocabulary().withTerms()
    return fetch_options
