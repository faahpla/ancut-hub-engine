"""episodio "sumido" que e sobra de outro sai do historico sozinho.

O FAAH via "Um episodio sumiu do disco" com o episodio inteiro na pasta do
lado (12/2026): a linha velha apontava pra uma pasta que nunca mais existiu,
e o MESMO episodio estava em outro registro. Aqui:

- a sobra achada pela memoria de pastas sai; a achada pelo video de origem
  tambem;
- com favorito, fica (nada que a pessoa marcou some calado);
- sumido de verdade (sem par vivo) fica, pro aviso continuar valendo;
- episodio diferente (outro numero) nunca e confundido.

Rodar da pasta do motor:
    python -m unittest discover -s tests -p "test_sobras.py"
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.storage.anime_folders import AnimeFolderStore
from app.storage.db import Database
from app.storage.reencontrar import tirar_sobras


class SobrasTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self.tmp.name)
        self.saida = self.raiz / "Animes"
        self.db = Database(self.raiz / "index.db")
        self.pastas = AnimeFolderStore(self.raiz)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ep(self, titulo: str, pasta: str, slug: str, ep: int, fonte: str, viva: bool) -> int:
        aid = self.db.upsert_anime(anilist_id=None, title=titulo)
        raiz = self.saida / pasta / slug
        if viva:
            (raiz / "metadata").mkdir(parents=True)
        eid = self.db.upsert_episode(aid, 1, ep, fonte, "", root=str(raiz))
        self.db.set_episode_root(eid, str(raiz))
        self.db.insert_shot(eid, 0, "shots/0000.mp4", None, 0.0, 1.0)
        return eid

    def _ids(self) -> set[int]:
        return {int(r["id"]) for r in self.db.all_episode_roots()}

    def test_sobra_pela_memoria_de_pastas_sai(self) -> None:
        self.pastas.remember("Diários de uma Apotecária", "The Apothecary Diaries")
        viva = self._ep("Kusuriya no Hitorigoto", "The Apothecary Diaries", "S01E01", 1, "b.mkv", True)
        sobra = self._ep("Diários de uma Apotecária", "Diários de uma Apotecária", "S01E01", 1, "a.mkv", False)
        tiradas = tirar_sobras(self.db, self.pastas)
        self.assertEqual([t["episodeId"] for t in tiradas], [sobra])
        self.assertEqual(self._ids(), {viva})

    def test_sobra_pelo_mesmo_video_sai(self) -> None:
        viva = self._ep("Black Clover", "Black Clover", "S01E05", 5, "D:/ep05.mkv", True)
        sobra = self._ep("Black Clover TV", "Black Clover (velha)", "S01E05", 5, "D:/ep05.mkv", False)
        tirar_sobras(self.db, self.pastas)
        self.assertEqual(self._ids(), {viva})
        self.assertNotIn(sobra, self._ids())

    def test_com_favorito_fica(self) -> None:
        self.pastas.remember("Velho", "Novo")
        self._ep("Novo", "Novo", "S01E01", 1, "b.mkv", True)
        sobra = self._ep("Velho", "Velho", "S01E01", 1, "a.mkv", False)
        with self.db.connect() as c:
            sid = c.execute("SELECT id FROM shot WHERE episode_id=?", (sobra,)).fetchone()[0]
        self.db.toggle_favorite(int(sid), 0)
        self.assertEqual(tirar_sobras(self.db, self.pastas), [])
        self.assertIn(sobra, self._ids())

    def test_sumido_de_verdade_fica(self) -> None:
        sumido = self._ep("Bleach", "Bleach", "S01E03", 3, "x.mkv", False)
        self.assertEqual(tirar_sobras(self.db, self.pastas), [])
        self.assertIn(sumido, self._ids())

    def test_outro_episodio_nao_e_confundido(self) -> None:
        self.pastas.remember("Velho", "Novo")
        self._ep("Novo", "Novo", "S01E02", 2, "b.mkv", True)
        sumido = self._ep("Velho", "Velho", "S01E01", 1, "b.mkv", False)
        self.assertEqual(tirar_sobras(self.db, self.pastas), [])
        self.assertIn(sumido, self._ids())


if __name__ == "__main__":
    unittest.main()
