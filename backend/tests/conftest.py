"""Configuração de testes.

Por padrão, DESLIGA o snapshot automático nas mutações para que os testes de
lógica de mutação sejam determinísticos (sem depender do espaço em disco real).
Os testes específicos de snapshot ligam explicitamente via `snapshot=True`.
"""

import os

os.environ.setdefault("NEXUS_SNAPSHOT_ENABLED", "false")
