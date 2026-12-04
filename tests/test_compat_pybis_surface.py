"""Every public method of pybis's classes exists on its llpybis counterpart.

The method lists are pybis's own, read from ``api-openbis-python3-pybis/src/python/pybis`` at the
openBIS commit named in the README's Attribution section. A name counts as present when it
resolves on an instance, which covers fields and the relationship helpers ``a`` delegates to.
Classes outside the compatibility scope (spreadsheets, imaging, RO-Crate, search predicates, the
internal upload/download queues) are not listed.
"""

from __future__ import annotations

from typing import Any, Callable

import pytest

from llpybis.afs.client import AfsClient
from llpybis.compat import Openbis
from llpybis.compat.attributes import AttrHolder
from llpybis.compat.datasets import Transaction
from llpybis.compat.entities import DataSet, Experiment, Project, Sample, Space
from llpybis.compat.entity_types import PropertyAssignment, SampleType
from llpybis.compat.properties import PropertyHolder
from llpybis.compat.server_information import Attachment, ServerInformation
from llpybis.compat.simple_entities import (
    Group, Person, PersonalAccessToken, PropertyType, RoleAssignment, SemanticAnnotation, Tag,
    TypeGroup, Vocabulary, VocabularyTerm,
)
from llpybis.compat.things import Things

PYBIS: dict[str, tuple[str, ...]] = {
    "AfsClient": ('copy', 'create', 'delete', 'download_files', 'free', 'hash', 'is_session_valid', 'list', 'move', 'preview', 'read', 'snapshot', 'truncate', 'upload_files', 'write'),
    "AttrHolder": ('add_attachment', 'add_children', 'add_components', 'add_containers', 'add_parents', 'add_tags', 'add_users', 'all', 'del_children', 'del_components', 'del_containers', 'del_parents', 'del_tags', 'del_users', 'download_attachments', 'get_attachments', 'get_children', 'get_components', 'get_container', 'get_containers', 'get_parents', 'get_tags', 'get_type', 'set_children', 'set_components', 'set_containers', 'set_parents', 'set_tags', 'set_users', 'tags'),
    "DataSet": ('archive', 'download', 'download_path', 'file_links', 'file_list', 'folder', 'get_dataset_files', 'get_eln_url', 'get_file_list', 'get_files', 'linkedData', 'physicalData', 'props', 'rel_file_links', 'request_archiving', 'request_unarchiving', 'revoke_request_archiving', 'revoke_request_unarchiving', 'save', 'set_properties', 'status', 'symlink', 'type', 'unarchive', 'upload_files_v1', 'upload_files_v3', 'zipit'),
    "EntityType": ('assign_property', 'codes', 'get_next_code', 'get_next_sequence', 'get_property_assignments', 'get_validationPlugin', 'move_property_after', 'move_property_to_top', 'revoke_property'),
    "SampleType": ('add_semantic_annotation', 'get_semantic_annotations'),
    "PropertyType": ('save',),
    "PropertyAssignment": ('get_property_type',),
    "Experiment": ('add_samples', 'del_samples', 'get_datasets', 'get_eln_url', 'get_projects', 'get_samples', 'props', 'set_properties', 'type'),
    "Group": ('assign_role', 'get_persons', 'get_roles', 'revoke_role', 'save'),
    "OpenBisObject": ('attrs', 'delete', 'experiment', 'is_marked_to_be_deleted', 'mark_to_be_deleted', 'permId', 'project', 'sample', 'save', 'space', 'unmark_to_be_deleted'),
    "Transaction": ('add', 'commit'),
    "Person": ('assign_role', 'delete', 'get_roles', 'revoke_role', 'save'),
    "Project": ('get_datasets', 'get_eln_url', 'get_experiments', 'get_sample', 'get_samples', 'props'),
    "PropertyHolder": ('all', 'all_nonempty', 'get', 'set'),
    "Openbis": ('archive_datasets', 'assign_role', 'clear_cache', 'confirm_deletions', 'create_external_data_management_system', 'create_permId', 'data_set_to_data_set_id', 'decode_attribute', 'delete_content_copy', 'delete_entity', 'delete_openbis_entity', 'delete_type_group', 'delete_type_group_assignment', 'execute_custom_as_service', 'execute_custom_dss_service', 'experiment_to_experiment_id', 'external_data_managment_system_to_dms_id', 'gen_code', 'gen_codes', 'gen_permId', 'gen_token_path', 'get_dataset', 'get_dataset_type', 'get_dataset_types', 'get_datasets', 'get_datastores', 'get_deletions', 'get_entity_type', 'get_entity_types', 'get_experiment', 'get_experiment_type', 'get_experiment_types', 'get_experiments', 'get_external_data_management_system', 'get_external_data_management_systems', 'get_group', 'get_groups', 'get_mountpoint', 'get_or_create_personal_access_token', 'get_person', 'get_personal_access_token', 'get_personal_access_tokens', 'get_persons', 'get_plugin', 'get_plugins', 'get_project', 'get_projects', 'get_property_type', 'get_property_types', 'get_role_assignment', 'get_role_assignments', 'get_sample', 'get_sample_type', 'get_sample_types', 'get_samples', 'get_semantic_annotation', 'get_semantic_annotations', 'get_server_information', 'get_session_info', 'get_space', 'get_spaces', 'get_tag', 'get_tags', 'get_term', 'get_terms', 'get_type_group', 'get_type_group_assignment', 'get_vocabularies', 'get_vocabulary', 'is_mounted', 'is_session_active', 'is_token_valid', 'login', 'logout', 'mount', 'new_content_copy', 'new_dataset', 'new_dataset_type', 'new_experiment', 'new_experiment_type', 'new_git_data_set', 'new_group', 'new_person', 'new_plugin', 'new_project', 'new_property_type', 'new_sample', 'new_sample_type', 'new_semantic_annotation', 'new_space', 'new_spreadsheet', 'new_tag', 'new_term', 'new_transaction', 'new_type_group', 'new_type_group_assignment', 'new_vocabulary', 'projects', 'request_archiving', 'request_unarchiving', 'revert_deletions', 'revoke_request_archiving', 'revoke_request_unarchiving', 'sample_to_sample_id', 'save_token_on_behalf', 'search_files', 'search_semantic_annotations', 'search_type_group_assignments', 'search_type_groups', 'set_token', 'spaces', 'token', 'unarchive_datasets', 'unmount'),
    "ServerInformation": ('get_major_version', 'get_minor_version', 'get_service_props', 'is_openbis_1605', 'is_openbis_1806', 'is_version_greater_than'),
    "PersonalAccessToken": ('renew',),
    "RoleAssignment": ('delete',),
    "Sample": ('experiment', 'get_datasets', 'get_eln_url', 'get_projects', 'save', 'set_properties', 'type'),
    "SemanticAnnotation": ('delete', 'save'),
    "Space": ('get_eln_url', 'get_experiment', 'get_experiments', 'get_project', 'get_projects', 'get_sample', 'get_samples', 'new_project', 'new_sample'),
    "Tag": ('get_experiments', 'get_owner', 'get_samples'),
    "Things": ('df', 'get_children', 'get_datasets', 'get_parents', 'get_samples', 'is_df_initialised', 'is_objects_initialised', 'objects'),
    "TypeGroup": ('delete', 'get_assignments', 'save'),
    "Vocabulary": ('delete', 'get_terms', 'save'),
    "VocabularyTerm": ('delete', 'move_after_term', 'move_to_top', 'save', 'vocabularyCode', 'vocabularyTermId'),
    "Attachment": ('get_data', 'get_data_short'),
}

_ENTITIES = (Sample, Experiment, Project, Space, DataSet)


def _openbis() -> Any:
    client = Openbis.__new__(Openbis)
    client.token = None
    return client


#: pybis class -> the llpybis objects that must offer its methods
COUNTERPARTS: dict[str, Callable[[], list[Any]]] = {
    "AfsClient": lambda: [AfsClient],
    "AttrHolder": lambda: [AttrHolder(cls(None)) for cls in (Sample, DataSet)] + [
        AttrHolder(Group(None))
    ],
    "DataSet": lambda: [DataSet(None)],
    "EntityType": lambda: [SampleType(None)],
    "SampleType": lambda: [SampleType(None)],
    "PropertyType": lambda: [PropertyType(None)],
    "PropertyAssignment": lambda: [PropertyAssignment(None)],
    "Experiment": lambda: [Experiment(None)],
    "Group": lambda: [Group(None)],
    "OpenBisObject": lambda: [cls(None) for cls in _ENTITIES],
    "Transaction": lambda: [Transaction],
    "Person": lambda: [Person(None)],
    "Project": lambda: [Project(None)],
    "PropertyHolder": lambda: [PropertyHolder],
    "Openbis": lambda: [_openbis()],
    "ServerInformation": lambda: [ServerInformation({"api-version": "3.7"})],
    "PersonalAccessToken": lambda: [PersonalAccessToken(None)],
    "RoleAssignment": lambda: [RoleAssignment(None)],
    "Sample": lambda: [Sample(None)],
    "SemanticAnnotation": lambda: [SemanticAnnotation(None)],
    "Space": lambda: [Space(None)],
    "Tag": lambda: [Tag(None)],
    "Things": lambda: [Things(None, "sample")],
    "TypeGroup": lambda: [TypeGroup(None)],
    "Vocabulary": lambda: [Vocabulary(None)],
    "VocabularyTerm": lambda: [VocabularyTerm(None)],
    "Attachment": lambda: [Attachment],
}


def _resolves(obj: Any, name: str) -> bool:
    """Defined on the class, or resolving on the instance. A lookup failing with anything but
    ``AttributeError`` exists but needs a server or fetched data to evaluate."""
    cls = obj if isinstance(obj, type) else type(obj)
    if any(name in vars(klass) for klass in cls.__mro__):
        return True
    try:
        getattr(obj, name)
    except AttributeError:
        return False
    except Exception:  # noqa: BLE001
        return True
    return True


@pytest.mark.parametrize("pybis_class", sorted(PYBIS))
def test_every_pybis_method_exists(pybis_class: str):
    missing = sorted({
        f"{type(obj).__name__ if not isinstance(obj, type) else obj.__name__}.{name}"
        for obj in COUNTERPARTS[pybis_class]()
        for name in PYBIS[pybis_class]
        if not _resolves(obj, name)
    })
    assert not missing, f"pybis {pybis_class} methods missing in llpybis: {missing}"


def test_every_listed_class_has_a_counterpart():
    assert set(PYBIS) == set(COUNTERPARTS)
