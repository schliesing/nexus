"""Test helpers: a scripted brain transport so tests never hit the network."""

from __future__ import annotations

import json
from typing import Any, Callable

from nexus_core.brain import NexusBrain


class ScriptedChatClient:
    """Returns canned JSON for the brain. Accepts a dict, a list (sequential),
    a JSON string, or a callable(user_prompt) -> dict."""

    def __init__(self, responses: Any):
        self._responses = responses
        self._index = 0

    def complete(self, system: str, user: str, *, max_tokens: int = 2000) -> str:
        responses = self._responses
        if callable(responses):
            return _to_json(responses(user))
        if isinstance(responses, list):
            item = responses[min(self._index, len(responses) - 1)]
            self._index += 1
            return _to_json(item)
        return _to_json(responses)


def _to_json(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def scripted_brain(responses: Any) -> NexusBrain:
    return NexusBrain(client=ScriptedChatClient(responses))
