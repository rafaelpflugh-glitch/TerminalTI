"""Sem rede: a impressora é simulada. Uso: py -3.11 -m unittest discover tests"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import controle_mapa as cm  # noqa: E402
from core.agent import TerminalTIAgent  # noqa: E402

TELA = "EWS:0.system.16384"
CAMPO = "0.system.16384"


class ImpressoraFalsa:
    """Responde como o EWS. `aplica` diz se o envio muda mesmo o valor."""
    base_url = "http://teste"
    timeout = 1
    valores, envios, aplica, efeito_colateral = {}, [], True, False

    def __init__(self, ip):
        self.session = self

    def ler_formulario(self, pagina):
        v = dict(type(self).valores)
        return "http://teste/cgi-bin/posttest/printer/config/gen/setupgen_timeouts.html", "POST", list(v.items()), v

    def post(self, url, data, timeout):
        type(self).envios.append(data)
        if self.aplica:
            type(self).valores.update(dict(data))
        if self.efeito_colateral:
            type(self).valores["0.system.5"] = "1"
        return mock.Mock()


class TesteControle(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        F = ImpressoraFalsa
        F.valores, F.envios, F.aplica, F.efeito_colateral = {CAMPO: "30", "0.system.5": "90"}, [], True, False
        self.serial = cm.SERIAL_BANCADA
        for alvo, novo in (("LexmarkEWSClient", F), ("snmp_get", lambda *a, **k: self.serial),
                           ("HISTORICO", Path(self.pasta.name) / "h.jsonl")):
            p = mock.patch.object(cm, alvo, novo)
            p.start()
            self.addCleanup(p.stop)

    def test_altera_so_o_campo_pedido_e_registra(self):
        r = cm.alterar_item("x", TELA, "45", "30")
        self.assertTrue(r["confirmado"])
        self.assertEqual((r["anterior"], r["outros"]), ("30", []))
        self.assertEqual(ImpressoraFalsa.envios, [[(CAMPO, "45"), ("0.system.5", "90")]])
        self.assertEqual(len(cm.HISTORICO.read_text(encoding="utf-8").splitlines()), 2)

    def test_http_ok_sem_efeito_nao_vira_sucesso(self):
        ImpressoraFalsa.aplica = False
        with self.assertRaisesRegex(cm.ControleErro, "não aplicou"):
            cm.alterar_item("x", TELA, "45", "30")

    def test_avisa_quando_outro_campo_muda(self):
        ImpressoraFalsa.efeito_colateral = True
        self.assertEqual(cm.alterar_item("x", TELA, "45", "30")["outros"], ["0.system.5"])

    def test_nada_e_enviado_quando_deve_recusar(self):
        casos = [("14", "30"), ("301", "30"), ("abc", "30"), ("45", "31")]
        for valor, lido in casos:
            with self.subTest(valor=valor, lido=lido), self.assertRaises(cm.ControleErro):
                cm.alterar_item("x", TELA, valor, lido)
        self.serial = "OUTRA"
        with self.assertRaisesRegex(cm.ControleErro, "bancada"):
            cm.alterar_item("x", TELA, "45", "30")
        self.assertEqual(ImpressoraFalsa.envios, [])

    def test_so_itens_de_risco_baixo_do_ews_sao_alteraveis(self):
        liberados = [i for i in cm._mapa().values() if cm.motivo_bloqueio(i) is None]
        self.assertGreater(len(liberados), 300)
        for i in liberados:
            self.assertEqual((i["canal"], i["risco"]), ("EWS", "baixo"))
            self.assertIn(i["tipo"], ("lista", "número", "sim/não"))
            self.assertFalse(i.get("sensivel"))

    def test_caixa_de_selecao(self):
        item = {"campo": "2.system.1", "tipo": "sim/não"}
        atual = [("a", "1"), ("2.system.1", "0"), ("2.system.1", "1"), ("b", "2")]
        self.assertEqual(cm.montar_envio(atual, item, "0"), [("a", "1"), ("2.system.1", "0"), ("b", "2")])
        self.assertEqual(cm.montar_envio(atual, item, "1"), atual)

    def test_disparos_liberados_sao_exatamente_estes(self):
        self.assertEqual({i["chave"] for i in cm._mapa().values() if i.get("disparo")},
                         {"LBEEP", 'RDYMSG DISPLAY="texto"', "LPRINTMENUS", "LPRINTDIRECTORY", "LPRINTPCLFONTS", "LPRINTPSFONTS",
                          'LRUNFILE DEVICE=rom FILENAME="Demo Page.demo"', 'LRUNFILE DEVICE=rom FILENAME="PPDS Info.demo"'})

    def test_disparo_recusado_nao_envia(self):
        rdymsg = 'PJL:RDYMSG DISPLAY="texto"'
        with mock.patch.object(cm, "enviar_pjl") as envio:
            for item, texto in (("PJL:LFORMAT", ""), ("PJL:LRUNFILE", ""), ("PJL:INITIALIZE", ""), ("PJL:LPRINTDIAG1TEST", ""),
                                (rdymsg, 'a"\r\n@PJL INITIALIZE'), (rdymsg, "x" * 33)):
                with self.subTest(item=item), self.assertRaises(cm.ControleErro):
                    cm.executar_disparo("x", item, texto)
            self.serial = "OUTRA"
            with self.assertRaisesRegex(cm.ControleErro, "bancada"):
                cm.executar_disparo("x", "PJL:LBEEP")
            envio.assert_not_called()

    def test_demonstracao_usa_o_arquivo_da_rom(self):
        with mock.patch.object(cm, "enviar_pjl") as envio, mock.patch.object(cm, "_paginas_impressas", return_value=1), \
                mock.patch.object(cm, "snmp_get", side_effect=[self.serial, "10"]):
            r = cm.executar_disparo("x", 'PJL:LRUNFILE DEVICE=rom FILENAME="Demo Page.demo"')
        self.assertTrue(r["confirmado"])
        self.assertEqual(envio.call_args.args[1], ['@PJL LRUNFILE DEVICE=rom FILENAME="Demo Page.demo"'])

    def test_impressao_so_e_confirmada_pelo_contador(self):
        for leituras, esperado in (([100, 100, 102, 104, 104, 104], True), ([100] * 6, False)):
            fila = iter(leituras)
            relogio = iter(range(0, 1000, 10))
            with self.subTest(esperado=esperado), mock.patch.object(cm, "enviar_pjl"), \
                    mock.patch.object(cm, "conferir_bancada"), \
                    mock.patch.object(cm, "snmp_get", lambda *a, **k: str(next(fila, leituras[-1]))), \
                    mock.patch.object(cm, "time", mock.Mock(sleep=lambda s: None, monotonic=lambda: next(relogio))), \
                    mock.patch.object(cm, "CONTADOR_PARADO", 25):
                r = cm.executar_disparo("x", "PJL:LPRINTMENUS")
                self.assertEqual(r["confirmado"], esperado)
                if esperado:
                    self.assertIn("4 face", r["mensagem"])

    def test_agente_consulta_sem_executar(self):
        agente = TerminalTIAgent()
        r = agente.processar_comando("mapa apagar memória", "x")
        self.assertEqual(r.acao, "consultar_mapa")
        self.assertIsNone(agente.acao_pendente)
        self.assertIn("Fuser Temp", agente.processar_comando("mapa fusor", "x").mensagem)


if __name__ == "__main__":
    unittest.main()
