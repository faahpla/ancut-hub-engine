from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


# Episódio com ATÉ 4 dígitos (25/11/2026): One Piece passa de 1000 e o arquivo
# vem "One Piece - 1053 - Título". Com 3 dígitos o número não casava, o nome
# inteiro virava o anime e cada episódio virava um anime próprio com S01E01.
# Ano (19xx/20xx) continua virando filme: a regra do ano roda depois.
# Combined season+episode patterns — strongest signal when both are present.
_SE_PATTERNS = [
    re.compile(r"\b[Ss](\d{1,2})[Ee](\d{1,4})\b"),
    # "S2 E04", "S02 - E04", "T2 E04", "T2E04" (T de temporada).
    re.compile(r"\b[SsTt](\d{1,2})\s*-?\s*[Ee][Pp]?(\d{1,4})\b"),
    re.compile(r"\bSeason\s*(\d{1,2}).*?Episode\s*(\d{1,4})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2})x(\d{1,4})\b"),
]

# Season-only signals (when episode is specified separately).
# Order matters — "4th Season" must win over "Season 01" (where 01 is episode).
_SEASON_PATTERNS = [
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s*Season\b", re.IGNORECASE), # 4th Season
    re.compile(r"\b[Ss](\d{1,2})\b"),                                   # S4 / s04
    re.compile(r"\bSeason\s*(\d{1,2})\b", re.IGNORECASE),                # Season 4
    re.compile(r"\bTemporada\s*(\d{1,2})\b", re.IGNORECASE),             # Portuguese
]

# Episode-only signals.
_EPISODE_PATTERNS = [
    re.compile(r"\s-\s*(\d{1,4})(?:\s*(?:v\d+)?(?:\s|$))"),               # " - 01", " - 1053"
    re.compile(r"\bEpis[oó]dio\s*(\d{1,4})\b", re.IGNORECASE),             # PT
    re.compile(r"\bEpisode\s*(\d{1,4})\b", re.IGNORECASE),
    re.compile(r"\bEp\.?\s*(\d{1,4})\b", re.IGNORECASE),
    re.compile(r"\s#(\d{1,4})\b"),
    # "Jujutsu Kaisen - E04". Dois dígitos no mínimo: "E3" é a feira de games
    # ("Cyberpunk 2077 Official E3 Trailer").
    re.compile(r"\b[Ee](\d{2,4})\b"),
]

# Fansub / release tags and quality markers that should be stripped from names.
_BRACKETED = re.compile(r"\[[^\]]*\]|\{[^}]*\}")
_QUALITY_PAREN = re.compile(
    r"\((?:\d{3,4}p|\d{3,4}x\d{3,4}|BD|BDRip|DVD|DVDRip|WEB|WEB-?DL|HDTV|"
    r"Hi10p?|Ma10p?|x264|x265|HEVC|AAC|FLAC|Dual.?Audio|Multi.?Audio)\)",
    re.IGNORECASE,
)
_TRAILING_JUNK = re.compile(
    r"(?:\b(?:1080p|720p|480p|2160p|4k|x264|x265|HEVC|AAC|FLAC|BluRay|BDRip|WEB-?DL|HDTV)\b.*)$",
    re.IGNORECASE,
)


def clean_title(raw: str) -> str:
    s = _BRACKETED.sub(" ", raw)
    s = _QUALITY_PAREN.sub(" ", s)
    s = _TRAILING_JUNK.sub(" ", s)
    # Filenames often use dots/underscores as word separators. Normalize so
    # the regexes for "S4", "Season 4", etc. match.
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -_.")
    return s


@dataclass
class EpisodeInfo:
    anime: str
    season: int
    episode: int
    source: Path
    skip_head_seconds: float = 0.0
    skip_tail_seconds: float = 0.0
    #: "" = episódio, "OP" = abertura, "ED" = encerramento. Faz parte da
    #: IDENTIDADE: sem isto a abertura da 2ª temporada ocupava a mesma vaga
    #: que o episódio 1 dela, e uma sobrescrevia a outra.
    kind: str = ""
    #: Ano do lançamento, quando o nome do arquivo traz ("Filme (2019)").
    #: Só o TMDB usa — é o que desempata refilmagem de original.
    year: int | None = None
    #: Pasta do anime na saída, quando o usuário escolheu uma explicitamente.
    #: Vazio = decide o motor (memória de pastas → nome digitado). Ver
    #: `storage/anime_folders.py`.
    output_folder: str = ""
    #: B-roll: o título do vídeo ("Official Launch Trailer") e o link de
    #: onde ele veio. Só valem pra `kind == "BROLL"`.
    titulo: str = ""
    origem: str = ""
    #: Parar (EpisodeExistsError) em vez de gravar por cima de um episódio que
    #: já existe e veio de outro vídeo. Desligado por padrão: o Dangai usa este
    #: motor e faz a pergunta dele antes de chamar.
    conferir_ocupado: bool = False

    @property
    def slug(self) -> str:
        if self.kind == "BROLL":
            return pasta_do_broll(self.episode, self.titulo)
        # Filme não tem temporada nem episódio, e "S01-MOVIE1" seria inventar
        # uma numeração. O ANO é o que distingue de verdade — e é o que
        # permite quatro John Wick na mesma pasta da franquia sem colidir.
        if self.kind == "MOVIE":
            return f"Filme ({self.episode})" if self.episode > 1900 else "Filme"
        if self.kind:
            return f"S{self.season:02d}-{self.kind}{self.episode}"
        return f"S{self.season:02d}E{self.episode:02d}"


_PROIBIDO_NO_WINDOWS = re.compile(r'[<>"/\\|?*\x00-\x1f]')


def pasta_do_broll(numero: int, titulo: str = "") -> str:
    """Nome da pasta de um B-roll: "B-roll 03 - Official Launch Trailer".

    O número vem na frente porque é ele que dá identidade (a chave do banco
    é anime+temporada+número+tipo) e ordena na ordem em que foram baixados;
    o título vem depois porque é o que a pessoa procura no Explorer.
    """
    base = f"B-roll {numero:02d}"
    t = (titulo or "").replace(":", " -")
    t = _PROIBIDO_NO_WINDOWS.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()[:80]
    # O Windows não aceita pasta terminando em ponto ou espaço.
    t = t.rstrip(". ")
    return f"{base} - {t}" if t else base


def parse_mmss(text: str) -> float:
    """Parse 'MM:SS' or plain seconds. Returns 0 on empty/invalid."""
    text = (text or "").strip()
    if not text:
        return 0.0
    try:
        if ":" in text:
            parts = text.split(":")
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        return float(text)
    except Exception:
        return 0.0


def format_mmss(seconds: float) -> str:
    if seconds <= 0:
        return ""
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}:{s:02d}"


_STRIP_ANIME = [
    re.compile(r"\s*-?\s*\b[Ss]\d{1,2}[Ee]\d{1,4}\b.*$"),
    re.compile(r"\s*-?\s*\b[SsTt]\d{1,2}\s*-?\s*[Ee][Pp]?\d{1,4}\b.*$"),      # "T2 E04"
    re.compile(r"\s*-?\s*\b[Ee]\d{2,4}\b.*$"),                               # "- E04"
    re.compile(r"\s*-?\s*\b\d+(?:st|nd|rd|th)\s*Season\b.*$", re.IGNORECASE),  # "4th Season ..."
    re.compile(r"\s*-?\s*\bSeason\s*\d+\b.*$", re.IGNORECASE),
    re.compile(r"\s*-?\s*\bTemporada\s*\d+\b.*$", re.IGNORECASE),
    re.compile(r"\s*-?\s*\bEpisode\s*\d+\b.*$", re.IGNORECASE),
    re.compile(r"\s*-?\s*\bEpis[oó]dio\s*\d+\b.*$", re.IGNORECASE),
    re.compile(r"\s*-?\s*\bEp\.?\s*\d+\b.*$", re.IGNORECASE),
    re.compile(r"\s+\b[Ss]\d{1,2}\b.*$"),             # " S4 ..."
    re.compile(r"\s+-\s*\d{1,4}(?:\s|$).*$"),          # " - 01", " - 1053"
    re.compile(r"\s+\d{1,2}x\d{1,4}\b.*$"),            # " 4x01"
]

# Pastas que indicam ORGANIZAÇÃO por temporada — o nome do anime está um
# nível acima ("Mushoku Tensei/Season 1/S01E01-....mkv").
_SEASON_DIR = re.compile(
    r"^(?:season\s*\d*|s\d{1,2}|temporada\s*\d*|specials?|extras?|ovas?|"
    r"filmes?|movies?)$",
    re.IGNORECASE,
)
# Pastas de armazenamento genérico — subir além delas só acha lixo
# (nome de usuário, raiz do disco).
_STORAGE_DIR = re.compile(
    r"^(?:downloads?|desktop|documents?|documentos|videos?|vídeos|animes?|"
    r"series|séries|torrents?|users|home|midia|mídia|media)$",
    re.IGNORECASE,
)

# "S01E01-Título do Episódio" → tag no COMEÇO = arquivo sem nome de anime.
_LEADING_SE_TAG = re.compile(r"^\s*[Ss]\d{1,2}[Ee]\d{1,4}\s*[-–—_.]*\s*")
# "... V2" no fim = versão de fansub, não faz parte de nome nenhum.
_VERSION_SUFFIX = re.compile(r"\s+[Vv]\d+\s*$")


def _name_from_parents(path: Path, max_up: int = 3) -> str:
    """Nome do anime a partir das PASTAS ("Mushoku Tensei/Season 1/ep.mkv").
    Pula pastas de temporada; para de subir ao encontrar pasta de
    armazenamento genérico (Downloads etc. — dali pra cima é nome de usuário)."""
    for parent in list(path.parents)[:max_up]:
        raw = parent.name
        if not raw:
            break
        cand = clean_title(raw)
        if not cand:
            continue
        if _SEASON_DIR.match(cand):
            continue          # "Season 1" → o nome está um nível acima
        if _STORAGE_DIR.match(cand):
            break             # "Downloads" → desiste, acima é lixo
        for pat in _STRIP_ANIME:
            cand = pat.sub("", cand)   # "Mushoku Tensei S1" → "Mushoku Tensei"
        cand = _VERSION_SUFFIX.sub("", cand).strip(" -_.")
        if len(cand) >= 3 and not cand.isdigit():
            return cand
    return ""


#: A pasta que diz a temporada: "Season 2", "S2", "Temporada 2", "T2",
#: "2ª Temporada".
_PASTA_DA_TEMPORADA = re.compile(
    r"^(?:(?:season|temporada|s|t)\s*(\d{1,2})|(\d{1,2})\s*[ªa]?\s*temporada)$", re.IGNORECASE
)


def _temporada_da_pasta(path: Path) -> int | None:
    m = _PASTA_DA_TEMPORADA.match(clean_title(path.parent.name))
    return int(m.group(1) or m.group(2)) if m else None


#: "Isekai Memories 04": o número solto no fim do nome.
_NUMERO_NO_FIM = re.compile(r"^(.*\S)\s(\d{1,4})(?:\s*v\d+)?$", re.IGNORECASE)
#: "04.mkv", "04 - O Título.mkv".
_NUMERO_NO_COMECO = re.compile(r"^(\d{1,4})(?:\s*v\d+)?(?:\s+-\s+.*)?$", re.IGNORECASE)


def _numero_solto(path: Path, limpo: str) -> tuple[str, int] | None:
    """(nome, episódio) quando o número está solto no nome, sem "E" nem traço.

    Número solto também faz parte de NOME ("Mob Psycho 100", "Dark Souls 3",
    "86"), então só conta com prova: zero na frente ("04"), ou os vizinhos da
    pasta numerados do mesmo jeito.
    """
    m = _NUMERO_NO_FIM.match(limpo)
    if m:
        nome, num = m.group(1).strip(" -_."), m.group(2)
        if nome and int(num) and (num.startswith("0") or _vizinhos_numerados(path, nome, num)):
            return nome, int(num)
        return None
    m = _NUMERO_NO_COMECO.match(limpo)
    if m and int(m.group(1)) and (m.group(1).startswith("0") or limpo == m.group(1)):
        # Sem o nome do anime no arquivo, quem diz é a pasta. Sem pasta que
        # diga ("Downloads/86.mkv"), o número é o próprio nome.
        nome = _name_from_parents(path)
        if nome:
            return nome, int(m.group(1))
    return None


def _vizinhos_numerados(path: Path, nome: str, num: str) -> bool:
    """A pasta tem uma SÉRIE com este nome? ("Anime 09" ao lado de "Anime 10",
    ou uns cinco números diferentes.) Dois ou três é franquia de filme."""
    numeros = {num}
    try:
        for i, arq in enumerate(path.parent.iterdir()):
            if i > 3000:
                break
            m = _NUMERO_NO_FIM.match(clean_title(arq.stem)) if arq.suffix else None
            if m and m.group(1).strip(" -_.").lower() == nome.lower():
                if m.group(2).startswith("0"):
                    return True
                numeros.add(m.group(2))
    except OSError:
        return False
    return len(numeros) >= 5


#: Abertura e encerramento no nome do arquivo. `NC` (no credits) é a marca
#: mais comum nos BDs; "Opening"/"Ending" cobrem o resto. O número é opcional
#: — anime com uma abertura só costuma vir sem ele.
_KIND_PATTERNS = [
    (re.compile(r"\bNC(?:OP|_?OPENING)\s*_?(\d+)?\b", re.I), "OP"),
    (re.compile(r"\bNC(?:ED|_?ENDING)\s*_?(\d+)?\b", re.I), "ED"),
    (re.compile(r"\bOP(?:ENING)?\s*_?(\d+)\b", re.I), "OP"),
    # O agrupamento em volta de ED|ENDING é o que importa aqui. Sem ele o `|`
    # partia a regra em duas, e o `\bED` sozinho, sem número, casava o começo
    # de qualquer palavra: "Cyberpunk EDgerunners S01E02" virava encerramento
    # 1, e a fila mandava os dez episódios pro mesmo lugar.
    (re.compile(r"\b(?:ED|ENDING)\s*_?(\d+)\b", re.I), "ED"),
]

#: Onde a marca de abertura/encerramento começa no nome já limpo — daí pra
#: frente não é mais o nome do anime. Fechada com `\b` dos dois lados: sem o
#: do fim, "EDgerunners" e "OPus" seriam cortados.
_KIND_MARK = re.compile(r"\b(?:NC ?)?(?:OPENING|ENDING|OP|ED)(?:\s*\d+)?\b", re.I)


#: Ano entre parênteses/colchetes ou solto — "Filme (2019)", "Filme.2019.1080p".
#: 19xx/20xx só: 1080p e 2160p não são anos, e o limite superior evita pegar
#: resolução como data.
_ANO = re.compile(r"[(\[\s._-](19\d{2}|20[0-4]\d)[)\]\s._-]")


def detect_year(text: str) -> int | None:
    m = _ANO.search(f" {text} ")
    return int(m.group(1)) if m else None


def detect_kind(text: str) -> tuple[str, int | None]:
    """Abertura/encerramento no nome do arquivo. Devolve ("OP"|"ED"|"", nº)."""
    for pat, kind in _KIND_PATTERNS:
        m = pat.search(text)
        if m:
            num = m.group(1)
            return kind, int(num) if num else None
    return "", None


def parse_filename(video_path: str | Path) -> EpisodeInfo:
    path = Path(video_path)
    stem = path.stem
    cleaned = clean_title(stem)

    season = 1
    episode = 1
    kind, kind_num = detect_kind(stem)

    # Try combined Season+Episode patterns first (strongest signal)
    combined_hit = False
    for pat in _SE_PATTERNS:
        m = pat.search(cleaned)
        if m:
            season = int(m.group(1))
            episode = int(m.group(2))
            combined_hit = True
            break

    # Fall back to independent season + episode detection
    solto: tuple[str, int] | None = None
    if not combined_hit:
        temporada_no_nome = achou = corrida = False
        for pat in _SEASON_PATTERNS:
            m = pat.search(cleaned)
            if m:
                season = int(m.group(1))
                temporada_no_nome = True
                break
        for pat in _EPISODE_PATTERNS:
            m = pat.search(cleaned)
            if m:
                episode = int(m.group(1))
                achou = True
                corrida = len(m.group(1)) > 2
                break
        if not achou and not kind and detect_year(stem) is None:
            solto = _numero_solto(path, cleaned)
            if solto:
                episode = solto[1]
                achou = True
        # "Season 2/Anime - 04.mkv". Três dígitos ("Naruto - 078") ou número
        # alto é numeração corrida: o episódio 78 da série, não da temporada.
        if achou and not temporada_no_nome and not corrida and episode <= 30:
            season = _temporada_da_pasta(path) or season

    # Strip anything after the first season/episode marker to isolate anime name.
    name = solto[0] if solto else cleaned
    for pat in _STRIP_ANIME:
        name = pat.sub("", name)
    name = _VERSION_SUFFIX.sub("", name).strip(" -_.")

    # Arquivo SEM nome de anime ("S01E01-Jobless Reincarnation V2.mkv" —
    # caso real): a tag vem primeiro e o strip acima zera o nome. Na ordem:
    # 1) nome da pasta ("Mushoku Tensei/Season 1/arquivo.mkv");
    # 2) o que vem DEPOIS da tag (título do episódio — a busca fuzzy da
    #    AniList costuma resolver, e é infinitamente melhor que mandar
    #    "S01E01-..." pra busca).
    if not name:
        name = _name_from_parents(path)
    if not name:
        name = _VERSION_SUFFIX.sub(
            "", _LEADING_SE_TAG.sub("", cleaned)
        ).strip(" -_.")
    if not name:
        name = cleaned.split(" - ")[0].strip() or stem

    if kind:
        # "Tensura S2 NCOP1": o `1` do NCOP é o número DA ABERTURA, e os
        # padrões de episódio acima já o leram como episódio 1. Aqui ele volta
        # pro lugar certo; sem número no nome, assume a primeira.
        episode = kind_num if kind_num is not None else 1
        # E a marca sai do NOME. "Black Clover - OP Opening 2 v1 PAiNT it
        # BLACK" chegava inteiro como nome do anime, então cada abertura
        # virava um anime próprio, numa pasta própria — foi o que o Ajk viu
        # com as aberturas do Black Clover. O nome é o que vem ANTES da marca.
        corte = _KIND_MARK.search(name)
        if corte and name[: corte.start()].strip(" -_."):
            name = name[: corte.start()].strip(" -_.")

    # FILME: sem marca de temporada/episódio e com ano no nome.
    #
    # As duas condições juntas, nunca só o ano — "Bleach S17E05 (2022)" tem
    # ano e é episódio. E `kind` é o lugar certo pra isso: ele já é parte da
    # identidade no banco (`UNIQUE(anime, season, episode, kind)`), então
    # filme entra sem migração nenhuma, ao lado de abertura e encerramento.
    ano = detect_year(stem)
    if not kind and not combined_hit and ano is not None:
        kind = "MOVIE"
        # O ano ocupa a vaga do episódio: é o que dá identidade única no banco
        # (a chave é anime+temporada+episódio+tipo) e o que ordena a estante
        # de uma franquia na ordem em que os filmes saíram.
        season, episode = 1, ano
        # O ano faz parte do nome do arquivo, não do título: "Matrix 1999"
        # procurado no TMDB acha menos que "Matrix" com o ano de fora.
        name = _ANO.sub(" ", f" {name} ").strip(" -_.") or name

    return EpisodeInfo(
        anime=name, season=season, episode=episode, source=path, kind=kind, year=ano
    )
