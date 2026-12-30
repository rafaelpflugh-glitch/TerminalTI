"""Resets: envio igual ao formulário da MX611 e resultado sem falsa confirmação. Nada vai à rede."""

from contextlib import ExitStack
import re
import time
import unittest
from unittest import mock

import requests

from core import agent as ag
from core import andamento
from core import ews_client as ec
from core import pjl_snmp_client as pjl
from core import safe_tools as st

SEGURO = "/cgi-bin/dynamic/printer/config/secure/"
MEMWIPE = """<FORM ACTION="/cgi-bin/posttest/printer/config/secure/memwipe.html" METHOD="post"><TABLE>
<TR><TD WIDTH=250><B>Status:</B></TD>
    <TD>Tue 2026-07-14 12:34:36 STD</TD></TR>
<TR><TD WIDTH=250><B>Disco:</B></TD><TD>Tue 2026-07-14 16:18:19 STD</TD></TR>
<INPUT TYPE="checkbox" NAME="option_css" VALUE="ENABLED" checked="checked">
<INPUT TYPE="checkbox" NAME="option_pdw" VALUE="ENABLED" checked="checked">
<SELECT NAME="option_pdw_type"><OPTION SELECTED VALUE="SINGLE">x</OPTION></SELECT>
<input type="checkbox" name="confirm" value="confirm" /></FORM>"""
FABRICA = f"""<form action="{SEGURO}restore_factory_settings.html" method="post"><select name="option">
<option value="base">a</option><option value="network">b</option><option value="les">c</option></select></form>"""
MEMORIA = f"""<form action="{SEGURO}erase_printer_memory.html" method="post">
<input type="checkbox" name="confirm" value="confirm" /></form>"""
LOGIN = '<form id="login_form"><input type="password" name="pin"></form>'


def resposta(html, url="http://10.0.0.9/x", status=200):
    r = requests.Response()
    r._content, r.status_code, r.url = html.encode(), status, url
    return r


class Envio(unittest.TestCase):
    def cliente(self, pagina, post=None):
        c = ec.LexmarkEWSClient("10.0.0.9")
        c.session = mock.Mock()
        c.session.get.return_value = resposta(pagina)
        c.session.post.side_effect = [resposta("ok") if post is None else post]
        return c

    def test_wipe_usa_o_endereco_certo_e_nunca_o_disco(self):
        c = self.cliente(MEMWIPE)
        c.apagar_fora_de_servico_wipe()
        (url,), kw = c.session.post.call_args
        self.assertEqual(url, "http://10.0.0.9/cgi-bin/posttest/printer/config/secure/memwipe.html")
        self.assertEqual(kw["data"], {"option_css": "ENABLED", "option_pdw_type": "SINGLE", "confirm": "confirm"})
        self.assertEqual(c.ler_data_apagamento(), "Tue 2026-07-14 12:34:36 STD")

    def test_contador_de_manutencao(self):
        def trava_no_fim():
            yield b"Printer Serial Number:   701644HH03ND3\n  stat 0, N NVMAIN"
            yield b"TCT=10"
            yield b"84.\n"
            raise requests.exceptions.ConnectionError("o resto não pode ser lido")

        def abrir(partes):
            c = self.cliente("índice")
            fluxo = mock.MagicMock()
            fluxo.__enter__.return_value.iter_content.return_value = partes
            c.session.get.side_effect = [resposta("índice"), fluxo]
            return c

        c = abrir(trava_no_fim())
        self.assertEqual(c.ler_contador_manutencao(), {"valor": 1084, "serial": "701644HH03ND3"})
        with self.assertRaises(ec.EWSClientError):
            abrir([b"outro modelo"]).ler_contador_manutencao()

    def test_demais_resets(self):
        for pagina, acao, dados in (
            (FABRICA, lambda c: c.restaurar_padroes_fabrica("les"), {"option": "les"}),
            (MEMORIA, lambda c: c.apagar_memoria_nvram(), {"confirm": "confirm"}),
        ):
            c = self.cliente(pagina)
            acao(c)
            self.assertEqual(c.session.post.call_args.kwargs["data"], dados)

    def test_nao_envia_com_login_ou_formulario_diferente(self):
        for pagina in (LOGIN, "<p>sem formulário</p>", MEMORIA, FABRICA.replace('"network"', '"outro"')):
            c = self.cliente(pagina)
            with self.assertRaises(ec.EWSClientError):
                c.restaurar_padroes_fabrica("network")
            c.session.post.assert_not_called()

    def test_respostas_ao_envio(self):
        for erro in (requests.exceptions.ConnectionError(), requests.exceptions.ReadTimeout()):
            c = self.cliente(MEMORIA, erro)
            self.assertEqual(c.apagar_memoria_nvram()["status_code"], "sem resposta")
            c.session.post.assert_called_once()
        for ruim in (requests.exceptions.ConnectTimeout(), resposta(LOGIN), resposta("x", status=500)):
            with self.assertRaises(ec.EWSClientError):
                self.cliente(MEMORIA, ruim).apagar_memoria_nvram()


class Resultado(unittest.TestCase):
    def rodar(self, uptimes, acao=st.critico_apagar_nvram, seriais=("A-1-0", "A-2-0"), datas=(), novo_ip=""):
        relogio, tempos, series = [0.0], list(uptimes), list(seriais)

        def snmp(_ip, oid, *_a, **_k):
            if oid == st.OID_SERIAL:
                return series.pop(0)
            valor = tempos.pop(0) if len(tempos) > 1 else tempos[0]
            return "N/D" if valor is None else pjl._decode_ber_value(0x43, int(valor).to_bytes(4, "big"))

        with ExitStack() as p:
            ews = p.enter_context(mock.patch.object(st, "LexmarkEWSClient")).return_value
            for metodo in ("apagar_memoria_nvram", "apagar_fora_de_servico_wipe"):
                getattr(ews, metodo).return_value = {"status_code": "200"}
            ews.ler_data_apagamento.side_effect = list(datas)
            p.enter_context(mock.patch.object(st, "_snmp_seguro", snmp))
            p.enter_context(mock.patch.object(st, "_procurar_serial", lambda *_: novo_ip))
            p.enter_context(mock.patch.object(st, "_esperar_pronta", lambda *_: "Pronto"))
            p.enter_context(mock.patch.object(st.time, "sleep", lambda s: relogio.__setitem__(0, relogio[0] + s)))
            p.enter_context(mock.patch.object(st.time, "monotonic", lambda: relogio[0]))
            return acao("10.0.0.9")

    def test_estados(self):
        for uptimes, seriais, estado, ok in (
            ([9000, 9300, None, None, None, None, 500], ("A", "A"), "reiniciou", True),
            ([9000, None, None, None, 500], ("A", "B"), "outra", False),
            ([9000, 9300, None], ("A", "A"), "sumiu", False),
            ([9000, None, 9600, 9900], ("A", "A"), "sem_reinicio", False),
            ([None], ("N/D", "N/D"), "sem_snmp", False),
        ):
            r = self.rodar(uptimes, seriais=seriais)
            self.assertEqual((r["estado"], r["ok"], r["confirmado"]), (estado, ok, None))
            self.assertEqual("concluído" in r["resumo"], ok)
        r = self.rodar([9000, None], novo_ip="10.0.0.50")
        self.assertEqual((r["estado"], r["ok"], r["novo_ip"]), ("mudou_ip", True, "10.0.0.50"))

    def test_procura_pelo_serial_e_espera_o_visor(self):
        with mock.patch.object(st, "_snmp_seguro", lambda ip, *_a, **_k: "A-9-0" if ip == "10.0.0.77" else "N/D"):
            self.assertEqual(st._procurar_serial("10.0.0.9", "public", "A"), "10.0.0.77")
            self.assertEqual(st._procurar_serial("10.0.0.9", "public", "B"), "")
        with mock.patch.object(st, "_snmp_seguro", side_effect=["", "N/D", "Ocupada .", "Pronto ."]), \
                mock.patch.object(st.time, "sleep"):
            self.assertEqual(st._esperar_pronta("10.0.0.9", "public"), "Pronto")

    def test_wipe_so_confirma_com_data_nova(self):
        volta = [9000, None, None, None, 500]
        r = self.rodar(volta, st.critico_wipe_fora_de_servico, datas=("julho", "dezembro"))
        self.assertTrue(r["confirmado"])
        r = self.rodar(volta, st.critico_wipe_fora_de_servico, datas=("julho", "julho"))
        self.assertIsNone(r["confirmado"])


class Pedido(unittest.TestCase):
    def setUp(self):
        self.agente = ag.TerminalTIAgent()
        alvo = mock.patch.object(ag, "identificar_alvo_rapido", return_value={"modelo": "X", "serial": "1"})
        alvo.start()
        self.addCleanup(alvo.stop)
        rede = mock.patch.object(ag, "LexmarkEWSClient", side_effect=OSError)
        rede.start()
        self.addCleanup(rede.stop)

    def pedir(self, texto):
        return self.agente.processar_comando(texto, ip_padrao="10.0.0.9", community="grupo")

    def test_escopo_por_palavra_inteira(self):
        for texto, escopo in (
            ("restaurar padroes de fabrica", "base"),
            ("restaurar padrões de fábrica do equipamento", "base"),
            ("restaurar padrões de fábrica daqueles", "base"),
            ("restaurar padroes de fabrica rede", "network"),
            ("restaurar padrões de fábrica dos apps", "les"),
        ):
            kw = self.pedir(texto).confirmacao_pendente.kwargs
            self.assertEqual((kw["escopo"], kw["community"]), (escopo, "grupo"), texto)

    def test_aviso_de_ip_fixo(self):
        for ucf, texto in ((b"IPDHCPENABLE TRUE\n", "automático"), (b"IPDHCPENABLE FALSE\n", "FIXO"), (b"", "Não deu para ler")):
            with mock.patch.object(ag, "LexmarkEWSClient") as ews:
                ews.return_value.exportar_configuracao_ucf.return_value = ucf
                riscos = self.pedir("restaurar padroes de fabrica rede").confirmacao_pendente.riscos
            self.assertIn(texto, riscos[1])

    def test_botoes_da_zona_critica(self):
        html = (ag.ROOT_DIR / "web_ui" / "static" / "index.html").read_text(encoding="utf-8")
        pedidos = [self.pedir(c).confirmacao_pendente for c in re.findall(r'crit-btn" data-cmd="([^"]+)"', html)]
        self.assertFalse(any(p.pede_pin for p in pedidos))
        self.assertTrue(self.agente.preparar_pjl_critico("LRESET", "10.0.0.9").confirmacao_pendente.pede_pin)
        self.assertEqual([(p.tool, p.kwargs.get("escopo")) for p in pedidos], [
            ("critico_restaurar_fabrica", "base"), ("critico_restaurar_fabrica", "network"),
            ("critico_restaurar_fabrica", "les"), ("critico_apagar_nvram", None), ("critico_wipe_fora_de_servico", None)])

    def test_formatar_disco_nao_vira_outro_reset(self):
        self.assertIsNone(self.pedir("formatar disco").confirmacao_pendente)

    def test_confirmacao_vale_uma_vez(self):
        token = self.pedir("wipe fora de servico").confirmacao_pendente.token
        acao = mock.Mock(return_value={"ok": True, "resumo": "acabou"})
        with mock.patch.dict(ag.CRITICAL_TOOL_REGISTRY, critico_wipe_fora_de_servico=acao):
            self.assertTrue(self.pedir(f"CONFIRMAR {token}").ok)
            self.assertFalse(self.pedir(f"CONFIRMAR {token}").ok)
            fim = time.monotonic() + 5
            while andamento.estado()["ativo"] and time.monotonic() < fim:
                time.sleep(0.01)
        acao.assert_called_once_with(ip="10.0.0.9", community="grupo")
        e = andamento.estado()
        self.assertEqual((e["tipo"], e["fase"], e["ok"], e["texto"]), ("reset", "fim", True, "acabou"))


if __name__ == "__main__":
    unittest.main()
