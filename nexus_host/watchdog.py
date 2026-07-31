"""Kill-switch CB-1 (host-side): se o arquivo HALT existe, PARA os containers do Nexus.

É o freio de mão que mora FORA do carro (invariante CB-1): mesmo que o container esteja
descontrolado, o worker-host no host o derruba. O container também checa o HALT por dentro
(pausa o proativo), mas a autoridade final de PARAR é aqui.
"""

from __future__ import annotations

from . import compose, config


def halted() -> bool:
    return config.HALT_FILE.exists()


def enforce() -> bool:
    """Se HALT presente, para os containers. Retorna True se agiu (halt ativo)."""
    if not halted():
        return False
    compose.stop()
    return True
