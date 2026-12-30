"""
Leitura e alteração de itens do mapa da MX611 (data/mapa_mx611.json).

Ler funciona nos quatro canais. Alterar, por enquanto, só pelos formulários do
EWS, em itens de risco baixo com valores conhecidos, e só na impressora de
bancada. O resultado nunca é presumido pelo HTTP 200: a página é lida de novo e
o valor, comparado, junto com os demais campos do formulário.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from html import unescape
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Tuple
import unicodedata

from core.ews_client import LexmarkEWSClient
from core.pjl_snmp_client import enviar_pjl, snmp_get

RAIZ = Path(__file__).resolve().parent.parent
MAPA = RAIZ / "data" / "mapa_mx611.json"
HISTORICO = RAIZ / "Historico_Alteracoes.jsonl"

SERIAL_BANCADA = "701644HH03ND3"
OID_SERIAL = "1.3.6.1.2.1.43.5.1.1.17.1"

_TRAVA = threading.Lock()


class ControleErro(Exception):
    """Recusa ou falha com mensagem pronta para o usuário."""


@lru_cache(maxsize=1)
def _mapa() -> Dict[str, Dict[str, Any]]:
    return {i["id"]: i for i in json.loads(MAPA.read_text(encoding="utf-8"))["itens"]}


def obter_item(item_id: str) -> Dict[str, Any]:
    item = _mapa().get(item_id)
    if item is None:
        raise ControleErro("Item não encontrado no mapa.")
    return item


# ------------------------------------------------------------------ Busca

def _normalizar(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c)).lower()


@lru_cache(maxsize=1)
def _indice() -> List[Tuple[str, str, Dict[str, Any]]]:
    return [(_normalizar(i["nome"]),
             _normalizar(" ".join(str(i.get(c, "")) for c in ("nome", "chave", "grupo", "pagina_titulo", "passos", "comando", "dica"))), i)
            for i in _mapa().values() if not i.get("oculto")]


def buscar(texto: str, limite: int = 8) -> Tuple[int, List[Dict[str, Any]]]:
    """Itens que contêm todos os termos; primeiro os que têm os termos no nome."""
    termos = _normalizar(texto).split()
    if not termos:
        return 0, []
    achados = [(not all(t in nome for t in termos), len(nome), i)
               for nome, tudo, i in _indice() if all(t in tudo for t in termos)]
    achados.sort(key=lambda a: a[:2])
    return len(achados), [i for _, _, i in achados[:limite]]


def consultar_mapa(texto: str, **_ignorados: Any) -> Dict[str, Any]:
    """Responde em texto o que o mapa sabe sobre um assunto. Não fala com a impressora."""
    total, itens = buscar(texto)
    if not total:
        return {"ok": False, "resumo": f"Nada no mapa da MX611 para \"{texto}\"."}
    linhas = [f"Mapa da MX611: {total} resultado(s) para \"{texto}\"."]
    for i in itens:
        como = i.get("comando") or i.get("passos") or i.get("pagina_titulo") or ""
        linhas.append(f"• {i['nome']} [{i['canal']}, risco {i['risco']}]" + (f"\n  {como}" if como else "") + f"\n  {i['chave']}")
    if total > len(itens):
        linhas.append("Veja todos em Diagnóstico > Mapa MX611.")
    return {"ok": True, "resumo": "\n".join(linhas)}


# ------------------------------------------------------------------ Leitura

def _pagina(item: Dict[str, Any]) -> str:
    if not item.get("paginas") or not item.get("campo"):
        raise ControleErro("Este item não tem um campo que possa ser lido.")
    return item["paginas"][0]


def _ler_ews(ip: str, item: Dict[str, Any]) -> str:
    if item["tipo"] == "consulta":
        html = LexmarkEWSClient(ip).ler_pagina_texto(item["paginas"][0])
        texto = unescape(re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", html))
        return "\n".join(filter(None, (" ".join(l.split()) for l in texto.splitlines())))[:12000]
    _, _, _, valores = LexmarkEWSClient(ip).ler_formulario(_pagina(item))
    if item["campo"] not in valores:
        raise ControleErro("O campo não apareceu na página. Ela pode ter mais de um formulário ou pedir login.")
    return valores[item["campo"]]


def _ler_pjl(ip: str, item: Dict[str, Any]) -> str:
    if item["tipo"] == "consulta":
        if not item["chave"].startswith("INFO "):
            raise ControleErro("Este comando precisa de um complemento. Use a tela Engenharia.")
        return enviar_pjl(ip, [item["comando"]], encapsular_job=False, aguardar_resposta=True)
    verbo = "INQUIRE" if item["acesso"] == "leitura" else "DINQUIRE"
    for pausa in (0, 3):                             # a 9100 ignora conexões muito seguidas
        time.sleep(pausa)
        resposta = enviar_pjl(ip, [f"@PJL {verbo} {item['chave']}"], encapsular_job=False, aguardar_resposta=True)
        linhas = [l.strip() for l in resposta.splitlines() if l.strip()]
        if len(linhas) > 1:
            break
    if len(linhas) < 2 or not linhas[0].startswith("@PJL") or linhas[1].strip('"') == "?":
        raise ControleErro("A impressora não respondeu com o valor desta variável.")
    return linhas[1].strip('"')


def _ler_snmp(ip: str, item: Dict[str, Any], community: str) -> str:
    valor = snmp_get(ip, item["exemplo_oid"], comunidade=community)
    if valor.startswith("NoSuch"):
        raise ControleErro("A impressora não tem este OID.")
    return valor


def _ler_ucf(ip: str, item: Dict[str, Any]) -> str:
    conteudo = LexmarkEWSClient(ip).exportar_configuracao_ucf("settingfile.ucf").decode("utf-8", "replace")
    achado = re.search(rf"(?m)^{re.escape(item['chave'])}[ \t]+(.*?)\r?$", conteudo)
    if not achado:
        raise ControleErro("A chave não veio no arquivo de configuração exportado agora.")
    return achado[1].strip().strip('"')


def ler_item(ip: str, item_id: str, community: str = "public") -> Dict[str, Any]:
    item = obter_item(item_id)
    if item.get("sensivel") or item["tipo"] == "senha":
        raise ControleErro("Item sensível: o valor não é exibido.")
    if item["tipo"] == "ação" or item["canal"] == "PAINEL":
        raise ControleErro("É uma ação, não tem valor para ler.")
    leitor = {"EWS": _ler_ews, "PJL": _ler_pjl, "UCF": _ler_ucf}.get(item["canal"])
    valor = leitor(ip, item) if leitor else _ler_snmp(ip, item, community)
    impedimento = motivo_bloqueio(item)
    return {"ok": True, "valor": valor, "texto": _texto_opcao(item, valor),
            "alteravel": impedimento is None, "motivo": impedimento}


def _texto_opcao(item: Dict[str, Any], valor: str) -> str:
    if item["tipo"] == "sim/não":
        return {"1": "Sim", "0": "Não"}.get(valor, valor)
    return next((o["texto"] for o in item.get("opcoes", []) if o["valor"] == valor and o.get("texto")), valor)


# ------------------------------------------------------------------ Disparo

OID_CONTADOR = "1.3.6.1.2.1.43.10.2.1.4.1.1"
OID_VISOR = "1.3.6.1.2.1.43.16.5.1.2.1.1"
ESPERA_IMPRESSAO = 45                                # segundos até desistir de ver o contador subir
CONTADOR_PARADO = 8                                  # segundos sem subir para dar a impressão por concluída


def _paginas_impressas(ip: str, antes: int) -> int:
    """Faces que o contador somou, esperando ele começar a subir e depois parar."""
    atual, limite = antes, time.monotonic() + ESPERA_IMPRESSAO
    while time.monotonic() < limite:
        time.sleep(2)
        try:
            novo = int(snmp_get(ip, OID_CONTADOR))
        except Exception:                            # uma leitura perdida não encerra a espera
            continue
        if novo != atual:
            atual, limite = novo, time.monotonic() + CONTADOR_PARADO
    return atual - antes


def executar_disparo(ip: str, item_id: str, texto: Any = "") -> Dict[str, Any]:
    item = obter_item(item_id)
    disparo = item.get("disparo")
    if not disparo or item["canal"] != "PJL" or item["risco"] != "baixo":
        raise ControleErro("Este disparo não está liberado.")
    comando = item["comando"]
    if disparo["texto"]:
        texto = "".join(c for c in unicodedata.normalize("NFD", str(texto)) if not unicodedata.combining(c)).strip()
        if len(texto) > 32 or not re.fullmatch(r'[ !#-~]*', texto):
            raise ControleErro("Use até 32 caracteres, sem aspas nem símbolos especiais.")
        comando = comando.replace('"texto"', f'"{texto}"')

    with _TRAVA:
        conferir_bancada(ip)
        antes = int(snmp_get(ip, OID_CONTADOR)) if disparo["papel"] else 0
        registro = {"quando": datetime.now().isoformat(timespec="seconds"), "ip": ip, "id": item_id, "comando": comando}
        _registrar({**registro, "etapa": "antes do envio"})
        enviar_pjl(ip, [comando], encapsular_job=False)
        if disparo["papel"]:
            faces = _paginas_impressas(ip, antes)
            confirmado = faces > 0
            mensagem = f"Impresso: o contador subiu {faces} face(s)." if confirmado else \
                "Comando enviado, mas o contador não subiu. Confira a impressora antes de repetir."
        elif disparo["texto"]:
            for _ in range(5):                       # logo após o envio o visor mostra "Ocupada"
                time.sleep(2)
                visor = snmp_get(ip, OID_VISOR).rstrip(" .")
                if visor == texto.rstrip(" .") or not texto and visor != "Ocupada":
                    break
            confirmado = visor == texto.rstrip(" .") if texto else None
            mensagem = f"A impressora informa no visor: {visor}"
        else:
            confirmado, mensagem = None, "Comando enviado. A impressora não informa se tocou."
        _registrar({**registro, "etapa": "concluído", "confirmado": confirmado, "resultado": mensagem})
    return {"ok": True, "confirmado": confirmado, "mensagem": mensagem}


# ------------------------------------------------------------------ Alteração

@lru_cache(maxsize=1)
def _paginas_restritas() -> frozenset:
    """Páginas com senha, arquivo ou item de risco: o envio leva o formulário inteiro."""
    return frozenset(p for i in _mapa().values() if i["canal"] == "EWS"
                     and (i.get("sensivel") or i["tipo"] in ("senha", "arquivo") or i["risco"] != "baixo")
                     for p in i.get("paginas", []))


def motivo_bloqueio(item: Dict[str, Any]) -> str | None:
    if item["canal"] != "EWS" or item["acesso"] != "leitura e escrita":
        return "Alteração ainda não liberada para este canal."
    if item["risco"] != "baixo":
        return f"Risco {item['risco']}: alteração não liberada."
    if set(item["paginas"]) & _paginas_restritas():
        return "A página também tem senha ou itens de risco, e o envio levaria todos juntos."
    if item["tipo"] == "sim/não" and item["campo"].startswith("2.system."):
        return None
    if item["tipo"] == "lista" and item.get("opcoes") or item["tipo"] == "número" and "minimo" in item:
        return None
    return "Os valores aceitos por este item não são conhecidos."


def validar_valor(item: Dict[str, Any], valor: Any) -> str:
    texto = str(valor).strip()
    if item["tipo"] == "número":
        if not re.fullmatch(r"-?\d+", texto) or not item["minimo"] <= int(texto) <= item["maximo"]:
            raise ControleErro(f"Use um número inteiro de {item['minimo']} a {item['maximo']}.")
        return str(int(texto))
    aceitos = ("0", "1") if item["tipo"] == "sim/não" else [o["valor"] for o in item["opcoes"]]
    if texto not in aceitos:
        raise ControleErro("Valor fora das opções aceitas.")
    return texto


def conferir_bancada(ip: str) -> None:
    serial = snmp_get(ip, OID_SERIAL)
    if not serial.startswith(SERIAL_BANCADA):
        raise ControleErro("Alteração bloqueada: esta não é a impressora de bancada.")


def montar_envio(pares: List[Tuple[str, str]], item: Dict[str, Any], valor: str) -> List[Tuple[str, str]]:
    """Formulário atual com um único campo trocado, na mesma ordem."""
    campo = item["campo"]
    novos = [(campo, valor)]
    if item["tipo"] == "sim/não":                    # hidden 0 + checkbox 1
        novos = [(campo, "0")] + ([(campo, "1")] if valor == "1" else [])
    posicao = next((n for n, (nome, _) in enumerate(pares) if nome == campo), None)
    if posicao is None:
        raise ControleErro("O campo não está no formulário atual. Nada foi enviado.")
    outros_antes = [p for p in pares[:posicao] if p[0] != campo]
    return outros_antes + novos + [p for p in pares[posicao:] if p[0] != campo]


def _registrar(registro: Dict[str, Any]) -> None:
    with HISTORICO.open("a", encoding="utf-8") as arq:
        arq.write(json.dumps(registro, ensure_ascii=False) + "\n")


def alterar_item(ip: str, item_id: str, valor: Any, valor_lido: Any) -> Dict[str, Any]:
    item = obter_item(item_id)
    impedimento = motivo_bloqueio(item)
    if impedimento:
        raise ControleErro(impedimento)
    novo = validar_valor(item, valor)
    campo, pagina = item["campo"], _pagina(item)

    with _TRAVA:
        conferir_bancada(ip)
        cliente = LexmarkEWSClient(ip)
        url, metodo, pares, antes = cliente.ler_formulario(pagina)
        if campo not in antes:
            raise ControleErro("O campo não está no formulário atual. Nada foi enviado.")
        if not url.startswith(f"{cliente.base_url}/") or not url.endswith(item["envio"]["caminho"]) or metodo != "POST":
            raise ControleErro("O destino do formulário não é o previsto no mapa. Nada foi enviado.")
        if antes[campo] != str(valor_lido):
            raise ControleErro(f"O valor mudou desde a leitura: agora é {_texto_opcao(item, antes[campo])}. Leia de novo.")
        if antes[campo] == novo:
            return {"ok": True, "confirmado": True, "valor": novo, "texto": _texto_opcao(item, novo),
                    "anterior": novo, "outros": [], "mensagem": "O valor já era esse. Nada foi enviado."}

        registro = {"quando": datetime.now().isoformat(timespec="seconds"), "ip": ip, "id": item_id,
                    "nome": item["nome"], "anterior": antes[campo], "pedido": novo}
        _registrar({**registro, "etapa": "antes do envio"})
        erro = ""
        try:
            resposta = cliente.session.post(url, data=montar_envio(pares, item, novo), timeout=cliente.timeout)
            resposta.raise_for_status()
        except Exception as e:                       # o envio pode ter chegado: a releitura decide
            erro = type(e).__name__
        try:
            depois = LexmarkEWSClient(ip).ler_formulario(pagina)[3]
        except Exception as e:
            _registrar({**registro, "etapa": "sem releitura", "erro": type(e).__name__})
            raise ControleErro(f"Pedido enviado, mas não consegui reler o valor. O anterior era {antes[campo]}.") from e

        outros = sorted(c for c in antes.keys() | depois.keys() if c != campo and antes.get(c) != depois.get(c))
        confirmado = depois.get(campo) == novo
        _registrar({**registro, "etapa": "conferido", "depois": depois.get(campo), "confirmado": confirmado,
                    "outros_campos": outros, "erro": erro})

    if not confirmado:
        raise ControleErro(f"A impressora não aplicou a mudança. O valor lido é {_texto_opcao(item, depois.get(campo, ''))}.")
    mensagem = f"Confirmado na impressora: {_texto_opcao(item, novo)}."
    if outros:
        mensagem += f" Atenção: {len(outros)} outro(s) campo(s) da página também mudaram: {', '.join(outros)}."
    return {"ok": True, "confirmado": True, "valor": novo, "texto": _texto_opcao(item, novo),
            "anterior": antes[campo], "outros": outros, "mensagem": mensagem}
