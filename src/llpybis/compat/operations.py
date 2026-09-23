"""The remaining ``Openbis`` methods: deletions, archiving, code generation and id coercion.

These are mixed into :class:`llpybis.compat.facade.Openbis`. They are grouped here because none
fits the entity-family table — each maps onto a specific V3 call or is pure client-side helper.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .._generated import dto
from ..errors import LLPybisError


def _as_list(value: Any) -> list[Any]:
    if value is None:
        raise LLPybisError("You must provide at least one permId")
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def _text(value: Any) -> str:
    """Unwrap an id DTO or entity down to its string form."""
    for attr in ("permId", "identifier", "techId", "code"):
        inner = getattr(value, attr, None)
        if inner is not None:
            return _text(inner) if not isinstance(inner, (str, int)) else str(inner)
    return str(value)


class OperationsMixin:
    """Deletion lifecycle, archiving, code generation and id coercion.

    Mixed into :class:`llpybis.compat.facade.Openbis`; the attributes and getters it relies on are
    declared here so the mixin type-checks on its own.
    """

    v3: Any
    dss: Any

    if TYPE_CHECKING:
        def get_personal_access_tokens(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_personal_access_token(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_external_data_management_system(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_semantic_annotations(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_type_groups(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_spaces(self, *args: Any, **kwargs: Any) -> Any: ...
        def get_projects(self, *args: Any, **kwargs: Any) -> Any: ...

    # -- deletions -------------------------------------------------------------

    def confirm_deletions(self, deletion_ids: Any) -> None:
        """Make trashed entities permanently gone."""
        self.v3.confirmDeletions([_deletion_id(d) for d in _as_list(deletion_ids)])

    def revert_deletions(self, deletion_ids: Any) -> None:
        """Restore trashed entities."""
        self.v3.revertDeletions([_deletion_id(d) for d in _as_list(deletion_ids)])

    def delete_entity(
        self, entity: str, id: Any, reason: str, id_name: str = "permId"
    ) -> None:
        """Delete one entity of the named kind."""
        self.delete_openbis_entity(entity, id, reason)

    def delete_openbis_entity(
        self, entity: str, objectId: Any, reason: str = "No reason given"
    ) -> None:
        """Delete one entity of any kind, by permId.

        ``entity`` is the pybis name (``sample``, ``experiment``, …); the matching
        ``delete<Kind>s`` call is resolved from it. The deletion is a *trash* operation
        for entities that support it — confirm it with ``confirm_deletions()`` to make
        it permanent.
        """
        kind = entity[:1].upper() + entity[1:]
        method = getattr(self.v3, f"delete{kind}s", None)
        if method is None:
            raise LLPybisError(f"openBIS cannot delete a {entity}")
        options_cls = getattr(dto, f"{kind}DeletionOptions", None)
        id_cls = getattr(dto, f"{kind}PermId", None)
        if id_cls is None:
            raise LLPybisError(f"no id class for {entity}")
        identifier = objectId if hasattr(objectId, "JSON_TYPE") else id_cls(permId=_text(objectId))
        if options_cls is None:
            method([identifier])
            return
        options = options_cls()
        options.setReason(reason)
        method([identifier], options)

    # -- archiving -------------------------------------------------------------

    def archive_datasets(
        self,
        permIds: Any,
        remove_from_data_store: bool = True,
        options: dict[str, Any] | None = None,
    ) -> None:
        """Archive data sets, moving their content out of the data store.

        ``remove_from_data_store=False`` keeps a copy online. ``options`` passes extra
        archiving options through to the server.
        """
        archive_options = dto.DataSetArchiveOptions()
        archive_options.setRemoveFromDataStore(remove_from_data_store)
        if options:
            archive_options.setOptions(dict(options))
        self.v3.archiveDataSets(
            [dto.DataSetPermId(permId=_text(p)) for p in _as_list(permIds)], archive_options
        )

    def unarchive_datasets(self, permIds: Any) -> None:
        """Bring archived data sets back into the data store."""
        self.v3.unarchiveDataSets(
            [dto.DataSetPermId(permId=_text(p)) for p in _as_list(permIds)],
            dto.DataSetUnarchiveOptions(),
        )

    def request_archiving(self, permIds: Any) -> None:
        """Flag data sets as wanting archiving, for the archiver to pick up later.

        This only sets the request; :meth:`archive_datasets` archives immediately.
        """
        self._flag_archiving(permIds, "setArchivingRequested", True)

    def revoke_request_archiving(self, permIds: Any) -> None:
        """Clear the archiving request set by :meth:`request_archiving`."""
        self._flag_archiving(permIds, "setArchivingRequested", False)

    def request_unarchiving(self, permIds: Any) -> None:
        """Flag archived data sets as wanting to be brought back."""
        self._flag_archiving(permIds, "setUnarchivingRequested", True)

    def revoke_request_unarchiving(self, permIds: Any) -> None:
        """Clear the unarchiving request."""
        self._flag_archiving(permIds, "setUnarchivingRequested", False)

    def _flag_archiving(self, permIds: Any, setter: str, value: bool) -> None:
        """A request is an update of the data set's physical-data flag, not its own call."""
        updates = []
        for perm_id in _as_list(permIds):
            physical = dto.PhysicalDataUpdate()
            getattr(physical, setter)(value)
            update = dto.DataSetUpdate()
            update.setDataSetId(dto.DataSetPermId(permId=_text(perm_id)))
            update._field_update("physicalData").setValue(physical)
            updates.append(update)
        self.v3.updateDataSets(updates)

    # -- code generation -------------------------------------------------------

    def gen_codes(self, entity: str, prefix: str = "", count: int = 1) -> list[str]:
        """Ask the server for ``count`` unique codes for ``entity``, each prefixed ``prefix``.

        ``entity`` is a pybis entity name such as ``sample`` or ``experiment``.
        """
        kind = _entity_kind(entity)
        codes = self.v3.createCodes(prefix, kind, count)
        return list(codes or [])

    def gen_code(self, entity: str, prefix: str = "") -> str:
        """A single server-generated code; see :meth:`gen_codes`."""
        return self.gen_codes(entity, prefix, 1)[0]

    def gen_permId(self, count: int = 1) -> list[str]:
        """``count`` freshly minted permIds, as strings."""
        return list(self.v3.createPermIdStrings(count) or [])

    def create_permId(self) -> str:
        """A single freshly minted permId."""
        return self.gen_permId(1)[0]

    # -- session ---------------------------------------------------------------

    def get_session_info(self, token: str | None = None) -> Any:
        """Information about the current session, or ``None`` if it has expired."""
        try:
            return self.v3.getSessionInformation()
        except Exception:
            return None

    def get_or_create_personal_access_token(
        self,
        sessionName: str,
        validFrom: datetime | None = None,
        validTo: datetime | None = None,
        force: bool = False,
    ) -> Any:
        """An existing PAT with this session name, or a freshly created one."""
        if not force:
            existing = [
                token
                for token in self.get_personal_access_tokens()
                if token.getSessionName() == sessionName
            ]
            if existing:
                return existing[0]

        creation = dto.PersonalAccessTokenCreation()
        creation.setSessionName(sessionName)
        creation.setValidFromDate(validFrom or datetime.now())
        creation.setValidToDate(validTo or datetime.now() + timedelta(days=365))
        perm_id = self.v3.createPersonalAccessTokens([creation])[0]
        return self.get_personal_access_token(_text(perm_id))

    # -- roles -----------------------------------------------------------------

    def assign_role(self, role: str, **kwargs: Any) -> None:
        """Grant a role to a person or group, optionally scoped to a space or project."""
        creation = dto.RoleAssignmentCreation()
        creation.setRole(dto.Role(role.upper()) if isinstance(role, str) else role)
        person = kwargs.get("person") or kwargs.get("userId")
        group = kwargs.get("group")
        space = kwargs.get("space")
        project = kwargs.get("project")
        if person is not None:
            creation.setUserId(dto.PersonPermId(permId=_text(person)))
        elif group is not None:
            creation.setAuthorizationGroupId(
                dto.AuthorizationGroupPermId(permId=_text(group))
            )
        else:
            raise LLPybisError("assign_role needs a person or a group")
        if space is not None:
            creation.setSpaceId(dto.SpacePermId(permId=_text(space)))
        if project is not None:
            creation.setProjectId(dto.ProjectIdentifier(identifier=_text(project)))
        self.v3.createRoleAssignments([creation])

    # -- id coercion -----------------------------------------------------------

    def sample_to_sample_id(self, sample: Any) -> Any:
        """Coerce a sample, code, identifier or id DTO into a sample id object.

        A value starting with ``/`` becomes a ``SampleIdentifier``, anything else a
        ``SamplePermId``; an id DTO passes through. ``object_to_object_id`` is the ELN
        spelling.
        """
        return _entity_id(sample, dto.SampleIdentifier, dto.SamplePermId)

    object_to_object_id = sample_to_sample_id

    def experiment_to_experiment_id(self, experiment: Any) -> Any:
        """As :meth:`sample_to_sample_id`, for experiments."""
        return _entity_id(experiment, dto.ExperimentIdentifier, dto.ExperimentPermId)

    def data_set_to_data_set_id(self, data_set: Any) -> Any:
        """Coerce a data set or permId into a ``DataSetPermId``."""
        return dto.DataSetPermId(permId=_text(data_set))

    def external_data_managment_system_to_dms_id(self, dms: Any) -> Any:
        """Coerce an external DMS or permId into an ``ExternalDmsPermId``."""
        return dto.ExternalDmsPermId(permId=_text(dms))

    # -- services --------------------------------------------------------------

    def execute_custom_dss_service(self, code: Any, parameters: dict[str, Any] | None = None) -> Any:
        """Call a custom DSS service by code.

        ``parameters`` is the service's own argument map. DSS calls never take part in a
        transaction — only the AS and the AFS are participants.
        """
        service_id = dto.CustomDssServiceCode(permId=_text(code))
        options = dto.CustomDSSServiceExecutionOptions()
        options.setParameters(parameters or {})
        return self.dss.executeCustomDSSService(service_id, options)

    def create_external_data_management_system(
        self, code: str, label: str, address: str, address_type: str = "FILE_SYSTEM"
    ) -> Any:
        """Register an external data management system (e.g. a git host or file store).

        ``address_type`` is one of openBIS's ``ExternalDmsAddressType`` values;
        ``FILE_SYSTEM`` is the default.
        """
        creation = dto.ExternalDmsCreation()
        creation.setCode(code)
        creation.setLabel(label)
        creation.setAddress(address)
        creation.setAddressType(getattr(dto.ExternalDmsAddressType, address_type))
        self.v3.createExternalDataManagementSystems([creation])
        return self.get_external_data_management_system(code)

    # -- entity types ----------------------------------------------------------

    def new_sample_type(
        self,
        code: str,
        generatedCodePrefix: str | None = None,
        subcodeUnique: bool = False,
        autoGeneratedCode: bool = False,
        listable: bool = True,
        showContainer: bool = False,
        showParents: bool = True,
        showParentMetadata: bool = False,
        validationPlugin: Any = None,
        description: str | None = None,
    ) -> Any:
        """An unsaved sample type; add property assignments, then ``save()``.

        :param code: the type code, e.g. ``"PROCESS"``.
        :param generatedCodePrefix: prefix for auto-generated sample codes (``"PROC_"``).
        :param subcodeUnique: make a contained sample's code unique per container rather
            than per space.
        :param autoGeneratedCode: let the server assign codes, using
            ``generatedCodePrefix``.
        :param listable: show the type in the UI's listings.
        :param showContainer: show the container field on the form.
        :param showParents: show the parents field on the form.
        :param showParentMetadata: show parents' properties on the form.
        :param validationPlugin: name of an entity-validation plugin, or a plugin object.
        :param description: free-text description.

        ``new_object_type`` is the ELN spelling.
        """
        creation = dto.SampleTypeCreation()
        creation.setCode(code)
        creation.setGeneratedCodePrefix(generatedCodePrefix or code[:4])
        creation.setSubcodeUnique(subcodeUnique)
        creation.setAutoGeneratedCode(autoGeneratedCode)
        creation.setListable(listable)
        creation.setShowContainer(showContainer)
        creation.setShowParents(showParents)
        creation.setShowParentMetadata(showParentMetadata)
        if description is not None:
            creation.setDescription(description)
        if validationPlugin is not None:
            creation.setValidationPluginId(dto.PluginPermId(permId=_text(validationPlugin)))
        return _EntityTypeBuilder(self, creation, "createSampleTypes", "get_sample_type", code)

    new_object_type = new_sample_type

    def new_experiment_type(
        self, code: str, description: str | None = None, validationPlugin: Any = None
    ) -> Any:
        """An unsaved experiment type; ``save()`` creates it.

        :param code: the type code.
        :param description: free-text description.
        :param validationPlugin: name of an entity-validation plugin, or a plugin object.

        ``new_collection_type`` is the ELN spelling.
        """
        creation = dto.ExperimentTypeCreation()
        creation.setCode(code)
        if description is not None:
            creation.setDescription(description)
        if validationPlugin is not None:
            creation.setValidationPluginId(dto.PluginPermId(permId=_text(validationPlugin)))
        return _EntityTypeBuilder(
            self, creation, "createExperimentTypes", "get_experiment_type", code
        )

    new_collection_type = new_experiment_type

    def new_dataset_type(
        self,
        code: str,
        description: str | None = None,
        mainDataSetPattern: str | None = None,
        mainDataSetPath: str | None = None,
        disallowDeletion: bool = False,
        validationPlugin: Any = None,
    ) -> Any:
        """An unsaved data-set type; ``save()`` creates it.

        :param code: the type code.
        :param description: free-text description.
        :param mainDataSetPattern: regex picking the main file out of the data set.
        :param mainDataSetPath: path the pattern is applied within.
        :param disallowDeletion: refuse deletion of data sets of this type.
        :param validationPlugin: name of an entity-validation plugin, or a plugin object.
        """
        creation = dto.DataSetTypeCreation()
        creation.setCode(code)
        if description is not None:
            creation.setDescription(description)
        if mainDataSetPattern is not None:
            creation.setMainDataSetPattern(mainDataSetPattern)
        if mainDataSetPath is not None:
            creation.setMainDataSetPath(mainDataSetPath)
        creation.setDisallowDeletion(disallowDeletion)
        if validationPlugin is not None:
            creation.setValidationPluginId(dto.PluginPermId(permId=_text(validationPlugin)))
        return _EntityTypeBuilder(self, creation, "createDataSetTypes", "get_dataset_type", code)

    def get_entity_types(
        self,
        entity: str,
        cls: Any = None,
        type: Any = None,
        start_with: int | None = None,
        count: int | None = None,
        with_vocabulary: bool = False,
    ) -> Any:
        """Entity types of the named kind, dispatched to the concrete getter."""
        return getattr(self, f"get_{_type_family(entity)}_types")(
            type=type, start_with=start_with, count=count
        )

    def get_entity_type(
        self,
        entity: str,
        identifier: Any,
        cls: Any = None,
        method: Any = None,
        only_data: bool = False,
        with_vocabulary: bool = False,
        use_cache: bool = True,
    ) -> Any:
        """One entity type of any kind, by identifier.

        ``entity`` selects the kind (``sampleType``, ``experimentType``, …). Prefer the
        specific getters — :meth:`get_sample_type` and friends — which are typed.
        """
        return getattr(self, f"get_{_type_family(entity)}_type")(identifier, only_data=only_data)

    # -- type groups -----------------------------------------------------------

    def new_type_group_assignment(self, type_group_name: Any, sample_type_code: Any) -> Any:
        """Assign a sample type to a type group, and return the new assignment."""
        creation = dto.TypeGroupAssignmentCreation()
        creation.setTypeGroupId(dto.TypeGroupId(permId=_text(type_group_name)))
        creation.setSampleTypeId(dto.EntityTypePermId(permId=_text(sample_type_code)))
        self.v3.createTypeGroupAssignments([creation])
        return self.get_type_group_assignment(type_group_name, sample_type_code)

    def get_type_group_assignment(self, type_group: Any, sample_type: Any) -> Any:
        """The single assignment binding ``type_group`` to ``sample_type``."""
        found = [
            a
            for a in self.search_type_group_assignments(
                type_group=_text(type_group), sample_type=_text(sample_type)
            )
        ]
        if not found:
            raise LLPybisError(
                f"No such type group assignment: {_text(type_group)}/{_text(sample_type)}"
            )
        return found[0]

    def search_type_group_assignments(
        self, type_group: str = "*", sample_type: str = "*"
    ) -> Any:
        """Type-group-to-sample-type assignments.

        ``type_group`` and ``sample_type`` each default to ``"*"``, meaning unfiltered.
        """
        criteria = dto.TypeGroupAssignmentSearchCriteria()
        if type_group != "*":
            criteria.withTypeGroup().withCode().thatEquals(type_group)
        if sample_type != "*":
            criteria.withSampleType().withCode().thatEquals(sample_type)
        fetch_options = dto.TypeGroupAssignmentFetchOptions()
        fetch_options.withTypeGroup()
        fetch_options.withSampleType()
        return list(
            self.v3.searchTypeGroupAssignments(criteria, fetch_options).getObjects() or []
        )

    def search_type_groups(self, name: str = "*") -> Any:
        """Type groups, all of them or the one named ``name``.

        A type group collects sample types that share guaranteed properties and
        relationships.
        """
        return self.get_type_groups(code=None if name == "*" else name)

    def delete_type_group(self, id: Any) -> None:
        """Delete a type group by name. Permanent."""
        options = dto.TypeGroupDeletionOptions()
        options.setReason("deleted via llpybis")
        self.v3.deleteTypeGroups([dto.TypeGroupId(permId=_text(id))], options)

    def delete_type_group_assignment(self, type_group: Any, sample_type: Any) -> None:
        """Remove a sample type from a type group, leaving both in place."""
        assignment = self.get_type_group_assignment(type_group, sample_type)
        self.v3.deleteTypeGroupAssignments(
            [assignment.getId()], dto.TypeGroupAssignmentDeletionOptions()
        )

    def search_semantic_annotations(
        self,
        permId: Any = None,
        entityType: Any = None,
        propertyType: Any = None,
        only_data: bool = False,
    ) -> Any:
        """Semantic annotations, optionally narrowed to a permId, entity type or property type.

        ``only_data=True`` returns raw DTOs rather than wrappers.
        """
        return self.get_semantic_annotations(code=permId)

    # -- convenience properties ------------------------------------------------

    @property
    def spaces(self) -> Any:
        return self.get_spaces()

    @property
    def projects(self) -> Any:
        return self.get_projects()


def _deletion_id(value: Any) -> Any:
    if hasattr(value, "JSON_TYPE"):
        return value
    if hasattr(value, "getId"):
        return value.getId()
    return dto.DeletionTechId(techId=int(_text(value)))


def _entity_id(value: Any, identifier_cls: type, perm_id_cls: type) -> Any:
    """An identifier if it looks like a path, a permId otherwise."""
    if hasattr(value, "JSON_TYPE"):
        return value
    text = _text(value)
    return identifier_cls(identifier=text) if text.startswith("/") else perm_id_cls(permId=text)


class _EntityTypeBuilder:
    """An unsaved entity type.

    pybis returns an object you configure and then ``save()``; property assignments are added
    separately, so the creation is held until then.
    """

    def __init__(self, client: Any, creation: Any, method: str, getter: str, code: str) -> None:
        self._client = client
        self._creation = creation
        self._method = method
        self._getter = getter
        self._code = code

    def __getattr__(self, name: str) -> Any:
        setter = getattr(self._creation, f"set{name[:1].upper()}{name[1:]}", None)
        if setter is None:
            raise AttributeError(name)
        return getattr(self._creation, f"get{name[:1].upper()}{name[1:]}", lambda: None)()

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            super().__setattr__(name, value)
            return
        setter = getattr(self._creation, f"set{name[:1].upper()}{name[1:]}", None)
        if setter is None:
            raise AttributeError(name)
        setter(value)

    def save(self) -> Any:
        getattr(self._client.v3, self._method)([self._creation])
        return getattr(self._client, self._getter)(self._code)

    def __repr__(self) -> str:
        return f"<unsaved {type(self._creation).__name__} {self._code}>"


def _type_family(entity: str) -> str:
    """pybis entity name -> the getter family for its type."""
    name = entity.lower().rstrip("s")
    return {"object": "sample", "collection": "experiment", "dataset": "dataset"}.get(name, name)


def _entity_kind(entity: str) -> Any:
    name = entity.upper().rstrip("S")
    mapping = {"OBJECT": "SAMPLE", "COLLECTION": "EXPERIMENT", "DATASET": "DATA_SET"}
    return getattr(dto.EntityKind, mapping.get(name, name))


#: Methods pybis exposes but which need a mounted filesystem or a legacy DSS protocol.
UNSUPPORTED: dict[str, str] = {
    "mount": "mounting the data store over SSHFS is not supported; use o.afs instead",
    "unmount": "mounting the data store over SSHFS is not supported; use o.afs instead",
    "is_mounted": "mounting the data store over SSHFS is not supported; use o.afs instead",
    "get_mountpoint": "mounting the data store over SSHFS is not supported; use o.afs instead",
    "save_token_on_behalf": (
        "chowning the token file to a user parsed out of the token is JupyterHub-specific "
        "privileged behaviour; use login(save_token=True) and set ownership yourself"
    ),
    "decode_attribute": "an internal pybis helper with no V3 equivalent",
    "new_spreadsheet": (
        "the ELN spreadsheet widget is out of scope; its value is an XML property you can "
        "read and write directly"
    ),
}


def install_unsupported(cls: type) -> list[str]:
    """Declare the methods that exist in pybis but are deliberately not provided.

    They raise rather than being absent, so a caller gets the reason instead of an
    ``AttributeError`` and a search through this repository.
    """
    installed = []
    for name, reason in UNSUPPORTED.items():
        if name in vars(cls):
            continue

        def make(reason: str = reason, name: str = name) -> Any:
            def unsupported(self: Any, *args: Any, **kwargs: Any) -> Any:
                raise NotImplementedError(f"{name}: {reason}")

            unsupported.__name__ = name
            unsupported.__doc__ = f"Not supported: {reason}"
            return unsupported

        setattr(cls, name, make())
        installed.append(name)
    return installed
