"""RSI Fase C — Archive de variantes (DGM stepping stones).

Guarda um histórico das variantes propostas (de prompt, skill ou código), mesmo as que
não venceram. A ideia darwinista: uma variante "pior" agora pode ser o degrau pra uma
melhor depois (stepping stone), então não se joga fora — arquiva-se.

Aqui o archive é só um REGISTRO de metadados (quem veio de quem, qual o fitness externo,
status). As tags git de verdade vivem no worker-host (invariante #15: nada de git/push
dentro do container) — este módulo nunca toca git nem aplica nada.
"""

from __future__ import annotations

from typing import Any


class VariantArchive:
    def __init__(self, store: Any) -> None:
        self.store = store

    def record(self, *, kind: str, summary: str, fitness: float = 0.0,
               parent_id: str | None = None, ref: str = "") -> str:
        """Arquiva uma variante. `ref` é um ponteiro opaco (ex: id de skill/proposta).

        `fitness` deve vir de medição EXTERNA (ver promptbreeder.fitness), nunca
        auto-reportado pelo Worker (invariante #1).
        """
        return self.store.add_variant(
            kind=kind, summary=summary, fitness=float(fitness), parent_id=parent_id, ref=ref,
        )

    def lineage(self, variant_id: str, *, max_depth: int = 50) -> list[dict]:
        """Cadeia de ancestrais (do mais novo ao mais antigo). Protegida contra ciclos."""
        chain: list[dict] = []
        seen: set[str] = set()
        current = self.store.get_variant(variant_id)
        while current and len(chain) < max_depth:
            vid = current.get("id")
            if vid is None or vid in seen:
                break
            chain.append(current)
            seen.add(vid)
            parent = current.get("parent_id")
            current = self.store.get_variant(parent) if parent else None
        return chain

    def best(self, *, kind: str | None = None, limit: int = 1) -> list[dict]:
        """Top variantes por fitness externo (degraus mais promissores)."""
        variants = self.store.list_variants(kind=kind)
        variants.sort(key=lambda v: v.get("fitness", 0.0), reverse=True)
        return variants[:limit]
