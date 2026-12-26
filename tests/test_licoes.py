"""O que a pessoa corrige numa cena vale pro anime inteiro (matching/licoes).

Rodar da pasta do motor:
    python -m unittest tests.test_licoes
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from app.matching import licoes
from app.matching.embedding_engine import to_bytes
from app.storage.db import Database
from app.storage.marcar import desfazer, marcar_varias, remover_personagem

D = licoes.DIMENSAO


class LicoesTest(unittest.TestCase):
    """Nozel é o personagem; a Charmy está marcada como ele por engano. Os
    dois se parecem (0,8), e cada rosto varia um pouco em volta do dono."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.db = Database(self.t / "index.db")
        self.rng = np.random.default_rng(1)
        a = self.norma(self.rng.normal(size=D))
        b = self.rng.normal(size=D)
        b = self.norma(b - (b @ a) * a)
        self.nozel, self.charmy = a, self.norma(0.8 * a + 0.6 * b)
        self.anime = self.db.upsert_anime(anilist_id=1, title="Black Clover")
        self.cid = self.db.upsert_character(anime_id=self.anime, name="Nozel", anilist_id=None)
        with self.db.connect() as c:
            c.execute("UPDATE character SET embedding=? WHERE id=?", (to_bytes(a.astype(np.float32)), self.cid))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @staticmethod
    def norma(v):
        return v / np.linalg.norm(v)

    def rosto(self, dono):
        r = self.rng.normal(size=D)
        return self.norma(dono + 0.35 * self.norma(r)).astype(np.float32)

    def episodio(self, n: int, donos: list, marcar: bool = True) -> tuple[int, list[int]]:
        """Uma cena por dono (None = sem rosto), todas marcadas como Nozel."""
        raiz = self.t / "Black Clover" / f"S01E{n:02d}"
        for s in ("shots", "keyframes", "metadata"):
            (raiz / s).mkdir(parents=True)
        ep = self.db.upsert_episode(self.anime, 1, n, "x.mkv", "", root=str(raiz))
        self.db.set_episode_root(ep, str(raiz))
        arrays, index, ids = {}, {}, []
        for i, dono in enumerate(donos):
            (raiz / "shots" / f"{i:04d}.mp4").write_bytes(b"x")
            s = self.db.insert_shot(ep, i, f"shots\\{i:04d}.mp4", None, float(i), i + 1.0)
            ids.append(s)
            if dono is not None:
                index[str(raiz / "keyframes" / f"{i:04d}_1.jpg").lower()] = {"id": i, "mtime": 1, "size": 1}
                arrays[f"a{i}:embs"] = np.stack([self.rosto(dono)])
            if marcar:
                self.db.assign_character(s, self.cid, 0.88)
        np.savez(raiz / "metadata" / "face_cache.npz",
                 __meta__=np.array(json.dumps({"meta": {}, "index": index})), **arrays)
        (raiz / "metadata" / "shots.json").write_text("[]", encoding="utf-8")
        return ep, ids

    def marcadas(self, ep: int) -> set[int]:
        with self.db.connect() as c:
            return {int(r[0]) for r in c.execute(
                "SELECT s.idx FROM shot s JOIN shot_character sc ON sc.shot_id=s.id WHERE s.episode_id=?", (ep,))}

    def test_acha_o_mesmo_engano_neste_e_nos_outros(self) -> None:
        N, C = self.nozel, self.charmy
        e1, s1 = self.episodio(1, [N, N, N, N, C, C, C, N])
        _e2, s2 = self.episodio(2, [C, N, C, N, N])
        r = marcar_varias(self.db, [s1[4]], self.cid, remover=True)
        self.assertEqual([a[:2] for a in r["antes"]], [[s1[4], self.cid]])
        achou = {a["shotId"] for a in licoes.mesmo_rosto(self.db, self.cid, e1)}
        self.assertEqual(achou, {s1[5], s1[6], s2[0], s2[2]})

    def test_duas_pessoas_confundidas_com_a_mesma(self) -> None:
        """O padre e o soldado, os dois marcados como Nozel: "passar pra Yami"
        só pode levar o rosto que ela acabou de corrigir."""
        N, C = self.nozel, self.charmy
        b = self.rng.normal(size=D)
        outro = self.norma(0.8 * N + 0.6 * self.norma(b - (b @ N) * N))
        e1, s1 = self.episodio(1, [N, N, N, N, C, C, outro, outro])
        marcar_varias(self.db, [s1[4]], self.cid, remover=True)
        marcar_varias(self.db, [s1[6]], self.cid, remover=True)
        achou = {a["shotId"]: a["deAgora"] for a in licoes.mesmo_rosto(self.db, self.cid, e1, [s1[6]])}
        self.assertEqual(achou, {s1[5]: False, s1[7]: True})

    def test_tirar_mais_uma_da_mesma_pessoa(self) -> None:
        """Tirou o soldado ontem e outra cena dele hoje: é tudo o de agora."""
        N, C = self.nozel, self.charmy
        e1, s1 = self.episodio(1, [N, N, N, N, C, C, C, C, C])
        marcar_varias(self.db, [s1[4]], self.cid, remover=True)
        marcar_varias(self.db, [s1[5]], self.cid, remover=True)
        achou = licoes.mesmo_rosto(self.db, self.cid, e1, [s1[5]])
        self.assertEqual([a["deAgora"] for a in achou], [True] * 3)

    def test_o_que_ela_confirmou_nao_e_oferecido(self) -> None:
        N, C = self.nozel, self.charmy
        e1, s1 = self.episodio(1, [N, N, N, N, C, C, C])
        marcar_varias(self.db, [s1[5]], self.cid)
        marcar_varias(self.db, [s1[4]], self.cid, remover=True)
        achou = {a["shotId"] for a in licoes.mesmo_rosto(self.db, self.cid, e1)}
        self.assertNotIn(s1[5], achou)

    def test_episodio_novo_ja_nasce_corrigido(self) -> None:
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, _ = self.episodio(2, [N, C, N, C, N, None])
        nao = licoes.aplicar(self.db, e2)
        self.assertEqual({i for i, _c in nao}, {1, 3})
        self.assertEqual(self.marcadas(e2), {0, 2, 4, 5})

    def test_batizado_por_ela_vale_mais_que_a_licao(self) -> None:
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, _ = self.episodio(2, [N, C, N])
        self.assertEqual(licoes.aplicar(self.db, e2, {self.cid}), {})
        self.assertEqual(self.marcadas(e2), {0, 1, 2})

    def test_cena_sem_ninguem_tambem_fica_proibida(self) -> None:
        """A repescagem recebe a lista: não pode devolver o que foi rejeitado."""
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, _ = self.episodio(2, [N, C, C], marcar=False)
        self.assertEqual(set(licoes.proibidos(self.db, e2)), {(1, self.cid), (2, self.cid)})

    def test_marcada_a_mao_nao_sai(self) -> None:
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, s2 = self.episodio(2, [N, C, N])
        marcar_varias(self.db, [s2[1]], self.cid)
        self.assertEqual(licoes.aplicar(self.db, e2), {})
        self.assertEqual(self.marcadas(e2), {0, 1, 2})

    def test_sem_correcao_nao_le_nem_muda_nada(self) -> None:
        e1, s1 = self.episodio(1, [self.nozel, self.charmy])
        with self.db.connect() as c:  # tirado pelo Explorer: não ensina
            c.execute("INSERT INTO manual_override(episode_id,shot_idx,character_id,action) VALUES(?,?,?,'block')",
                      (e1, 1, self.cid))
        lidos = []
        guarda, licoes.rostos_das_cenas = licoes.rostos_das_cenas, lambda *a: lidos.append(a) or {}
        try:
            self.assertEqual(licoes.aplicar(self.db, e1), {})
        finally:
            licoes.rostos_das_cenas = guarda
        self.assertEqual(lidos, [])

    def _terminar(self, ep: int, **mais):
        """O fim de uma análise (a parte que todas dividem) neste episódio."""
        from app.config import Config
        from app.pipeline import Pipeline
        from app.providers.anime_provider import AnimeBundle
        from app.video_ingest import EpisodeInfo

        cfg = Config()
        cfg.cache_dir, cfg.output_dir = str(self.t / "cache"), str(self.t)
        p = Pipeline(cfg)
        p.db = self.db
        cenas = self.db.shots_for_episode(ep)
        raiz = self.t / "Black Clover" / "S01E02"
        with mock.patch.object(p, "_repescar") as repescar, mock.patch.object(p, "_indexar_cenas"):
            p._finalize_episode(
                cb=lambda *a: None, info=EpisodeInfo("Black Clover", 1, 2, self.t / "x.mkv"),
                episode_id=ep, episode_root=raiz, metadata_dir=raiz / "metadata",
                bundle=AnimeBundle(anilist_id=1, mal_id=None, title="Black Clover", title_english=None, characters=[]),
                refs_per_char={}, cut_results=[
                    (SimpleNamespace(idx=s["idx"], start=s["start"], end=s["end"]), raiz / s["file"], []) for s in cenas],
                shot_db_ids=[s["id"] for s in cenas], per_shot_names=[["Nozel"] for _ in cenas],
                name_to_id={"Nozel": self.cid}, characters_json=[], **mais)
        return repescar.call_args.args[-1]

    def test_a_analise_de_verdade_usa_a_correcao(self) -> None:
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, _ = self.episodio(2, [N, C, N, C, N])
        self.assertEqual(self._terminar(e2), {(1, self.cid), (3, self.cid)})
        self.assertEqual(self.marcadas(e2), {0, 2, 4})
        pasta = self.t / "Black Clover" / "S01E02" / "by_character" / "Nozel"
        self.assertEqual(sorted(f.name for f in pasta.iterdir()), ["0000.mp4", "0002.mp4", "0004.mp4"])

    def test_no_batismo_o_nome_dela_manda(self) -> None:
        N, C = self.nozel, self.charmy
        _e1, s1 = self.episodio(1, [N, N, N, N, N, C, C, C])
        marcar_varias(self.db, s1[5:], self.cid, remover=True)
        e2, _ = self.episodio(2, [N, C, N, C, N])
        self._terminar(e2, descoberta=True, batizados={self.cid})
        self.assertEqual(self.marcadas(e2), {0, 1, 2, 3, 4})

    def test_desfazer_volta_como_era(self) -> None:
        N, C = self.nozel, self.charmy
        e1, s1 = self.episodio(1, [N, N, N, C, C])
        r = marcar_varias(self.db, s1[3:], self.cid, remover=True)
        self.assertEqual(self.marcadas(e1), {0, 1, 2})
        self.assertEqual(desfazer(self.db, r["antes"]), 2)
        self.assertEqual(self.marcadas(e1), {0, 1, 2, 3, 4})
        self.assertEqual(licoes.mesmo_rosto(self.db, self.cid, e1), [])
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT confidence FROM shot_character WHERE shot_id=?", (s1[3],)).fetchone()[0], 0.88)

    def test_desfazer_uma_troca_de_personagem(self) -> None:
        N, C = self.nozel, self.charmy
        e1, s1 = self.episodio(1, [N, N, N, C])
        outro = self.db.upsert_character(anime_id=self.anime, name="Charmy", anilist_id=None)
        raiz = self.t / "Black Clover" / "S01E01" / "by_character" / "Charmy"
        a = marcar_varias(self.db, [s1[3]], self.cid, remover=True)["antes"]
        b = marcar_varias(self.db, [s1[3]], outro)["antes"]
        self.assertTrue((raiz / "0003.mp4").is_file())
        desfazer(self.db, a + b)
        self.assertEqual([c["id"] for c in self.db.characters_in_shot(s1[3])], [self.cid])
        self.assertFalse(raiz.exists())
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM manual_override").fetchone()[0], 0)

    def test_desfazer_guarda_a_confirmacao_antiga(self) -> None:
        e1, s1 = self.episodio(1, [self.nozel, self.nozel])
        marcar_varias(self.db, [s1[0]], self.cid)
        r = marcar_varias(self.db, [s1[0]], self.cid, remover=True)
        desfazer(self.db, r["antes"])
        with self.db.connect() as c:
            self.assertEqual(c.execute("SELECT action FROM manual_override").fetchone()[0], "add")
        self.assertEqual(self.marcadas(e1), {0, 1})

    def test_tirar_o_personagem_inteiro_ensina(self) -> None:
        N, C = self.nozel, self.charmy
        self.episodio(1, [N, N, N, N])
        e2, _ = self.episodio(2, [C, C, C])
        remover_personagem(self.db, e2, self.cid)
        e3, _ = self.episodio(3, [N, C])
        self.assertEqual({i for i, _c in licoes.aplicar(self.db, e3)}, {1})


if __name__ == "__main__":
    unittest.main()
