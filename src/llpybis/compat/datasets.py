"""Data sets, files, attachments and the transaction shim.

The last of the pybis ``Openbis`` surface. Data sets are the one area where openBIS has two
storage backends, and the distinction matters:

* **AFS** — the file store, addressed by the owning entity's permId. A data set is created with
  ``afsData=True`` and its content written through :attr:`llpybis.client.Openbis.afs`.
* **DSS** — the legacy data store. ``search_files`` is a DSS call in pybis and stays one here;
  routing it to AFS would silently return nothing for a DSS-backed data set.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from .._generated import dto
from ..dto_base import is_id, text_of
from ..errors import LLPybisError


class DataSetMixin:
    """File search, attachments and content copies."""

    v3: Any
    dss: Any
    afs: Any

    if TYPE_CHECKING:
        hostname: str | None

        def get_dataset(self, *args: Any, **kwargs: Any) -> Any: ...

    @property
    def download_prefix(self) -> str:
        """Where ``DataSet.download`` puts files by default: ``data/<hostname>``."""
        prefix = self.__dict__.get("_download_prefix")
        return str(prefix) if prefix is not None else os.path.join("data", self.hostname or "")

    @download_prefix.setter
    def download_prefix(self, value: str) -> None:
        self.__dict__["_download_prefix"] = value

    def search_files(
        self,
        data_set_id: Any,
        dss_code: str | None = None,
        start_with: int | None = None,
        count: int | None = None,
    ) -> Any:
        """Files of a **DSS-backed** data set.

        This is the call pybis makes. Content held in AFS is listed with
        ``o.afs.list(owner, path)`` instead — they are different backends, and asking one for the
        other's files returns nothing rather than failing.
        """
        criteria = dto.DataSetFileSearchCriteria()
        criteria.withDataSet().withPermId().thatEquals(text_of(data_set_id))
        fetch_options = dto.DataSetFileFetchOptions()
        if start_with is not None:
            fetch_options.setFrom(start_with)
        if count is not None:
            fetch_options.setCount(count)
        return self.dss.searchFiles(criteria, fetch_options)

    # -- attachments -----------------------------------------------------------

    def new_attachment(
        self,
        fileName: str,
        content: bytes,
        title: str | None = None,
        description: str | None = None,
    ) -> Any:
        """An attachment creation, to add to a sample's or experiment's ``attachments``."""
        import base64

        creation = dto.AttachmentCreation()
        creation.setFileName(fileName)
        creation.setContent(list(base64.b64encode(content)))
        if title is not None:
            creation.setTitle(title)
        if description is not None:
            creation.setDescription(description)
        return creation

    # -- content copies --------------------------------------------------------

    def new_content_copy(
        self, path: str, commit_id: str, repository_id: str, edms_id: Any, data_set_id: Any
    ) -> Any:
        """Add a content copy to an existing link data set."""
        copy = dto.ContentCopyCreation()
        copy.setPath(path)
        copy.setGitCommitHash(commit_id)
        copy.setGitRepositoryId(repository_id)
        copy.setExternalDmsId(dto.ExternalDmsPermId(permId=text_of(edms_id)))

        update = dto.DataSetUpdate()
        update.setDataSetId(dto.DataSetPermId(permId=text_of(data_set_id)))
        linked = dto.LinkedDataUpdate()
        linked.getContentCopies().add([copy])
        update.getLinkedData().setValue(linked)
        self.v3.updateDataSets([update])
        return self.get_dataset(text_of(data_set_id))

    def delete_content_copy(self, data_set_id: Any, content_copy: Any) -> None:
        """Remove one content copy from a link data set."""
        copy_id = content_copy if is_id(content_copy) else dto.ContentCopyPermId(
            permId=text_of(content_copy)
        )
        update = dto.DataSetUpdate()
        update.setDataSetId(dto.DataSetPermId(permId=text_of(data_set_id)))
        linked = dto.LinkedDataUpdate()
        linked.getContentCopies().remove([copy_id])
        update.getLinkedData().setValue(linked)
        self.v3.updateDataSets([update])

    def new_git_data_set(
        self,
        data_set_type: Any,
        path: str,
        commit_id: str,
        repository_id: str,
        dms: Any,
        sample: Any = None,
        experiment: Any = None,
        properties: dict[str, Any] | None = None,
        dss_code: str | None = None,
        parents: Any = None,
        data_set_code: str | None = None,
        contents: Any = None,
    ) -> Any:
        """A LINK data set whose content lives in a git repository."""
        if sample is None and experiment is None:
            raise LLPybisError("A git data set needs a sample or an experiment")

        creation = dto.DataSetCreation()
        creation.setTypeId(dto.EntityTypePermId(permId=text_of(data_set_type)))
        creation.setDataSetKind(dto.DataSetKind.LINK)
        creation.setAutoGeneratedCode(data_set_code is None)
        if data_set_code is not None:
            creation.setCode(data_set_code)
        if sample is not None:
            creation.setSampleId(dto.SamplePermId(permId=text_of(sample)))
        if experiment is not None:
            creation.setExperimentId(dto.ExperimentPermId(permId=text_of(experiment)))
        if properties:
            creation.setProperties(properties)
        if parents:
            creation.setParentIds(
                [dto.DataSetPermId(permId=text_of(p)) for p in parents]
            )

        copy = dto.ContentCopyCreation()
        copy.setPath(path)
        copy.setGitCommitHash(commit_id)
        copy.setGitRepositoryId(repository_id)
        copy.setExternalDmsId(dto.ExternalDmsPermId(permId=text_of(dms)))

        linked = dto.LinkedDataCreation()
        linked.setContentCopies([copy])
        creation.setLinkedData(linked)

        perm_id = self.v3.createDataSets([creation])[0]
        return self.get_dataset(text_of(perm_id))


class Transaction:
    """pybis's ``new_transaction()``, backed by the real two-phase commit.

    pybis batches one request per entity type with no atomicity across types — the weakness this
    client exists to remove. Collecting the entities and committing them inside a real transaction
    keeps the old API working and makes it atomic: a failure now rolls the whole set back rather
    than leaving part of it applied.
    """

    def __init__(self, client: Any, *entities: Any) -> None:
        self._client = client
        self._entities: list[Any] = list(entities)
        self.reason = "no reason"

    def add(self, entity: Any) -> None:
        self._entities.append(entity)

    def commit(self) -> None:
        if not self._entities:
            return
        with self._client.transaction():
            for entity in self._entities:
                if entity.is_marked_to_be_deleted():
                    entity.delete(self.reason)
                else:
                    entity.save()
        self._entities.clear()

    def __repr__(self) -> str:
        return f"<Transaction of {len(self._entities)} entities (two-phase commit)>"
