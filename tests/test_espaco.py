"""Liberar espaço: só sai do disco o vídeo original que não faz mais falta.

Apagar o original não tem volta pelo app, então o que importa testar é o NÃO:
episódio sem personagem, com corte faltando, com clipe pela metade, com o
vídeo dentro da própria pasta de cortes, ou dividido com outro que não
terminou.

    python -m unittest discover -s tests -p "test_espaco.py"
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.storage.db import Database
from app.storage.espaco import FALTA_CORTE, PRESO, PRONTO, SO_CORTADO, TROCADO, conferir, levantar

from tests.mp4_de_mentira import clipe as mp4

#: Um MP4 de mentira com a duração que o histórico diz (1 s por cena).
INTEIRO = mp4(1.0)
#: Pela metade: o mdat promete mais bytes do que há.
METADE = (8).to_bytes(4, "big") + b"ftyp" + (999).to_bytes(4, "big") + b"mdat"


class EspacoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self.tmp.name)
        self.db = Database(self.raiz / "index.db")
        self.anime = self.db.upsert_anime(anilist_id=None, title="Teste")
        self.lucy = self.db.upsert_character(anime_id=self.anime, name="Lucy", anilist_id=None)
        (self.raiz / "Episodios").mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _ep(self, n: int, *, gente: bool = True, fonte: Path | None = None,
            cenas: int = 3, kind: str = "", clipe: bytes = INTEIRO) -> tuple[int, Path]:
        raiz = self.raiz / "Animes" / "Teste" / f"S01E{n:02d}{kind}"
        (raiz / "shots").mkdir(parents=True)
        fonte = fonte or self.raiz / "Episodios" / f"ep{n}{kind}.mkv"
        fonte.parent.mkdir(parents=True, exist_ok=True)
        fonte.write_bytes(b"x" * 100)
        eid = self.db.upsert_episode(self.anime, 1, n, str(fonte), kind, root=str(raiz))
        self.db.set_episode_root(eid, str(raiz))
        for i in range(cenas):
            (raiz / "shots" / f"{i:04d}.mp4").write_bytes(clipe)
            sid = self.db.insert_shot(eid, i, f"shots\\{i:04d}.mp4", None, float(i), i + 1.0)
            if gente and i == 0:
                self.db.assign_character(sid, self.lucy, 0.9)
        return eid, raiz

    def _estados(self) -> dict[int, str]:
        return {r["episodeId"]: r["estado"] for r in levantar(self.db)}

    def test_pronto(self) -> None:
        eid, _ = self._ep(1)
        (r,) = levantar(self.db)
        self.assertEqual((r["episodeId"], r["estado"], r["bytes"], r["shots"], r["tagged"]),
                         (eid, PRONTO, 100, 3, 1))

    def test_so_cortado_nao_sai(self) -> None:
        eid, _ = self._ep(1, gente=False)
        self.assertEqual(self._estados(), {eid: SO_CORTADO})
        self.assertEqual(conferir(self.db, [eid])[0], [])

    def test_corte_faltando_nao_sai(self) -> None:
        eid, raiz = self._ep(1)
        (raiz / "shots" / "0002.mp4").unlink()
        self.assertEqual(self._estados(), {eid: FALTA_CORTE})

    def test_clipes_de_outro_corte_nao_sai(self) -> None:
        eid, _ = self._ep(1, clipe=mp4(4.0))
        sim, nao = conferir(self.db, [eid])
        self.assertEqual((sim, [r["estado"] for r in nao]), ([], [TROCADO]))

    def test_corte_vazio_nao_sai(self) -> None:
        eid, raiz = self._ep(1)
        (raiz / "shots" / "0001.mp4").write_bytes(b"")
        self.assertEqual(self._estados(), {eid: FALTA_CORTE})

    def test_pasta_dos_cortes_sumiu(self) -> None:
        import shutil

        eid, raiz = self._ep(1)
        shutil.rmtree(raiz)
        self.assertEqual(self._estados(), {eid: FALTA_CORTE})

    def test_clipe_pela_metade_so_a_conferencia_pega(self) -> None:
        eid, _ = self._ep(1, clipe=METADE)
        self.assertEqual(self._estados(), {eid: PRONTO})
        sim, nao = conferir(self.db, [eid])
        self.assertEqual(sim, [])
        self.assertEqual([r["estado"] for r in nao], [FALTA_CORTE])

    def test_video_dentro_da_pasta_de_cortes(self) -> None:
        eid, raiz = self._ep(1)
        dentro = raiz / "original.mkv"
        dentro.write_bytes(b"x")
        with self.db.connect() as c:
            c.execute("UPDATE episode SET source_file=? WHERE id=?", (str(dentro), eid))
        self.assertEqual(self._estados(), {eid: PRESO})

    def test_broll_cortado_ja_serve(self) -> None:
        eid, _ = self._ep(1, gente=False, kind="BROLL")
        self.assertEqual(self._estados(), {eid: PRONTO})

    def test_sem_original_nao_aparece(self) -> None:
        self._ep(1, fonte=self.raiz / "Episodios" / "some.mkv")
        (self.raiz / "Episodios" / "some.mkv").unlink()
        self.assertEqual(levantar(self.db), [])

    def test_mesmo_video_em_dois_episodios(self) -> None:
        fonte = self.raiz / "Episodios" / "duplo.mkv"
        a, _ = self._ep(1, fonte=fonte)
        b, _ = self._ep(2, fonte=fonte, gente=False)
        self.assertEqual(self._estados(), {a: PRESO, b: SO_CORTADO})
        self.assertEqual(conferir(self.db, [a])[0], [])

    def test_mesmo_video_os_dois_prontos_conta_uma_vez(self) -> None:
        fonte = self.raiz / "Episodios" / "duplo.mkv"
        a, _ = self._ep(1, fonte=fonte)
        b, _ = self._ep(2, fonte=fonte)
        self.assertEqual(self._estados(), {a: PRONTO, b: PRONTO})
        self.assertEqual(sum(r["bytes"] for r in levantar(self.db)), 100)

    def test_mesmo_video_clipe_estragado_no_outro(self) -> None:
        fonte = self.raiz / "Episodios" / "duplo.mkv"
        a, _ = self._ep(1, fonte=fonte)
        b, _ = self._ep(2, fonte=fonte, clipe=METADE)
        sim, nao = conferir(self.db, [a, b])
        self.assertEqual(sim, [])
        self.assertEqual({r["episodeId"]: r["estado"] for r in nao}, {a: PRESO, b: FALTA_CORTE})

    def test_conferir_so_os_pedidos(self) -> None:
        a, _ = self._ep(1)
        self._ep(2)
        andou: list[tuple[int, int]] = []
        sim, nao = conferir(self.db, [a], ao_andar=lambda n, t: andou.append((n, t)))
        self.assertEqual(([r["episodeId"] for r in sim], nao, andou), ([a], [], [(1, 1)]))


if __name__ == "__main__":
    unittest.main()
