"""De qual corte são os clipes que já estão na pasta.

O corte reaproveita o clipe que já existe (`0012.mp4`): é o que faz a
reanálise sair em segundos. Só que ele olhava apenas se o arquivo EXISTIA. Em
12/2026 isso trocou clipes no acervo do FAAH de dois jeitos:

- três vídeos lidos como o mesmo episódio ("Anime - E04", "E05" e "E06" viraram
  S01E01): o segundo "cortou" em 0,6 s — ficou com os clipes do primeiro;
- o corte refeito por um detector novo (One Piece 1178): as cenas mudaram de
  tamanho e os clipes velhos ficaram no lugar.

Nos dois casos a tela mostrava uma cena e o arquivo era outra, sem aviso.

Agora a pasta guarda de que vídeo e de que trecho saiu cada clipe
(`shots/.cortes.json`), e só vale o que bate. Pasta cortada antes disto não
tem o arquivo: aí quem responde é a DURAÇÃO do clipe, que está dentro do MP4.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ARQUIVO = ".cortes.json"
#: Diferença de duração que ainda é o mesmo clipe. O corte cai no quadro mais
#: próximo e o áudio fecha num pacote inteiro. Medido no acervo do FAAH (102
#: mil clipes): os certos ficam todos abaixo disto.
TOLERANCIA = 0.25
#: Fração de clipes fora da duração que condena a pasta inteira. Numa pasta
#: trocada, um em cada cinco bate por ACASO (cena curta é toda parecida), então
#: aproveitar "os que batem" deixaria clipe errado no meio dos certos.
FRACAO_TROCADA = 0.05


def _caixas(f, inicio: int, fim: int):
    """(tipo, começo do conteúdo, fim) de cada caixa do MP4 no intervalo."""
    pos = inicio
    while pos + 8 <= fim:
        f.seek(pos)
        cab = f.read(16)
        if len(cab) < 8:
            return
        n = int.from_bytes(cab[:4], "big")
        corpo = pos + 8
        if n == 1:
            if len(cab) < 16:
                return
            n = int.from_bytes(cab[8:16], "big")
            corpo = pos + 16
        if n < 8:
            return
        yield cab[4:8], corpo, min(pos + n, fim)
        pos += n


def duracao(arquivo: Path) -> float | None:
    """Segundos da faixa de VÍDEO, lendo só os cabeçalhos (sem ffprobe: são
    dezenas de milhares de clipes). None = não deu pra ler."""
    try:
        with open(arquivo, "rb") as f:
            tamanho = os.fstat(f.fileno()).st_size
            for tipo, a, b in _caixas(f, 0, tamanho):
                if tipo != b"moov":
                    continue
                for t2, a2, b2 in _caixas(f, a, b):
                    if t2 != b"trak":
                        continue
                    for t3, a3, b3 in _caixas(f, a2, b2):
                        if t3 != b"mdia":
                            continue
                        seg = None
                        video = False
                        for t4, a4, _b4 in _caixas(f, a3, b3):
                            if t4 == b"mdhd":
                                f.seek(a4)
                                d = f.read(32)
                                if d[0] == 1:
                                    escala, dur = int.from_bytes(d[20:24], "big"), int.from_bytes(d[24:32], "big")
                                else:
                                    escala, dur = int.from_bytes(d[12:16], "big"), int.from_bytes(d[16:20], "big")
                                seg = dur / escala if escala else None
                            elif t4 == b"hdlr":
                                f.seek(a4 + 8)
                                video = f.read(4) == b"vide"
                        if video:
                            return seg
    except (OSError, IndexError):
        pass
    return None


def bate(arquivo: Path, esperada: float) -> bool:
    d = duracao(arquivo)
    return d is not None and abs(d - esperada) <= TOLERANCIA


# ---------------------------------------------------------------------------
# O registro da pasta
# ---------------------------------------------------------------------------


def identidade(video: str | Path) -> dict:
    """Quem é o vídeo: nome e tamanho. Sem o caminho, de propósito — mudar o
    arquivo de pasta não é trocar de vídeo."""
    p = Path(video)
    try:
        tam = p.stat().st_size
    except OSError:
        tam = 0
    return {"video": p.name, "tamanho": tam}


def mesmo_video(a: dict, b: dict) -> bool:
    if str(a.get("video", "")).lower() != str(b.get("video", "")).lower():
        return False
    ta, tb = int(a.get("tamanho") or 0), int(b.get("tamanho") or 0)
    return not ta or not tb or ta == tb


def ler(shots_dir: Path) -> dict | None:
    try:
        d = json.loads((shots_dir / ARQUIVO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("cenas"), dict) else None


def gravar(shots_dir: Path, quem: dict, shots: list, velhos: set[int], antes: dict | None) -> None:
    """Anota o corte que a pasta vai ter e os clipes que ainda são de OUTRO.

    É gravado ANTES de cortar: se o app fechar no meio, os `velhos` que não
    foram refeitos continuam marcados, e ninguém os toma por bons.
    """
    cenas = {}
    if antes is not None and mesmo_video(antes, quem):
        cenas.update(antes["cenas"])  # as cenas que este corte pulou (abertura)
    cenas.update({f"{s.idx:04d}": [round(s.start, 3), round(s.end, 3)] for s in shots})
    dados = {**quem, "velhos": sorted(velhos), "cenas": dict(sorted(cenas.items()))}
    tmp = shots_dir / (ARQUIVO + ".tmp")
    try:
        tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        tmp.replace(shots_dir / ARQUIVO)
    except OSError:
        pass  # sem registro, a duração responde


def de_outro_corte(shots_dir: Path, shots: list, quem: dict, outro_video: bool = False) -> set[int]:
    """As cenas cujos arquivos na pasta (clipe e quadros) NÃO são deste corte.

    `outro_video`: quem chama já sabe que a pasta foi cortada de outro arquivo.
    """
    todas = {s.idx for s in shots}
    if outro_video:
        return todas
    reg = ler(shots_dir)
    if reg is not None:
        if not mesmo_video(reg, quem):
            return todas
        velhos = {int(i) for i in reg.get("velhos") or []} & todas
        for s in shots:
            c = reg["cenas"].get(f"{s.idx:04d}")
            if c is not None and (abs(float(c[0]) - s.start) >= 0.01 or abs(float(c[1]) - s.end) >= 0.01):
                velhos.add(s.idx)
        return velhos
    existem = [s for s in shots if (shots_dir / f"{s.idx:04d}.mp4").is_file()]
    fora = {s.idx for s in existem if not bate(shots_dir / f"{s.idx:04d}.mp4", s.end - s.start)}
    # Um ou outro com a duração diferente, no meio de uma pasta certa, é clipe
    # que a pessoa aparou no editor: refazer apagaria o trabalho dela.
    return todas if pasta_trocada(len(fora), len(existem)) else set()


def pasta_trocada(fora: int, total: int) -> bool:
    """Tantos clipes com a duração errada que a pasta é de outro corte."""
    # Um ou dois soltos num episódio grande são retoque (cena juntada, clipe
    # reexportado), não troca — a não ser que sejam boa parte dele.
    return fora > FRACAO_TROCADA * total and (fora > 2 or fora * 4 >= total)
