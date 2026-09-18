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


#: Every family with a regular getter pair. Order is the order they are defined in.
FAMILIES: tuple[EntityFamily, ...] = (
    EntityFamily(
        "vocabulary", "vocabularies",
        "VocabularySearchCriteria", "VocabularyFetchOptions", "searchVocabularies",
    ),
    EntityFamily(
        "term", "terms",
        "VocabularyTermSearchCriteria", "VocabularyTermFetchOptions", "searchVocabularyTerms",
    ),
    EntityFamily(
        "property_type", "property_types",
        "PropertyTypeSearchCriteria", "PropertyTypeFetchOptions", "searchPropertyTypes",
    ),
    EntityFamily(
        "plugin", "plugins",
        # A plugin is identified by its name; PluginSearchCriteria has no withCode.
        "PluginSearchCriteria", "PluginFetchOptions", "searchPlugins",
        identifier="name", criterion_builder="withName",
    ),
    EntityFamily(
        "person", "persons",
        "PersonSearchCriteria", "PersonFetchOptions", "searchPersons",
        identifier="userId",
    ),
    EntityFamily(
        "group", "groups",
        "AuthorizationGroupSearchCriteria", "AuthorizationGroupFetchOptions",
        "searchAuthorizationGroups",
    ),
    EntityFamily(
        "role_assignment", "role_assignments",
        "RoleAssignmentSearchCriteria", "RoleAssignmentFetchOptions", "searchRoleAssignments",
        identifier="id", id_class="RoleAssignmentTechId",
    ),
    EntityFamily(
        "tag", "tags",
        "TagSearchCriteria", "TagFetchOptions", "searchTags",
    ),
    EntityFamily(
        "semantic_annotation", "semantic_annotations",
        "SemanticAnnotationSearchCriteria", "SemanticAnnotationFetchOptions",
        "searchSemanticAnnotations",
        identifier="permId",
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
    ),
)

#: pybis aliases: alias -> the family method it points at.
ALIASES: dict[str, str] = {
    "get_user": "get_person",
    "get_users": "get_persons",
    "get_externalDms": "get_external_data_management_system",
}
