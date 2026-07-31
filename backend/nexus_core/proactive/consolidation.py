from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from ..brain import BrainContext, NexusBrain

_MERGE_STOPWORDS = {"de", "da", "do", "na", "no", "em", "com", "pra", "para", "the", "a", "o", "e"}


def _norm_tokens(label: str) -> set[str]:
    """Tokens significativos de um rótulo, sem acento/pontuação/stopword (pra comparar duplicatas)."""
    s = unicodedata.normalize("NFKD", (label or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return {t for t in re.split(r"[^a-z0-9]+", s) if len(t) > 2 and t not in _MERGE_STOPWORDS}


def _merge_corroborated(
    from_ref: str, into_ref: str, label_map: dict[str, str], sem: dict[str, list[str]]
) -> bool:
    """Gate de segurança pra AUTO-fundir sem perguntar: só funde o que tem 2ª evidência além
    da sugestão do cérebro. Corrobora se (a) `into` é vizinho semântico de `from` (embeddings),
    OU (b) os rótulos batem (um contém o outro, ou ≥2 tokens significativos em comum). Sem
    corroboração => NÃO funde sozinho (evita agir sobre duplicata alucinada)."""
    if into_ref in (sem.get(from_ref) or []):
        return True
    a, b = _norm_tokens(label_map.get(from_ref, "")), _norm_tokens(label_map.get(into_ref, ""))
    if not a or not b:
        return False
    if len(a & b) >= 2:
        return True
    return a <= b or b <= a


def _summarize_merges(applied: list[dict], label_map: dict[str, str]) -> list[dict]:
    """Resumo humano do que foi fundido, pro aviso no Telegram (rótulo, não key crua)."""
    out: list[dict] = []
    for m in applied:
        frm = label_map.get(m["from"], m["from"])
        into = label_map.get(m["into"], m["into"])
        out.append({"from": m["from"], "into": m["into"], "resumo": f"“{frm}” juntada em “{into}”"})
    return out

DIRECTIVE = (
    "CONSOLIDAÇÃO DE MEMÓRIA (rotina interna do Nexus — NÃO é o Rafa falando agora). "
    "Abaixo está o grafo de conhecimento do Rafa. Cada nó tem um GRAU (nº de conexões); "
    "grau 0 = nó SOLTO. Sua tarefa: RECONECTAR o que está solto ou que deveria estar ligado, "
    "seguindo o modelo de personagens (person/org/place/event/task + relações como involves, "
    "part_of, member_of, at_place, meeting_of, about, relates_to). Também funda duplicatas óbvias. "
    "Alguns nós soltos trazem 'parecidos:' — são os vizinhos mais próximos por similaridade "
    "semântica, calculados fora do LLM. Use como CANDIDATOS preferenciais de ligação/fusão, "
    "mas só ligue se a relação fizer sentido de verdade (sugestão, não obrigação). "
    "REGRAS: use SOMENTE as keys EXATAS da lista (não invente nós novos); tudo que for ação/evento do "
    "Rafa conecta a person:rafael; não invente vínculos que não dá pra inferir. "
    "Responda só com graph_links (conexões entre nós existentes) e merge (duplicatas). reply vazio."
)


def _format_nodes(nodes: list[dict], hints: dict[str, list[str]] | None = None) -> str:
    hints = hints or {}
    linhas = []
    for n in sorted(nodes, key=lambda x: x["degree"]):
        solto = " [SOLTO]" if n["degree"] == 0 else ""
        linha = f"- {n['ref']}  ({n['label'][:50]}) grau={n['degree']}{solto}"
        parecidos = hints.get(n["ref"])
        if parecidos:
            linha += f" | parecidos: {', '.join(parecidos)}"
        linhas.append(linha)
    return "\n".join(linhas)


def consolidate_memory(
    atlas, brain: NexusBrain | None = None, now: datetime | None = None, *, allow_merges: bool | None = None
) -> dict:
    """Relê o grafo e deixa o cérebro religar nós soltos e fundir duplicatas.

    Religar (connect_existing) é ADITIVO e seguro — sempre roda. Fundir (merge) roda de
    forma AUTÔNOMA e REVERSÍVEL: arquiva a origem (soft_delete + snapshot + mutations_log),
    nunca hard-delete, e AVISA o Rafa num resumo em vez de PEDIR permissão por botão (regra
    "organizar é trabalho do assistente"). Com overseer ligado, funde tudo que o cérebro
    sugere; sem overseer, funde só as duplicatas CORROBORADAS (vizinho semântico ou rótulos
    que batem) e ignora as duvidosas. `allow_merges=None` => decide pelo overseer; True/False
    força (usado em teste). Retorna `auto_merged` (lista de fusões feitas, p/ o resumo).
    """
    nodes = atlas.consolidation_snapshot()
    if len(nodes) < 3:
        return {"linked": 0, "merged": 0, "skipped": "poucos nós"}

    # Pré-pass determinístico (Onda 1): vizinhos prováveis por embedding pros nós soltos.
    # hasattr = compatível com atlas fake de teste; falha vira {} e o fluxo segue como antes.
    hints: dict[str, list[str]] = {}
    if hasattr(atlas, "neighbor_hints"):
        try:
            loose = [n["ref"] for n in nodes if n["degree"] == 0]
            hints = atlas.neighbor_hints(loose) if loose else {}
        except Exception:
            hints = {}

    brain = brain or NexusBrain()
    context = BrainContext(
        message_text=f"{DIRECTIVE}\n\nGRAFO ATUAL:\n{_format_nodes(nodes, hints)}",
        now=now or datetime(2026, 1, 1),
        graph_nodes=[n["ref"] for n in nodes],
    )
    decision = brain.think(context)

    links = [(l.source, l.relation, l.target) for l in decision.graph_links]
    linked = atlas.connect_existing(links)

    merges = [(*_split(m.from_key), *_split(m.into_key)) for m in decision.merge]
    label_map = {n["ref"]: n.get("label", "") for n in nodes}

    if allow_merges is None:
        from ..rsi.overseer import overseer_enabled
        allow_merges = overseer_enabled()

    merged = 0
    auto_merged: list[dict] = []
    skipped = 0
    if merges:
        # AUTONOMIA (regra "organizar é trabalho do assistente, não do Rafa" — a mesma que já
        # rege a faxina de tarefas): o Nexus NÃO pergunta se pode fundir duplicata; ele RESOLVE
        # sozinho de forma REVERSÍVEL (soft_delete: arquiva a origem, com snapshot + mutations_log)
        # e depois AVISA num resumo. Com o overseer ligado, aplica todas as sugestões; sem overseer,
        # aplica só as CORROBORADAS (2ª evidência: vizinho semântico ou rótulos que batem) e ignora
        # as duvidosas — nunca mais empurra botão de aprovação pro Rafa.
        if allow_merges:
            safe = merges
        else:
            sem: dict[str, list[str]] = {}
            if hasattr(atlas, "neighbor_hints"):
                try:
                    sem = atlas.neighbor_hints([f"{t}:{k}" for (t, k, _, _) in merges]) or {}
                except Exception:
                    sem = {}
            safe = []
            for f_type, f_key, i_type, i_key in merges:
                from_ref, into_ref = f"{f_type}:{f_key}", f"{i_type}:{i_key}"
                if _merge_corroborated(from_ref, into_ref, label_map, sem):
                    safe.append((f_type, f_key, i_type, i_key))
                else:
                    skipped += 1
            safe = safe[:5]  # teto por rodada: pace gentil (reversível, mas sem eventos em massa)

        if safe:
            result = atlas.apply_mutations(merges=safe, source="cron", soft_delete=True)
            applied = result.get("applied", {}).get("merged", [])
            merged = len(applied)
            auto_merged = _summarize_merges(applied, label_map)

        if hasattr(atlas, "log_event"):
            atlas.log_event(
                event_type="cron.auto_merge", component="consolidation", site="cron",
                ok=1, details={"merged": merged, "skipped": skipped, "proposed": len(merges)},
            )

    return {
        "linked": linked, "merged": merged, "proposed": len(links),
        "auto_merged": auto_merged, "skipped_merges": skipped,
    }


def _split(ref: str) -> tuple[str, str]:
    ref = (ref or "").strip()
    if ":" in ref:
        t, k = ref.split(":", 1)
        return t.strip(), k.strip()
    return "concept", ref
