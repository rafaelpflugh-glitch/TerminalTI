"""
Coleta SOMENTE LEITURA da impressora de bancada, para alimentar o mapa.

- EWS : apenas GET, e só em páginas já conhecidas do dump. Páginas de reset,
        apagamento e afins ficam fora da lista.
- PJL : apenas INFO, sem abrir JOB.
- SNMP: apenas GETBULK.

O serial é conferido antes de qualquer coleta. O resultado contém valores reais
da impressora e por isso vai para Mapa_Coleta/, que é ignorada pelo Git.

Uso: python tools/coletar_mx611.py CANAL [CANAL...]   (ews, pjl, snmp)
"""

import json
import random
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from core import pjl_snmp_client as ber  # noqa: E402

IP_BANCADA = "192.168.14.134"
SERIAL_BANCADA = "701644HH03ND3"
DUMP_EWS = Path(r"C:\PrinterAssistant\coleta_printer\ews_dump")
SAIDA = RAIZ / "Mapa_Coleta"

# Nunca abrir, nem por GET.
EWS_PROIBIDO = re.compile(
    r"reset|erase|memwipe|restore|wip(e|ing)|remove|delete|langbar|logout|install|"
    r"code_update|import|export|autokey|vncviewer|setCertDef|applytemp|addsecutemp|ntpfilepost|/wiz/|postpf|posttest|exportfile",
    re.I,
)

PJL_INFO = ["ID", "CONFIG", "STATUS", "PAGECOUNT", "MEMORY", "FILESYS", "USTATUS", "VARIABLES"]
# A MIB-2 é lida em partes: a impressora não responde a certos trechos da
# HOST-RESOURCES (25) e um travamento ali não pode esconder a Printer-MIB (43).
SNMP_RAIZES = [f"1.3.6.1.2.1.{n}" for n in (1, 2, 4, 6, 7, 11, 25, 43)] + ["1.3.6.1.4.1.641", "1.3.6.1.4.1.2699"]
LIMITE_SNMP_SEG = 50


def conferir_serial() -> None:
    serial = ber.snmp_get(IP_BANCADA, "1.3.6.1.2.1.43.5.1.1.17.1")
    if not serial.startswith(SERIAL_BANCADA):
        raise SystemExit(f"Serial inesperado em {IP_BANCADA}: {serial!r}. Coleta cancelada.")


def coletar_ews() -> dict:
    caminhos = set()
    for arq in DUMP_EWS.glob("*.html"):
        html = arq.read_text(encoding="utf-8", errors="replace")
        for acao in re.findall(r'(?i)<form\b[^>]*action\s*=\s*["\']?(/[^"\'\s>]+)', html):
            acao = acao.split("?")[0]
            acao = acao.replace("/cgi-bin/postpf/cgi-bin/", "/cgi-bin/").replace("/cgi-bin/posttest/", "/cgi-bin/dynamic/")
            if not EWS_PROIBIDO.search(acao):
                caminhos.add(acao)

    def baixar(caminho):
        try:
            r = requests.get(f"http://{IP_BANCADA}{caminho}", timeout=12, allow_redirects=False)
            return caminho, {"status": r.status_code, "html": r.content.decode("utf-8", "replace")}
        except requests.RequestException as erro:
            return caminho, {"status": 0, "erro": type(erro).__name__}

    # Duas conexões por vez: o servidor web da impressora é modesto.
    with ThreadPoolExecutor(2) as pool:
        return dict(pool.map(baixar, sorted(caminhos)))


def coletar_pjl() -> dict:
    """Uma única conexão: a impressora ignora conexões seguidas na 9100."""
    saida = {}
    with socket.create_connection((IP_BANCADA, 9100), timeout=5) as s:
        s.sendall(b"\x1b%-12345X@PJL\r\n")
        for item in PJL_INFO:
            s.sendall(f"@PJL INFO {item}\r\n".encode("ascii"))
            s.settimeout(4.0)
            dados = bytearray()
            try:
                while True:
                    parte = s.recv(8192)
                    if not parte:
                        break
                    dados += parte
                    s.settimeout(1.0)
            except socket.timeout:
                pass
            saida[f"INFO {item}"] = dados.decode("cp1252", "replace").replace("\x0c", "").strip()
        s.sendall(b"\x1b%-12345X")
    return saida


def _oid_texto(raw: bytes) -> str:
    partes, n = [raw[0] // 40, raw[0] % 40], 0
    for b in raw[1:]:
        n = (n << 7) | (b & 0x7F)
        if not b & 0x80:
            partes.append(n)
            n = 0
    return ".".join(map(str, partes))


def _bulk(sock, oid: str, repeticoes: int = 20) -> list:
    vb = ber._ber_tlv(0x30, ber._ber_tlv(0x30, ber._ber_oid(oid) + b"\x05\x00"))
    req = random.randint(10000, 999999)
    pdu = ber._ber_tlv(0xA5, ber._ber_int(req) + ber._ber_int(0) + ber._ber_int(repeticoes) + vb)
    pacote = ber._ber_tlv(0x30, ber._ber_int(1) + ber._ber_str("public") + pdu)
    for tentativa in range(3):
        sock.sendto(pacote, (IP_BANCADA, 161))
        try:
            while True:
                resp = sock.recv(65535)
                _, corpo, _ = ber._parse_ber_tlv(resp, 0)
                i = 0
                _, _, i = ber._parse_ber_tlv(corpo, i)
                _, _, i = ber._parse_ber_tlv(corpo, i)
                _, p, _ = ber._parse_ber_tlv(corpo, i)
                _, rid, j = ber._parse_ber_tlv(p, 0)
                if ber._decode_ber_int(rid) == req:
                    break
        except socket.timeout:
            continue
        _, _, j = ber._parse_ber_tlv(p, j)
        _, _, j = ber._parse_ber_tlv(p, j)
        _, lista, _ = ber._parse_ber_tlv(p, j)
        itens, k = [], 0
        while k < len(lista):
            _, par, k = ber._parse_ber_tlv(lista, k)
            _, o, m = ber._parse_ber_tlv(par, 0)
            tag, val, _ = ber._parse_ber_tlv(par, m)
            itens.append((_oid_texto(o), tag, val))
        return itens
    raise TimeoutError(f"SNMP sem resposta depois de {oid}")


def coletar_snmp() -> dict:
    saida, completo = {}, {}
    fim = time.time() + LIMITE_SNMP_SEG
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(2.0)
        for raiz in SNMP_RAIZES:
            atual, completo[raiz] = raiz, False
            while time.time() < fim:
                try:
                    itens = _bulk(sock, atual)
                except TimeoutError as erro:
                    completo[raiz] = str(erro)
                    break
                dentro = [i for i in itens if i[0].startswith(raiz + ".") and i[1] != 0x82]
                novos = [i for i in dentro if i[0] not in saida]
                for oid, tag, val in novos:
                    texto = _oid_texto(val) if tag == 0x06 and val else ber._decode_ber_value(tag, val)
                    saida[oid] = {"tag": tag, "valor": texto}
                if len(dentro) < len(itens) or not novos:
                    completo[raiz] = True
                    break
                atual = novos[-1][0]
    return {"completo": completo, "oids": saida}


COLETORES = {"ews": coletar_ews, "pjl": coletar_pjl, "snmp": coletar_snmp}

if __name__ == "__main__":
    canais = sys.argv[1:] or list(COLETORES)
    conferir_serial()
    SAIDA.mkdir(exist_ok=True)
    for canal in canais:
        inicio = time.time()
        dados = COLETORES[canal]()
        (SAIDA / f"{canal}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{canal}: concluído em {time.time() - inicio:.1f}s")
