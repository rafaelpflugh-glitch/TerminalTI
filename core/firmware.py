"""
Atualização e downgrade de firmware Lexmark (famílias LWxx / LHSxx).

A versão instalada vem do SNMP e a do arquivo vem do cabeçalho NETFLASH (campo RIP).
O sucesso só é declarado quando a própria impressora informa a versão nova.
Regras de downgrade: LW60.TU.P630/EC6_ReleaseNotes_P630.txt (pasta de firmware) e suporte Lexmark.
"""

import os
import re
import shutil
import socket
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urljoin

import requests

from core.ews_client import EWSClientError, LexmarkEWSClient, _EWSHTMLFormParser
from core.pjl_snmp_client import snmp_get

PASTA_FIRMWARE = Path(r"W:\TEC\Firmware")
PAGINA_ENVIO = "/cgi-bin/dynamic/config/gen/code_update.html"
OID_DESCRICAO = "1.3.6.1.2.1.25.3.2.1.3.1"  # "Lexmark MX611dhe 701644HH03ND3 LW70.SB7.P022"
OID_UPTIME = "1.3.6.1.2.1.1.3.0"
FIM_PJL = b"\x1b%-12345X"

INTERVALO = 5.0
ESPERA_TOTAL = 1200.0  # gravação e reinício, contados do fim do envio
ESPERA_SEM_REINICIO = 600.0  # recebeu o arquivo, mas nunca reiniciou
ESPERA_PARADA = 180.0  # sem a impressora ler nada durante o envio
ESPERA_VERSAO_VELHA = 180.0  # voltou com a versão antiga (pode reiniciar mais de uma vez)

_RE_CODIGO = re.compile(r"\b(LW|LHS)(\d+)\.([A-Z]+\d*)\.P(\d+)\w*")


def ler_codigo(texto: str) -> Optional[Dict[str, Any]]:
    """'LW63.SB4.P638' -> família 'LW.SB4' e versão (63, 638)."""
    m = _RE_CODIGO.search(texto or "")
    if not m:
        return None
    return {
        "codigo": m.group(0),
        "familia": f"{m.group(1)}.{m.group(3)}",
        "versao": (int(m.group(2)), int(m.group(4))),
    }


def ler_arquivo(caminho: Any) -> Dict[str, Any]:
    """Identifica o firmware pelo conteúdo, nunca pelo nome. Recusa arquivo incompleto ou desconhecido."""
    arq = Path(str(caminho or "").strip().strip("\"'"))
    if not arq.is_file():
        raise ValueError(f"Arquivo de firmware não encontrado: {arq}")
    tamanho = arq.stat().st_size
    with open(arq, "rb") as fp:
        cabecalho = fp.read(8192)
        fp.seek(max(0, tamanho - 64))
        fim = fp.read()
    linha = re.search(rb'@PJL COMMENT NETFLASH[^\r\n]*?\bRIP="([^"]+)"[^\r\n]*', cabecalho)
    dados = ler_codigo(linha.group(1).decode("ascii", "replace")) if linha else None
    if not cabecalho.startswith(FIM_PJL) or not dados:
        raise ValueError(f"{arq.name} não é um firmware Lexmark que o programa reconhece (LW ou LHS).")
    if tamanho < 10 * 1024 * 1024 or not fim.rstrip(b"\r\n\x00").endswith(FIM_PJL):
        raise ValueError(f"{arq.name} está incompleto. Copie o arquivo de novo.")
    data = re.search(rb'DATE="(\d{8})', linha.group(0))
    d = data.group(1).decode() if data else ""
    return {
        **dados,
        "caminho": str(arq.resolve()),
        "nome": arq.name,
        "tamanho": tamanho,
        "tamanho_mb": round(tamanho / (1024 * 1024), 1),
        "data": f"{d[6:]}/{d[4:6]}/{d[:4]}" if d else "",
    }


def ler_instalado(ip: str, community: str = "public", timeout: float = 3.0) -> Dict[str, Any]:
    texto = str(snmp_get(ip, OID_DESCRICAO, comunidade=community, timeout=timeout)).strip()
    dados = ler_codigo(texto)
    partes = texto[: texto.find(dados["codigo"])].split() if dados else []
    if not dados or len(partes) < 2:
        raise ValueError(f"A impressora {ip} não informou uma versão que o programa reconhece: '{texto[:80]}'")
    return {**dados, "serial": partes[-1], "modelo": " ".join(partes[:-1])}


def avaliar(instalado: Dict[str, Any], arquivo: Dict[str, Any]) -> Dict[str, Any]:
    """Diz se o arquivo serve para a impressora e se é para subir, voltar ou regravar."""
    de, para = instalado["versao"], arquivo["versao"]
    sentido = "regravar" if para == de else ("atualizar" if para > de else "voltar")
    bloqueio = ""
    if instalado["familia"] != arquivo["familia"]:
        bloqueio = f"É de outro modelo ({arquivo['codigo']}). Esta impressora usa {instalado['familia']}."
    elif sentido == "voltar" and de[0] >= 90 and instalado["familia"].startswith("LW."):
        bloqueio = f"A Lexmark bloqueia o downgrade a partir da LW90, e a impressora está em {instalado['codigo']}."
    elif para[0] == 40 and de[0] >= 50 and instalado["familia"].startswith("LW."):
        bloqueio = "Da LW50 em diante não se vai direto para a LW40 (erro 900). Envie antes uma LW41."
    return {"sentido": sentido, "bloqueio": bloqueio}


def listar_para(instalado: Dict[str, Any], pasta: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Firmwares da pasta que são do mesmo modelo da impressora, do mais novo para o mais antigo."""
    pasta = pasta or PASTA_FIRMWARE
    if not pasta.is_dir():
        raise ValueError(f"A pasta de firmware não abriu: {pasta}")
    itens = []
    for raiz, _, nomes in os.walk(pasta):
        for nome in nomes:
            if not nome.lower().endswith(".fls"):
                continue
            try:
                arq = ler_arquivo(Path(raiz) / nome)
            except (ValueError, OSError):
                continue
            if arq["familia"] == instalado["familia"]:
                itens.append({**arq, **avaliar(instalado, arq)})
    return sorted(itens, key=lambda a: a["versao"], reverse=True)


class _Corpo:
    """Formulário de envio lido em blocos, para não carregar 200 MB na memória e medir o progresso."""

    def __init__(self, caminho: Path, nome: str, campo: str, avisar: Callable[[int, int], None]):
        self.limite = uuid.uuid4().hex
        self.inicio = (
            f'--{self.limite}\r\nContent-Disposition: form-data; name="{campo}"; filename="{nome}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("ascii", "replace")
        self.fim = f"\r\n--{self.limite}--\r\n".encode("ascii")
        self.avisar = avisar
        self.tamanho = caminho.stat().st_size
        self.enviado = 0
        self.completo = False
        self.arquivo = open(caminho, "rb")

    def __len__(self) -> int:
        return len(self.inicio) + self.tamanho + len(self.fim)

    def __iter__(self):
        yield self.inicio
        while bloco := self.arquivo.read(65536):
            yield bloco
            self.enviado += len(bloco)
            self.avisar(self.enviado, self.tamanho)
        yield self.fim
        self.completo = True


def preparar_formulario(ews: LexmarkEWSClient) -> Dict[str, str]:
    """Abre a página de firmware e confere se é a conhecida. Não envia nada."""
    resp = ews._get_com_auth(PAGINA_ENVIO)
    html = ews._decodificar(resp)
    parser = _EWSHTMLFormParser()
    parser.feed(html)
    campo = re.search(r'<input\b(?=[^>]*type="?file)[^>]*name="?([\w.-]+)', html, re.IGNORECASE)
    if not parser.form_found or parser.method != "POST" or not campo or "code_update" not in (parser.action or ""):
        raise EWSClientError("A página de firmware desta impressora é diferente da conhecida. Nada foi enviado.")
    return {"url": urljoin(resp.url, parser.action), "campo": campo.group(1)}


def enviar(ews: LexmarkEWSClient, form: Dict[str, str], caminho: Path, avisar: Callable[[int, int], None]) -> str:
    """Envia uma única vez. Volta o texto da resposta ou 'sem resposta'; levanta erro se o arquivo não foi inteiro."""
    corpo = _Corpo(caminho, caminho.name, form["campo"], avisar)
    try:
        r = ews.session.post(
            form["url"],
            data=corpo,
            headers={"Content-Type": f"multipart/form-data; boundary={corpo.limite}"},
            timeout=(ESPERA_PARADA, 300),  # o 1º valor também vale para cada bloco enviado
            allow_redirects=False,
        )
    except requests.exceptions.RequestException as erro:
        if corpo.completo:
            return "sem resposta"  # ela pode reiniciar sem responder
        pct = int(corpo.enviado * 100 / corpo.tamanho)
        if "timed out" in str(erro).lower():
            raise EWSClientError(f"A impressora parou de receber em {pct}% do arquivo.") from erro
        raise EWSClientError(f"A conexão caiu com {pct}% do arquivo enviado.") from erro
    finally:
        corpo.arquivo.close()
    html = ews._decodificar(r)
    if ews._eh_tela_login(html, r):
        raise EWSClientError("A impressora pediu login e recusou o arquivo.")
    if r.status_code >= 300:
        raise EWSClientError(f"A impressora recusou o arquivo (HTTP {r.status_code}).")
    texto = re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I)
    return " ".join(texto.split())[:200] or f"HTTP {r.status_code}"


def _ticks(ip: str, community: str) -> Optional[int]:
    try:
        m = re.search(r"\((\d+) ticks\)", str(snmp_get(ip, OID_UPTIME, comunidade=community, timeout=2.0)))
    except Exception:
        return None
    return int(m.group(1)) if m else None


def acompanhar(
    ip: str, community: str, antes: Dict[str, Any], alvo: Dict[str, Any], ticks_antes: Optional[int],
    avisar: Callable[[str], None],
) -> Dict[str, Any]:
    """Espera a impressora gravar e reiniciar. 'ok' só com o mesmo serial, reinício visto e a versão do arquivo."""
    inicio = time.monotonic()
    reiniciou, volta, atual, falhas = False, None, None, 0
    while (passou := time.monotonic() - inicio) < ESPERA_TOTAL:
        time.sleep(INTERVALO)
        ticks = _ticks(ip, community)
        try:
            atual = ler_instalado(ip, community, timeout=2.0)
        except Exception:
            atual = None
        if ticks is None or atual is None:
            falhas += 1
            volta = None
            avisar("Gravando ou reiniciando. NÃO DESLIGUE a impressora.")
            continue
        if ticks_antes is not None and ticks < ticks_antes:
            reiniciou = True
        ticks_antes = ticks
        if atual["serial"] != antes["serial"]:
            return {"ok": False, "texto": f"Outra impressora responde agora em {ip} (serial {atual['serial']}). "
                                          "Procure a original pelo botão Rede e confira a versão."}
        # Versão diferente depois de sair do ar também prova o reinício (o relógio dela pode enganar).
        trocou = falhas >= 3 and alvo["versao"] != antes["versao"]
        if atual["versao"] == alvo["versao"] and atual["familia"] == alvo["familia"] and (reiniciou or trocou):
            return {"ok": True, "texto": f"Confirmado: a impressora passou de {antes['codigo']} para {atual['codigo']}."}
        if reiniciou:
            volta = volta or time.monotonic()
            avisar(f"A impressora voltou em {atual['codigo']}. Conferindo se ainda vai reiniciar.")
            if time.monotonic() - volta > ESPERA_VERSAO_VELHA:
                return {"ok": False, "texto": f"NÃO mudou: a impressora reiniciou e continua em {atual['codigo']}. "
                                              "Ela pode ter recusado o arquivo. Veja o visor."}
        else:
            avisar("Arquivo entregue. A impressora está processando. NÃO DESLIGUE.")
            if passou > ESPERA_SEM_REINICIO:
                return {"ok": False, "texto": f"NÃO mudou: a impressora não reiniciou e continua em {atual['codigo']}. "
                                              "Veja no visor se ela recusou o arquivo."}
    return {"ok": False, "texto": f"Sem confirmação depois de {int(ESPERA_TOTAL // 60)} minutos. NÃO DESLIGUE se o visor "
                                  "mostrar gravação. Se ela mudou de IP, procure pelo botão Rede."}


def processa_dados(ip: str, espera: float = 12.0) -> bool:
    """Pede um eco pela porta 9100. Sem eco, a fila está parada e o firmware também pararia no meio."""
    marca = f"TI{uuid.uuid4().hex[:8]}".encode()
    recebido = b""
    try:
        with socket.create_connection((ip, 9100), timeout=5) as s:
            s.sendall(FIM_PJL + b"@PJL \r\n@PJL ECHO " + marca + b"\r\n" + FIM_PJL)
            fim = time.monotonic() + espera
            while marca not in recebido and (resta := fim - time.monotonic()) > 0:
                s.settimeout(resta)
                bloco = s.recv(4096)
                if not bloco:
                    break
                recebido += bloco
    except OSError:
        pass
    return marca in recebido


COMO_DESTRAVAR = (
    "A impressora não está processando dados pela rede, e o envio pararia no meio.\n"
    "1. Desligue a impressora.\n"
    "2. Segure 3, 4 e 6 no teclado e ligue. Solte depois de 10 segundos.\n"
    "3. Espere ela terminar de ligar e clique em Enviar firmware de novo."
)


# ---------------------------------------------------------------- trabalho em segundo plano
_TRAVA = threading.Lock()
_ESTADO: Dict[str, Any] = {"ativo": False, "ip": "", "fase": "", "percentual": 0, "texto": "", "ok": None}


def estado() -> Dict[str, Any]:
    with _TRAVA:
        return dict(_ESTADO)


def _marcar(**novo: Any) -> None:
    with _TRAVA:
        _ESTADO.update(novo)


def ocupada(ip: str) -> bool:
    e = estado()
    return bool(e["ativo"] and e["ip"] == ip)


def iniciar(ip: str, caminho: str, serial: str, codigo: str, community: str = "public") -> None:
    """Começa o envio já confirmado por PIN. Um por vez; fechar a janela não interrompe."""
    with _TRAVA:
        if _ESTADO["ativo"]:
            raise RuntimeError(f"Já existe um firmware em andamento em {_ESTADO['ip']}.")
        _ESTADO.update(ativo=True, ip=ip, fase="preparo", percentual=0, ok=None, texto="Conferindo a impressora e o arquivo.")
    try:
        threading.Thread(target=_trabalhar, args=(ip, caminho, serial, codigo, community), daemon=False).start()
    except Exception:
        _marcar(ativo=False)
        raise


def _trabalhar(ip: str, caminho: str, serial: str, codigo: str, community: str) -> None:
    pasta = None
    enviando = False
    resultado: Dict[str, Any] = {"ok": False, "texto": "Falha inesperada. Veja o visor antes de desligar."}
    try:
        arquivo = ler_arquivo(caminho)
        pasta = Path(tempfile.mkdtemp(prefix="terminalti_fw_"))
        _marcar(texto="Copiando o arquivo para este PC.")
        local = pasta / re.sub(r"[^\w.-]", "_", arquivo["nome"])
        shutil.copyfile(arquivo["caminho"], local)
        copia = ler_arquivo(local)
        antes = ler_instalado(ip, community)
        if antes["serial"] != serial:
            raise ValueError(f"Agora quem responde em {ip} é outra impressora (serial {antes['serial']}). Nada foi enviado.")
        if copia["codigo"] != codigo or copia["tamanho"] != arquivo["tamanho"]:
            raise ValueError("O arquivo mudou depois da confirmação. Nada foi enviado.")
        bloqueio = avaliar(antes, copia)["bloqueio"]
        if bloqueio:
            raise ValueError(f"{bloqueio} Nada foi enviado.")
        ticks = _ticks(ip, community)
        if ticks is None:
            raise ValueError("Não foi possível ler o tempo ligada. Sem isso não há como confirmar. Nada foi enviado.")
        if not processa_dados(ip):
            raise ValueError(COMO_DESTRAVAR)
        ews = LexmarkEWSClient(ip, timeout=20)
        form = preparar_formulario(ews)

        enviando = True
        _marcar(fase="envio", texto="Enviando. NÃO DESLIGUE a impressora nem este PC.")
        resposta = enviar(ews, form, local, lambda f, t: _marcar(percentual=int(f * 100 / t)))
        _marcar(fase="gravação", percentual=100, texto="Arquivo entregue. NÃO DESLIGUE a impressora.")
        resultado = acompanhar(ip, community, antes, copia, ticks, lambda t: _marcar(texto=t))
        if not resultado["ok"]:
            resultado["texto"] += f"\nResposta da impressora ao envio: {resposta}"
    except Exception as erro:
        aviso = "\nNão desligue ainda: veja o visor e, se estiver Pronto, leia a versão de novo." if enviando else ""
        resultado = {"ok": False, "texto": f"{erro}{aviso}"}
    finally:
        if pasta:
            shutil.rmtree(pasta, ignore_errors=True)
        _marcar(ativo=False, fase="fim", ok=resultado["ok"], texto=resultado["texto"])
