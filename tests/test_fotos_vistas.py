"""As fotos do elenco não são abertas de novo a cada análise (references/fotos_vistas).

Rodar da pasta do motor:
    python -m unittest tests.test_fotos_vistas
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from app.references import fotos_vistas as F


class FotosVistasTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.pasta = Path(self.tmp.name)
        cor = np.random.default_rng(0).integers(0, 255, (80, 80, 3), dtype=np.uint8)
        cinza = np.repeat(cor[:, :, :1], 3, axis=2)
        cv2.imwrite(str(self.pasta / "cor.png"), cor)
        cv2.imwrite(str(self.pasta / "mono.png"), cinza)
        (self.pasta / "ruim.png").write_bytes(b"nada")
        self.fotos = [self.pasta / n for n in ("cor.png", "mono.png", "ruim.png")]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_julga_uma_vez_so(self) -> None:
        f = F.FotosVistas(self.pasta)
        f.conferir(self.fotos)
        self.assertEqual([f.veredito(x) for x in self.fotos], [F.COLORIDA, F.MONO, F.ILEGIVEL])
        f.salvar()
        with mock.patch.object(F, "_julgar", side_effect=AssertionError("abriu de novo")):
            g = F.FotosVistas(self.pasta)
            g.conferir(self.fotos)
            self.assertEqual([g.veredito(x) for x in self.fotos], [F.COLORIDA, F.MONO, F.ILEGIVEL])

    def test_foto_trocada_e_julgada_de_novo(self) -> None:
        f = F.FotosVistas(self.pasta)
        f.conferir(self.fotos)
        f.salvar()
        (self.pasta / "cor.png").write_bytes((self.pasta / "mono.png").read_bytes())
        os.utime(self.pasta / "cor.png", ns=(1, 1))
        self.assertEqual(F.FotosVistas(self.pasta).veredito(self.pasta / "cor.png"), F.MONO)

    def test_registro_estragado_nao_derruba(self) -> None:
        for ruim in ("{", "[]", '{"regra": 1, "fotos": 3}'):
            (self.pasta / F.ARQUIVO).write_text(ruim, encoding="utf-8")
            self.assertEqual(F.FotosVistas(self.pasta).veredito(self.pasta / "cor.png"), F.COLORIDA)

    def test_endereco_morto_volta_depois_de_uma_semana(self) -> None:
        f = F.FotosVistas(self.pasta)
        self.assertFalse(f.morto("http://x/1.jpg"))
        f.morreu("http://x/1.jpg")
        f.salvar()
        g = F.FotosVistas(self.pasta)
        self.assertTrue(g.morto("http://x/1.jpg"))
        depois = F.time.time() + F.TENTAR_DE_NOVO_S + 1
        with mock.patch.object(F.time, "time", return_value=depois):
            self.assertFalse(g.morto("http://x/1.jpg"))


if __name__ == "__main__":
    unittest.main()
