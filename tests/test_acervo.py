"""Conferir acervo: achar os episódios com clipe de outro corte e consertar.

    python -m unittest discover -s tests -p "test_acervo.py"
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app import clipes
from app.storage.acervo import acertar_tempos, conferir
from app.storage.db import Database

from tests.mp4_de_mentira import clipe


class AcervoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.db = Database(self.t / "index.db")
        self.anime = self.db.upsert_anime(anilist_id=None, title="Jujutsu Kaisen")
        self.yuji = self.db.upsert_character(anime_id=self.anime, name="Yuji", anilist_id=None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def ep(self, n: int, fonte: str, no_banco: list[float], na_pasta: list[float] | None = None,
           original: bool = True, temporada: int = 1) -> int:
        """`no_banco`: a duração de cada cena no histórico; `na_pasta`: a dos clipes."""
        raiz = self.t / "Animes" / "JJK" / f"S{temporada:02d}E{n:02d}"
        for d in ("shots", "keyframes", "metadata"):
            (raiz / d).mkdir(parents=True)
        video = self.t / "Season 1" / fonte
        video.parent.mkdir(exist_ok=True)
        if original:
            video.write_bytes(b"x")
        eid = self.db.upsert_episode(self.anime, temporada, n, str(video), "", root=str(raiz))
        self.db.set_episode_root(eid, str(raiz))
        t = 0.0
        for i, d in enumerate(no_banco):
            self.db.insert_shot(eid, i, f"shots\\{i:04d}.mp4", None, t, t + d)
            t += d
        for i, d in enumerate(no_banco if na_pasta is None else na_pasta):
            (raiz / "shots" / f"{i:04d}.mp4").write_bytes(clipe(d))
            (raiz / "keyframes" / f"{i:04d}_1.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        return eid

    def acoes(self) -> dict[int, str]:
        return {r["episodeId"]: r["acao"] for r in conferir(self.db)}

    def test_duracao_do_clipe(self) -> None:
        a = self.t / "a.mp4"
        a.write_bytes(clipe(2.75))
        self.assertEqual(clipes.duracao(a), 2.75)

    def test_acervo_certo_nao_acusa(self) -> None:
        self.ep(1, "a.mkv", [1, 2, 3, 4])
        andou = []
        self.assertEqual(conferir(self.db, lambda f, t: andou.append((f, t))), [])
        self.assertEqual(andou, [(4, 4)])

    def test_clipe_que_a_pessoa_apagou_nao_e_defeito(self) -> None:
        self.ep(1, "a.mkv", [1, 2, 3, 4], [1, 2])
        self.assertEqual(self.acoes(), {})

    def test_clipe_estragado(self) -> None:
        self.ep(1, "a.mkv", [1, 2, 3, 4])
        (self.t / "Animes/JJK/S01E01/shots/0002.mp4").write_bytes(b"pela metade")
        (r,) = conferir(self.db)
        self.assertEqual((r["acao"], r["trocados"], r["estragados"]), ("recortar", 0, 1))

    def test_trocado_com_original_recorta(self) -> None:
        eid = self.ep(8, "Cyberpunk - 08.mkv", [1, 2, 3, 4], [4, 3, 2, 1])
        (r,) = conferir(self.db)
        self.assertEqual((r["episodeId"], r["acao"], r["trocados"], r["certo"]), (eid, "recortar", 4, None))

    def test_o_nome_diz_outro_episodio(self) -> None:
        eid = self.ep(1, "Jujutsu Kaisen - E06.mkv", [1, 2, 3, 4], [4, 3, 2, 1])
        (r,) = conferir(self.db)
        self.assertEqual((r["acao"], r["certo"]), ("renumerar", {"season": 1, "episode": 6}))
        # Depois de cortado no lugar certo, o S01E01 é sobra.
        self.ep(6, "Jujutsu Kaisen - E06.mkv", [1, 2])
        self.assertEqual(self.acoes(), {eid: "sobra"})

    def test_sem_original_acerta_os_tempos(self) -> None:
        eid = self.ep(9, "One Piece - 1178.mkv", [1, 2, 3], [4, 0.5, 6, 2], original=False)
        self.assertEqual(self.acoes(), {eid: "acertar-tempos"})
        cena = self.db.shots_for_episode(eid)[1]
        self.db.assign_character(cena["id"], self.yuji, 0.9)
        self.db.toggle_favorite(cena["id"], 0)

        self.assertEqual(acertar_tempos(self.db, eid), {"episodeId": eid, "acertadas": 3, "novas": 1})
        cenas = self.db.shots_for_episode(eid)
        self.assertEqual([(s["idx"], s["start"], s["end"]) for s in cenas],
                         [(0, 0, 4), (1, 4, 4.5), (2, 4.5, 10.5), (3, 10.5, 12.5)])
        self.assertEqual(self.db.favorite_shot_ids(), {cena["id"]})
        self.assertEqual(self.acoes(), {})
        j = json.loads((self.t / "Animes/JJK/S01E09/metadata/shots.json").read_text(encoding="utf-8"))
        self.assertEqual([x["duration"] for x in j], [4, 0.5, 6, 2])
        self.assertEqual([c["name"] for c in j[1]["characters"]], ["Yuji"])

    def test_com_original_nao_mexe(self) -> None:
        eid = self.ep(9, "a - 09.mkv", [1, 2, 3], [4, 0.5, 6])
        with self.assertRaises(ValueError):
            acertar_tempos(self.db, eid)


if __name__ == "__main__":
    unittest.main()
