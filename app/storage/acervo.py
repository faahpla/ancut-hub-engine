"""Conferir acervo: os clipes de cada episódio são mesmo os que o histórico diz?

Até o motor 0.24 um clipe era reaproveitado só por existir (ver `clipes.py`),
e três episódios do FAAH ficaram com clipes de outro corte sem ninguém ver:
a tela mostra uma cena, o arquivo é outra. Aqui se procura isso no acervo
inteiro, lendo só o cabeçalho de cada clipe (100 mil em menos de um minuto).

O conserto depende do que sobrou:

- `recortar`: o vídeo original existe — a fila corta de novo;
- `renumerar`: idem, mas o nome do arquivo diz outro episódio ("- E06" que
  virou S01E01): corta no número certo;
- `sobra`: o número certo já existe; este aqui pode ser apagado;
- `acertar-tempos`: o original já saiu do disco. Os clipes são o que há, então
  o histórico passa a contar o que ELES são. Só este mexe aqui dentro.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .. import clipes
from ..video_ingest import parse_filename
from .metadata_writer import build_shot_payload, write_shots_json


def conferir(db, ao_andar: Callable[[int, int], None] | None = None,
             ids: set[int] | None = None) -> list[dict]:
    """Os episódios com clipe trocado ou estragado. Não muda nada."""
    with db.connect() as c:
        eps = [dict(r) for r in c.execute(
            "SELECT e.id, e.season, e.episode, e.kind, e.output_root, e.source_file, e.titulo, "
            "       a.title AS anime_title FROM episode e JOIN anime a ON a.id = e.anime_id "
            "WHERE e.output_root IS NOT NULL AND e.output_root <> ''"
        )]
        cenas: dict[int, list[tuple[str, float]]] = {}
        for r in c.execute("SELECT episode_id, file, start, end FROM shot"):
            cenas.setdefault(int(r["episode_id"]), []).append(
                (str(r["file"]), float(r["end"]) - float(r["start"])))
        marcadas = {int(r["episode_id"]): int(r["n"]) for r in c.execute(
            "SELECT s.episode_id, COUNT(DISTINCT s.id) AS n FROM shot s "
            "JOIN shot_character sc ON sc.shot_id = s.id GROUP BY s.episode_id")}

    alvo = [e for e in eps if cenas.get(int(e["id"])) and (ids is None or int(e["id"]) in ids)]
    total = sum(len(cenas[int(e["id"])]) for e in alvo)
    feitos = 0
    achados: list[dict] = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        for e in alvo:
            raiz, lista = Path(e["output_root"]), cenas[int(e["id"])]
            estados = list(pool.map(lambda c, r=raiz: _estado(r / c[0], c[1]), lista, chunksize=8))
            feitos += len(lista)
            if ao_andar is not None:
                ao_andar(feitos, total)
            trocados, ruins = estados.count("trocado"), estados.count("estragado")
            existem = len(lista) - estados.count("sumiu")
            if not clipes.pasta_trocada(trocados, existem):
                trocados = 0
            if trocados or ruins:
                achados.append(_problema(e, eps, len(lista), trocados, ruins, marcadas.get(int(e["id"]), 0)))
    return achados


def _estado(clipe: Path, dura: float) -> str:
    d = clipes.duracao(clipe)
    if d is None:
        # Clipe que a pessoa tirou pelo Explorer não é defeito.
        return "estragado" if clipe.is_file() else "sumiu"
    return "" if abs(d - dura) <= clipes.TOLERANCIA else "trocado"


def _problema(e: dict, eps: list[dict], total: int, trocados: int, ruins: int, marcadas: int) -> dict:
    fonte = Path(e["source_file"]) if e["source_file"] else None
    existe = bool(fonte and fonte.is_file())
    certo = _numero_certo(e, fonte) if trocados else None
    if not existe:
        acao = "acertar-tempos" if trocados else "nada"
    elif certo is None:
        acao = "recortar"
    else:
        ja = any(
            o["id"] != e["id"] and not o["kind"] and o["season"] == certo[0] and o["episode"] == certo[1]
            and str(o["source_file"] or "").lower() == str(fonte).lower()
            for o in eps
        )
        acao = "sobra" if ja else "renumerar"
    return {
        "episodeId": int(e["id"]),
        "animeTitle": e["anime_title"],
        "season": e["season"],
        "episode": e["episode"],
        "kind": e["kind"] or "",
        "titulo": e.get("titulo") or "",
        "episodeRoot": str(e["output_root"]),
        "source": str(fonte or ""),
        "sourceExists": existe,
        "shots": total,
        "tagged": marcadas,
        "trocados": trocados,
        "estragados": ruins,
        "acao": acao,
        "certo": {"season": certo[0], "episode": certo[1]} if certo else None,
    }


def _numero_certo(e: dict, fonte: Path | None) -> tuple[int, int] | None:
    """(temporada, episódio) do nome do arquivo, se não é o do histórico.

    Só quando o histórico diz S01E01: é o que sai quando o nome não é
    entendido. Outro número foi alguém que digitou, e quem digitou sabe.
    """
    if fonte is None or e["kind"] or (e["season"], e["episode"]) != (1, 1):
        return None
    i = parse_filename(fonte)
    return None if i.kind or (i.season, i.episode) == (1, 1) else (i.season, i.episode)


_CLIPE = re.compile(r"(\d{4})\.mp4")


def acertar_tempos(db, episode_id: int) -> dict:
    """O histórico passa a contar o que os clipes da pasta são.

    Sem o vídeo original não há como recortar. Os clipes estão inteiros e em
    ordem, e as marcas foram feitas olhando pra eles: o que está errado são
    os tempos — e as cenas que o corte novo escondeu. As que já estavam no
    histórico continuam com personagem e favorito; as escondidas entram.
    """
    with db.connect() as c:
        e = c.execute(
            "SELECT e.*, a.title AS anime_title FROM episode e JOIN anime a ON a.id = e.anime_id WHERE e.id=?",
            (episode_id,)).fetchone()
    if e is None or not e["output_root"]:
        raise ValueError("Episódio não encontrado.")
    e = dict(e)
    if e["source_file"] and Path(e["source_file"]).is_file():
        raise ValueError("O vídeo original ainda existe: o certo é cortar de novo.")
    raiz = Path(e["output_root"])
    linhas = {int(s["idx"]): dict(s) for s in db.shots_for_episode(episode_id)}
    arquivos = {i: raiz / str(s["file"]) for i, s in linhas.items()}
    for arq in (raiz / "shots").iterdir():
        m = _CLIPE.fullmatch(arq.name)
        if m:
            arquivos.setdefault(int(m.group(1)), arq)

    t, tempos, novas = 0.0, {}, []
    for idx in sorted(arquivos):
        d = clipes.duracao(arquivos[idx])
        if d is None:
            continue  # sumiu ou não abre: a cena fica como estava
        tempos[idx] = (round(t, 3), round(t + d, 3))
        t += d
        if idx not in linhas:
            novas.append(idx)
    with db.connect() as c:
        for idx, (a, b) in tempos.items():
            if idx in linhas:
                c.execute("UPDATE shot SET start=?, end=?, duration=? WHERE id=?",
                          (a, b, b - a, linhas[idx]["id"]))
    for idx in novas:
        quadros = sorted((raiz / "keyframes").glob(f"{idx:04d}_*.jpg"))
        meio = quadros[len(quadros) // 2] if quadros else None
        db.insert_shot(episode_id, idx, str(arquivos[idx].relative_to(raiz)),
                       str(meio.relative_to(raiz)) if meio else None, *tempos[idx])

    _regravar_json(db, e, raiz, tempos)
    return {"episodeId": episode_id, "acertadas": len(tempos) - len(novas), "novas": len(novas)}


def _regravar_json(db, e: dict, raiz: Path, tempos: dict[int, tuple[float, float]]) -> None:
    marcas = db.assignments_for_episode(int(e["id"]))
    payload = [
        build_shot_payload(
            dict(s), e["anime_title"], e["season"], e["episode"],
            [{"name": a["name"], "confidence": float(a["confidence"] or 0.0)} for a in marcas.get(s["id"], [])],
            e["kind"] or "", e.get("titulo") or "",
        )
        for s in db.shots_for_episode(int(e["id"]))
    ]
    write_shots_json(raiz / "metadata" / "shots.json", payload)
    # O shot_bounds.json também: é dele que sairia o próximo reaproveitamento.
    arq = raiz / "metadata" / "shot_bounds.json"
    try:
        b = json.loads(arq.read_text(encoding="utf-8"))
        b["shots"] = [{"idx": i, "start": a, "end": f} for i, (a, f) in sorted(tempos.items())]
        arq.write_text(json.dumps(b, indent=2), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass
