"""Trabalho demorado em segundo plano (firmware ou reset), um por vez, com andamento para a tela."""

import threading
import time
from typing import Any, Callable, Dict

_TRAVA = threading.Lock()
_VAZIO: Dict[str, Any] = {
    "ativo": False, "tipo": "", "titulo": "", "ip": "", "novo_ip": "", "fase": "",
    "percentual": 0, "texto": "", "ok": None, "segundos": 0,
}
_ESTADO: Dict[str, Any] = dict(_VAZIO)
_INICIO = [0.0]


def estado() -> Dict[str, Any]:
    with _TRAVA:
        e = dict(_ESTADO)
        if e["ativo"]:
            e["segundos"] = int(time.time() - _INICIO[0])
        return e


def marcar(**novo: Any) -> None:
    with _TRAVA:
        _ESTADO.update(novo)


def ocupada(ip: str) -> bool:
    e = estado()
    return bool(e["ativo"] and e["ip"] == ip)


def iniciar(tipo: str, ip: str, titulo: str, trabalho: Callable[[], Dict[str, Any]]) -> None:
    """Roda `trabalho` fora da tela. Ele devolve {'ok', 'texto', 'novo_ip'?}. Fechar a janela não interrompe."""
    with _TRAVA:
        if _ESTADO["ativo"]:
            raise RuntimeError(f"{_ESTADO['titulo']} ainda está em andamento em {_ESTADO['ip']}. Espere terminar.")
        _ESTADO.update({**_VAZIO, "ativo": True, "tipo": tipo, "ip": ip, "titulo": titulo, "fase": "preparo"})
        _INICIO[0] = time.time()

    def rodar() -> None:
        try:
            r = trabalho()
        except Exception as erro:
            r = {"ok": False, "texto": str(erro)}
        with _TRAVA:
            _ESTADO.update(
                ativo=False, fase="fim", ok=bool(r["ok"]), texto=r["texto"], novo_ip=r.get("novo_ip", ""),
                segundos=int(time.time() - _INICIO[0]),
            )

    try:
        threading.Thread(target=rodar, daemon=False).start()
    except Exception:
        marcar(ativo=False)
        raise
