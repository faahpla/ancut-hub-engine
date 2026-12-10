"""As cenas de um episódio cujo vídeo original já saiu do disco.

Quem libera espaço apaga o vídeo original e fica só com os cortes (FAAH,
12/2026). Reconhecer personagem não precisa dele: o YOLO e o CLIP olham os
quadros de `keyframes/`, e os clipes já estão em `shots/`. O que faltava era
montar a lista de cenas sem passar pela detecção, que lê o vídeo.

Vale o que o BANCO diz — é ele que sabe das cenas juntadas e apagadas à mão.
Sem linha no banco (análise que morreu no meio), vale o `shots.json`.
"""
from __future__ import annotations

from pathlib import Path

from ..keyframe_extractor import extract_keyframes_batch, frame_numbers_for, jpg_inteiro
from ..shot_detection import ShotBounds

Cena = tuple[ShotBounds, Path, list[Path]]


def _linhas(db, raiz: Path) -> list[dict]:
    with db.connect() as c:
        ep = c.execute(
            "SELECT e.id FROM episode e WHERE lower(e.output_root) = lower(?) "
            "AND EXISTS (SELECT 1 FROM shot s WHERE s.episode_id = e.id) "
            "ORDER BY e.id DESC",
            (str(raiz),),
        ).fetchone()
    if ep is not None:
        return db.shots_for_episode(int(ep["id"]))
    return _linhas_do_json(raiz)


def _linhas_do_json(raiz: Path) -> list[dict]:
    from .recovery import _read_shots

    linhas = []
    for s in _read_shots(raiz):
        try:
            linhas.append({
                "idx": int(str(s.get("shot_id", "")).lstrip("0") or 0),
                "file": str(s["file"]),
                "start": float(s.get("start") or 0.0),
                "end": float(s.get("end") or 0.0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return linhas


def _quadros_do_disco(pasta: Path) -> dict[int, list[Path]]:
    """{cena: quadros} lendo a pasta uma vez só."""
    achados: dict[int, list[Path]] = {}
    if not pasta.is_dir():
        return achados
    for p in sorted(pasta.glob("*.jpg")):
        try:
            idx = int(p.name.split("_", 1)[0])
        except ValueError:
            continue
        if jpg_inteiro(p):
            achados.setdefault(idx, []).append(p)
    return achados


def _quadros_do_clipe(clipe: Path, cena: ShotBounds, pasta: Path, quantos: int) -> list[Path]:
    """Cena sem quadro guardado: tira do próprio clipe."""
    import cv2

    try:
        v = cv2.VideoCapture(str(clipe))
        fps = v.get(cv2.CAP_PROP_FPS) if v.isOpened() else 0.0
        v.release()
        pasta.mkdir(parents=True, exist_ok=True)
        no_clipe = ShotBounds(idx=cena.idx, start=0.0, end=max(cena.end - cena.start, 0.0))
        return extract_keyframes_batch(
            clipe, [(cena.idx, frame_numbers_for(no_clipe, fps or 24.0, quantos))], pasta
        ).get(cena.idx, [])
    except Exception as e:  # noqa: BLE001 — sem quadro a cena segue viva, só sem rosto
        print(f"[CorteCenas] cena {cena.idx}: sem quadro ({e})", flush=True)
        return []


def cenas_ja_cortadas(db, raiz: Path, quadros_por_cena: int = 3) -> list[Cena]:
    """[(cena, clipe, quadros)] do que já está na pasta. Vazio = nada pra usar."""
    raiz = Path(raiz)
    pasta_kf = raiz / "keyframes"
    quadros = _quadros_do_disco(pasta_kf)
    saida: list[Cena] = []
    for l in _linhas(db, raiz):
        clipe = raiz / str(l["file"])
        if not clipe.is_file():
            continue  # clipe apagado no Explorer: a cena não existe mais
        cena = ShotBounds(idx=int(l["idx"]), start=float(l["start"]), end=float(l["end"]))
        kfs = quadros.get(cena.idx) or _quadros_do_clipe(clipe, cena, pasta_kf, quadros_por_cena)
        saida.append((cena, clipe, sorted(kfs)))
    saida.sort(key=lambda t: t[0].idx)
    return saida
