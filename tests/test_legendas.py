"""Achar a cena pela fala (app/legendas).

Rodar da pasta do motor:
    python -m unittest tests.test_legendas
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from app import falas, legendas as L
from app.ffmpeg_locate import ffmpeg_binary
from app.storage.db import Database

SRT_PT = """1
00:00:00,500 --> 00:00:01,500
<i>Eu prometo que volto.</i>

2
00:00:02,200 --> 00:00:03,000
Nunca vou desistir

3
00:00:03,100 --> 00:00:03,900
de ser o Rei Mago!
"""
SRT_EN = """1
00:00:00,500 --> 00:00:01,500
I promise I'll come back.
"""


def faixa(i, codec, lingua, titulo=""):
    return {"index": i, "codec_name": codec, "tags": {"language": lingua, "title": titulo}}


class PecasTest(unittest.TestCase):
    def test_escolhe_dialogo_do_brasil(self) -> None:
        f = [faixa(2, "ass", "por", "Forced"), faixa(3, "ass", "por", "Portugal"),
             faixa(4, "subrip", "por", "Brazilian (CC)"), faixa(5, "ass", "por", "Brazilian"),
             faixa(6, "ass", "eng", "Signs & Songs"), faixa(7, "ass", "eng", "Dialogue"),
             faixa(8, "ass", "spa", "")]
        self.assertEqual(L.escolher(f), {"pt": 5, "en": 7})

    def test_legenda_em_imagem_nao_serve(self) -> None:
        self.assertEqual(L.escolher([faixa(2, "hdmv_pgs_subtitle", "eng", "Dialogue")]), {})

    def test_limpa_marcas_e_pula_letreiro(self) -> None:
        self.assertEqual(L.limpar(r"{\i1}Oi,{\i0}\Ntudo bem?"), "Oi, tudo bem?")
        self.assertEqual(L.limpar(r"{\an8}Lá em cima"), "Lá em cima")
        self.assertEqual(L.limpar(r"{\pos(10,20)}TAVERNA"), "")
        self.assertEqual(L.limpar(r"{\k20}na{\k15}ni"), "")
        self.assertEqual(L.limpar(r"{\p1}m 0 0 l 10 10"), "")

    def test_nota(self) -> None:
        def n(a, b):
            return L.nota(L.normalizar(a), L.normalizar(b))

        self.assertEqual(n("não vou desistir", "Eu NAO vou desistir!"), 1.0)
        self.assertEqual(n("im not done", "I'm not done."), 1.0)
        self.assertEqual(n("prometo voltar", "Voltar... eu prometo."), 0.9)
        self.assertEqual(n("prometo voltar", "Voltar... eu prometi."), 0.8)
        self.assertEqual(n("capitão", "Vamos pra capital."), 0.8)
        self.assertEqual(n("de um", "Eu vou de barco."), 0.0)
        self.assertEqual(n("dragão", "Bom dia."), 0.0)
        self.assertEqual(n("", "Bom dia."), 0.0)

    def test_frase_partida_em_duas_legendas(self) -> None:
        d = [[1.0, 2.0, "Nunca vou desistir"], [2.1, 3.0, "de ser o Rei Mago!"]]
        r = [x for x in L.procurar(d, "desistir de ser o rei") if x[0] == 1.0]
        self.assertEqual(r, [(1.0, 1.0, 3.0, "Nunca vou desistir de ser o Rei Mago!")])


class VideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        (t / "pt.srt").write_text(SRT_PT, encoding="utf-8")
        (t / "en.srt").write_text(SRT_EN, encoding="utf-8")
        cls.video = t / "ep.mkv"
        subprocess.run([str(ffmpeg_binary()), "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=black:s=64x36:r=10:d=4", "-i", str(t / "pt.srt"), "-i", str(t / "en.srt"),
                        "-map", "0", "-map", "1", "-map", "2", "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:s", "srt", "-metadata:s:s:0", "language=por", "-metadata:s:s:1", "language=eng",
                        str(cls.video)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        falas._LIDAS.clear()
        self.t2 = tempfile.TemporaryDirectory()
        self.saida = Path(self.t2.name)
        self.db = Database(self.saida / "index.db")
        self.anime = self.db.upsert_anime(anilist_id=1, title="Black Clover")

    def tearDown(self) -> None:
        self.t2.cleanup()

    def episodio(self, n: int, video: Path) -> tuple[int, Path]:
        raiz = self.saida / "Black Clover" / f"S01E{n:02d}"
        (raiz / "metadata").mkdir(parents=True)
        ep = self.db.upsert_episode(self.anime, 1, n, str(video), "", root=str(raiz))
        self.db.set_episode_root(ep, str(raiz))
        for i in range(2):
            self.db.insert_shot(ep, i, f"shots\\{i:04d}.mp4", None, i * 2.0, i * 2.0 + 2.0)
        return ep, raiz

    def test_acha_nas_duas_linguas_e_sem_o_original(self) -> None:
        video = self.saida / "copia.mkv"
        video.write_bytes(self.video.read_bytes())
        ep, raiz = self.episodio(1, video)
        passos = []
        r = L.buscar(self.db, self.saida, [ep], "prometo que volto", 50, lambda a, b: passos.append((a, b)))
        self.assertEqual([(s["idx"], s["fala"]) for s in r["shots"]], [(0, "Eu prometo que volto.")])
        self.assertEqual(passos, [(0, 1), (1, 1)])
        video.unlink()
        passos.clear()
        r = L.buscar(self.db, self.saida, [ep], "come back", 50, lambda a, b: passos.append((a, b)))
        self.assertEqual([s["idx"] for s in r["shots"]], [0])
        r = L.buscar(self.db, self.saida, [ep], "desistir de ser o rei mago", 50)
        self.assertEqual([s["idx"] for s in r["shots"]], [1])
        self.assertEqual(passos, [])

    def test_o_pronto_aparece_antes_de_ler_o_resto(self) -> None:
        a, raiz = self.episodio(1, self.video)
        L.guardar(self.video, raiz)
        b, _ = self.episodio(2, self.video)
        antes = []
        r = L.buscar(self.db, self.saida, [a, b], "prometo", 50, None, antes.append)
        self.assertEqual([len(p["shots"]) for p in antes], [1])
        self.assertEqual([s["episode"] for s in r["shots"]], [1, 2])

    def test_achou_a_palavra_nao_mostra_a_parecida(self) -> None:
        ep, raiz = self.episodio(1, self.saida / "sumiu.mkv")
        (raiz / "metadata" / L.ARQUIVO).write_text(json.dumps({"versao": L.VERSAO, "tamanho": 1, "pt": [
            [0.5, 1.0, "O capitão chegou."], [2.5, 3.0, "Vamos pra capital."]]}), encoding="utf-8")
        r = L.buscar(self.db, self.saida, [ep], "capitão", 50)
        self.assertEqual([s["idx"] for s in r["shots"]], [0])

    def test_sem_original_e_sem_falas_e_contado(self) -> None:
        ep, _ = self.episodio(1, self.saida / "sumiu.mkv")
        r = L.buscar(self.db, self.saida, [ep], "prometo", 50)
        self.assertEqual((r["shots"], r["total"], r["semLegenda"]), ([], 1, 1))

    def test_outro_video_na_pasta_le_de_novo(self) -> None:
        _, raiz = self.episodio(1, self.video)
        L.guardar(self.video, raiz)
        outro = self.saida / "outro.mkv"
        outro.write_bytes(self.video.read_bytes() + b"x" * 64)
        self.assertFalse(L._vale(L.guardada(raiz), outro))
        self.assertTrue(L.guardar(outro, raiz))
        self.assertTrue(L._vale(L.guardada(raiz), outro))

    def test_so_cortar_ja_guarda_a_legenda(self) -> None:
        from app.config import Config
        from app.pipeline import Pipeline
        from app.video_ingest import EpisodeInfo

        cfg = Config()
        cfg.cache_dir, cfg.output_dir = str(self.saida / "cache"), str(self.saida)
        p = Pipeline(cfg)
        r = p.run_cut_only(EpisodeInfo("Teste", 1, 1, self.video, output_folder="Teste"))
        for t in threading.enumerate():
            if t.name == "legenda":
                t.join(20)
        d = L.guardada(r.episode_root)
        self.assertEqual([len(d["pt"]), len(d["en"])], [3, 1])

    def test_liberar_espaco_guarda_antes_de_apagar(self) -> None:
        from app.storage.espaco import conferir
        from tests.mp4_de_mentira import clipe

        ep, raiz = self.episodio(1, self.video)
        (raiz / "shots").mkdir()
        cid = self.db.upsert_character(anime_id=self.anime, name="Asta", anilist_id=None)
        for s in self.db.shots_for_episode(ep):
            (raiz / s["file"]).write_bytes(clipe(2.0))
            self.db.assign_character(s["id"], cid, 0.9)
        sim, nao = conferir(self.db, [ep])
        self.assertEqual((len(sim), nao), (1, []))
        self.assertEqual(len(L.guardada(raiz)["pt"]), 3)

    def test_pasta_que_sumiu_nao_e_recriada(self) -> None:
        L.guardar_por_tras(self.video, self.saida / "nao-existe").join(20)
        self.assertFalse((self.saida / "nao-existe").exists())


if __name__ == "__main__":
    unittest.main()
