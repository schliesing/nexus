"""Guarda de segurança do worker-host — re-verifica TUDO de forma independente antes de aplicar.

Princípio: o host NÃO confia no que o container disse. Mesmo que o container tenha gerado a
proposta e o Maestro tenha aprovado, o host re-checa: caminho seguro, alvo na whitelist e fora da
lista imutável, conteúdo passa no ast_scan (mesmo filtro endurecido), e o hash bate com o aprovado.
Qualquer falha = recusa (não aplica). Só stdlib.
"""

from __future__ import annotations

import ast
import hashlib

from . import config

# Espelho do ast_scan endurecido do container (defesa em profundidade — o isolamento REAL é o
# sandbox --network none). Mantido em sincronia com backend/nexus_core/rsi/skills.py.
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
_DANGEROUS_DUNDERS = {
    "__class__", "__globals__", "__builtins__", "__code__", "__subclasses__",
    "__bases__", "__base__", "__mro__", "__reduce__", "__reduce_ex__", "__dict__",
    "__getattribute__", "__setattr__", "__delattr__", "__getattr__",
    "__init_subclass__", "__subclasshook__",
}


def ast_scan(code: str) -> list[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax_error:{exc.msg}"]
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mod = (node.module if isinstance(node, ast.ImportFrom) else None) or ""
            for target in [mod, *[a.name for a in node.names]]:
                if (target or "").split(".")[0] in _FORBIDDEN_IMPORTS:
                    violations.append(f"forbidden_import:{(target or '').split('.')[0]}")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _FORBIDDEN_CALLS:
                violations.append(f"forbidden_call:{func.id}")
            elif isinstance(func, ast.Attribute) and func.attr in _FORBIDDEN_ATTR:
                violations.append(f"forbidden_attr:{func.attr}")
        elif isinstance(node, ast.Attribute) and node.attr in _DANGEROUS_DUNDERS:
            violations.append(f"forbidden_dunder:{node.attr}")
    return violations


def _normalize(rel: str) -> str | None:
    """Normaliza o caminho relativo a nexus_core/. None se inseguro (absoluto/traversal)."""
    if not rel:
        return None
    r = rel.replace("\\", "/").strip()
    if r.startswith("/") or ":" in r:
        return None
    parts = [p for p in r.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def check_proposal(target_path: str, content: str, content_hash: str | None) -> list[str]:
    """Re-verificação completa. Retorna lista de motivos de RECUSA (vazia = pode aplicar)."""
    reasons: list[str] = []
    rel = _normalize(target_path)
    if rel is None:
        return ["unsafe_path"]
    if rel in config.IMMUTABLE_FILES:
        reasons.append("immutable_target")
    if rel not in config.EDITABLE_WHITELIST:
        reasons.append("not_whitelisted")
    reasons.extend(ast_scan(content))
    # Cadeia de custódia: o conteúdo aplicado tem de ser EXATAMENTE o que o container registrou/
    # aprovou (o container guarda sha256 do conteúdo truncado). Divergência = recusa.
    if content_hash:
        actual = hashlib.sha256((content or "")[:50000].encode("utf-8")).hexdigest()
        if actual != content_hash:
            reasons.append("content_hash_mismatch")
    return reasons
