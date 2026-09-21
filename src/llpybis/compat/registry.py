"""The entity families whose ``get_x`` / ``get_xs`` pairs are all the same shape.

pybis exposes a getter pair per entity that differs only in which search criteria, fetch options
and facade method it uses. Writing fifty-odd near-identical methods invites copy-paste divergence,
so they are described once here and built by :mod:`llpybis.compat.generated_getters`.

Irregular cases stay explicit rather than being derived from the name: openBIS has
``searchVocabularies`` and ``searchExternalDataManagementSystems``, not the plural a rule would
guess.
"""

from __future__ import annotations

from typing import NamedTuple


class EntityFamily(NamedTuple):
    """One entity's getter pair."""

    singular: str
    """pybis name, e.g. ``vocabulary`` -> ``get_vocabulary`` / ``get_vocabularies``."""

    plural: str
    """pybis plural, spelled as pybis spells it."""

    criteria: str
    """Generated search-criteria class."""

    fetch_options: str
    """Generated fetch-options class."""

    search_method: str
    """Facade method on ``o.v3``."""

    identifier: str = "code"
    """Attribute a single-item lookup matches on."""

    wrapper: str | None = None
    """Compat class to wrap results in; ``None`` yields the raw DTO."""

    with_property_assignments: bool = False
    """Entity types are only useful with their property assignments resolved."""

    id_class: str | None = None
    """For entities matched by an id object rather than a string (``withId().thatEquals(id)``)."""

    criterion_builder: str | None = None
    """Builder used for the single-item lookup when it is not withCode/withPermId/withUserId."""

    creation: str | None = None
    """Generated creation DTO, when the entity can be created."""

    update: str | None = None
    """Generated update DTO, when the entity can be updated."""

    create_method: str | None = None
    """Facade method creating it; irregular plurals mean this cannot be derived from the name."""

    update_method: str | None = None
    """Facade method updating it. ``None`` for entities openBIS only lets you create and delete."""

    delete_method: str | None = None
    """Facade method deleting it."""

    deletion_options: str | None = None
    """Generated deletion-options DTO, when deletion takes a reason."""

    new_name: str | None = None
    """pybis constructor name, when it is not ``new_<singular>`` (new_group, new_term)."""

    write_id_class: str | None = None
    """Id DTO addressing the entity in an update or delete; too varied to derive from the name."""

    update_id_setter: str | None = None
    """Setter naming the target of an update (``setVocabularyTermId``, ``setAuthorizationGroupId``)."""

    navigations: tuple[tuple[str, str, str], ...] = ()
    """``(method, client getter, keyword)`` — ``tag.get_samples()`` is
    ``client.get_samples(tags=[code])``. The keyword's value is this entity's identifier."""


#: Every family with a regular getter pair. Order is the order they are defined in.
FAMILIES: tuple[EntityFamily, ...] = (
    EntityFamily(
        "vocabulary", "vocabularies",
        "VocabularySearchCriteria", "VocabularyFetchOptions", "searchVocabularies",
        creation="VocabularyCreation", update="VocabularyUpdate",
        create_method="createVocabularies", update_method="updateVocabularies",
        delete_method="deleteVocabularies", deletion_options="VocabularyDeletionOptions",
        write_id_class="VocabularyPermId",
        update_id_setter="setVocabularyId",
        navigations=(("get_terms", "get_terms", "vocabulary"),),
    ),
    EntityFamily(
        "term", "terms",
        "VocabularyTermSearchCriteria", "VocabularyTermFetchOptions", "searchVocabularyTerms",
        creation="VocabularyTermCreation", update="VocabularyTermUpdate",
        create_method="createVocabularyTerms", update_method="updateVocabularyTerms",
        delete_method="deleteVocabularyTerms", deletion_options="VocabularyTermDeletionOptions",
        write_id_class="VocabularyTermPermId",
        update_id_setter="setVocabularyTermId",
    ),
    EntityFamily(
        "property_type", "property_types",
        "PropertyTypeSearchCriteria", "PropertyTypeFetchOptions", "searchPropertyTypes",
        creation="PropertyTypeCreation", update="PropertyTypeUpdate",
        create_method="createPropertyTypes", update_method="updatePropertyTypes",
        delete_method="deletePropertyTypes", deletion_options="PropertyTypeDeletionOptions",
        write_id_class="PropertyTypePermId",
        update_id_setter="setTypeId",
    ),
    EntityFamily(
        "plugin", "plugins",
        # A plugin is identified by its name; PluginSearchCriteria has no withCode.
        "PluginSearchCriteria", "PluginFetchOptions", "searchPlugins",
        identifier="name", criterion_builder="withName",
        creation="PluginCreation", update="PluginUpdate",
        create_method="createPlugins", update_method="updatePlugins",
        delete_method="deletePlugins", deletion_options="PluginDeletionOptions",
        write_id_class="PluginPermId",
        update_id_setter="setPluginId",
    ),
    EntityFamily(
        "person", "persons",
        "PersonSearchCriteria", "PersonFetchOptions", "searchPersons",
        identifier="userId",
        creation="PersonCreation", update="PersonUpdate",
        create_method="createPersons", update_method="updatePersons",
        write_id_class="PersonPermId",
        update_id_setter="setUserId",
        navigations=(("get_roles", "get_role_assignments", "user"), ("get_groups", "get_groups", "user")),
    ),
    EntityFamily(
        "group", "groups",
        "AuthorizationGroupSearchCriteria", "AuthorizationGroupFetchOptions",
        "searchAuthorizationGroups",
        creation="AuthorizationGroupCreation", update="AuthorizationGroupUpdate",
        create_method="createAuthorizationGroups", update_method="updateAuthorizationGroups",
        delete_method="deleteAuthorizationGroups",
        deletion_options="AuthorizationGroupDeletionOptions",
        write_id_class="AuthorizationGroupPermId",
        update_id_setter="setAuthorizationGroupId",
        navigations=(("get_persons", "get_persons", "userId"), ("get_roles", "get_role_assignments", "authorizationGroup")),
    ),
    EntityFamily(
        "role_assignment", "role_assignments",
        "RoleAssignmentSearchCriteria", "RoleAssignmentFetchOptions", "searchRoleAssignments",
        identifier="id", id_class="RoleAssignmentTechId",
        # openBIS has no update for a role assignment: it is created and deleted.
        creation="RoleAssignmentCreation",
        create_method="createRoleAssignments", delete_method="deleteRoleAssignments",
        deletion_options="RoleAssignmentDeletionOptions",
        write_id_class="RoleAssignmentTechId",
    ),
    EntityFamily(
        "tag", "tags",
        "TagSearchCriteria", "TagFetchOptions", "searchTags",
        creation="TagCreation", update="TagUpdate",
        create_method="createTags", update_method="updateTags",
        delete_method="deleteTags", deletion_options="TagDeletionOptions",
        write_id_class="TagPermId",
        update_id_setter="setTagId",
        navigations=(("get_samples", "get_samples", "tags"), ("get_experiments", "get_experiments", "tags"), ("get_owner", "get_person", "owner")),
    ),
    EntityFamily(
        "semantic_annotation", "semantic_annotations",
        "SemanticAnnotationSearchCriteria", "SemanticAnnotationFetchOptions",
        "searchSemanticAnnotations",
        identifier="permId",
        creation="SemanticAnnotationCreation", update="SemanticAnnotationUpdate",
        create_method="createSemanticAnnotations", update_method="updateSemanticAnnotations",
        delete_method="deleteSemanticAnnotations",
        deletion_options="SemanticAnnotationDeletionOptions",
        write_id_class="SemanticAnnotationPermId",
        update_id_setter="setSemanticAnnotationId",
    ),
    EntityFamily(
        "datastore", "datastores",
        "DataStoreSearchCriteria", "DataStoreFetchOptions", "searchDataStores",
    ),
    EntityFamily(
        "deletion", "deletions",
        "DeletionSearchCriteria", "DeletionFetchOptions", "searchDeletions",
        identifier="id", id_class="DeletionTechId",
    ),
    EntityFamily(
        "external_data_management_system", "external_data_management_systems",
        # Renamed: ExternalDmsSearchCriteria exists in both the dataset and externaldms packages.
        "ExternaldmsExternalDmsSearchCriteria", "ExternalDmsFetchOptions",
        "searchExternalDataManagementSystems",
        creation="ExternalDmsCreation", update="ExternalDmsUpdate",
        create_method="createExternalDataManagementSystems",
        update_method="updateExternalDataManagementSystems",
        delete_method="deleteExternalDataManagementSystems",
        deletion_options="ExternalDmsDeletionOptions",
        write_id_class="ExternalDmsPermId",
        update_id_setter="setExternalDmsId",
    ),
    EntityFamily(
        "personal_access_token", "personal_access_tokens",
        "PersonalAccessTokenSearchCriteria", "PersonalAccessTokenFetchOptions",
        "searchPersonalAccessTokens",
        identifier="permId", id_class="PersonalAccessTokenPermId",
    ),
    EntityFamily(
        "type_group", "type_groups",
        "TypeGroupSearchCriteria", "TypeGroupFetchOptions", "searchTypeGroups",
        creation="TypeGroupCreation", update="TypeGroupUpdate",
        create_method="createTypeGroups", update_method="updateTypeGroups",
        delete_method="deleteTypeGroups", deletion_options="TypeGroupDeletionOptions",
        write_id_class="TypeGroupTechId",
        update_id_setter="setTypeGroupId",
    ),
)

#: pybis aliases: alias -> the family method it points at.
ALIASES: dict[str, str] = {
    "get_user": "get_person",
    "get_users": "get_persons",
    "get_externalDms": "get_external_data_management_system",
}
