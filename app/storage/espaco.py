"""Liberar espaço: quais vídeos originais já podem sair do disco.

O disco do FAAH enche (12/2026: 20 GB livres de 447), e o que pesa são os
episódios baixados — depois de cortados e reconhecidos, o AnCut não precisa
mais deles. Este módulo só RESPONDE o que pode sair; quem apaga é a
interface, depois de a pessoa confirmar.

As travas, porque apagar o original não tem volta pelo app:

- todo clipe que o histórico conhece tem que estar no disco, inteiro, e ser
  mesmo daquela cena;
- episódio sem NENHUM personagem marcado não entra (falta analisar);
- o vídeo não pode morar dentro da pasta de cortes de um episódio;
- se o mesmo vídeo serve a dois registros, os dois têm que estar prontos.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

#: pode sair.
PRONTO = "pronto"
#: cortado, mas sem nenhum personagem marcado ainda.
SO_CORTADO = "so-cortado"
#: falta clipe no disco: o original é a única cópia do que sumiu.
FALTA_CORTE = "falta-corte"
#: os clipes da pasta são de outro corte (ver clipes.py): o original é o único
#: jeito de consertar.
TROCADO = "trocado"
#: mora junto dos cortes, ou serve a outro episódio que ainda não terminou.
PRESO = "preso"


def _chave(p: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def _clipes(raiz: Path, arquivos: list[str]) -> list[Path]:
    """Os clipes do episódio que FALTAM no disco (ou estão vazios).

    Lê cada pasta uma vez só: conferir 400 clipes um por um, vezes 160
    episódios, seriam 60 mil idas ao disco pra abrir uma janela.
    """
    pastas: dict[str, dict[str, int]] = {}
    faltam: list[Path] = []
    for rel in arquivos:
        p = raiz / rel
        mae = str(p.parent)
        if mae not in pastas:
            conteudo: dict[str, int] = {}
            try:
                with os.scandir(mae) as it:
                    for e in it:
                        try:
                            conteudo[e.name.lower()] = e.stat().st_size
                        except OSError:
                            pass
            except OSError:
                pass
            pastas[mae] = conteudo
        if pastas[mae].get(p.name.lower(), 0) <= 0:
            faltam.append(p)
    return faltam


def levantar(db) -> list[dict]:
    """Um registro por episódio que ainda tem o vídeo original no disco."""
    with db.connect() as c:
        eps = [dict(r) for r in c.execute(
            "SELECT e.id, e.season, e.episode, e.kind, e.output_root, e.source_file, "
            "       e.titulo, a.title AS anime_title "
            "FROM episode e JOIN anime a ON a.id = e.anime_id "
            "WHERE e.output_root IS NOT NULL AND e.source_file IS NOT NULL "
            "  AND e.source_file <> '' "
            "  AND EXISTS (SELECT 1 FROM shot s WHERE s.episode_id = e.id)"
        )]
        arquivos: dict[int, list[str]] = {}
        for r in c.execute("SELECT episode_id, file FROM shot"):
            arquivos.setdefault(int(r["episode_id"]), []).append(str(r["file"]))
        marcadas = {
            int(r["episode_id"]): int(r["n"]) for r in c.execute(
                "SELECT s.episode_id, COUNT(DISTINCT s.id) AS n FROM shot s "
                "JOIN shot_character sc ON sc.shot_id = s.id GROUP BY s.episode_id"
            )
        }
        raizes = [
            _chave(r["output_root"]) + os.sep
            for r in c.execute("SELECT output_root FROM episode WHERE output_root IS NOT NULL")
        ]

    saida: list[dict] = []
    for e in eps:
        fonte = Path(e["source_file"])
        try:
            if not fonte.is_file():
                continue
            tamanho = fonte.stat().st_size
        except OSError:
            continue
        eid = int(e["id"])
        chave = _chave(fonte)
        clipes = arquivos.get(eid, [])
        faltam = _clipes(Path(e["output_root"]), clipes)
        if any(chave.startswith(r) for r in raizes):
            estado = PRESO
        elif faltam:
            estado = FALTA_CORTE
        elif not marcadas.get(eid) and e["kind"] != "BROLL":
            # B-roll (trailer, gameplay) não tem elenco: cortado já é o fim.
            estado = SO_CORTADO
        else:
            estado = PRONTO
        saida.append({
            "episodeId": eid,
            "animeTitle": e["anime_title"],
            "season": e["season"],
            "episode": e["episode"],
            "kind": e["kind"],
            "titulo": e.get("titulo") or "",
            "episodeRoot": str(e["output_root"]),
            "source": str(fonte),
            "bytes": tamanho,
            "shots": len(clipes),
            "tagged": marcadas.get(eid, 0),
            "estado": estado,
            "_chave": chave,
        })

    # O mesmo vídeo em dois registros: só sai quando os dois estão prontos, e
    # o tamanho conta uma vez só.
    grupos: dict[str, list[dict]] = {}
    for r in saida:
        grupos.setdefault(r["_chave"], []).append(r)
    for g in grupos.values():
        if len(g) < 2:
            continue
        if any(r["estado"] != PRONTO for r in g):
            for r in g:
                if r["estado"] == PRONTO:
                    r["estado"] = PRESO
        for r in g[1:]:
            r["bytes"] = 0
    for r in saida:
        del r["_chave"]
    return saida


def conferir(db, ids: list[int], ao_andar=None) -> tuple[list[dict], list[dict]]:
    """(pode apagar, não pode) — a última olhada, na hora de apagar.

    Refaz o levantamento (o disco pode ter mudado desde que a janela abriu) e
    abre cada clipe: um MP4 pela metade tem tamanho mas não toca, e aqui é a
    última chance de descobrir isso com o original ainda vivo.

    `ao_andar(feitos, total)` a cada episódio. São dezenas de milhares de
    arquivos (39 mil no acervo do FAAH), por isso vários de uma vez.
    """
    from concurrent.futures import ThreadPoolExecutor

    from .. import clipes as conf
    from .. import legendas
    from ..keyframe_extractor import clipe_inteiro

    def olhar(c: tuple[Path, float]) -> str:
        if not clipe_inteiro(c[0]):
            return FALTA_CORTE
        return PRONTO if conf.bate(*c) else TROCADO

    querem = {int(i) for i in ids}
    todos = levantar(db)
    pedidos = [r for r in todos if r["episodeId"] in querem]
    with ThreadPoolExecutor(max_workers=16) as pool:
        for n, r in enumerate(pedidos, 1):
            if r["estado"] == PRONTO:
                raiz = Path(r["episodeRoot"])
                clipes = [(raiz / s["file"], s["end"] - s["start"])
                          for s in db.shots_for_episode(r["episodeId"])]
                vistos = list(pool.map(olhar, clipes))
                if FALTA_CORTE in vistos:
                    r["estado"] = FALTA_CORTE
                elif conf.pasta_trocada(vistos.count(TROCADO), len(vistos)):
                    r["estado"] = TROCADO
                else:
                    # As falas só existem dentro do original: é agora ou nunca.
                    try:
                        legendas.guardar(r["source"], raiz)
                    except Exception as e:  # noqa: BLE001 -- não segura a limpeza
                        print(f"[espaco] legenda nao guardada: {e}", file=sys.stderr, flush=True)
            if ao_andar is not None:
                ao_andar(n, len(pedidos))
    # Um clipe estragado segura o vídeo inteiro, mesmo pro outro registro.
    segura = {_chave(r["source"]) for r in todos if r["estado"] in (FALTA_CORTE, TROCADO)}
    for r in pedidos:
        if r["estado"] == PRONTO and _chave(r["source"]) in segura:
            r["estado"] = PRESO
    return (
        [r for r in pedidos if r["estado"] == PRONTO],
        [r for r in pedidos if r["estado"] != PRONTO],
    )
