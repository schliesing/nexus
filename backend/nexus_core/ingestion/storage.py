from __future__ import annotations

from .types import FileArtifact, StorageDecision, StorageResult


def decide_storage(artifact: FileArtifact, decision: StorageDecision) -> StorageResult:
    if decision == StorageDecision.STORE_FULL_DOCUMENT:
        return StorageResult(
            decision=decision,
            summary_stored=True,
            full_document_stored=True,
            storage_key=f"documents/full/{artifact.filename}",
        )
    if decision == StorageDecision.ABSORB_AND_CLASSIFY:
        return StorageResult(
            decision=decision,
            summary_stored=True,
            full_document_stored=False,
            storage_key=f"documents/summaries/{artifact.filename}.summary",
        )
    return StorageResult(
        decision=decision,
        summary_stored=False,
        full_document_stored=False,
        storage_key=None,
    )

