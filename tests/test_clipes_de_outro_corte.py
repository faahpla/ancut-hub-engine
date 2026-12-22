"""Clipe de outro corte nunca é reaproveitado.

O caso do FAAH (12/2026): "Jujutsu Kaisen - E04", "E05" e "E06" foram lidos
como S01E01, e o segundo "cortou" em 0,6 s — ficou com os clipes do primeiro.
E o One Piece 1178, recortado por um detector novo, ficou com os clipes velhos
em cima dos tempos novos.

    python -m unittest discover -s tests -p "test_clipes_de_outro_corte.py"
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import cv2

from app import clipes
from app.config import Config
from app.keyframe_extractor import cut_all_shots
from app.pipeline import Pipeline
from app.pipeline_types import EpisodeExistsError
from app.shot_detection import ShotBounds
from app.video_ingest import EpisodeInfo

from tests.mp4_de_mentira import clipe


def _video(destino: Path, blocos: list[tuple[str, float]]) -> Path:
    """Um vídeo de blocos de cor chapada: dá pra saber de onde saiu o clipe."""
    ent, n = [], len(blocos)
    for cor, seg in blocos:
        ent += ["-f", "lavfi", "-i", f"color=c={cor}:s=320x180:r=24:d={seg}"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *ent, "-filter_complex",
         "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]", "-map", "[v]",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(destino)],
        check=True)
    return destino


def _cor(arquivo: Path) -> str:
    if arquivo.suffix == ".jpg":
        q = cv2.imread(str(arquivo))
    else:
        v = cv2.VideoCapture(str(arquivo))
        v.set(cv2.CAP_PROP_POS_FRAMES, 10)
        _ok, q = v.read()
        v.release()
    b, g, r = q[90, 160].tolist()
    return "".join(n for n, x in (("R", r), ("G", g), ("B", b)) if x > 90)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dir = Path(tempfile.mkdtemp(prefix="outrocorte-"))
        # O mesmo tanto de cenas com a MESMA duração: só a cor denuncia.
        cls.a = _video(cls.dir / "Anime - E04.mkv", [("red", 3), ("lime", 3), ("blue", 3)])
        cls.b = _video(cls.dir / "Anime - E05.mkv", [("cyan", 3), ("magenta", 3), ("yellow", 3)])

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self) -> None:
        self.t = Path(tempfile.mkdtemp(prefix="caso-", dir=self.dir))
        self.shots, self.kfs = self.t / "shots", self.t / "keyframes"

    def cenas(self, *tempos: tuple[float, float]) -> list[ShotBounds]:
        return [ShotBounds(i, a, b) for i, (a, b) in enumerate(tempos)]

    def cortar(self, video: Path, shots: list[ShotBounds], **kw) -> int:
        """Corta e devolve quantas cenas vieram prontas da pasta."""
        prontas = [0]
        cut_all_shots(video, shots, self.shots, self.kfs, 3, True, render_mode="compat",
                      on_progress=lambda _d, _t, s: prontas.__setitem__(0, s), **kw)
        return prontas[0]

    def cores(self, n: int = 3) -> tuple[list[str], list[str]]:
        return ([_cor(self.shots / f"{i:04d}.mp4") for i in range(n)],
                [_cor(self.kfs / f"{i:04d}_1.jpg") for i in range(n)])


class DuracaoTest(Base):
    def test_le_a_duracao_sem_ffprobe(self) -> None:
        self.cortar(self.a, self.cenas((0, 3), (3, 6), (6, 9)))
        d = clipes.duracao(self.shots / "0001.mp4")
        self.assertIsNotNone(d)
        self.assertAlmostEqual(d, 3.0, delta=0.1)
        self.assertIsNone(clipes.duracao(self.shots / "nao-existe.mp4"))
        ruim = self.t / "ruim.mp4"
        ruim.write_bytes(b"isto nao e um mp4 de verdade")
        self.assertIsNone(clipes.duracao(ruim))


class CorteTest(Base):
    TRES = ((0, 3), (3, 6), (6, 9))

    def test_o_mesmo_corte_continua_rapido(self) -> None:
        self.assertEqual(self.cortar(self.a, self.cenas(*self.TRES)), 0)
        self.assertEqual(self.cortar(self.a, self.cenas(*self.TRES)), 3)

    def test_outro_video_com_as_mesmas_duracoes(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        self.assertEqual(self.cortar(self.b, self.cenas(*self.TRES)), 0)
        self.assertEqual(self.cores(), (["GB", "RB", "RG"], ["GB", "RB", "RG"]))

    def test_outro_video_numa_pasta_antiga_sem_registro(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        (self.shots / clipes.ARQUIVO).unlink()
        self.assertEqual(self.cortar(self.b, self.cenas(*self.TRES), outro_video=True), 0)
        self.assertEqual(self.cores()[0], ["GB", "RB", "RG"])

    def test_cortes_novos_no_mesmo_video(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        for registro in (True, False):
            if not registro:
                (self.shots / clipes.ARQUIVO).unlink()
            novos = self.cenas((3, 6), (6, 9), (0, 1.5), (1.5, 3)) if registro else self.cenas(
                (6, 9), (0, 1.5), (3, 6), (1.5, 3))
            self.cortar(self.a, novos)
            clip, quadro = self.cores(4)
            certo = ["G", "B", "R", "R"] if registro else ["B", "R", "G", "R"]
            # Sem registro só a duração responde: a pasta inteira cai junto.
            self.assertEqual(clip, certo, f"registro={registro}")
            self.assertEqual(quadro, certo, f"registro={registro}")

    def test_pasta_antiga_certa_e_aproveitada(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        (self.shots / clipes.ARQUIVO).unlink()
        self.assertEqual(self.cortar(self.a, self.cenas(*self.TRES)), 3)

    def test_pasta_trocada_leva_as_sobras(self) -> None:
        """O caso do Cyberpunk: 380 clipes na pasta, 352 cenas no corte certo."""
        cenas = self.cenas((0, 2), (2, 4), (4, 6))
        self.shots.mkdir(parents=True, exist_ok=True)
        for i in range(6):
            (self.shots / f"{i:04d}.mp4").write_bytes(clipe(9.0))
        (self.shots / "0001-0002.mp4").write_bytes(clipe(9.0))
        self.assertEqual(self.cortar(self.a, cenas), 0)
        self.assertEqual(
            sorted(p.name for p in self.shots.glob("*.mp4")),
            ["0000.mp4", "0001-0002.mp4", "0001.mp4", "0002.mp4"],
        )

    def test_clipe_aparado_a_mao_fica(self) -> None:
        cenas = self.cenas(*[(i * 0.5, i * 0.5 + 0.5) for i in range(18)])
        self.cortar(self.a, cenas)
        (self.shots / clipes.ARQUIVO).unlink()
        meu = (self.shots / "0003.mp4")
        meu.write_bytes(clipe(9.0))
        self.assertEqual(self.cortar(self.a, cenas), 18)
        self.assertEqual(meu.read_bytes(), clipe(9.0))

    def test_cancelar_no_meio_nao_deixa_clipe_velho_passar(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))

        def cancela(_d, _t, _s):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            cut_all_shots(self.b, self.cenas(*self.TRES), self.shots, self.kfs, 3, True,
                          render_mode="compat", on_progress=cancela)
        self.cortar(self.b, self.cenas(*self.TRES))
        self.assertEqual(self.cores(), (["GB", "RB", "RG"], ["GB", "RB", "RG"]))

    def test_sobra_do_outro_video_sai_da_pasta(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        (self.shots / "minha edicao.mp4").write_bytes(b"da pessoa")
        self.cortar(self.b, self.cenas((0, 3), (3, 6)))
        self.assertEqual(sorted(p.name for p in self.shots.glob("*.mp4")),
                         ["0000.mp4", "0001.mp4", "minha edicao.mp4"])
        self.assertEqual({p.name[:4] for p in self.kfs.glob("*.jpg")}, {"0000", "0001"})

    def test_abertura_pulada_nao_e_sobra_do_mesmo_video(self) -> None:
        self.cortar(self.a, self.cenas(*self.TRES))
        self.cortar(self.a, self.cenas(*self.TRES)[1:])
        self.assertTrue((self.shots / "0000.mp4").is_file())
        self.assertEqual(self.cortar(self.a, self.cenas(*self.TRES)), 3)


class EpisodioTest(Base):
    def setUp(self) -> None:
        super().setUp()
        cfg = Config()
        cfg.cache_dir, cfg.output_dir = str(self.t / "cache"), str(self.t / "Animes")
        cfg.render_export_mode = "compat"
        (self.t / "cache").mkdir()
        self.p = Pipeline(cfg)
        self.p._parece_live_action = lambda *a, **k: False
        self.raiz = self.t / "Animes" / "Anime" / "S01E01"

    def info(self, video: Path, **kw) -> EpisodeInfo:
        return EpisodeInfo("Anime", 1, 1, video, output_folder="Anime", **kw)

    def test_nao_grava_por_cima_sem_perguntar(self) -> None:
        self.p.run_cut_only(self.info(self.a, conferir_ocupado=True))
        antes = (self.raiz / "shots" / "0000.mp4").read_bytes()
        with self.assertRaises(EpisodeExistsError) as e:
            self.p.run_cut_only(self.info(self.b, conferir_ocupado=True))
        self.assertIn("Anime - E04.mkv", str(e.exception))
        self.assertEqual((self.raiz / "shots" / "0000.mp4").read_bytes(), antes)
        # De novo o MESMO vídeo não é conflito.
        self.p.run_cut_only(self.info(self.a, conferir_ocupado=True))

    def test_por_cima_de_proposito_troca_tudo(self) -> None:
        r = self.p.run_cut_only(self.info(self.a))
        gente = self.p.db.upsert_character(anime_id=1, name="Ana", anilist_id=None, mal_id=None, role="Main")
        self.p.db.record_manual(r.episode_id, 0, gente or 1, "block")
        r2 = self.p.run_cut_only(self.info(self.b))
        self.assertEqual(r2.episode_id, r.episode_id)
        self.assertEqual(self.p.db.manual_overrides(r.episode_id), [])
        for s in self.p.db.shots_for_episode(r.episode_id):
            self.assertTrue(clipes.bate(self.raiz / s["file"], s["end"] - s["start"]))
        self.assertEqual(_cor(self.raiz / "shots" / "0000.mp4"), "GB")

    def test_video_so_mudou_de_pasta(self) -> None:
        self.p.run_cut_only(self.info(self.a))
        nova = self.t / "Season 1"
        nova.mkdir()
        mudado = nova / self.a.name
        shutil.copy(self.a, mudado)
        original = self.a.with_name("guardado.mkv")
        self.a.rename(original)
        try:
            prontas = [0]
            self.p.run_cut_only(self.info(mudado, conferir_ocupado=True), on_progress=lambda e, _f, m:
                                prontas.__setitem__(0, m) if e == "detect_shots" else None)
            self.assertIn("(cache)", str(prontas[0]))
        finally:
            original.rename(self.a)


if __name__ == "__main__":
    unittest.main()
