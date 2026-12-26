"""Tirar da lista, de uma vez, os episódios que já não estão no disco.

Rodar da pasta do motor:
    python -m unittest tests.test_tirar_sumidos
"""
from __future__ import annotations

import string
import tempfile
import unittest
from pathlib import Path

from app.storage.db import Database
from app.storage.reencontrar import disco_desligado, tirar_sumidos


def letra_livre() -> str:
    return next(f"{x}:\\" for x in reversed(string.ascii_uppercase) if not Path(f"{x}:\\").exists())


class TirarSumidosTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.db = Database(self.t / "index.db")
        self.anime = self.db.upsert_anime(anilist_id=1, title="Slime")
        self.cid = self.db.upsert_character(anime_id=self.anime, name="Rimuru", anilist_id=None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def episodio(self, n: int, raiz: Path) -> int:
        ep = self.db.upsert_episode(self.anime, 1, n, "x.mkv", "", root=str(raiz))
        self.db.set_episode_root(ep, str(raiz))
        for i in range(3):
            s = self.db.insert_shot(ep, i, f"shots\\{i:04d}.mp4", None, float(i), i + 1.0)
            self.db.assign_character(s, self.cid, 0.9)
            self.db.toggle_favorite(s, self.cid)
        self.db.record_manual(ep, 0.5, self.cid, "add")
        return ep

    def conta(self, tabela: str) -> int:
        with self.db.connect() as c:
            return c.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]

    def test_tira_todos_de_uma_vez_e_deixa_o_resto(self) -> None:
        pasta = self.t / "Slime" / "S01E01"
        pasta.mkdir(parents=True)
        (pasta / "0000.mp4").write_bytes(b"x")
        fica = self.episodio(1, pasta)
        somem = [self.episodio(n, self.t / "Apagado" / f"S01E{n:02d}") for n in range(2, 12)]
        r = tirar_sumidos(self.db, [fica, *somem])
        self.assertEqual(r, {"tirados": 10, "voltaram": 1, "desligados": 0})
        self.assertEqual([int(e["id"]) for e in self.db.all_episode_roots()], [fica])
        self.assertEqual([self.conta(t) for t in ("shot", "shot_character", "favorite", "manual_override")], [3, 3, 3, 1])
        self.assertTrue((pasta / "0000.mp4").is_file())
        # O personagem aprendido continua valendo pra próxima análise.
        self.assertEqual(self.conta("character"), 1)

    def test_hd_desligado_nao_e_episodio_apagado(self) -> None:
        fora = Path(letra_livre()) / "Animes" / "Slime" / "S01E01"
        self.assertTrue(disco_desligado(fora))
        self.assertFalse(disco_desligado(self.t / "nao-existe"))
        ep = self.episodio(1, fora)
        self.assertEqual(tirar_sumidos(self.db, [ep]), {"tirados": 0, "voltaram": 0, "desligados": 1})
        self.assertEqual(self.conta("shot"), 3)

    def test_pedido_vazio_ou_repetido(self) -> None:
        ep = self.episodio(1, self.t / "Apagado" / "S01E01")
        self.assertEqual(tirar_sumidos(self.db, [])["tirados"], 0)
        self.assertEqual(tirar_sumidos(self.db, [ep, ep])["tirados"], 1)
        self.assertEqual(tirar_sumidos(self.db, [ep])["tirados"], 0)


if __name__ == "__main__":
    unittest.main()
