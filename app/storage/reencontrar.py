"""Reencontrar episódios cuja pasta mudou de lugar.

O banco guarda o caminho de cada episódio (`output_root`). Quando a pessoa
move a pasta do anime pelo Explorer — o Ajk reorganiza o acervo em
`E:\\work\\avatar cuts\\…` —, o caminho gravado passa a apontar pro nada, e a
Biblioteca esconde o episódio (só conta "N sem pasta"). Os clipes, os
personagens, a curadoria: tudo intacto, no banco e no disco, só desligados.

Aqui as pastas de episódio são procuradas onde a biblioteca mora e o caminho
é religado. Nada é movido nem apagado; só o caminho no banco muda.

**Como uma pasta é reconhecida.** Primeiro pelo vídeo de origem: cada pasta
guarda em `metadata/shot_bounds.json` o caminho do vídeo de onde saiu, e o
banco guarda o mesmo — é a identidade mais forte que existe. Sem ele (pasta
antiga), pelo par nome da pasta do anime + nome do episódio (`S01E05`), e só
quando há UMA candidata: com duas, adivinhar erraria em silêncio.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .db import Database
from .recovery import _bounds_source, _slug_parts


@dataclass
class Religacao:
    religados: list[dict] = field(default_factory=list)
    sem_pasta: int = 0
    raizes: list[str] = field(default_factory=list)

    def payload(self) -> dict:
        return {
            "religados": self.religados,
            "semPasta": self.sem_pasta,
            "raizes": self.raizes,
        }


def _eh_episodio(p: Path) -> bool:
    if _slug_parts(p.name) is None:
        return False
    m = p / "metadata"
    return (m / "shots.json").is_file() or (m / "shot_bounds.json").is_file()


def pastas_de_episodio(raizes: list[Path]) -> list[Path]:
    """Toda pasta de episódio em `raiz/anime/S01E01` — ou `raiz/S01E01`,
    quando a pessoa aponta a pasta do próprio anime."""
    achadas: dict[str, Path] = {}
    for raiz in raizes:
        try:
            filhos = [p for p in raiz.iterdir() if p.is_dir()]
        except OSError:
            continue
        for filho in filhos:
            if _eh_episodio(filho):
                achadas[str(filho).lower()] = filho
                continue
            try:
                netos = [p for p in filho.iterdir() if p.is_dir()]
            except OSError:
                continue
            for neto in netos:
                if _eh_episodio(neto):
                    achadas[str(neto).lower()] = neto
    return list(achadas.values())


def raizes_da_biblioteca(db: Database, saida: Path, extras: list[Path]) -> list[Path]:
    """Onde a biblioteca mora: a pasta de saída, as pastas escolhidas, e a
    "avó" de cada episódio que ainda está no lugar — a pasta que contém as
    pastas de anime. É ela que pega o caso comum: a pessoa leva parte do
    acervo pra uma pasta nova onde outros episódios já estão."""
    vistas: dict[str, Path] = {}

    def add(p: Path) -> None:
        if p.is_dir():
            vistas.setdefault(str(p.resolve()).lower(), p)

    add(saida)
    for e in extras:
        add(e)
        add(e.parent)  # apontou a pasta do anime: a raiz é a de cima
    for r in db.all_episode_roots():
        root = Path(str(r["output_root"] or ""))
        if root.name and root.is_dir():
            add(root.parent.parent)
    return list(vistas.values())


def religar(db: Database, saida: Path, extras: list[Path]) -> Religacao:
    out = Religacao()
    raizes = raizes_da_biblioteca(db, saida, extras)
    out.raizes = [str(r) for r in raizes]

    with db.connect() as c:
        linhas = [
            dict(r) for r in c.execute(
                "SELECT e.id, e.season, e.episode, e.kind, e.source_file, e.output_root "
                "FROM episode e WHERE e.output_root IS NOT NULL"
            )
        ]
    perdidos = [r for r in linhas if not Path(str(r["output_root"])).is_dir()]
    if not perdidos:
        return out

    # Pastas que já pertencem a um episódio no lugar não podem ser
    # "reencontradas" por outro.
    ocupadas = {
        str(r["output_root"]).rstrip("\\/").lower()
        for r in linhas if Path(str(r["output_root"])).is_dir()
    }
    candidatas = [
        p for p in pastas_de_episodio(raizes) if str(p).lower() not in ocupadas
    ]

    por_fonte: dict[str, list[Path]] = {}
    por_nome: dict[tuple[str, str], list[Path]] = {}
    for p in candidatas:
        fonte = _bounds_source(p)
        if fonte:
            por_fonte.setdefault(fonte.lower(), []).append(p)
        por_nome.setdefault((p.parent.name.lower(), p.name.lower()), []).append(p)

    usadas: set[str] = set()
    for r in perdidos:
        antigo = Path(str(r["output_root"]))
        achou: Path | None = None
        fonte = str(r["source_file"] or "").lower()
        if fonte and len(por_fonte.get(fonte, [])) == 1:
            achou = por_fonte[fonte][0]
        else:
            nomes = por_nome.get((antigo.parent.name.lower(), antigo.name.lower()), [])
            # Duas pastas com o mesmo anime/S01E05 e sem vídeo de origem pra
            # desempatar: não chuta.
            if len(nomes) == 1 and not (fonte and _bounds_source(nomes[0])
                                        and _bounds_source(nomes[0]).lower() != fonte):
                achou = nomes[0]
        if achou is None or str(achou).lower() in usadas:
            out.sem_pasta += 1
            continue
        usadas.add(str(achou).lower())
        db.set_episode_root(int(r["id"]), str(achou))
        out.religados.append({"episodeId": int(r["id"]), "de": str(antigo), "para": str(achou)})
    return out


def _norm(p: Path) -> str:
    return str(p).rstrip("\\/").lower()


def _favoritos(db: Database, episode_id: int) -> int:
    with db.connect() as c:
        try:
            return int(c.execute(
                "SELECT COUNT(*) FROM favorite f JOIN shot s ON s.id = f.shot_id WHERE s.episode_id=?",
                (episode_id,),
            ).fetchone()[0])
        except Exception:
            return 0


def tirar_sobras(db: Database, pastas) -> list[dict]:
    r"""Tira do histórico o episódio sem pasta que é SOBRA de outro.

    O FAAH (12/2026) via "Um episódio sumiu do disco" com o episódio inteiro
    na pasta do lado: o registro "Diários de uma Apotecária S01E01" apontava
    pra `D:\Animes\Diários de uma Apotecária\S01E01`, que nunca mais
    existiu, e o MESMO episódio estava inteiro em outro registro, na pasta
    `The Apothecary Diaries\S01E01` — pra onde a memória de pastas manda esse
    nome hoje. Uma análise repetida deixou a linha velha pra trás, e o aviso
    mandava ele procurar uma coisa que nunca sumiu.

    É sobra quando o episódio (mesma temporada, número e tipo) já está num
    registro vivo, achado por um destes caminhos:
      - o mesmo vídeo de origem;
      - a pasta onde a memória de pastas põe aquele nome hoje, com o mesmo
        nome de episódio (`S01E01`), na mesma pasta de saída.

    Só sai do histórico (não há pasta pra apagar), e nunca com favorito: o que
    a pessoa marcou não some calado.
    """
    with db.connect() as c:
        linhas = [
            dict(r) for r in c.execute(
                "SELECT e.id, e.season, e.episode, e.kind, e.source_file, e.output_root, "
                "a.title AS anime_title FROM episode e JOIN anime a ON a.id = e.anime_id "
                "WHERE e.output_root IS NOT NULL"
            )
        ]
    vivas: dict[str, dict] = {}
    perdidas: list[dict] = []
    for r in linhas:
        if Path(str(r["output_root"])).is_dir():
            vivas[_norm(Path(str(r["output_root"])))] = r
        else:
            perdidas.append(r)
    if not perdidas:
        return []

    def mesmo(a: dict, b: dict) -> bool:
        return (int(a["season"]), int(a["episode"]), a["kind"] or "") == (
            int(b["season"]), int(b["episode"]), b["kind"] or "")

    por_fonte: dict[str, list[dict]] = {}
    for r in vivas.values():
        if r["source_file"]:
            por_fonte.setdefault(str(r["source_file"]).lower(), []).append(r)

    tiradas: list[dict] = []
    for r in perdidas:
        antiga = Path(str(r["output_root"]))
        dono = next(
            (v for v in por_fonte.get(str(r["source_file"] or "").lower(), []) if mesmo(v, r)),
            None,
        )
        if dono is None and antiga.name:
            nomes = {pastas.folder_for_name(r["anime_title"] or ""),
                     pastas.folder_for_name(antiga.parent.name)} - {None, ""}
            for nome in nomes:
                v = vivas.get(_norm(antiga.parent.parent / nome / antiga.name))
                if v is not None and mesmo(v, r):
                    dono = v
                    break
        if dono is None or _favoritos(db, int(r["id"])):
            continue
        db.delete_episode(int(r["id"]))
        tiradas.append({"episodeId": int(r["id"]), "era": str(antiga), "fica": str(dono["output_root"])})
        print(f"[Biblioteca] sobra tirada do histórico: {antiga} (o episódio está em {dono['output_root']})",
              flush=True)
    return tiradas


def disco_desligado(raiz: Path | str) -> bool:
    """O HD (ou a pasta de rede) desta pasta não está ligado agora?

    Aí a pasta não sumiu: só não dá pra ver. Tirar do histórico um acervo
    inteiro porque o HD externo estava fora da tomada não teria volta.
    """
    ancora = Path(str(raiz)).anchor
    return bool(ancora) and not Path(ancora).exists()


def tirar_sumidos(db: Database, episode_ids: list[int]) -> dict:
    """Tira do histórico os episódios cuja pasta já não existe, de uma vez.

    Só mexe no banco: nenhum arquivo é tocado. Cada pasta é olhada de novo
    aqui, e não na hora em que a lista foi montada: a que voltou fica, e a que
    está num disco desligado também.
    """
    tirar: list[int] = []
    voltaram = desligados = 0
    for r in db.episodes_by_ids(episode_ids):
        raiz = str(r["output_root"] or "")
        if not raiz or Path(raiz).is_dir():
            voltaram += 1
        elif disco_desligado(raiz):
            desligados += 1
        else:
            tirar.append(int(r["id"]))
    if tirar:
        db.delete_episodes(tirar)
    return {"tirados": len(tirar), "voltaram": voltaram, "desligados": desligados}
