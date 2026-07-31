"""RSI (Recursive Self-Improvement) — camada de auto-melhoria do Nexus.

- Fase 0: telemetria + salvaguardas (overseer, criticality, sandbox, snapshots, integrity).
- Fase A: reflexivo (reflexion, self_discover, sleep_time).
- Fase B: skill library, promptbreeder, MAD debate.
- Fase C: darwinista (self_edit propõe/host aplica, archive, echo).

TODAS as capacidades arriscadas nascem DESLIGADAS (ver config.py). Nada executa código
gerado dentro do container; auto-edição só PROPÕE. Ver docs/RSI-BLUEPRINT.md.
"""

from . import (
    archive, config, criticality, echo, embeddings, integrity, mad,
    promptbreeder, reflexion, report, sandbox, self_discover, self_edit, skills, snapshots,
)
from .archive import VariantArchive
from .overseer import Overseer, overseer_enabled
from .skills import SkillLibrary, build_skill_library
from .telemetry import NullTelemetry, Telemetry, resolve_telemetry

__all__ = [
    "Telemetry", "NullTelemetry", "resolve_telemetry",
    "snapshots", "criticality", "sandbox", "config", "reflexion", "self_discover",
    "embeddings", "skills", "promptbreeder", "mad",
    "integrity", "self_edit", "archive", "echo", "report",
    "Overseer", "overseer_enabled", "SkillLibrary", "build_skill_library", "VariantArchive",
]
