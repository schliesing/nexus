from __future__ import annotations

from dataclasses import dataclass, field

from .models import GraphEdge, GraphNode


@dataclass
class IntelligenceGraph:
    nodes: dict[tuple[str, str], GraphNode] = field(default_factory=dict)
    edges: list[GraphEdge] = field(default_factory=list)

    def add_node(self, node_type: str, key: str, label: str | None = None, **properties: object) -> GraphNode:
        node_key = (node_type, key)
        if node_key not in self.nodes:
            self.nodes[node_key] = GraphNode(
                node_type=node_type,
                key=key,
                label=label or key,
                properties=dict(properties),
            )
        return self.nodes[node_key]

    def add_edge(
        self,
        source_type: str,
        source_key: str,
        relation: str,
        target_type: str,
        target_key: str,
    ) -> GraphEdge:
        edge = GraphEdge(source_type, source_key, relation, target_type, target_key)
        if edge not in self.edges:
            self.edges.append(edge)
        return edge

    def put_node(self, node_type: str, key: str, label: str | None = None, **properties: object) -> GraphNode:
        """Upsert: cria ou SOBRESCREVE label/propriedades de um no existente."""
        existing = self.nodes.get((node_type, key))
        merged_props = dict(existing.properties) if existing else {}
        merged_props.update(properties)
        node = GraphNode(
            node_type=node_type,
            key=key,
            label=label or (existing.label if existing else key),
            properties=merged_props,
        )
        self.nodes[(node_type, key)] = node
        return node

    def remove_node(self, node_type: str, key: str) -> None:
        self.nodes.pop((node_type, key), None)
        self.edges = [
            edge
            for edge in self.edges
            if not (
                (edge.source_type == node_type and edge.source_key == key)
                or (edge.target_type == node_type and edge.target_key == key)
            )
        ]

    def merge_nodes(self, from_type: str, from_key: str, into_type: str, into_key: str) -> None:
        """Move as arestas de um no para outro e remove o duplicado."""
        if (from_type, from_key) == (into_type, into_key):
            return
        remapped: list[GraphEdge] = []
        for edge in self.edges:
            s_type, s_key = edge.source_type, edge.source_key
            t_type, t_key = edge.target_type, edge.target_key
            if (s_type, s_key) == (from_type, from_key):
                s_type, s_key = into_type, into_key
            if (t_type, t_key) == (from_type, from_key):
                t_type, t_key = into_type, into_key
            if (s_type, s_key) == (t_type, t_key):
                continue
            remapped.append(GraphEdge(s_type, s_key, edge.relation, t_type, t_key))
        # dedup
        seen: list[GraphEdge] = []
        for edge in remapped:
            if edge not in seen:
                seen.append(edge)
        self.edges = seen
        self.nodes.pop((from_type, from_key), None)

    def has_node(self, node_type: str, key: str) -> bool:
        return (node_type, key) in self.nodes

    def has_edge(
        self,
        source_type: str,
        source_key: str,
        relation: str,
        target_type: str,
        target_key: str,
    ) -> bool:
        return GraphEdge(source_type, source_key, relation, target_type, target_key) in self.edges

