"""Analisar um episódio cujo vídeo original já saiu do disco.

Depois do "Liberar espaço" sobram só os cortes, e reconhecer tem que
continuar funcionando com eles. E uma análise que para no meio não pode
deixar o episódio sem cena nenhuma (ele sumia da Biblioteca).

    python -m unittest discover -s tests -p "test_sem_original.py"
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.config import Config
from app.pipeline import Pipeline
from app.pipeline_types import InsufficientRefsError
from app.storage.db import Database
from app.storage.sem_original import cenas_ja_cortadas
from app.video_ingest import EpisodeInfo

JPG = b"\xff\xd8 foto \xff\xd9"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.cfg = Config()
        self.cfg.cache_dir = str(self.t / "cache")
        self.cfg.output_dir = str(self.t / "Animes")
        self.cfg.use_danbooru = False
        (self.t / "cache").mkdir()
        self.db = Database(self.t / "cache" / "index.db")
        self.raiz = self.t / "Animes" / "Teste" / "S01E01"
        for d in ("shots", "keyframes", "metadata"):
            (self.raiz / d).mkdir(parents=True)
        self.anime = self.db.upsert_anime(anilist_id=None, title="Teste")
        self.info = EpisodeInfo("Teste", 1, 1, self.t / "ja-apagado.mkv", output_folder="Teste")
        self.ep = self.db.upsert_episode(
            self.anime, 1, 1, str(self.info.source), "", root=str(self.raiz))
        self.db.set_episode_root(self.ep, str(self.raiz))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _cena(self, idx: int, nome: str | None = None, *, banco: bool = True, quadros: int = 3) -> None:
        arq = nome or f"{idx:04d}.mp4"
        (self.raiz / "shots" / arq).write_bytes(b"clipe")
        for k in range(quadros):
            (self.raiz / "keyframes" / f"{idx:04d}_{k}.jpg").write_bytes(JPG)
        if banco:
            self.db.insert_shot(self.ep, idx, f"shots\\{arq}", None, idx * 2.0, idx * 2.0 + 2)


class CenasTest(Base):
    def test_do_banco_com_cena_juntada(self) -> None:
        self._cena(0)
        self._cena(1, "0001-0003.mp4")  # juntada à mão
        self._cena(4)
        cenas = cenas_ja_cortadas(self.db, self.raiz)
        self.assertEqual([(s.idx, f.name, len(k)) for s, f, k in cenas],
                         [(0, "0000.mp4", 3), (1, "0001-0003.mp4", 3), (4, "0004.mp4", 3)])
        self.assertEqual((cenas[2][0].start, cenas[2][0].end), (8.0, 10.0))

    def test_clipe_apagado_no_explorer_nao_volta(self) -> None:
        self._cena(0)
        self._cena(1)
        (self.raiz / "shots" / "0000.mp4").unlink()
        self.assertEqual([s.idx for s, _f, _k in cenas_ja_cortadas(self.db, self.raiz)], [1])

    def test_sem_linha_no_banco_vale_o_json(self) -> None:
        self._cena(0, banco=False)
        self._cena(7, banco=False)
        (self.raiz / "metadata" / "shots.json").write_text(json.dumps([
            {"shot_id": "0000", "file": "shots/0000.mp4", "start": 0, "end": 2},
            {"shot_id": "0007", "file": "shots/0007.mp4", "start": 14, "end": 16},
        ]), encoding="utf-8")
        self.assertEqual([(s.idx, s.start) for s, _f, _k in cenas_ja_cortadas(self.db, self.raiz)],
                         [(0, 0.0), (7, 14.0)])

    def test_cena_sem_quadro_nao_derruba(self) -> None:
        self._cena(0, quadros=0)  # e o "clipe" nem é vídeo
        self.assertEqual([(s.idx, k) for s, _f, k in cenas_ja_cortadas(self.db, self.raiz)], [(0, [])])


class PrepararTest(Base):
    def _pipeline(self) -> Pipeline:
        p = Pipeline(self.cfg)
        p.db = self.db
        return p

    def test_usa_os_cortes(self) -> None:
        self._cena(0)
        self._cena(1)
        avisos: list = []
        with mock.patch("app.pipeline.cut_all_shots") as corta, \
                mock.patch("app.pipeline.detect_shots") as detecta:
            raiz, meta, cenas = self._pipeline()._prepare_shots(
                self.info, lambda *_a: None, "Teste",
                ao_ter_keyframes=lambda m, s, k: avisos.append((m, [x.idx for x in s], sorted(k))))
        corta.assert_not_called()
        detecta.assert_not_called()
        self.assertEqual((raiz, meta, [c[0].idx for c in cenas]),
                         (self.raiz, self.raiz / "metadata", [0, 1]))
        self.assertEqual(avisos, [(self.raiz / "metadata", [0, 1], [0, 1])])

    def test_nao_detecta_por_tras(self) -> None:
        self.assertIsNone(self._pipeline()._deteccao_por_tras(self.info))

    def test_sem_corte_nenhum_diz_o_que_houve(self) -> None:
        info = EpisodeInfo("Teste", 1, 9, self.t / "ja-apagado.mkv", output_folder="Teste")
        with self.assertRaisesRegex(FileNotFoundError, "não está mais no lugar"):
            self._pipeline()._prepare_shots(info, lambda *_a: None, "Teste")
        self.assertFalse((self.t / "Animes" / "Teste" / "S01E09").exists())


class AnaliseQueParaTest(Base):
    """Sem foto do elenco a análise para — e o episódio tem que continuar lá."""

    def test_cenas_continuam(self) -> None:
        from types import SimpleNamespace

        self._cena(0)
        self._cena(1)
        fav = self.db.shots_for_episode(self.ep)[0]["id"]
        self.db.toggle_favorite(fav, 0)
        bundle = SimpleNamespace(
            anilist_id=None, mal_id=None, title="Teste", title_english=None,
            franchise_ids=[], franchise_root_id=None, characters=[])
        prov = mock.Mock()
        prov.resolve.return_value = bundle
        prov.source_warnings = []
        p = Pipeline(self.cfg)
        p.db = self.db
        with mock.patch("app.pipeline._provider_para", return_value=prov), \
                mock.patch("app.pipeline._cache_id_for", return_value="local-teste"), \
                mock.patch.object(p, "_previa_das_features", return_value=0), \
                mock.patch("app.pipeline.ReferenceStore.ensure_references", return_value={}):
            with self.assertRaises(InsufficientRefsError):
                p.run(self.info, merge_previous=True)
        ids = [s["id"] for s in self.db.shots_for_episode(self.ep)]
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids[0], fav)
        self.assertEqual([e["id"] for e in self.db.recent_episodes()], [self.ep])


class PreviaTest(Base):
    def test_todas_as_cenas_na_ordem_e_conta(self) -> None:
        """A leitura adiantada em janela passa por todas, na ordem."""
        import threading

        p = Pipeline.__new__(Pipeline)
        vistas: list[int] = []
        p._features_do_grupo = lambda grupo, *_a: vistas.extend(int(ks[0].stem) for ks, _im in grupo)
        cenas = [[Path(f"{i}.jpg")] for i in range(100)]
        contou: list[int] = []
        with mock.patch("app.pipeline.cv2.imread", return_value=None):
            n = p._previa_das_features(cenas, None, None, None, threading.Event(), ao_andar=contou.append)
        self.assertEqual((n, vistas), (100, list(range(100))))
        self.assertEqual(contou, [*range(6, 100, 6), 100])

    def test_em_lote_da_o_mesmo_que_cena_a_cena(self) -> None:
        import threading

        import cv2
        import numpy as np

        from app.matching.feature_cache import FeatureCache

        rng = np.random.default_rng(5)
        cenas = []
        for i in range(15):
            quadros = []
            for k in range(3):
                q = self.t / f"{i:04d}_{k}.jpg"
                cv2.imwrite(str(q), rng.integers(0, 255, (60, 80, 3), np.uint8))
                quadros.append(q)
            cenas.append(quadros)

        class Rostos:
            """Cada quadro tem de 0 a 3 rostos, decididos pelos pixels."""

            def crop_faces_batch(self, ims, pad=0.0):
                saida = []
                for im in ims:
                    caixas = [(5 * j, 3 * j, 20 + j, 24) for j in range(int(im[0, 0, 0]) % 4)]
                    saida.append(([im[y:y + h, x:x + w] for x, y, w, h in caixas], caixas))
                return saida

        class Motor:
            lotes: list[int] = []

            def preparar(self, im):
                return im.astype(np.float32).mean((0, 1))

            def embed_prontos(self, ts):
                self.lotes.append(len(ts))
                return np.stack(ts)

            def embed_images(self, ims):
                return np.stack([self.preparar(i) for i in ims])

        p = Pipeline(self.cfg)
        meta = {"version": 1}
        a, b = FeatureCache(self.t / "a.npz", meta), FeatureCache(self.t / "b.npz", meta)
        motor = Motor()
        for ks in cenas:
            p._features_do_shot(ks, a, lambda: motor, Rostos, lambda q: cv2.imread(str(q)))
        motor.lotes.clear()
        p._previa_das_features(cenas, b, lambda: motor, Rostos, threading.Event())
        self.assertLess(len(motor.lotes), len(cenas), "tem que juntar cenas")
        rostos = 0
        for q in (q for ks in cenas for q in ks):
            np.testing.assert_array_equal(a.get(q, "boxes"), b.get(q, "boxes"))
            ea, eb = a.get(q, "embs"), b.get(q, "embs")
            self.assertEqual(ea is None, eb is None)
            if ea is not None:
                np.testing.assert_array_equal(ea, eb)
                rostos += len(ea)
        self.assertGreater(rostos, 20)


if __name__ == "__main__":
    unittest.main()
