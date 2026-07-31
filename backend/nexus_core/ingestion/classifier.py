from __future__ import annotations

from ..pre_llm.classifiers import classify_text
from ..pre_llm.extractors import extract_projects
from .types import DocumentClassification, ExtractionResult, FileArtifact


def classify_artifact(artifact: FileArtifact, extraction: ExtractionResult) -> DocumentClassification:
    flags = list(extraction.flags)
    tags = [artifact.modality]

    if extraction.text:
        classification = classify_text(extraction.text)
        tags.extend(extract_projects(extraction.text))
        return DocumentClassification(
            primary_type=classification.primary_type.value,
            confidence=min(classification.confidence, extraction.confidence),
            tags=list(dict.fromkeys(tags)),
            flags=flags,
        )

    if artifact.modality == "image":
        tags.append("needs_vision_model")
        return DocumentClassification(
            primary_type="image_pending_vision",
            confidence=0.3,
            tags=list(dict.fromkeys(tags)),
            flags=flags + ["vision_required"],
        )

    tags.append("needs_document_parser")
    return DocumentClassification(
        primary_type=f"{artifact.modality}_pending_extraction",
        confidence=0.35,
        tags=list(dict.fromkeys(tags)),
        flags=flags + ["document_structure_required"],
    )

