"""Uso: python -m unittest discover tests"""
import json
import re
import unittest
from pathlib import Path

ARQUIVO = Path(__file__).resolve().parent.parent / "data" / "mapa_mx611.json"


class TesteMapa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.texto = ARQUIVO.read_text(encoding="utf-8")
        cls.itens = json.loads(cls.texto)["itens"]
        cls.por_id = {i["id"]: i for i in cls.itens}

    def test_ids_unicos_e_equivalentes_existem(self):
        self.assertEqual(len(self.itens), len(self.por_id))
        for i in self.itens:
            if "equivalente" in i:
                self.assertIn(i["equivalente"], self.por_id)

    def test_sem_dados_reais_da_bancada(self):
        self.assertNotRegex(self.texto, r"192\.168\.\d|701\d{3}HH|0021B7|[\w.+-]+@[\w-]+\.\w")
        for i in self.itens:
            self.assertFalse({"valor", "valor_atual"} & set(i), i["id"])

    def test_resets_sao_criticos(self):
        for i in self.itens:
            if re.search(r"memwipe|erase_|restore_factory|prtGeneralReset", i["chave"] + i["nome"]):
                self.assertEqual(i["risco"], "crítico", i["id"])

    def test_wipe_aponta_para_o_formulario_real(self):
        wipe = self.por_id["EWS:memwipe.html#option_css"]
        self.assertEqual(wipe["envio"]["caminho"], "/cgi-bin/posttest/printer/config/secure/memwipe.html")

    def test_faixa_e_opcoes(self):
        espera = self.por_id["EWS:0.system.16928"]
        self.assertEqual((espera["minimo"], espera["maximo"]), (1, 240))
        self.assertIn({"valor": "22", "texto": "A4"}, self.por_id["EWS:0.system.49"]["opcoes"])


if __name__ == "__main__":
    unittest.main()
