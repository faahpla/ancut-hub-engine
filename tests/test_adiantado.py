"""Os cortes do próximo da fila, achados antes da hora.

    python -m unittest discover -s tests -p "test_adiantado.py"
"""
from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import adiantado
from app.config import Config
from app.pipeline import _achar_cortes, chave_do_corte
from app.shot_detection import Cortes, ShotBounds

CORTES = Cortes([ShotBounds(0, 0.0, 2.5), ShotBounds(1, 2.5, 7.041666)], "detector-x")


class AdiantadoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.video = self.t / "Anime - 05.mkv"
        self.video.write_bytes(b"x" * 500)
        self.cfg = Config()
        self.cfg.cache_dir = str(self.t / "cache")
        self.cfg.ensure_dirs()
        self.chave = chave_do_corte(self.cfg)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def adiantar(self, detectar=lambda *a, **k: CORTES) -> bool:
        with mock.patch("app.adiantado.detect_shots", side_effect=detectar):
            return adiantado.adiantar(self.cfg.cache_path, self.video, self.chave)

    def test_a_analise_usa_e_apaga(self) -> None:
        self.assertTrue(self.adiantar())
        self.assertFalse(self.adiantar(), "já estava pronto")
        with mock.patch("app.pipeline.detect_shots", side_effect=AssertionError("não era pra detectar")):
            shots = _achar_cortes(self.video, self.cfg, lambda f: None)
        self.assertEqual(list(shots), list(CORTES))
        self.assertEqual(shots.detector, "detector-x")
        self.assertEqual(list((self.cfg.cache_path / adiantado.PASTA).iterdir()), [])

    def test_video_ou_ajuste_diferente_nao_serve(self) -> None:
        self.adiantar()
        self.assertIsNone(adiantado.pegar(self.cfg.cache_path, self.video, {**self.chave, "versao": 1}))
        self.video.write_bytes(b"outro video")
        self.assertIsNone(adiantado.pegar(self.cfg.cache_path, self.video, self.chave))

    def test_espera_quem_esta_no_meio(self) -> None:
        def devagar(*_a, on_progress=None, **_k):
            on_progress(0.6)
            time.sleep(2.2)
            return CORTES

        t = threading.Thread(target=self.adiantar, args=(devagar,))
        t.start()
        time.sleep(0.3)
        vistos: list[float] = []
        shots = adiantado.pegar(self.cfg.cache_path, self.video, self.chave, vistos.append)
        t.join()
        self.assertEqual(list(shots), list(CORTES))
        self.assertIn(0.6, vistos)

    def test_cancelar_enquanto_espera(self) -> None:
        arq = adiantado._arquivo(self.cfg.cache_path, self.video, self.chave)
        arq.parent.mkdir(parents=True)
        arq.with_suffix(".andando").write_text("0.2")

        def cancela(_f):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            adiantado.pegar(self.cfg.cache_path, self.video, self.chave, cancela)

    def test_quem_adiantava_morreu(self) -> None:
        import os

        arq = adiantado._arquivo(self.cfg.cache_path, self.video, self.chave)
        arq.parent.mkdir(parents=True)
        andando = arq.with_suffix(".andando")
        andando.write_text("0.2")
        os.utime(andando, (time.time() - 60,) * 2)
        self.assertIsNone(adiantado.pegar(self.cfg.cache_path, self.video, self.chave))

    def test_erro_nao_deixa_marca(self) -> None:
        with self.assertRaises(ValueError):
            self.adiantar(mock.Mock(side_effect=ValueError("vídeo ruim")))
        self.assertEqual(list((self.cfg.cache_path / adiantado.PASTA).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
