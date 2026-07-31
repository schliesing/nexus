#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from nexus_core.ingestion import IngestionService, StorageDecision


DECISION_MAP = {
    "ask": StorageDecision.ASK_USER,
    "absorb": StorageDecision.ABSORB_AND_CLASSIFY,
    "store-full": StorageDecision.STORE_FULL_DOCUMENT,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Classify and prepare a document/image for Nexus ingestion.")
    parser.add_argument("path", help="Path to image, PDF, Word, TXT, CSV or Excel file.")
    parser.add_argument(
        "--decision",
        choices=sorted(DECISION_MAP),
        default="ask",
        help="Ask user, absorb/classify only, or store the full document.",
    )
    args = parser.parse_args()

    result = IngestionService().ingest_file(args.path, decision=DECISION_MAP[args.decision])
    payload = {
        "artifact": {
            "filename": result.artifact.filename,
            "extension": result.artifact.extension,
            "modality": result.artifact.modality,
            "size_bytes": result.artifact.size_bytes,
        },
        "extraction": {
            "summary": result.extraction.summary,
            "needs_llm": result.extraction.needs_llm,
            "method": result.extraction.extraction_method,
            "confidence": result.extraction.confidence,
            "flags": result.extraction.flags,
        },
        "classification": {
            "primary_type": result.classification.primary_type,
            "confidence": result.classification.confidence,
            "tags": result.classification.tags,
            "flags": result.classification.flags,
        },
        "storage": {
            "decision": result.storage.decision.value,
            "summary_stored": result.storage.summary_stored,
            "full_document_stored": result.storage.full_document_stored,
            "storage_key": result.storage.storage_key,
        },
        "requires_user_decision": result.requires_user_decision,
        "user_prompt": result.user_prompt,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

