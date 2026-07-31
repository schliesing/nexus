from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class StorageDecision(str, Enum):
    ASK_USER = "ask_user"
    ABSORB_AND_CLASSIFY = "absorb_and_classify"
    STORE_FULL_DOCUMENT = "store_full_document"


class UnsupportedFileTypeError(ValueError):
    pass


@dataclass(frozen=True)
class FileArtifact:
    path: Path
    filename: str
    extension: str
    modality: str
    size_bytes: int


@dataclass(frozen=True)
class ExtractionResult:
    text: str
    summary: str
    needs_llm: bool
    extraction_method: str
    confidence: float
    flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DocumentClassification:
    primary_type: str
    confidence: float
    tags: list[str]
    flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class StorageResult:
    decision: StorageDecision
    summary_stored: bool
    full_document_stored: bool
    storage_key: str | None = None


@dataclass(frozen=True)
class IngestionResult:
    artifact: FileArtifact
    extraction: ExtractionResult
    classification: DocumentClassification
    storage: StorageResult
    requires_user_decision: bool
    user_prompt: str

