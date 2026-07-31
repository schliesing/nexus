from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .classifier import classify_artifact
from .detectors import detect_artifact
from .extractors import extract_content
from .storage import decide_storage
from .types import IngestionResult, StorageDecision


USER_DECISION_PROMPT = (
    "Arquivo recebido. Voce quer apenas absorver, armazenar e classificar a informacao, "
    "ou guardar o documento inteiro?"
)


@dataclass
class IngestionService:
    default_decision: StorageDecision = StorageDecision.ASK_USER

    def ingest_file(self, path: str | Path, decision: StorageDecision | None = None) -> IngestionResult:
        artifact = detect_artifact(Path(path))
        extraction = extract_content(artifact)
        classification = classify_artifact(artifact, extraction)
        effective_decision = decision or self.default_decision
        requires_user_decision = effective_decision == StorageDecision.ASK_USER
        storage = decide_storage(artifact, effective_decision)
        return IngestionResult(
            artifact=artifact,
            extraction=extraction,
            classification=classification,
            storage=storage,
            requires_user_decision=requires_user_decision,
            user_prompt=USER_DECISION_PROMPT if requires_user_decision else "",
        )

