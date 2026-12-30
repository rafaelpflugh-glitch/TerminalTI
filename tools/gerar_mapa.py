"""
Gera data/mapa_mx611.json: tudo o que a MX611 expõe por EWS, UCF, PJL e SNMP.

O mapa guarda só a estrutura (nome, opções, limites, risco). Valores atuais da
impressora ficam de fora, porque o arquivo vai para o Git.

Fontes: Mapa_Coleta/ (tools/coletar_mx611.py), dump EWS e UCF do Printer
Assistant, e as MIBs públicas em Mapa_Coleta/mibs.

Uso: python tools/gerar_mapa.py
"""

import json
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

import acoes_documentadas as doc

RAIZ = Path(__file__).resolve().parent.parent
COLETA = RAIZ / "Mapa_Coleta"
DUMP_EWS = Path(r"C:\PrinterAssistant\coleta_printer\ews_dump")
UCF = Path(r"C:\PrinterAssistant\data\printers\192.168.14.134\config.ucf")
DESTINO = RAIZ / "data" / "mapa_mx611.json"

SENSIVEL = re.compile(r"passw|senha|secret|segredo|\bpin\b|credential|private.?key|community|comunidade", re.I)
LIM_TEXTO = 160
# Disparos que a tela pode executar: gasta papel? pede texto?
DISPAROS = {"LBEEP": (False, False), 'RDYMSG DISPLAY="texto"': (False, True), "LPRINTMENUS": (True, False),
            "LPRINTDIRECTORY": (True, False), "LPRINTPCLFONTS": (True, False), "LPRINTPSFONTS": (True, False),
            'LRUNFILE DEVICE=rom FILENAME="Demo Page.demo"': (True, False),
            'LRUNFILE DEVICE=rom FILENAME="PPDS Info.demo"': (True, False)}
PJL_VALIDADOS = {"LPRINTMENUS", "LBEEP", 'RDYMSG DISPLAY="texto"', "LPRINTPCLFONTS", "LPRINTPSFONTS",
                 'LRUNFILE DEVICE=rom FILENAME="Demo Page.demo"'}
EWS_VALIDADOS = {"0.system.16384"}      # alterados e conferidos na bancada


def limpar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto or "").strip(" :+\xa0")


def item(canal, chave, nome, grupo, **extra):
    base = {
        "id": f"{canal}:{chave}", "canal": canal, "chave": chave,
        "nome": limpar(nome)[:LIM_TEXTO] or chave, "grupo": limpar(grupo) or "Geral",
        "tipo": "texto", "acesso": "leitura e escrita", "risco": "baixo",
        "leitura": "não testada", "escrita": "não testada",
    }
    base.update({k: v for k, v in extra.items() if v not in (None, "", [], {})})
    if SENSIVEL.search(f"{chave} {nome}"):
        base["sensivel"] = True
    return base


# ------------------------------------------------------------------ EWS

class LeitorPagina(HTMLParser):
    """Extrai campos, rótulos, opções e limites de um formulário EWS Lexmark."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.titulo = ""
        self.h4 = ""
        self.forms = []          # (action, método)
        self.campos = []
        self.rotulos = {}        # for= -> texto
        self._buf = {}           # blocos de texto abertos: title, h4, label, option
        self._linha = ""         # texto da linha de tabela até aqui
        self._trecho = ""        # texto desde o campo anterior da mesma linha
        self._select = None
        self._ignorar = 0
        self._ultimo = None      # último campo, para anexar a dica que vem depois
        self._for = ""

    def handle_starttag(self, tag, attrs):
        if tag == "h4":
            self._buf[tag] = ""
        a = {k: (v or "") for k, v in attrs}
        if tag in ("script", "style"):
            self._ignorar += 1
        elif tag == "title":
            self._buf[tag] = ""
        elif tag == "form":
            self.forms.append((a.get("action", ""), a.get("method", "get").upper()))
        elif tag in ("tr", "h3", "h4", "p", "br", "hr"):
            self._linha, self._trecho, self._ultimo = "", "", None
        elif tag == "label":
            self._for, self._buf["label"] = a.get("for", ""), ""
        elif tag == "option" and self._select is not None:
            self._fechar_opcao()
            self._buf["option"] = ""
            self._select["opcoes"].append({"valor": a.get("value", ""), "texto": ""})
        elif tag in ("input", "select", "textarea"):
            self._campo(tag, a)

    def _campo(self, tag, a):
        nome, tipo = a.get("name", ""), a.get("type", "text").lower() if tag == "input" else tag
        if not self.forms or tipo in ("submit", "reset", "button", "image") or not nome or "csrf" in nome.lower():
            return
        c = {"name": nome, "id": a.get("id", ""), "tipo": tipo, "linha": limpar(self._trecho) or limpar(self._linha), "dica": "",
             "opcoes": [], "valor": a.get("value", ""), "maxlength": a.get("maxlength", ""),
             "js": a.get("onchange", ""), "secao": self.h4}
        self.campos.append(c)
        self._trecho = ""
        self._ultimo = c
        if tag == "select":
            self._select = c

    def _fechar_opcao(self):
        if "option" in self._buf and self._select and self._select["opcoes"]:
            self._select["opcoes"][-1]["texto"] = limpar(self._buf.pop("option"))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._ignorar = max(0, self._ignorar - 1)
        elif tag == "title":
            self.titulo = limpar(self._buf.pop("title", ""))
        elif tag == "h4":
            self.h4 = limpar(self._buf.pop("h4", ""))
        elif tag == "label":
            texto = limpar(self._buf.pop("label", ""))
            if texto:
                self.rotulos.setdefault(self._for, texto)
        elif tag == "option":
            self._fechar_opcao()
        elif tag == "select":
            self._fechar_opcao()
            self._select = None

    def handle_data(self, dado):
        if self._ignorar:
            return
        for k in self._buf:
            self._buf[k] += dado
        if self._select is None:
            self._linha += dado
            self._trecho += dado
            if self._ultimo is not None:
                self._ultimo["dica"] += dado


def sem_prefixo(nome: str) -> str:
    return re.sub(r"^\d+\.", "", nome)


def pagina_dinamica(acao: str) -> str:
    acao = acao.split("?")[0]
    acao = acao.replace("/cgi-bin/postpf/cgi-bin/", "/cgi-bin/").replace("/cgi-bin/posttest/", "/cgi-bin/dynamic/")
    return re.sub(r"^/cgi-bin/postpf/", "/cgi-bin/dynamicpf/pf/", acao)


def risco_pagina(caminho: str) -> str:
    if re.search(r"reset|erase|memwipe|restore|disk_|code_update", caminho, re.I):
        return "crítico"
    if re.search(r"/net/|/secure/|import|install|unifiedSolutions|vcc_", caminho, re.I):
        return "alto"
    return "baixo"


GRUPOS_EWS = [
    ("/secure/auth", "Segurança: autenticação"), ("/secure/cert", "Segurança: certificados"),
    ("/secure/wiz", "Segurança: assistente"), ("/secure", "Segurança e manutenção"),
    ("/net/", "Rede"), ("/paper/", "Papel"), ("papermenu", "Papel"), ("/shortcuts/", "Atalhos"),
    ("/fax", "Fax"), ("/ftpemail/", "E-mail e FTP"), ("scan", "Digitalização"), ("usb", "USB"),
    ("copy", "Cópia"), ("unifiedSolutions", "Aplicativos embarcados"), ("vcc_", "Aplicativos embarcados"),
    ("menu_", "Impressão"), ("pcl", "Impressão"), ("PPDS", "Impressão"),
]


def grupo_ews(caminho: str) -> str:
    return next((g for t, g in GRUPOS_EWS if t in caminho), "Configurações gerais")


def ler_dump(arq: Path) -> str:
    """O dump de julho gravou UTF-8 lido como Latin-1; desfaz a troca."""
    html = arq.read_text(encoding="utf-8", errors="replace")
    try:
        return html.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return html


def ler_ews() -> list:
    ao_vivo = {k: v["html"] for k, v in json.loads((COLETA / "ews.json").read_text(encoding="utf-8")).items()
               if v["status"] == 200}
    paginas = {}                                     # página -> (html, veio da bancada agora?)
    for arq in sorted(DUMP_EWS.glob("*.html")):
        html = ler_dump(arq)
        for acao in re.findall(r'(?i)<form\b[^>]*action\s*=\s*["\']?(/[^"\'\s>]+)', html):
            if "langbar" not in acao and "exportfile" not in acao:
                paginas.setdefault(pagina_dinamica(acao), (html, False))
    paginas.update({k: (h, True) for k, h in ao_vivo.items()})

    itens, por_chave = [], {}
    for caminho, (html, vivo) in sorted(paginas.items()):
        p = LeitorPagina()
        p.feed(html)
        p.close()
        acoes = [f for f in p.forms if pagina_dinamica(f[0]) == caminho] or p.forms
        if not acoes:
            continue
        envio = {"caminho": acoes[0][0], "metodo": acoes[0][1]}
        risco, grupo = risco_pagina(caminho), grupo_ews(caminho)
        titulo = p.titulo if p.titulo not in ("", "Configurações") else (p.h4 or p.titulo)
        vistos = {}
        for c in p.campos:
            if c["name"] in vistos:                  # hidden 0 + checkbox 1, ou grupo de radio
                ant = vistos[c["name"]]
                if c["tipo"] == "checkbox":
                    ant["tipo"] = "sim/não"
                    ant.pop("oculto", None)
                elif c["tipo"] == "radio":
                    ant.setdefault("opcoes", []).append({"valor": c["valor"], "texto": limpar(c["dica"])[:60]})
                rot = p.rotulos.get(c["id"])
                if rot and ant["nome"] == ant["chave"].split("#")[-1]:
                    ant["nome"] = rot
                continue
            rotulo = (p.rotulos.get(c["name"]) or p.rotulos.get(c["id"]) or p.rotulos.get(sem_prefixo(c["name"]))
                      or c["linha"][-LIM_TEXTO:] or c["name"])
            universal = re.fullmatch(r"\d\.system\.\d+", c["name"])
            chave = c["name"] if universal else f"{caminho.rsplit('/', 1)[-1]}#{c['name']}"
            if chave in por_chave:                   # mesmo parâmetro em outra página
                por_chave[chave]["paginas"].append(caminho)
                continue
            tipo = {"select": "lista", "checkbox": "sim/não", "radio": "lista", "password": "senha",
                    "file": "arquivo", "hidden": "oculto", "textarea": "texto"}.get(c["tipo"], "texto")
            faixa = re.search(r"checkInput\([^,]+,\s*(-?\d+),\s*(-?\d+)", c["js"])
            if faixa:
                tipo = "número"
            novo = item(
                "EWS", chave, rotulo, grupo, tipo=tipo,
                campo=c["name"], pagina_titulo=titulo, secao=c["secao"], envio=envio, risco=risco,
                minimo=int(faixa[1]) if faixa else None, maximo=int(faixa[2]) if faixa else None,
                dica=limpar(c["dica"])[:LIM_TEXTO] if tipo == "número" else None,
                leitura="confirmada" if vivo else "cópia de julho",
            )
            novo["paginas"] = [caminho]
            if chave in EWS_VALIDADOS:
                novo["escrita"] = "validada"
            if tipo == "oculto":
                novo["oculto"] = True
            if tipo == "senha":
                novo["sensivel"] = True
            if c["tipo"] == "radio":
                novo["opcoes"] = [{"valor": c["valor"], "texto": limpar(c["dica"])[:60]}]
            elif c["opcoes"]:
                novo["opcoes"] = c["opcoes"]
            vistos[c["name"]] = por_chave[chave] = novo
            itens.append(novo)
        if not p.campos:                             # página que é só um botão
            itens.append(item("EWS", caminho.rsplit("/", 1)[-1], titulo, grupo, tipo="ação", acesso="escrita",
                              risco=risco, envio=envio, paginas=[caminho],
                              leitura="confirmada" if vivo else "cópia de julho"))
    for caminho, nome in doc.EWS_CONSULTAS:
        itens.append(item("EWS", caminho.rsplit("/", 1)[-1] + "#página", nome, "Relatórios e consultas", tipo="consulta",
                          acesso="leitura", escrita="não se aplica", paginas=[caminho]))
    for i in itens:
        if i["tipo"] == "oculto":
            i["acesso"] = "interno"
    return itens


# ------------------------------------------------------------------ UCF

def ler_ucf() -> list:
    itens = {}
    for linha in UCF.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^([A-Za-z][\w.\-]*)\s+(.*)$", linha.strip())
        if not m:
            continue
        chave, valor = m[1], m[2].strip()
        indexado = re.match(r'^(\d+)\s+(".*"|\S+)$', valor)
        if indexado:
            chave, valor = f"{chave} {indexado[1]}", indexado[2]
        valor = valor.strip('"')
        tipo = "sim/não" if valor.lower() in ("true", "false") else "número" if re.fullmatch(r"-?\d+", valor) else "texto"
        prefixo = ".".join(chave.split(".")[:2]) if chave.startswith("mfp.") else re.split(r"[.\s\d]", chave)[0]
        rede = re.match(r"IP|ports|HTTP|LPD|SNMP|nvVNC|mfp\.(security|network|auth)", chave)
        itens[chave] = item("UCF", chave, chave, prefixo if "." in chave or " " in chave else "Rede e sistema",
                            tipo=tipo, risco="alto" if rede else "baixo", leitura="cópia de julho",
                            escrita="validada" if chave == "mfp.scanner.scannerDisabled" else "não testada")
    return list(itens.values())


# ------------------------------------------------------------------ PJL

ACOES_PJL = [
    ("RDYMSG DISPLAY=\"texto\"", "Escreve uma mensagem no visor", "baixo"),
    ("INITIALIZE", "Volta as variáveis PJL ao padrão de fábrica", "alto"),
    ("RESET", "Volta o ambiente do trabalho atual ao padrão", "baixo"),
    ("LPRINTMENUS", "Imprime a página de configurações de menu", "baixo"),
    ("LPRINTTESTPAGE", "Página de teste (na MX611, sai a página de menus)", "baixo"),
    ("LPRINTDIRECTORY", "Imprime o diretório interno", "baixo"),
    ("LPRINTPCLFONTS", "Imprime a lista de fontes PCL", "baixo"),
    ("LPRINTPSFONTS", "Imprime a lista de fontes PostScript", "baixo"),
    ("LPRINTDIAG1TEST", "Página de diagnóstico 1", "médio"),
    ("LPRINTDIAG2TEST", "Página de diagnóstico 2", "médio"),
    ("LPRINTDIAG3TEST", "Página de diagnóstico 3", "médio"),
]


def grupo_pjl(v: str) -> str:
    if "FAX" in v:
        return "Fax"
    if re.search(r"TRAY|PAPER|MEDIA|WEIGHT|TEXTURE|LOADING|ENVELOPE|FEEDER|CUSTOMTYPE|SIZE", v):
        return "Papel"
    if re.search(r"HOLD|HELD|JOB|QTY|COPIES|REPRINT", v):
        return "Trabalhos"
    if re.search(r"POWER|HIBERNATE|ECOMODE|QUIET|IDLE", v):
        return "Energia"
    return "PCL e PostScript" if v.startswith("LPARM") else "Impressão"


def ler_pjl() -> list:
    dados = json.loads((COLETA / "pjl.json").read_text(encoding="utf-8"))
    itens = [item("PJL", c, c, "Consultas", tipo="consulta", acesso="leitura", escrita="não se aplica",
                  comando=f"@PJL {c}", leitura="confirmada" if v else "sem resposta") for c, v in dados.items()]
    for m in re.finditer(r"(?m)^(\S[^=\n]*)=(.*?) ?\[(\d+) ([A-Z ]+)\]((?:\r?\n[ \t]+.*)*)", dados["INFO VARIABLES"]):
        var, forma = m[1].strip(), m[4]
        ops = [o.strip() for o in m[5].splitlines() if o.strip()]
        so_leitura = "READONLY" in forma
        faixa = forma.startswith("RANGE") and len(ops) == 2
        itens.append(item(
            "PJL", var, var, grupo_pjl(var),
            tipo="número" if faixa else "lista" if forma.startswith("ENUM") else "texto",
            opcoes=None if faixa or not ops else [{"valor": o, "texto": o} for o in ops],
            minimo=ops[0] if faixa else None, maximo=ops[1] if faixa else None,
            acesso="leitura" if so_leitura else "leitura e escrita",
            escrita="não se aplica" if so_leitura else "não testada",
            comando=f"@PJL INQUIRE {var}" if so_leitura else f"@PJL DEFAULT {var}=valor",
            risco="alto" if var in ("PASSWORD", "CPLOCK", "LRESET", "LDOWNLOADTARGET") else "baixo",
            leitura="confirmada"))
    itens += [item("PJL", c, n, "Ações", tipo="ação", acesso="escrita", risco=r, leitura="não se aplica",
                   comando=f"@PJL {c}", escrita="não testada")
              for c, n, r in ACOES_PJL]
    for comando, nome, grupo, risco, obs in doc.PJL:
        consulta = grupo == "Consultas"
        itens.append(item("PJL", comando.split(" DEVICE=flash")[0], nome, grupo, tipo="consulta" if consulta else "ação",
                          acesso="leitura" if consulta else "escrita", risco=risco, comando=f"@PJL {comando}",
                          leitura="não testada" if consulta else "não se aplica",
                          escrita="não se aplica" if consulta else "não testada", dica=obs, fonte=doc.FONTE_PLI))
    for i in itens:
        if i["chave"] in DISPAROS:
            i["disparo"] = dict(zip(("papel", "texto"), DISPAROS[i["chave"]]))
        if i["chave"] in PJL_VALIDADOS:
            i["escrita"] = "validada"
    return itens


# ------------------------------------------------------------------ SNMP

RAIZES_MIB = {"iso": "1", "enterprises": "1.3.6.1.4.1", "mib-2": "1.3.6.1.2.1", "printmib": "1.3.6.1.2.1.43",
              "lexmark": "1.3.6.1.4.1.641", "internet": "1.3.6.1", "snmpV2": "1.3.6.1.6", "transmission": "1.3.6.1.2.1.10"}


def ler_mibs() -> dict:
    texto = "\n".join(a.read_text(encoding="utf-8", errors="replace") for a in sorted((COLETA / "mibs").iterdir()))
    texto = re.sub(r'--[^\n]*', "", re.sub(r'"[^"]*"', '""', texto))
    enums = {m[1]: m[2] for m in re.finditer(
        r"(\w+)\s*::=\s*TEXTUAL-CONVENTION\b(?:(?!::=).)*?SYNTAX\s+INTEGER\s*\{(.*?)\}", texto, re.S)}
    nos, pais = {}, dict(RAIZES_MIB)
    pend = {}
    for m in re.finditer(r"(?m)^[ \t]*([a-z][\w-]*)\s+(OBJECT IDENTIFIER|OBJECT-TYPE)\b((?:(?!::=).)*?)::=\s*\{\s*([\w-]+)\s+(\d+)\s*\}",
                         texto, re.S):
        pend[m[1]] = (m[4], m[5], m[2], m[3])
    mudou = True
    while mudou:
        mudou = False
        for nome, (pai, n, classe, corpo) in list(pend.items()):
            if pai in pais:
                pais[nome] = f"{pais[pai]}.{n}"
                if classe == "OBJECT-TYPE":
                    sint = re.search(r"SYNTAX\s+([\w-]+)\s*(?:\{(.*?)\})?", corpo, re.S)
                    acesso = re.search(r"ACCESS\s+([\w-]+)", corpo)
                    lista = (sint[2] if sint and sint[2] else enums.get(sint[1] if sint else "", "")) or ""
                    nos[pais[nome]] = {
                        "nome": nome, "pai": pai, "acesso": acesso[1] if acesso else "",
                        "opcoes": [{"valor": v, "texto": t} for t, v in re.findall(r"([\w-]+)\s*\(\s*(-?\d+)\s*\)", lista)],
                    }
                del pend[nome]
                mudou = True
    return nos


# Conexões, rotas e vizinhos: mudam a cada instante e expõem IPs da rede.
OID_VOLATIL = re.compile(r"1\.3\.6\.1\.2\.1\.(3|4\.2[0-9]|4\.3[0-9]|6\.13|6\.19|6\.20|7\.5|7\.7)\.")

GRUPOS_OID = [("1.3.6.1.2.1.43", "Printer-MIB"), ("1.3.6.1.4.1.641.6.3", "Lexmark: inventário"),
              ("1.3.6.1.4.1.641.6", "Lexmark: dispositivo e estatísticas"), ("1.3.6.1.4.1.641", "Lexmark: rede e sistema"),
              ("1.3.6.1.2.1.25", "Host"), ("1.3.6.1.4.1.2699", "Porta de impressão"), ("1.3.6.1.2.1", "Rede padrão")]


def ler_snmp() -> list:
    oids = json.loads((COLETA / "snmp.json").read_text(encoding="utf-8"))["oids"]
    mibs, grupos = ler_mibs(), {}
    for oid, d in oids.items():
        if OID_VOLATIL.match(oid):
            continue
        partes = oid.split(".")
        base = next((".".join(partes[:n]) for n in range(len(partes), 6, -1) if ".".join(partes[:n]) in mibs), None)
        if base is None:
            # Sem MIB: em tabela a coluna vem depois de um ".1." e o resto é índice.
            base = oid[:-2] if oid.endswith(".0") else ".".join(partes[:-1])
        g = grupos.setdefault(base, {"inst": 0, "tag": d["tag"], "ex": oid})
        g["inst"] += 1
    itens = []
    for oid, g in grupos.items():
        mib = mibs.get(oid, {})
        grava = mib.get("acesso") == "read-write"
        nome = mib.get("nome", oid)
        reset = nome == "prtGeneralReset"
        itens.append(item(
            "SNMP", oid, nome, next((n for p, n in GRUPOS_OID if oid.startswith(p)), "Outros"),
            tipo="lista" if mib.get("opcoes") else {2: "número", 4: "texto", 6: "OID", 64: "endereço"}.get(g["tag"], "número"),
            opcoes=mib.get("opcoes"), instancias=g["inst"], exemplo_oid=g["ex"],
            acesso="leitura e escrita" if grava else "leitura" if mib else "leitura (escrita desconhecida)",
            escrita="não testada" if grava else "não se aplica" if mib else "desconhecida",
            risco="crítico" if reset else "alto" if grava else "baixo", leitura="confirmada",
            dica="powerCycleReset(4) pode substituir o desligar e ligar; resetToFactoryDefaults(6) apaga ajustes." if reset else None))
    return itens


# ------------------------------------------------------------------ Painel físico

PAINEL = [
    ("Redefinir contador do kit de manutenção do ADF", "Redef. contador kit de manut. ADF > Definir rolo separador e escolher contador conj", None),
    ("Redefinir contador de manutenção", "Redefinir contador de manutenção > confirmar", None),
    ("Restaurar definições da impressora", "Restaurar padrões de fábrica > Rest. definições > Reset Printer Settings > Sim", "restore_factory_settings.html#option"),
    ("Restaurar definições de rede", "Restaurar padrões de fábrica > Rest. definições > Reset Network Settings > Sim", "restore_factory_settings.html#option"),
    ("Restaurar apps", "Restaurar padrões de fábrica > Rest. definições > Reset Apps > Sim", "restore_factory_settings.html#option"),
    ("Apagar memória da impressora", "Restaurar padrões de fábrica > Apag mem impressora > Sim", "erase_printer_memory.html#confirm"),
    ("Apagar fora de serviço", "Restaurar padrões de fábrica > Apag fora de serviço > Apagar memória > Sim", "memwipe.html#option_css"),
]


def ler_painel() -> list:
    itens = [item("PAINEL", f"reset-{n}", nome, "Menu de Configuração (2+6)", tipo="ação", acesso="físico", risco="crítico",
                  leitura="não se aplica", escrita="feita no painel", passos=passos,
                  equivalente=f"EWS:{eq}" if eq else None) for n, (nome, passos, eq) in enumerate(PAINEL, 1)]
    itens.append(item("PAINEL", "energia", "Desligar e ligar", "Energia", tipo="ação", acesso="físico", risco="médio",
                      leitura="não se aplica", escrita="feita no painel",
                      equivalente="SNMP:1.3.6.1.2.1.43.5.1.1.3"))
    itens.append(item("PAINEL", "menu-2-6", "Entrar no Menu de Configuração", "Energia", tipo="ação", acesso="físico",
                      risco="médio", leitura="não se aplica", escrita="feita no painel",
                      passos="Ligar a impressora segurando as teclas 2 e 6"))
    comum = {"tipo": "ação", "acesso": "físico", "leitura": "não se aplica", "escrita": "feita no painel",
             "fonte": doc.FONTE_7016}
    itens += [item("PAINEL", chave, nome, "Entradas especiais", risco=risco, passos=passos, **comum)
              for chave, nome, risco, passos in doc.ENTRADAS]
    itens += [item("PAINEL", f"menu: {caminho}", nome, "Relatórios e guias do painel", passos=f"Menu > {caminho}", dica=obs, **comum)
              for caminho, nome, obs in doc.RELATORIOS_PAINEL]
    for prefixo, grupo, lista in (("diag", "Menu de Diagnóstico (3+6)", doc.DIAGNOSTICO),
                                  ("config", "Menu de Configuração (2+6)", doc.CONFIGURACAO)):
        itens += [item("PAINEL", f"{prefixo}: {caminho}", nome, grupo, risco=risco, passos=caminho, **comum)
                  for caminho, nome, risco in lista]
    itens += [item("PAINEL", f"se: {caminho}", nome, "Menu de serviço web (/se)", risco=risco,
                   passos=f"Abrir http://IP/se no navegador > {caminho}",
                   **{**comum, "acesso": "navegador", "escrita": "não testada"}) for caminho, nome, risco in doc.SERVICO_WEB]
    return itens


def gerar() -> dict:
    itens = ler_ews() + ler_ucf() + ler_pjl() + ler_snmp() + ler_painel()
    ids = Counter(i["id"] for i in itens)
    repetidos = [k for k, n in ids.items() if n > 1]
    if repetidos:
        raise SystemExit(f"IDs repetidos no mapa: {repetidos[:10]}")
    sem_alvo = [i["id"] for i in itens if i.get("equivalente") and i["equivalente"] not in ids]
    if sem_alvo:
        raise SystemExit(f"Equivalente inexistente em: {sem_alvo}")
    return {"modelo": "Lexmark MX611dhe", "firmware": "NH7.SB.N022", "versao": 1,
            "totais": dict(Counter(i["canal"] for i in itens)), "itens": itens}


if __name__ == "__main__":
    mapa = gerar()
    DESTINO.parent.mkdir(exist_ok=True)
    corpo = ",\n".join(json.dumps(i, ensure_ascii=False) for i in mapa.pop("itens"))
    DESTINO.write_text(json.dumps(mapa, ensure_ascii=False)[:-1] + ', "itens": [\n' + corpo + "\n]}\n",
                       encoding="utf-8", newline="\n")
    print(mapa["totais"], f"{DESTINO.stat().st_size / 1024:.0f} KB")
