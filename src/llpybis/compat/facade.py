"""``Openbis`` — the pybis-compatible front door.

Subclasses the typed client, so the same object serves both spellings::

    o.get_samples(type="PROCESS")        # pybis
    o.v3.searchSamples(criteria, fo)     # generated V3 API

Entity types are cached: pybis re-fetches property types, vocabularies and their terms on every
sample call when its cache is off, which measured as 78% of all traffic during an import.
"""

from __future__ import annotations

from typing import Any, Sequence

from . import entity_types, simple_entities
from .datasets import DataSetMixin, Transaction
from .entities import DataSet, Experiment, Project, Sample, Space
from .operations import OperationsMixin, install_unsupported
from .things import Things
from .tokens import TokenFileMixin
from .._generated import dto
from ..client import Openbis as _TypedOpenbis
from ..dto_base import DtoBase, text_of
from ..typeinfo import generated_base
from ..errors import LLPybisError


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
        """Authenticate and return the session token.

        ``save_token`` caches it in ``~/.pybis/<hostname>.token``, which a later
        ``Openbis(...)`` picks up so a script need not log in again.
        """
        if username is None or password is None:
            raise LLPybisError("login() needs a username and a password")
        token = super().login(username, password)
        if save_token:
            self._save_token_to_disk()
        return token

    def is_token_valid(self, token: str | None = None) -> bool:
        """Whether the session is still live on the server.

        Passing ``token`` adopts it first, so this doubles as "adopt and check".
        """
        if token is not None:
            self.token = token
        return self.is_session_active()

    def set_token(self, token: str, save_token: bool = False) -> None:
        """Use an existing session token instead of logging in.

        ``save_token`` also writes it to the token file.
        """
        self.token = token
        if save_token:
            self._save_token_to_disk()

    def logout(self) -> None:
        """Log out and drop any cached token, so it is not reused after being invalidated."""
        super().logout()
        self._delete_saved_token()

    def clear_cache(self, entity: str | None = None) -> None:
        """Drop cached entity types, all of them or one kind.

        ``entity`` is the kind as the cache keys it: ``sample``, ``experiment`` or
        ``dataSet``. Needed after a type's property assignments change; the entity-type
        wrappers already do this for changes they make.
        """
        if entity is None:
            self._type_cache.clear()
        else:
            for key in [k for k in self._type_cache if k[0] == entity]:
                del self._type_cache[key]

    # -- types -----------------------------------------------------------------

    def get_sample_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        """All sample types, as ``Things``.

        :param type: restrict to this type code; omit for all.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.

        ``get_object_types`` is the ELN spelling.
        """
        criteria = dto.SampleTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(text_of(type))
        result = self.v3.searchSampleTypes(criteria, _type_fetch_options(dto.SampleTypeFetchOptions))
        return self.things("sampleType", result, None, None, start_with, count)

    get_object_types = get_sample_types

    def get_sample_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One sample type, with its property assignments resolved.

        :param type: the type code, e.g. ``"PROCESS"``.
        :param only_data: accepted for pybis; the type is already the DTO.
        :raises LLPybisError: if no such type exists.

        Cached unless ``use_cache`` is off; see :meth:`clear_cache`.
        ``get_object_type`` is the ELN spelling.
        """
        return self._entity_type("sample", text_of(type))

    get_object_type = get_sample_type

    def get_experiment_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        """All experiment types, as ``Things``.

        :param type: restrict to this type code; omit for all.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.

        ``get_collection_types`` is the ELN spelling.
        """
        criteria = dto.ExperimentTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(text_of(type))
        result = self.v3.searchExperimentTypes(
            criteria, _type_fetch_options(dto.ExperimentTypeFetchOptions)
        )
        return self.things("experimentType", result, None, None, start_with, count)

    get_collection_types = get_experiment_types

    def get_experiment_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One experiment type, with its property assignments.

        :param type: the type code.
        :param only_data: accepted for pybis; the type is already the DTO.

        ``get_collection_type`` is the ELN spelling.
        """
        return self._entity_type("experiment", text_of(type))

    get_collection_type = get_experiment_type

    def get_dataset_types(
        self, type: Any = None, start_with: int | None = None, count: int | None = None
    ) -> Things[Any]:
        """All data-set types, as ``Things``.

        :param type: restrict to this type code; omit for all.
        :param start_with: index of the first result, for paging.
        :param count: maximum number of results.
        """
        criteria = dto.DataSetTypeSearchCriteria()
        if type is not None:
            criteria.withCode().thatEquals(text_of(type))
        result = self.v3.searchDataSetTypes(
            criteria, _type_fetch_options(dto.DataSetTypeFetchOptions)
        )
        return self.things("dataSetType", result, None, None, start_with, count)

    def get_dataset_type(self, type: Any, only_data: bool = False, **kwargs: Any) -> Any:
        """One data-set type, with its property assignments.

        :param type: the type code.
        :param only_data: accepted for pybis; the type is already the DTO.
        """
        return self._entity_type("dataSet", text_of(type))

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

        entity_type = objects[0]
        if self.use_cache:
            self._type_cache[key] = entity_type
        return entity_type

    # -- services --------------------------------------------------------------

    def new_transaction(self, *entities: Any) -> Transaction:
        """pybis's batching transaction, backed by the real two-phase commit."""
        return Transaction(self, *entities)

    def execute_custom_as_service(self, code: Any, parameters: dict[str, Any] | None = None) -> Any:
        """Call a custom AS service (a core plugin under ``services/<code>/``).

        :param code: the service code, which is its plugin directory name.
        :param parameters: the service's own argument map.
        :returns: whatever the service returns.

        Inside a transaction the call is routed through the transaction coordinator like
        any other AS operation.
        """
        service_id = dto.CustomASServiceCode(permId=text_of(code))
        options = dto.CustomASServiceExecutionOptions()
        options.setParameters(parameters or {})
        return self.v3.executeCustomASService(service_id, options)

    # -- internals -------------------------------------------------------------

    def dto_class_for(self, json_type: str) -> type[DtoBase] | None:
        """Responses are rebuilt as the compat subclasses, so they carry the pybis surface."""
        return _COMPAT_CLASSES.get(json_type) or super().dto_class_for(json_type)

    # Not underscore-prefixed despite being internal plumbing: the entity classes in
    # entities.py call this across the module boundary to build their own search results.
    def things(
        self,
        entity: str,
        result: Any,
        attrs: Sequence[str] | None,
        props: Sequence[str] | None,
        start_with: int | None,
        count: int | None,
    ) -> Things[Any]:
        """A V3 search ``result`` as ``Things``."""
        return Things(
            self,
            entity,
            objects=list(result.getObjects() or []),
            totalCount=result.getTotalCount(),
            start_with=start_with,
            count=count,
            attrs=attrs,
            props=props,
        )


# wire ``@type`` -> compat subclass, for every compat class that is also a generated DTO
_COMPAT_CLASSES = {
    cls.JSON_TYPE: cls
    for cls in (
        *simple_entities.ENTITY_CLASSES, *entity_types.ENTITY_TYPE_CLASSES,
        Sample, Experiment, Project, Space, DataSet,
    )
    if generated_base(cls) is not cls
}

# The regular get_x/get_xs/new_x triples come from each entity class registering itself; a
# hand-written method above (or on a mixin Openbis inherits) always wins.
_INSTALLED_GETTERS = []
for _cls in (*simple_entities.ENTITY_CLASSES, Sample, Experiment, Project, Space, DataSet):
    _INSTALLED_GETTERS.extend(_cls.register(Openbis))

# pybis methods with no equivalent here raise with the reason, rather than being absent.
_UNSUPPORTED = install_unsupported(Openbis)


def _type_fetch_options(factory: type) -> Any:
    """An entity type is only useful with its property assignments resolved."""
    fetch_options = factory()
    assignments = fetch_options.withPropertyAssignments()
    assignments.withPropertyType().withVocabulary().withTerms()
    return fetch_options
