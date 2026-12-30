"""PJL destrutivo e painel remoto só saem depois do PIN. Nada é enviado à rede."""

import unittest
from unittest import mock

from core import agent as ag
from core import safe_tools as st
from web_ui import server

ALVO = {"modelo": "Lexmark X", "serial": "123"}


class Confirmacoes(unittest.TestCase):
    def setUp(self):
        self.agente = ag.TerminalTIAgent()
        for alvo in (mock.patch.object(ag, "identificar_alvo_rapido", return_value=ALVO),
                     mock.patch.object(server, "_AGENTE_SINGLETON", self.agente)):
            alvo.start()
            self.addCleanup(alvo.stop)

    def rota(self, caminho, **corpo):
        return server._dispatch_api(caminho, {"ip": "10.0.0.9", **corpo}, "10.0.0.9")

    def test_pjl_destrutivo_espera_o_pin(self):
        with mock.patch.object(server, "enviar_pjl") as direto, mock.patch.object(st, "enviar_pjl", return_value="") as envio:
            for cmd in ("LFORMAT DEVICE=disk", "@PJL lformat device=flash", "INFO ID\r\n@PJL LDELETEFILE X",
                        "INITIALIZE", "LPROGRAMENG", "FSDELETE NAME=x"):
                pend = self.rota("/api/engineering/pjl", comando=cmd)["confirmacao_pendente"]
                self.assertEqual((pend["ip"], pend["serial"]), ("10.0.0.9", "123"), cmd)
            errado = "0000" if pend["token"] != "0000" else "1111"
            self.assertFalse(self.agente.processar_comando(f"CONFIRMAR {errado}", ip_padrao="10.0.0.9").ok)
            direto.assert_not_called()
            envio.assert_not_called()
            self.assertTrue(self.agente.processar_comando(f"CONFIRMAR {pend['token']}", ip_padrao="10.0.0.9").ok)
            envio.assert_called_once()

    def test_pjl_comum_continua_direto(self):
        with mock.patch.object(server, "enviar_pjl", return_value="ok") as direto:
            for cmd in ("INFO STATUS", "LPRINTMENUS", 'RDYMSG DISPLAY="TESTE"'):
                self.assertNotIn("confirmacao_pendente", self.rota("/api/engineering/pjl", comando=cmd))
        self.assertEqual(direto.call_count, 3)

    def test_painel_remoto_espera_o_pin(self):
        with mock.patch.object(st, "LexmarkEWSClient") as ews:
            r = self.agente.processar_comando("ativar vnc", ip_padrao="10.0.0.9")
            ews.assert_not_called()
            self.agente.processar_comando(f"CONFIRMAR {r.confirmacao_pendente.token}", ip_padrao="10.0.0.9")
            self.assertEqual(ews.return_value.gravar_campos_formulario.call_count, 1)

    def test_salvar_brilho_nao_liga_o_painel_remoto(self):
        with mock.patch.object(st, "LexmarkEWSClient") as ews:
            self.rota("/api/system/panel", brilho=80, bipe_adf=True, ativar_vnc=True)
        paginas = [c.args[0] for c in ews.return_value.gravar_campos_formulario.call_args_list]
        self.assertEqual(paginas, ["/cgi-bin/dynamic/printer/config/gen/general.html"])

    def test_pedido_de_desligar_nao_liga(self):
        self.assertIsNone(self.agente._resolver_local("desativar vnc", "10.0.0.9", "public"))


if __name__ == "__main__":
    unittest.main()
