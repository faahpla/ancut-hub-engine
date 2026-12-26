"""O que é dito em cada cena, pra achar a cena pela fala.

A legenda mora no vídeo original, e o original costuma ir embora depois do
corte (Liberar espaço). Então o texto é guardado em `metadata/legenda.json`
do episódio, uma vez: na análise, na primeira busca, ou logo antes de apagar o
original. Sem o original e sem o arquivo guardado, não há o que ler.

Guarda português e inglês, quando tem: o FAAH escreve em português, e metade
do acervo dele só tem legenda em inglês.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Callable

from . import falas as _falas

ARQUIVO = "legenda.json"
VERSAO = 1
#: Legenda em texto. PGS/VobSub são imagens: não dá pra ler sem OCR.
_TEXTO = {"ass", "ssa", "subrip", "mov_text", "webvtt", "text"}
_FORA = re.compile(r"sign|song|forc|lyric|karaok|ttitle|nep", re.I)
_MARCA = re.compile(r"\{[^}]*\}")
_HTML = re.compile(r"<[^>]+>")
#: Letreiro posicionado na tela, desenho e letra de música sílaba a sílaba.
_LETREIRO = re.compile(r"\\(?:pos|move|clip|iclip|p[1-9]|k|K|kf|ko)\b|\\(?:pos|move|k\d|K\d|kf\d|ko\d)")


def _idioma(faixa: dict) -> str:
    tags = faixa.get("tags") or {}
    lingua = str(tags.get("language") or "").lower()
    titulo = str(tags.get("title") or "").lower()
    if lingua in ("por", "pt", "pob", "pt-br") or "portug" in titulo or "brazil" in titulo:
        return "pt"
    if lingua in ("eng", "en") or not lingua or lingua == "und":
        return "en"
    return ""


def escolher(faixas: list[dict]) -> dict[str, int]:
    """{idioma: índice da faixa}: a de diálogo de cada idioma que interessa."""
    saida: dict[str, int] = {}
    for lingua in ("pt", "en"):
        boas = []
        for f in faixas:
            titulo = str((f.get("tags") or {}).get("title") or "")
            if f.get("codec_name") not in _TEXTO or _idioma(f) != lingua or _FORA.search(titulo):
                continue
            # A do Brasil antes da de Portugal; ASS antes (é a que traz quem
            # fala, ver falas.py); a pra surdos por último.
            boas.append((
                lingua == "pt" and "brazil" not in titulo.lower() and "brasil" not in titulo.lower(),
                bool(re.search(r"\bcc\b|sdh", titulo, re.I)),
                f.get("codec_name") not in ("ass", "ssa"),
                int(f.get("index", 0)),
            ))
        if boas:
            saida[lingua] = min(boas)[-1]
    return saida


def limpar(texto: str) -> str:
    """O texto como se lê na tela, ou vazio se é letreiro/desenho/música."""
    if _LETREIRO.search("".join(_MARCA.findall(texto))):
        return ""
    t = _HTML.sub("", _MARCA.sub("", texto))
    t = t.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    return " ".join(t.split())


def ler_dialogos(ass: str) -> list[list]:
    """[[início, fim, texto]] de uma legenda ASS (o ffmpeg converte as outras)."""
    cols: list[str] | None = None
    saida: list[list] = []
    vistos: set[tuple] = set()
    for linha in ass.splitlines():
        if linha.startswith("Format:") and cols is None and "Text" in linha:
            cols = [c.strip().lower() for c in linha[7:].split(",")]
        elif linha.startswith("Dialogue:") and cols:
            partes = linha[9:].split(",", len(cols) - 1)
            if len(partes) < len(cols):
                continue
            reg = dict(zip(cols, partes))
            ini, fim = _falas._segundos(reg.get("start", "")), _falas._segundos(reg.get("end", ""))
            texto = limpar(reg.get("text", ""))
            if ini < 0 or fim <= ini or not texto:
                continue
            chave = (round(ini, 1), texto)
            if chave not in vistos:
                vistos.add(chave)
                saida.append([round(ini, 2), round(fim, 2), texto])
    return sorted(saida)


def _extrair(video: Path, indices: list[int]) -> dict[int, str]:
    """As faixas pedidas, numa passada só: o que demora é atravessar o arquivo
    inteiro, e isso custa o mesmo pra uma faixa ou três."""
    from .ffmpeg_locate import ffmpeg_binary

    if not indices:
        return {}
    with tempfile.TemporaryDirectory(prefix="ancut-leg-") as t:
        cmd = [str(ffmpeg_binary()), "-v", "error", "-y", "-i", str(video)]
        for i in indices:
            cmd += ["-map", f"0:{i}", "-c:s", "ass", "-f", "ass", str(Path(t) / f"{i}.ass")]
        try:
            subprocess.run(cmd, capture_output=True, timeout=600, creationflags=_falas._SEM_JANELA)
        except Exception:  # noqa: BLE001 -- legenda é bônus
            return {}
        saida = {}
        for i in indices:
            try:
                saida[i] = (Path(t) / f"{i}.ass").read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
        return saida


def ler_do_video(video: Path) -> dict | None:
    """{"pt": [...], "en": [...]} do vídeo. None = não deu pra abrir."""
    if not video.is_file():
        return None
    qual = escolher(_falas._faixas(video))
    textos = _extrair(video, sorted(set(qual.values())))
    if qual and not textos:
        return None
    for i, t in textos.items():
        _falas.lembrar(video, i, t)  # quem fala sai daqui, sem ler de novo
    return {lingua: ler_dialogos(textos.get(i, "")) for lingua, i in qual.items()}


def guardada(raiz: Path) -> dict | None:
    try:
        d = json.loads((Path(raiz) / "metadata" / ARQUIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("versao") == VERSAO else None


def _vale(d: dict | None, video: Path) -> bool:
    """O guardado é DESTE vídeo? (Vídeo que não existe mais não desmente.)"""
    if d is None:
        return False
    try:
        return d.get("tamanho") == video.stat().st_size
    except OSError:
        return True


def _gravar(raiz: Path, video: Path, dialogos: dict) -> None:
    pasta = Path(raiz) / "metadata"
    try:
        if not pasta.is_dir():
            return  # a pasta do episódio foi embora: não se recria
        tam = video.stat().st_size
        tmp = pasta / (ARQUIVO + ".tmp")
        tmp.write_text(
            json.dumps({"versao": VERSAO, "video": video.name, "tamanho": tam, **dialogos},
                       ensure_ascii=False), encoding="utf-8")
        tmp.replace(pasta / ARQUIVO)
    except OSError:
        pass


def guardar(video: Path | str, raiz: Path | str) -> bool:
    """Garante a legenda do episódio no disco. True se está (ou se o vídeo não
    tem legenda em texto: também é uma resposta, e fica guardada)."""
    video, raiz = Path(video), Path(raiz)
    if _vale(guardada(raiz), video):
        return True
    d = ler_do_video(video)
    if d is None:
        return False
    _gravar(raiz, video, d)
    return True


def guardar_por_tras(video: Path | str, raiz: Path | str) -> threading.Thread:
    """Guarda a legenda enquanto o episódio é cortado, sem ninguém esperar: o
    arquivo já está sendo lido pra achar os cortes, e esta passada pega quase
    tudo da memória do Windows. A thread não é daemon: se a análise acabar
    antes, o processo ainda espera a legenda ser gravada."""
    def rodar() -> None:
        try:
            guardar(video, raiz)
        except Exception as e:  # noqa: BLE001 -- legenda é bônus
            print(f"[CorteCenas] Legenda nao guardada: {e}", flush=True)

    t = threading.Thread(target=rodar, name="legenda")
    t.start()
    return t


# ---------------------------------------------------------------------------
# A busca
# ---------------------------------------------------------------------------


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^\w\s]", " ", t.replace("'", "")).split())


#: Palavras que quase toda fala tem: sozinhas não acham nada.
_VAZIAS = set(
    "a o e os as um uma de do da dos das em no na nos nas que se por para pra com eu voce ele ela "
    "me te lhe isso isto esse essa este esta the an of to in on is are was i you he she it we they "
    "and or that this my your".split()
)


def nota(consulta: str, fala: str) -> float:
    """0 (nada a ver) a 1 (é a frase). Os dois já normalizados."""
    if not consulta or not fala:
        return 0.0
    if f" {consulta} " in f" {fala} ":
        return 1.0
    if len(consulta) >= 4 and consulta in fala:
        return 0.97
    palavras = consulta.split()
    fortes = [p for p in palavras if p not in _VAZIAS] or palavras
    tem = set(fala.split())
    if all(p in tem for p in fortes):
        return 0.9
    # "prometo" acha "prometi": quem lembra da fala erra a terminação. Vale
    # menos, porque "capitão" também acha "capital" assim.
    def bate(p: str) -> bool:
        return p in tem or (len(p) >= 5 and any(t.startswith(p[:-2]) for t in tem))

    fracao = sum(map(bate, fortes)) / len(fortes)
    return 0.8 * fracao if fracao == 1 or (len(fortes) >= 3 and fracao >= 0.6) else 0.0


def procurar(dialogos: list[list], consulta: str) -> list[tuple[float, float, float, str]]:
    """[(nota, início, fim, texto)] das falas que batem com a consulta."""
    alvo = normalizar(consulta)
    normais = [normalizar(d[2]) for d in dialogos]
    saida = []
    for i, (ini, fim, texto) in enumerate(dialogos):
        n = nota(alvo, normais[i])
        # A frase partida em duas legendas seguidas.
        if n < 1.0 and i + 1 < len(dialogos) and 0 <= dialogos[i + 1][0] - fim < 1.5:
            junta = f"{normais[i]} {normais[i + 1]}"
            if f" {alvo} " in f" {junta} " and f" {alvo} " not in f" {normais[i + 1]} ":
                n, fim, texto = 1.0, dialogos[i + 1][1], f"{texto} {dialogos[i + 1][2]}"
        if n > 0:
            saida.append((n, float(ini), float(fim), texto))
    return saida


def buscar(db, output_dir: Path | str, episode_ids: list[int], consulta: str, limite: int,
           progresso: Callable[[int, int], None] | None = None,
           parcial: Callable[[dict], None] | None = None) -> dict:
    """As cenas em que alguém diz a `consulta`, com a fala.

    Episódio com o original no disco e sem legenda guardada é lido agora (só
    na primeira vez, uns segundos cada). Enquanto isso, `parcial` já recebe o
    que os episódios prontos deram.
    """
    with db.connect() as c:
        eps = [dict(r) for r in c.execute(
            "SELECT id, output_root, source_file, season, episode, kind FROM episode "
            f"WHERE id IN ({','.join('?' * len(episode_ids))}) AND output_root IS NOT NULL",
            [int(i) for i in episode_ids])] if episode_ids else []
    eps = [e for e in eps if Path(e["output_root"]).is_dir()]
    falta = [e for e in eps if e["source_file"] and Path(e["source_file"]).is_file()
             and not _vale(guardada(Path(e["output_root"])), Path(e["source_file"]))]
    if falta and parcial and len(falta) < len(eps):
        ids = {e["id"] for e in falta}
        parcial(_montar(db, output_dir, [e for e in eps if e["id"] not in ids], consulta, limite))
    for n, e in enumerate(falta):
        if progresso:
            progresso(n, len(falta))
        guardar(e["source_file"], e["output_root"])
    if falta and progresso:
        progresso(len(falta), len(falta))
    return _montar(db, output_dir, eps, consulta, limite)


def _montar(db, output_dir: Path | str, eps: list[dict], consulta: str, limite: int) -> dict:
    from .storage.personagens import _rel

    base = Path(output_dir).resolve()
    achados: list[tuple[float, dict, float, float, str]] = []
    sem = so_ingles = 0
    for e in eps:
        d = guardada(Path(e["output_root"]))
        if d is None or not (d.get("pt") or d.get("en")):
            sem += 1
            continue
        so_ingles += not d.get("pt")
        por_lingua = {lg: procurar(d.get(lg) or [], consulta) for lg in ("pt", "en")}
        # A língua em que a frase foi escrita é a que bate melhor.
        melhor = max(por_lingua.values(), key=lambda r: max((x[0] for x in r), default=0.0))
        achados.extend((n, e, a, b, t) for n, a, b, t in melhor)
    if any(n >= 0.9 for n, *_ in achados):
        achados = [a for a in achados if a[0] >= 0.9]  # achou a frase: sem os "parecidos"
    achados.sort(key=lambda a: (-a[0], a[1]["season"], a[1]["episode"], a[2]))

    saida: list[dict] = []
    por_cena: dict[int, dict] = {}
    cenas_de: dict[int, list] = {}
    for n, e, ini, fim, texto in achados:
        if len(saida) >= limite:
            break
        if e["id"] not in cenas_de:
            with db.connect() as c:
                cenas_de[e["id"]] = [dict(r) for r in c.execute(
                    "SELECT id, idx, file, keyframe, start, end, duration FROM shot WHERE episode_id=?",
                    (e["id"],))]
        junto = [(min(fim, s["end"]) - max(ini, s["start"]), s) for s in cenas_de[e["id"]]]
        junto = [x for x in junto if x[0] > 0]
        if not junto:
            continue  # dita numa parte pulada (abertura) ou numa cena apagada
        s = max(junto, key=lambda x: x[0])[1]
        if s["id"] in por_cena:
            por_cena[s["id"]]["fala"] += f" / {texto}"
            continue
        raiz = Path(e["output_root"])
        arquivo = raiz / str(s["file"] or "")
        linha = {
            "id": s["id"], "idx": s["idx"], "file": _rel(str(arquivo), base),
            "keyframe": _rel(str(raiz / s["keyframe"]), base) if s["keyframe"] else "",
            "absolute": str(arquivo), "duration": s["duration"], "confidence": None,
            "anime": raiz.parent.name, "season": e["season"], "episode": e["episode"],
            "kind": e["kind"] or "", "episodeId": e["id"], "fala": texto,
        }
        por_cena[s["id"]] = linha
        saida.append(linha)
    return {"shots": saida, "total": len(eps), "semLegenda": sem, "soIngles": so_ingles}
