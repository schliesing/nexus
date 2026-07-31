from __future__ import annotations

from datetime import datetime

from ..brain import BrainContext, NexusBrain
from ..graph import IntelligenceGraph


def build_daily_pulse(brain: NexusBrain, graph: IntelligenceGraph, now: datetime) -> str | None:
    """Pulso proativo: o cerebro varre o que sabe e oferece insights de rotina.

    Disparado uma vez por dia, sem o Rafa pedir. Retorna o texto a enviar, ou
    None se nao houver nada util a dizer.
    """
    graph_nodes = [f"{node_type}:{key}" for (node_type, key) in graph.nodes.keys()]
    open_tasks = [node.label for (node_type, _), node in graph.nodes.items() if node_type == "task"]
    if not graph_nodes and not open_tasks:
        return None

    directive = (
        "PULSO DIÁRIO PROATIVO. Não foi o Rafa que falou agora — é você se antecipando. "
        "Olhe o grafo de conhecimento e as tarefas em aberto e gere um bom-dia curto e humano "
        "com 1 a 3 observações ÚTEIS e específicas sobre a rotina/trabalho dele: o que priorizar "
        "hoje, conexões que você notou, gargalos ou algo que talvez tenha ficado para trás. "
        "Se não houver nada que valha a pena dizer, responda só com reply vazio."
    )
    context = BrainContext(
        message_text=directive,
        now=now,
        graph_nodes=graph_nodes,
        open_tasks=open_tasks,
    )
    decision = brain.think(context)
    text = (decision.reply or "").strip()
    if not text or len(text) < 8:
        return None
    if decision.insights:
        bullets = "\n".join(f"• {insight}" for insight in decision.insights[:3])
        return f"{text}\n\n{bullets}"
    return text
