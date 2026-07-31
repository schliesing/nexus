#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from nexus_core.models import Channel, InboundMessage
from nexus_core.pre_llm import PreLLMProcessor


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Nexus pre-LLM triage over local text samples.")
    parser.add_argument("texts", nargs="+", help="One or more messages to classify before LLM usage.")
    parser.add_argument("--user-id", default="local-user")
    args = parser.parse_args()

    processor = PreLLMProcessor()
    messages = [
        InboundMessage(
            message_id=f"local-{index}",
            channel=Channel.TELEGRAM,
            user_id=args.user_id,
            text=text,
            received_at=datetime.now(timezone.utc),
        )
        for index, text in enumerate(args.texts, start=1)
    ]
    report = processor.process_batch(messages)
    payload = {
        "items": [
            {
                "message_id": item.message.message_id,
                "type": item.primary_type.value,
                "confidence": item.confidence,
                "priority": item.priority.value,
                "needs_llm": item.needs_llm,
                "entities": item.entities,
                "temporal": item.temporal,
                "associations": item.associations,
                "conflicts": [conflict.title for conflict in item.conflicts],
                "sanitized_text": item.sanitized_text,
                "reasons": item.reasons,
            }
            for item in report.items
        ],
        "filtered": [
            {
                "message_id": filtered.message_id,
                "reason": filtered.reason,
            }
            for filtered in report.filtered
        ],
        "needs_llm_count": report.needs_llm_count,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
