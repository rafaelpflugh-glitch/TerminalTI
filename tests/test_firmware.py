"""Firmware: regras de versão e envio completo contra uma impressora simulada em 127.0.0.1."""

from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

from core import agent as ag
from core import andamento
from core import firmware as fw
from core.ews_client import LexmarkEWSClient
from web_ui import server as web

FORM = """<FORM NAME="codeupdate" ACTION="/cgi-bin/postpf/cgi-bin/dynamicpf/pf/config/gen/code_update.html"
 enctype="multipart/form-data" METHOD="post"><INPUT type="file" NAME="code_update"></FORM>"""


def inst(codigo):
    return {**fw.ler_codigo(codigo), "serial": "S1", "modelo": "Lexmark MX511dhe"}


def criar(pasta, codigo, nome=None, fim=fw.FIM_PJL):
    p = Path(pasta) / (nome or f"{codigo}.fls")
    cab = fw.FIM_PJL + f'@PJL \n@PJL COMMENT NETFLASH ID="x" RIP="{codigo}" DATE="20161121" \n'.encode()
    p.write_bytes(cab + bytes(range(256)) * 41000 + fim)
    return p


class Impressora:
    """Guarda a versão, recebe o POST e reinicia conforme o modo."""

    def __init__(self, codigo, modo="grava"):
        self.codigo, self.modo, self.serial = codigo, modo, "S1"
        self.pagina, self.recebido, self.posts = FORM, None, 0
        self.solta = threading.Event()
        self.fora_ate, self.ligada = 0.0, time.monotonic() - 9000
        imp = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def responder(self, texto, status=200):
                self.send_response(status)
                self.send_header("Content-Length", str(len(texto)))
                self.end_headers()
                self.wfile.write(texto.encode())

            def do_GET(self):
                self.responder(imp.pagina)

            def do_POST(self):
                imp.posts += 1
                total = int(self.headers["Content-Length"])
                if imp.modo == "cai_no_meio":
                    self.rfile.read(100000)
                    self.connection.close()
                    return
                if imp.modo == "para_de_ler":
                    self.rfile.read(100000)
                    imp.solta.wait(8)
                    self.close_connection = True
                    return
                corpo = self.rfile.read(total)
                if imp.modo == "recusa":
                    return self.responder("erro", 500)
                msg = BytesParser().parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + corpo)
                parte = msg.get_payload()[0]
                imp.campo = parte.get_param("name", header="content-disposition")
                imp.recebido = parte.get_payload(decode=True)
                imp.reiniciar()
                if imp.modo == "muda":
                    self.connection.close()
                else:
                    self.responder("<html>File Transfer Complete</html>")

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.handle_error = lambda *a: None
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def reiniciar(self):
        if self.modo == "ignora":
            return
        self.fora_ate = self.ligada = time.monotonic() + 0.25
        if self.modo != "volta_igual":
            self.codigo = fw.ler_codigo(self.recebido[:400].decode("latin1"))["codigo"]
        if self.modo == "outra":
            self.serial = "S2"

    def snmp(self, ip, oid, comunidade="public", timeout=3.0):
        if time.monotonic() < self.fora_ate:
            raise TimeoutError
        if oid == fw.OID_DESCRICAO:
            return f"Lexmark MX511dhe {self.serial} {self.codigo}"
        if oid == fw.OID_UPTIME:
            return f"0h 0m ({int((time.monotonic() - self.ligada) * 100)} ticks)"
        raise TimeoutError

    def cliente(self, ip, timeout=20):
        c = LexmarkEWSClient(ip, timeout=timeout)
        c.base_url = f"http://127.0.0.1:{self.http.server_port}"
        return c


class Regras(unittest.TestCase):
    def test_bloqueios_e_sentido(self):
        casos = [
            ("LW70.SB4.P022", "LW63.SB4.P638", "voltar", False),
            ("LW63.SB4.P638", "LW73.SB4.P034", "atualizar", False),
            ("LW63.SB4.P640", "LW63.SB4.P638", "voltar", False),
            ("LW63.SB4.P638", "LW63.SB4.P638", "regravar", False),
            ("LW70.SB4.P022", "LW63.SB7.P638", "voltar", True),
            ("LW90.SB4.P231", "LW73.SB4.P034", "voltar", True),
            ("LW80.SB4.P100", "LW90.SB4.P231", "atualizar", False),
            ("LW63.SB7.P638", "LW40.SB7.P439", "voltar", True),
            ("LW63.SB7.P638", "LW41.SB7.P454", "voltar", False),
            ("LW41.SB7.P454", "LW40.SB7.P439", "voltar", False),
        ]
        for de, para, sentido, bloqueia in casos:
            r = fw.avaliar(inst(de), fw.ler_codigo(para))
            self.assertEqual((r["sentido"], bool(r["bloqueio"])), (sentido, bloqueia), (de, para))

    def test_arquivo_pelo_conteudo(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(fw.ler_arquivo(criar(d, "LW63.SB7.P638", "LW63.SB4.P638.fls"))["familia"], "LW.SB7")
            with self.assertRaisesRegex(ValueError, "incompleto"):
                fw.ler_arquivo(criar(d, "LW63.SB4.P638", "cortado.fls", fim=b""))
            app = Path(d) / "app.fls"
            app.write_bytes(b"PK" + b"0" * 1000)
            with self.assertRaisesRegex(ValueError, "não é um firmware"):
                fw.ler_arquivo(app)
            criar(d, "LW73.SB4.P034")
            criar(d, "LW63.SB4.P638")
            lista = fw.listar_para(inst("LW70.SB4.P022"), Path(d))
            self.assertEqual([(a["codigo"], a["sentido"]) for a in lista],
                             [("LW73.SB4.P034", "atualizar"), ("LW63.SB4.P638", "voltar")])


class Envio(unittest.TestCase):
    @staticmethod
    def sobras():
        return sorted(p.name for p in Path(tempfile.gettempdir()).glob("terminalti_fw_*"))

    def test_sem_eco_nao_envia(self):
        _, r = self.rodar("LW80.SB4.P210", "LW73.SB4.P034", eco=[False])
        self.assertIn("Segure 3, 4 e 6", r.mensagem)
        imp, e = self.rodar("LW80.SB4.P210", "LW73.SB4.P034", eco=[True, False])
        self.assertEqual(imp.posts, 0)
        self.assertIn("Segure 3, 4 e 6", e["texto"])

    def test_eco_pela_9100(self):
        for responde in (True, False):
            srv = socket.create_server(("127.0.0.1", 0))
            porta = srv.getsockname()[1]

            def atender():
                c, _ = srv.accept()
                pedido = c.recv(4096)
                if responde:
                    c.sendall(pedido.split(b"ECHO ")[1].split(b"\r")[0] + b"\r\n")
                time.sleep(0.6)
                c.close()

            threading.Thread(target=atender, daemon=True).start()
            real = socket.create_connection
            with mock.patch.object(fw.socket, "create_connection", lambda a, timeout: real(("127.0.0.1", porta), timeout)):
                self.assertEqual(fw.processa_dados("10.0.0.9", espera=0.4), responde)
            srv.close()

    def rodar(self, de, para, modo="grava", mexer=None, eco=(True, True)):
        imp = Impressora(de, modo)
        self.addCleanup(imp.solta.set)
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(
            fw, snmp_get=imp.snmp, LexmarkEWSClient=imp.cliente, INTERVALO=0.05, ESPERA_TOTAL=6.0,
            ESPERA_SEM_REINICIO=0.6, ESPERA_VERSAO_VELHA=0.4, ESPERA_PARADA=1.0,
            processa_dados=mock.Mock(side_effect=list(eco)),
        ), mock.patch.object(ag, "identificar_alvo_rapido", return_value={"modelo": "MX511", "serial": "S1", "lcd": ""}):
            arq = criar(d, para)
            a = ag.TerminalTIAgent()
            r = a.preparar_firmware(str(arq), "10.0.0.9")
            if not a.acao_pendente:
                self.assertEqual(imp.posts, 0)
                return imp, r
            if mexer:
                mexer(imp, arq)
            pin = a.acao_pendente.token
            antes = self.sobras()
            self.assertTrue(a._executar_acao_confirmada(pin).ok)
            bloqueado = web._dispatch_api("/api/critical/qualquer", {"ip": "10.0.0.9"}, "10.0.0.9")
            fim = time.monotonic() + 10
            while andamento.estado()["ativo"] and time.monotonic() < fim:
                time.sleep(0.02)
            e = andamento.estado()
            self.assertFalse(e["ativo"])
            self.assertIn("em andamento", bloqueado["erro"])
            self.assertLessEqual(imp.posts, 1)
            if imp.recebido is not None:
                self.assertEqual(imp.campo, "code_update")
                self.assertEqual(imp.recebido, arq.read_bytes())
            self.assertFalse(a._executar_acao_confirmada(pin).ok)
            self.assertEqual(self.sobras(), antes, "sobrou arquivo temporário")
        imp.solta.set()
        imp.http.shutdown()
        imp.http.server_close()
        return imp, e

    def test_sobe_volta_e_regrava(self):
        for de, para in (("LW63.SB4.P638", "LW73.SB4.P034"), ("LW73.SB4.P034", "LW63.SB4.P638"), ("LW63.SB4.P638",) * 2):
            imp, e = self.rodar(de, para)
            self.assertTrue(e["ok"], e)
            self.assertIn("Confirmado", e["texto"])
            self.assertEqual(imp.codigo, para)

    def test_reinicia_sem_responder(self):
        self.assertTrue(self.rodar("LW73.SB4.P034", "LW63.SB4.P638", "muda")[1]["ok"])

    def test_falhas_nunca_viram_sucesso(self):
        for modo, texto in (("volta_igual", "NÃO mudou"), ("ignora", "NÃO mudou"), ("recusa", "HTTP 500"),
                            ("cai_no_meio", "conexão caiu"), ("para_de_ler", "parou de receber"), ("outra", "Outra impressora")):
            _, e = self.rodar("LW73.SB4.P034", "LW63.SB4.P638", modo)
            self.assertFalse(e["ok"], modo)
            self.assertIn(texto, e["texto"], modo)

    def test_nada_e_enviado_quando_nao_confere(self):
        for de, para in (("LW90.SB4.P231", "LW63.SB4.P638"), ("LW70.SB4.P022", "LW63.SB7.P638")):
            _, r = self.rodar(de, para)
            self.assertIn("Nada foi enviado", r.mensagem)
        trocas = {
            "outra impressora": lambda i, a: setattr(i, "serial", "S2"),
            "diferente da conhecida": lambda i, a: setattr(i, "pagina", "<html>404</html>"),
            "mudou depois": lambda i, a: a.write_bytes(a.read_bytes().replace(b"P638", b"P640", 1)),
        }
        for texto, mexer in trocas.items():
            imp, e = self.rodar("LW73.SB4.P034", "LW63.SB4.P638", mexer=mexer)
            self.assertEqual(imp.posts, 0, texto)
            self.assertIn(texto, e["texto"])


if __name__ == "__main__":
    unittest.main()
