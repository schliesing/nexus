"""Concatenação: memória com `key` referenciada ATUALIZA o nó existente em vez de duplicar.

Cobre o protocolo de concatenação (2026-06-23): ao reconhecer o mesmo assunto, o cérebro
manda a key real do nó e o executor concatena (soma o entendimento novo) num nó só.
"""
from __future__ import annotations

from nexus_core.brain.schema import BrainDecision, MemoryOut
from nexus_core.calendar import CalendarIndex
from nexus_core.executor import DecisionExecutor, _memory_ref
from nexus_core.graph import IntelligenceGraph


def _executor() -> tuple[DecisionExecutor, IntelligenceGraph]:
    graph = IntelligenceGraph()
    return DecisionExecutor(graph=graph, calendar=CalendarIndex()), graph


def test_memory_with_key_updates_existing_node_instead_of_duplicating():
    ex, graph = _executor()
    ex.apply(
        BrainDecision(reply="ok", memories=[MemoryOut(type="note", label="Comprar ração do gato", summary="precisa comprar")]),
        user_id="u", chat_id=None,
    )
    notes = [k for k in graph.nodes if k[0] == "note"]
    assert len(notes) == 1
    existing_key = f"note:{notes[0][1]}"

    # Mesmo assunto, referenciando a key -> ATUALIZA, não cria segundo nó.
    ex.apply(
        BrainDecision(reply="ok", memories=[MemoryOut(type="note", label="Comprar ração do gato", summary="já comprei, era a premium", key=existing_key)]),
        user_id="u", chat_id=None,
    )
    notes = [k for k in graph.nodes if k[0] == "note"]
    assert len(notes) == 1, f"duplicou em vez de concatenar: {notes}"
    assert graph.nodes[notes[0]].properties.get("summary") == "já comprei, era a premium"


def test_memory_without_key_creates_new_node():
    ex, graph = _executor()
    ex.apply(
        BrainDecision(reply="ok", memories=[MemoryOut(type="idea", label="Ideia A", summary="x")]),
        user_id="u", chat_id=None,
    )
    ex.apply(
        BrainDecision(reply="ok", memories=[MemoryOut(type="idea", label="Ideia B", summary="y")]),
        user_id="u", chat_id=None,
    )
    ideas = [k for k in graph.nodes if k[0] == "idea"]
    assert len(ideas) == 2


def test_memory_ref_parsing():
    assert _memory_ref(None) == (None, None)
    assert _memory_ref("  ") == (None, None)
    assert _memory_ref("comprar-pao") == (None, "comprar-pao")
    assert _memory_ref("note:comprar-pao") == ("note", "comprar-pao")
    assert _memory_ref("decision:usar-pncp") == ("decision", "usar-pncp")
