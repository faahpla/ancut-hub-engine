"""Anime local (do nome do arquivo) junta num anime do AniList da mesma pasta.

Caso do FAAH (30/11/2026): "Black Clover (TV) - 115.mkv" (Erai-raws) criou o
anime local "Black Clover (TV)", sem personagens, na mesma pasta do "Black
Clover 2nd Season" com 46 batizados -- o batismo vinha sem sugestao.

    python -m unittest discover -s tests -p "test_anime_local_em_outro.py"
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.storage.db import Database
from app.storage.juntar_animes import fundir_anime_local_em


class TestAnimeLocalEmOutro(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        raiz = Path(self.tmp.name)
        self.db = Database(raiz / "cache" / "index.db")
        pasta = raiz / "saida" / "Black Clover"
        self.al = self.db.upsert_anime(anilist_id=195604, title="Black Clover 2nd Season")
        self.local = self.db.upsert_anime(anilist_id=None, title="Black Clover (TV)")
        self.asta = self.db.upsert_character(anime_id=self.al, name="Asta", anilist_id=None)
        self.yami_local = self.db.upsert_character(anime_id=self.local, name="Yami Sukehiro", anilist_id=None)
        for aid, n in ((self.al, 117), (self.local, 115), (self.local, 108)):
            root = pasta / f"S01E{n:03d}"
            (root / "shots").mkdir(parents=True)
            eid = self.db.upsert_episode(aid, 1, n, f"{n}.mkv", "", root=str(root))
            self.db.set_episode_root(eid, str(root))
            sid = self.db.insert_shot(eid, 0, "shots/0000.mp4", None, 0, 2)
            if aid == self.local and n == 108:
                self.db.assign_character(sid, self.yami_local, 0.9)
        # Um outro anime local, em OUTRA pasta: nao pode ser tocado.
        self.outro = self.db.upsert_anime(anilist_id=None, title="Outro")
        root = raiz / "saida" / "Outro" / "S01E01"
        (root / "shots").mkdir(parents=True)
        eid = self.db.upsert_episode(self.outro, 1, 1, "o.mkv", "", root=str(root))
        self.db.set_episode_root(eid, str(root))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_episodios_e_personagens_passam(self) -> None:
        r = fundir_anime_local_em(self.db, self.local, self.al)
        self.assertEqual(r["fundidos"], 1)
        with self.db.connect() as c:
            eps = sorted(int(x["episode"]) for x in c.execute("SELECT episode FROM episode WHERE anime_id=?", (self.al,)))
            self.assertEqual(eps, [108, 115, 117])
            self.assertIsNone(c.execute("SELECT 1 FROM anime WHERE id=?", (self.local,)).fetchone())
            nomes = sorted(str(x["name"]) for x in c.execute("SELECT name FROM character WHERE anime_id=?", (self.al,)))
            self.assertEqual(nomes, ["Asta", "Yami Sukehiro"])
            # A marcacao do Yami continua na cena do 108.
            self.assertEqual(c.execute("SELECT count(*) n FROM shot_character").fetchone()["n"], 1)
            # O anime da outra pasta fica.
            self.assertIsNotNone(c.execute("SELECT 1 FROM anime WHERE id=?", (self.outro,)).fetchone())

    def test_recusa_origem_do_anilist(self) -> None:
        r = fundir_anime_local_em(self.db, self.al, self.local)
        self.assertEqual(r["fundidos"], 0)
        self.assertTrue(r.get("erro"))


if __name__ == "__main__":
    unittest.main()
