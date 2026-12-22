"""Os cortes do PRÓXIMO episódio da fila, achados enquanto o atual ainda roda.

Achar onde cada cena começa custa uns 100 s por episódio e usa o processador;
cortar usa o codificador da placa, e reconhecer, a placa. Na fila, um esperava
o outro à toa. O app abre este modo num processo separado, de prioridade baixa,
e a análise do próximo episódio encontra a resposta pronta — ou, se ainda está
no meio, espera o que falta em vez de começar outra vez.

O resultado NÃO vai pra pasta do episódio: lá o `shot_bounds.json` diz de que
vídeo os clipes são (ver `clipes.py`), e escrever nele antes da hora esconderia
que a pasta é de outro.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

from .shot_detection import Cortes, ShotBounds, detect_shots

PASTA = "cortes_adiantados"
#: O `.andando` é reescrito enquanto a detecção anda; velho assim, quem
#: escrevia morreu.
VIVO_S = 15.0
#: Resultado que ninguém usou.
VALIDADE_S = 7 * 86400


def _arquivo(cache: Path, video: Path, chave: dict) -> Path | None:
    try:
        st = Path(video).stat()
    except OSError:
        return None
    quem = json.dumps([str(video).lower(), st.st_size, int(st.st_mtime), chave], sort_keys=True)
    return cache / PASTA / f"{hashlib.sha1(quem.encode('utf-8')).hexdigest()[:20]}.json"


def adiantar(cache: Path, video: Path, chave: dict, avisar: Callable[[float], None] | None = None) -> bool:
    """Acha os cortes e guarda. False = já estava feito, ou alguém está fazendo.

    `chave`: os argumentos do `detect_shots`. Outros números, outro resultado.
    """
    destino = _arquivo(cache, video, chave)
    if destino is None:
        raise FileNotFoundError(str(video))
    destino.parent.mkdir(parents=True, exist_ok=True)
    _limpar(destino.parent)
    andando = destino.with_suffix(".andando")
    if destino.is_file() or _vivo(andando) is not None:
        return False
    fracao = [0.0]
    acabou = threading.Event()

    def progresso(f: float) -> None:
        fracao[0] = f
        if avisar is not None:
            avisar(f)

    def bater() -> None:
        # Num relógio próprio: abrir o vídeo e a conta do fim não dão notícia.
        while not acabou.wait(1.0):
            _escrever(andando, f"{fracao[0]:.4f}")

    _escrever(andando, "0")
    relogio = threading.Thread(target=bater, name="adiantado", daemon=True)
    relogio.start()
    try:
        shots = detect_shots(video, on_progress=progresso, **chave)
        _escrever(destino, json.dumps({
            "detector": getattr(shots, "detector", ""),
            "shots": [[s.idx, s.start, s.end] for s in shots],
        }))
    finally:
        acabou.set()
        relogio.join()
        andando.unlink(missing_ok=True)
    return True


def pegar(cache: Path, video: Path, chave: dict,
          progresso: Callable[[float], None] | None = None) -> Cortes | None:
    """Os cortes adiantados deste vídeo (None = não há: detecte). Com o
    adiantamento no meio, espera por ele. Quem pega, apaga."""
    destino = _arquivo(cache, video, chave)
    if destino is None:
        return None
    andando = destino.with_suffix(".andando")
    while not destino.is_file():
        f = _vivo(andando)
        if f is None:
            # Entre o fim da conta e esta olhada ele pode ter acabado.
            if destino.is_file():
                break
            return None
        if progresso is not None:
            progresso(f)  # levanta quando a pessoa cancela
        time.sleep(0.25)
    try:
        d = json.loads(destino.read_text(encoding="utf-8"))
        shots = Cortes((ShotBounds(int(i), float(a), float(b)) for i, a, b in d["shots"]), str(d["detector"]))
    except (OSError, ValueError, KeyError, TypeError):
        shots = None
    try:
        destino.unlink()
    except OSError:
        pass
    return shots or None


def _escrever(arq: Path, texto: str) -> None:
    tmp = arq.with_name(f"{arq.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(texto, encoding="utf-8")
        os.replace(tmp, arq)
    except OSError:
        tmp.unlink(missing_ok=True)


def _vivo(andando: Path) -> float | None:
    """Quanto o outro processo já andou (0..1), ou None se não há ninguém."""
    try:
        if time.time() - andando.stat().st_mtime > VIVO_S:
            return None
        return float(andando.read_text(encoding="utf-8") or 0)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return 0.0  # pego no meio da troca do arquivo


def _limpar(pasta: Path) -> None:
    for arq in pasta.iterdir():
        try:
            if time.time() - arq.stat().st_mtime > VALIDADE_S:
                arq.unlink()
        except OSError:
            pass
