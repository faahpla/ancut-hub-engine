"""O log que dura semanas e o aviso de placa ocupada.

    python -m unittest discover -s tests -p "test_log_e_ritmo.py"
"""
from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path

from app import applog
from app.pipeline import _Ritmo


class LogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.arq = Path(self.tmp.name) / "app.log"
        self.log = logging.getLogger("teste-do-log")
        self.log.setLevel(logging.DEBUG)
        self.log.propagate = False
        self.h = applog._Arquivo(self.arq, maxBytes=400, backupCount=3, encoding="utf-8")
        self.log.addHandler(self.h)

    def tearDown(self) -> None:
        self.log.removeHandler(self.h)
        self.h.close()
        self.tmp.cleanup()

    def test_andamento_nao_enche(self) -> None:
        saiu: list[str] = []

        class Original:
            write = staticmethod(saiu.append)

        t = applog._Tee(Original(), self.log, logging.INFO)
        self.h.maxBytes = 10**6
        for i in range(300):
            t.write(json.dumps({"type": "stage", "stage": "cut_shots", "fraction": i / 300,
                                "message": f"cena {i} de 300", "elapsed": i * 0.1}) + "\n")
        t.write(json.dumps({"type": "stage", "stage": "organize", "fraction": 0.1, "message": "Gravando"}) + "\n")
        t.write("Traceback: deu ruim\n")
        t.write("x" * 9000 + "\n")
        linhas = self.arq.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(saiu), 303, "quem lê a saída (o app) continua vendo tudo")
        self.assertEqual(len(linhas), 4)
        self.assertIn("deu ruim", linhas[2])
        self.assertLess(len(linhas[3]), 2100)

    def test_rodizio(self) -> None:
        for i in range(60):
            self.log.info("linha %03d %s", i, "y" * 40)
        self.assertEqual({p.name for p in self.arq.parent.iterdir()}, {"app.log", "app.log.1", "app.log.2", "app.log.3"})
        self.assertIn("linha 059", self.arq.read_text(encoding="utf-8"))

    def test_outro_programa_com_o_log_aberto(self) -> None:
        self.arq.with_name("app.log.1").write_text("passado", encoding="utf-8")
        with open(self.arq, encoding="utf-8"):
            for i in range(60):
                self.log.info("linha %03d %s", i, "y" * 40)
        self.assertEqual(self.arq.with_name("app.log.1").read_text(encoding="utf-8"), "passado")
        self.assertIn("linha 059", self.arq.read_text(encoding="utf-8"))


class RitmoTest(unittest.TestCase):
    def test_parado_so_depois_de_20s_sem_andar(self) -> None:
        t = [0.0]
        r = _Ritmo(lambda: t[0])
        cena = 0
        for _ in range(60):  # 30 s andando
            t[0] += 0.5
            cena += 3
            self.assertFalse(r.parado(cena))
        avisos = []
        for _ in range(60):  # 30 s parado
            t[0] += 0.5
            avisos.append(r.parado(cena))
        self.assertFalse(any(avisos[:38]))
        self.assertTrue(all(avisos[42:]))
        for _ in range(4):  # voltou
            t[0] += 0.5
            cena += 3
            voltou = r.parado(cena)
        self.assertFalse(voltou)


if __name__ == "__main__":
    unittest.main()
