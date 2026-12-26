"""O que a pessoa corrige numa cena vale pro anime inteiro.

"Esta cena não é do Nozel" bloqueava só aquela cena. No episódio seguinte o
mesmo rosto era confundido de novo, e a correção nunca acabava. Aqui o rosto
tirado vira exemplo do que NÃO é aquele personagem:

- `mesmo_rosto`: na hora da correção, acha as outras cenas marcadas com o
  mesmo engano (neste e nos outros episódios) pra pessoa tirar de uma vez;
- `proibidos`: na análise de um episódio novo, a cena cujo rosto é o que já
  foi rejeitado não ganha aquele nome.

## Por que não basta "parecido com o que foi tirado"

O engano costuma estar repetido no acervo: as marcas do Nozel já têm dezenas
de rostos da outra pessoa. Comparar com "as marcas do Nozel" compara o errado
com o errado, e nada sai (medido: 4% dos enganos achados). Então as marcas são
SEPARADAS em dois lados: de um lado os rostos tirados, do outro os que mais
são do personagem (perto das referências dele, longe dos tirados); o resto vai
pro lado do vizinho mais parecido, um de cada vez.

Medido em 12/2026 nas marcas do acervo do FAAH, 280 pares de personagens
parecidos, fingindo que um estava marcado como o outro em vários episódios:

|                     | acha no episódio | nos outros | tira certo por engano |
|---------------------|------------------|------------|-----------------------|
| oferecer, 1 cena    | 74%              | 53%        | 2,0%                  |
| oferecer, 3 cenas   | 86%              | 68%        | 3,0%                  |
| sozinho, 1 cena     | 53%              | 26%        | 0,6%                  |
| sozinho, 3 cenas    | 73%              | 42%        | 0,6%                  |

"Oferecer" pode errar mais porque a pessoa olha antes de tirar.

Só com os vetores do CLIP que a análise já guardou: nenhum modelo é carregado.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

#: Quanto das marcas serve de certeza pro lado do personagem, e o quanto o
#: rosto tem que parecer com um dos tirados. Ver a tabela.
OFERECER = (0.10, 0.80)
SOZINHO = (0.25, 0.86)
#: Marcas de outros episódios que entram na conta (memória e tempo).
MAX_MARCAS = 1500
#: Os outros quadros da mesma cena com o mesmo rosto também são exemplo.
MESMO_NA_CENA = 0.88
#: Até esta diferença, duas correções parecem a mesma pessoa (ver mesmo_rosto).
EMPATE = 0.05
#: O CLIP do rosto de anime. Filme usa outro modelo, com outra escala: fica
#: de fora até alguém medir.
DIMENSAO = 768


@dataclass
class _Marca:
    episode_id: int
    shot_id: int
    idx: int
    vetor: np.ndarray
    fixa: bool = False   # a pessoa confirmou: nunca sai


@dataclass
class _Personagem:
    id: int
    nome: str
    centro: np.ndarray
    tirados: list[np.ndarray] = field(default_factory=list)
    #: De que cena veio cada um dos `tirados`: (episódio, idx).
    origem: list[tuple[int, int]] = field(default_factory=list)
    marcas: list[_Marca] = field(default_factory=list)


def rostos_das_cenas(raiz: Path, cenas: set[int] | None = None) -> dict[int, np.ndarray]:
    """{idx da cena: vetores dos rostos dela}, do `face_cache.npz`. Só lê os
    das `cenas` pedidas (None = todas)."""
    saida: dict[int, list[np.ndarray]] = defaultdict(list)
    try:
        with np.load(Path(raiz) / "metadata" / "face_cache.npz", allow_pickle=False) as z:
            tem = set(z.files)
            for caminho, ent in json.loads(str(z["__meta__"]))["index"].items():
                nome = Path(caminho).name
                try:
                    idx = int(nome[:4])
                except ValueError:
                    continue
                chave = f"a{ent['id']}:embs"
                if (cenas is not None and idx not in cenas) or chave not in tem:
                    continue
                e = z[chave]
                if e.size and e.ndim == 2 and e.shape[1] == DIMENSAO:
                    saida[idx].append(e.astype(np.float32))
    except Exception:  # noqa: BLE001 -- sem os rostos guardados não há o que comparar
        return {}
    return {i: np.concatenate(v) for i, v in saida.items()}


def espalhar(vetores: np.ndarray, tirados: np.ndarray, certos: np.ndarray) -> np.ndarray:
    """True pros que caem do lado dos `tirados`.

    Do mais parecido pro menos: cada rosto ainda sem lado fica com o do
    vizinho já decidido mais parecido, e passa a valer pros próximos. É como o
    mesmo rosto em ângulos diferentes se liga: um quadro puxa o outro.
    """
    n = len(vetores)
    S = vetores @ vetores.T
    np.fill_diagonal(S, -1.0)
    lado = np.zeros(n, dtype=np.int8)
    lado[certos] = 1
    lado[tirados] = -1
    a_tirar = S[:, lado == -1].max(1) if (lado == -1).any() else np.full(n, -1.0)
    a_certo = S[:, lado == 1].max(1) if (lado == 1).any() else np.full(n, -1.0)
    solto = lado == 0
    while solto.any():
        i = int(np.where(solto, np.maximum(a_tirar, a_certo), -2.0).argmax())
        lado[i] = -1 if a_tirar[i] > a_certo[i] else 1
        solto[i] = False
        if lado[i] == -1:
            a_tirar = np.maximum(a_tirar, S[:, i])
        else:
            a_certo = np.maximum(a_certo, S[:, i])
    return lado == -1


def _personagens(db, anime_id: int, so: int | None = None) -> dict[int, _Personagem]:
    """Os personagens deste anime com alguma cena tirada pela pessoa."""
    from .embedding_engine import from_bytes

    with db.connect() as c:
        linhas = c.execute(
            "SELECT m.character_id, m.episode_id, m.shot_idx, e.output_root, ch.name, ch.embedding "
            "FROM manual_override m JOIN episode e ON e.id = m.episode_id "
            "JOIN character ch ON ch.id = m.character_id "
            "WHERE m.action='block' AND m.licao=1 AND e.anime_id=? AND ch.embedding IS NOT NULL",
            (anime_id,),
        ).fetchall()
    saida: dict[int, _Personagem] = {}
    por_ep: dict[tuple[int, str], list] = defaultdict(list)
    for r in linhas:
        cid = int(r["character_id"])
        if so is not None and cid != so:
            continue
        if cid not in saida:
            centro = from_bytes(r["embedding"]).astype(np.float32)
            if centro.size != DIMENSAO:
                continue
            saida[cid] = _Personagem(cid, str(r["name"]), centro)
        por_ep[(int(r["episode_id"]), str(r["output_root"] or ""))].append((cid, int(r["shot_idx"])))
    for (ep, raiz), pares in por_ep.items():
        rostos = rostos_das_cenas(Path(raiz), {i for _c, i in pares}) if raiz else {}
        for cid, idx in pares:
            R = rostos.get(idx)
            if R is None:
                continue
            p = saida[cid]
            melhor = R[int((R @ p.centro).argmax())]
            novos = R[R @ melhor >= MESMO_NA_CENA]
            p.tirados.extend(novos)
            p.origem.extend([(ep, idx)] * len(novos))
    return {cid: p for cid, p in saida.items() if p.tirados}


def _carregar_marcas(db, anime_id: int, quem: dict[int, _Personagem],
                     episodio: int | None = None) -> None:
    """As cenas marcadas com cada um deles, com o rosto que levou à marca."""
    if not quem:
        return
    marcas = ",".join("?" * len(quem))
    with db.connect() as c:
        linhas = c.execute(
            "SELECT s.id, s.idx, s.episode_id, e.output_root, sc.character_id, sc.approved "
            "FROM shot_character sc JOIN shot s ON s.id = sc.shot_id "
            "JOIN episode e ON e.id = s.episode_id "
            f"WHERE e.anime_id=? AND e.output_root IS NOT NULL AND sc.character_id IN ({marcas})",
            (anime_id, *quem),
        ).fetchall()
        fixas = {
            (int(r[0]), int(r[1]), int(r[2])) for r in c.execute(
                "SELECT episode_id, shot_idx, character_id FROM manual_override WHERE action='add'")
        }
    por_personagem: dict[int, list] = defaultdict(list)
    for r in linhas:
        por_personagem[int(r["character_id"])].append(r)
    por_ep: dict[tuple[int, str], list] = defaultdict(list)
    for cid, rs in por_personagem.items():
        daqui = [r for r in rs if r["episode_id"] == episodio]
        fora = [r for r in rs if r["episode_id"] != episodio]
        if len(fora) > MAX_MARCAS:
            fora = random.Random(cid).sample(fora, MAX_MARCAS)
        for r in daqui + fora:
            por_ep[(int(r["episode_id"]), str(r["output_root"]))].append((cid, r))
    for (ep, raiz), itens in por_ep.items():
        rostos = rostos_das_cenas(Path(raiz), {int(r["idx"]) for _c, r in itens})
        for cid, r in itens:
            R = rostos.get(int(r["idx"]))
            if R is None:
                continue
            p = quem[cid]
            fixa = bool(r["approved"]) or (ep, int(r["idx"]), cid) in fixas
            p.marcas.append(_Marca(ep, int(r["id"]), int(r["idx"]),
                                   R[int((R @ p.centro).argmax())], fixa))


def _separar(p: _Personagem, regra: tuple[float, float], mais: np.ndarray | None = None):
    """(semelhança com os tirados, está do lado deles?) de cada marca — e, com
    `mais`, de cada um desses vetores também (na sequência)."""
    fracao, minimo = regra
    N = np.stack(p.tirados)
    M = np.stack([m.vetor for m in p.marcas]) if p.marcas else np.zeros((0, DIMENSAO), np.float32)
    media = N.mean(0)
    media /= max(float(np.linalg.norm(media)), 1e-6)
    # As sementes do lado certo: as confirmadas, e as que mais são dele.
    puxa = M @ media - M @ p.centro
    fixas = np.array([m.fixa for m in p.marcas], dtype=bool)
    certos = set(np.flatnonzero(fixas).tolist())
    certos.update(np.argsort(puxa)[: max(3, int(len(M) * fracao))].tolist())
    V = np.concatenate([N, M])
    lado = espalhar(V, np.arange(len(N)), np.array(sorted(certos), dtype=int) + len(N))
    if mais is not None and len(mais):
        # Os de fora não puxam ninguém: só ficam com o lado do mais parecido.
        extra = lado[(mais @ V.T).argmax(1)]
        V = np.concatenate([V, mais])
        lado = np.concatenate([lado, extra])
    perto = (V @ N.T).max(1)
    return perto[len(N):], (lado & (perto >= minimo))[len(N):]


def mesmo_rosto(db, character_id: int, episode_id: int, agora: list[int] | None = None) -> list[dict]:
    """As OUTRAS cenas marcadas com o mesmo engano, da mais certa pra menos.

    [{shotId, episodeId, semelhanca, deAgora}]. Cena que a pessoa confirmou não
    entra. `agora` são as cenas que ela acabou de tirar: `deAgora` diz se é o
    rosto delas ou o de uma correção antiga (duas pessoas diferentes podem ter
    sido confundidas com o mesmo personagem).
    """
    agora = [int(i) for i in agora or []]
    with db.connect() as c:
        r = c.execute("SELECT anime_id FROM episode WHERE id=?", (episode_id,)).fetchone()
        recentes = {
            (int(x[0]), int(x[1])) for x in c.execute(
                f"SELECT episode_id, idx FROM shot WHERE id IN ({','.join('?' * len(agora))})", agora)
        } if agora else set()
    if r is None:
        return []
    anime_id = int(r["anime_id"])
    quem = _personagens(db, anime_id, so=character_id)
    p = quem.get(character_id)
    if p is None:
        return []
    _carregar_marcas(db, anime_id, quem, episode_id)
    if not p.marcas:
        return []
    perto, fora = _separar(p, OFERECER)
    # A mesma pessoa pode ter sido tirada antes, e a cena velha ser um fio mais
    # parecida: empate conta como o rosto de agora.
    N = np.stack(p.tirados)
    novo = np.array([o in recentes for o in p.origem], dtype=bool)

    def de_agora(v: np.ndarray) -> bool:
        s = N @ v
        return bool(novo.any() and s[novo].max() >= s.max() - EMPATE)

    achadas = [
        {"shotId": m.shot_id, "episodeId": m.episode_id, "semelhanca": round(float(s), 3),
         "deAgora": de_agora(m.vetor)}
        for m, s, f in zip(p.marcas, perto, fora) if f and not m.fixa
    ]
    return sorted(achadas, key=lambda a: -a["semelhanca"])


def proibidos(db, episode_id: int) -> dict[tuple[int, int], str]:
    """{(idx da cena, personagem): nome} do que este episódio NÃO pode ganhar.

    Vale pra marca que a análise acabou de fazer e pra cena ainda sem ninguém
    (a repescagem não pode devolver). Sem correção no anime, não lê nada.
    """
    with db.connect() as c:
        r = c.execute("SELECT anime_id, output_root FROM episode WHERE id=?", (episode_id,)).fetchone()
        if r is None or not r["output_root"]:
            return {}
        confirmadas = {
            (int(x[0]), int(x[1])) for x in c.execute(
                "SELECT shot_idx, character_id FROM manual_override WHERE episode_id=? AND action='add'",
                (episode_id,))
        }
    quem = _personagens(db, int(r["anime_id"]))
    if not quem:
        return {}
    _carregar_marcas(db, int(r["anime_id"]), quem, episode_id)
    cenas = rostos_das_cenas(Path(str(r["output_root"])))
    ids = sorted(cenas)
    saida: dict[tuple[int, int], str] = {}
    for p in quem.values():
        if not ids:
            break
        # O rosto que daria este nome à cena: o mais parecido com ele.
        V = np.stack([cenas[i][int((cenas[i] @ p.centro).argmax())] for i in ids])
        _perto, fora = _separar(p, SOZINHO, V)
        for idx, nao in zip(ids, fora[len(p.marcas):]):
            if nao and (idx, p.id) not in confirmadas:
                saida[(idx, p.id)] = p.nome
    return saida


def aplicar(db, episode_id: int, menos: set[int] | None = None) -> dict[tuple[int, int], str]:
    """Tira do episódio as marcas proibidas. Devolve o que é proibido, pra
    repescagem não trazer de volta. `menos`: personagens que ela acabou de
    batizar neste episódio — o nome que ela deu vale mais que a lição."""
    nao_pode = {k: n for k, n in proibidos(db, episode_id).items() if k[1] not in (menos or ())}
    if not nao_pode:
        return {}
    with db.connect() as c:
        linhas = c.execute(
            "SELECT s.id, s.idx, sc.character_id FROM shot s "
            "JOIN shot_character sc ON sc.shot_id = s.id "
            "WHERE s.episode_id=? AND COALESCE(sc.approved, 0)=0", (episode_id,)).fetchall()
        tirar = [(int(r["id"]), int(r["character_id"])) for r in linhas
                 if (int(r["idx"]), int(r["character_id"])) in nao_pode]
        c.executemany("DELETE FROM shot_character WHERE shot_id=? AND character_id=?", tirar)
    if tirar:
        por_nome: dict[str, int] = defaultdict(int)
        nomes = {cid: n for (_i, cid), n in nao_pode.items()}
        for _s, cid in tirar:
            por_nome[nomes[cid]] += 1
        print("[CorteCenas] Correções suas valendo aqui: "
              + ", ".join(f"{n}({q})" for n, q in sorted(por_nome.items()))
              + " não foram marcadas.", flush=True)
    return nao_pode
