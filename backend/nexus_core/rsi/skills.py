"""RSI Fase B — Skill Library (Voyager-style): guardar e recuperar habilidades.

O que é SEGURO e mora aqui:
- store_skill / retrieve: guardar e achar skills por similaridade (embedding se houver,
  senão lexical). Não executa nada.
- ast_scan: pré-filtro estático determinístico que recusa código obviamente perigoso
  (defesa em profundidade — NÃO é a barreira principal).
- request_synthesis: faz o ast_scan e ENFILEIRA o teste no sandbox do worker-host.
  Se o sandbox está `off` (default), recusa — nada roda. NUNCA executa no container.
- promote_if_ready: só promove candidate→active com confirmação INDEPENDENTE (N runs de
  quarentena com sucesso registrado pelo host), nunca auto-avaliação da própria skill.

Invariantes honrados: #7 (sandbox nunca no container), #8 (sem exec/eval), confirmação
independente para "sucesso". Tudo gated por NEXUS_SKILL_LIBRARY_ENABLED no chamador.
"""

from __future__ import annotations

import ast
from typing import Any

from . import config, sandbox
from .embeddings import Embedder, cosine, from_json, lexical_overlap, to_json

# Nomes/módulos que NUNCA aparecem numa skill legítima do Nexus (pré-filtro estático).
_FORBIDDEN_CALLS = {
    "eval", "exec", "compile", "__import__", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "open",
}
_FORBIDDEN_IMPORTS = {
    "os", "subprocess", "socket", "ctypes", "shutil", "multiprocessing",
    "pty", "fcntl", "resource", "mmap", "importlib", "pickle", "marshal",
    "sys", "builtins", "types", "io", "pathlib", "tempfile", "threading",
    "signal", "zipfile", "zipimport", "runpy", "code", "codeop",
}
_FORBIDDEN_ATTR = {
    "system", "popen", "fork", "remove", "rmdir", "unlink", "rename",
    "chmod", "chown", "write", "truncate", "rmtree",
}
# Acesso a estes dunders é vetor de escape do sandbox; o resto (__name__, __doc__,
# __post_init__, __main__...) é legítimo e NÃO deve ser barrado (evita falso-positivo).
# Inclui os dunders EQUIVALENTES aos builtins bloqueados (getattr/setattr/delattr): sem eles,
# `obj.__setattr__(...)` / `x.__delattr__(...)` furavam o filtro (mesmo gap valia p/ self_edit).
_DANGEROUS_DUNDERS = {
    "__class__", "__globals__", "__builtins__", "__code__", "__subclasses__",
    "__bases__", "__base__", "__mro__", "__reduce__", "__reduce_ex__", "__dict__",
    "__getattribute__", "__setattr__", "__delattr__", "__getattr__",
    "__init_subclass__", "__subclasshook__",
}


def ast_scan(code: str) -> list[str]:
    """Recusa estática de código perigoso. Retorna lista de violações (vazia = limpo).

    Sintaxe inválida também é violação — código que nem parseia não vira skill.
    Esta é uma PRIMEIRA barreira (defesa em profundidade); o isolamento REAL é o
    sandbox host (docker --network none). Não confiar nisto como barreira única.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax_error:{exc.msg}"]
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = (node.module if isinstance(node, ast.ImportFrom) else None) or ""
            names = [a.name for a in node.names]
            for target in [mod, *names]:
                root = (target or "").split(".")[0]
                if root in _FORBIDDEN_IMPORTS:
                    violations.append(f"forbidden_import:{root}")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _FORBIDDEN_CALLS:
                violations.append(f"forbidden_call:{func.id}")
            elif isinstance(func, ast.Attribute) and func.attr in _FORBIDDEN_ATTR:
                violations.append(f"forbidden_attr:{func.attr}")
        elif isinstance(node, ast.Attribute) and node.attr in _DANGEROUS_DUNDERS:
            violations.append(f"forbidden_dunder:{node.attr}")
        elif isinstance(node, ast.Name):
            # Pega também a REFERÊNCIA a builtin perigoso sem chamada imediata
            # (ex.: `f = exec; f(...)` / `g = __import__`), não só `exec(...)`.
            if node.id in _DANGEROUS_DUNDERS:
                violations.append(f"forbidden_dunder:{node.id}")
            elif node.id in _FORBIDDEN_CALLS:
                violations.append(f"forbidden_name:{node.id}")
    return sorted(set(violations))


class SkillLibrary:
    def __init__(self, store: Any, embedder: Embedder | None = None) -> None:
        self.store = store
        self.embedder = embedder

    def _embed(self, text: str) -> str | None:
        if self.embedder is None:
            return None
        try:
            return to_json(self.embedder.embed(text))
        except Exception:
            return None

    def store_skill(self, *, name: str, description: str, code: str, tags: str = "") -> str:
        """Guarda como `candidate`. Computa embedding se houver embedder (senão lexical)."""
        embedding = self._embed(f"{name}\n{description}\n{tags}")
        return self.store.add_skill(
            name=name, description=description, code=code, tags=tags, embedding=embedding,
        )

    def retrieve(self, query: str, *, k: int = 5, statuses: tuple[str, ...] = ("active", "quarantine")) -> list[dict]:
        """Top-k skills por similaridade. Usa embeddings se query+skill os tiverem; senão lexical."""
        pool: list[dict] = []
        for status in statuses:
            pool.extend(self.store.list_skills(status=status))
        if not pool:
            return []
        q_vec = from_json(self._embed(query))  # _embed é protegido; nunca derruba o retrieve
        scored: list[tuple[float, dict]] = []
        for skill in pool:
            s_vec = from_json(skill.get("embedding"))
            if q_vec is not None and s_vec is not None:
                score = cosine(q_vec, s_vec)
            else:
                text = f"{skill.get('name', '')} {skill.get('description', '')} {skill.get('tags', '')}"
                score = lexical_overlap(query, text)
            scored.append((score, skill))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [skill for score, skill in scored[:k] if score > 0.0]

    def request_synthesis(self, *, name: str, description: str, code: str, tags: str = "") -> dict:
        """AST-scan + enfileira teste no sandbox host. NUNCA executa. Retorna o resultado.

        - rejected_unsafe: o pré-filtro estático barrou (não guarda).
        - blocked_sandbox_off: sem worker-host/sandbox (default) — guarda como candidate,
          mas não há como validar ainda.
        - queued: guardou e enfileirou o teste pro host (quando sandbox=docker).
        """
        violations = ast_scan(code)
        if violations:
            return {"status": "rejected_unsafe", "violations": violations}
        skill_id = self.store_skill(name=name, description=description, code=code, tags=tags)
        job_id = sandbox.enqueue_job(self.store, code=code, source="skill_synthesis", op="test")
        if job_id is None:
            return {"status": "blocked_sandbox_off", "skill_id": skill_id}
        return {"status": "queued", "skill_id": skill_id, "job_id": job_id}

    def promote_if_ready(self, skill_id: str, *, min_runs: int = 3, min_success: int = 3) -> bool:
        """Promove candidate/quarantine → active só com confirmação independente suficiente.

        success_count vem do worker-host (record_skill_run), nunca da própria skill.
        """
        skill = self.store.get_skill(skill_id)
        if not skill:
            return False
        if skill.get("quarantine_runs", 0) >= min_runs and skill.get("success_count", 0) >= min_success:
            self.store.set_skill_status(skill_id, "active")
            return True
        return False


def build_skill_library(store: Any) -> SkillLibrary:
    from .embeddings import build_embedder_from_env
    return SkillLibrary(store, embedder=build_embedder_from_env())
