"""O que já se sabe de cada foto do elenco, pra não abrir todas de novo.

Toda análise conferia, foto por foto, se ela é colorida (página de mangá em
preto e branco não serve de referência) — duas vezes cada, uma a uma. No
Jujutsu Kaisen do FAAH são 668 fotos: 85 dos 183 segundos da análise, com
tudo já baixado (12/2026).

O veredito de uma foto não muda enquanto o arquivo não muda, então ele fica
em `fotos_vistas.json`, na pasta do anime, preso ao tamanho e à data. Aqui
também se lembra o endereço que o site diz que não existe mais.
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2

from .image_filters import is_monochrome

ARQUIVO = "fotos_vistas.json"
#: Muda junto com a regra de `is_monochrome`: veredito velho não vale.
REGRA = 1
#: Endereço morto (404) volta a ser tentado depois disto.
TENTAR_DE_NOVO_S = 7 * 24 * 3600

COLORIDA, MONO, ILEGIVEL = "c", "m", "x"


def _julgar(foto: Path) -> str:
    img = cv2.imread(str(foto))
    if img is None:
        return ILEGIVEL
    return MONO if is_monochrome(img) else COLORIDA


class FotosVistas:
    def __init__(self, pasta_anime: Path) -> None:
        self.pasta = Path(pasta_anime)
        self._fotos: dict[str, list] = {}
        self._mortos: dict[str, float] = {}
        self._sujo = False
        try:
            d = json.loads((self.pasta / ARQUIVO).read_text(encoding="utf-8"))
            if d.get("regra") == REGRA:
                self._fotos = dict(d.get("fotos") or {})
                self._mortos = {k: float(v) for k, v in (d.get("mortos") or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    # --- fotos ---

    def _chave(self, foto: Path) -> str:
        try:
            return foto.relative_to(self.pasta).as_posix().lower()
        except ValueError:
            return str(foto).lower()

    @staticmethod
    def _carimbo(foto: Path) -> list | None:
        try:
            st = os.stat(foto)
        except OSError:
            return None
        return [st.st_size, st.st_mtime_ns]

    def _lembrado(self, foto: Path) -> str | None:
        c, v = self._carimbo(foto), self._fotos.get(self._chave(foto))
        return v[2] if c is not None and v and v[:2] == c else None

    def conferir(self, fotos: list[Path]) -> None:
        """Julga de uma vez, em várias threads, as que ainda não são conhecidas."""
        novas = [f for f in fotos if self._lembrado(f) is None]
        if not novas:
            return
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
            for foto, veredito in zip(novas, pool.map(_julgar, novas)):
                self._guardar(foto, veredito)

    def _guardar(self, foto: Path, veredito: str) -> None:
        c = self._carimbo(foto)
        if c is not None:
            self._fotos[self._chave(foto)] = [*c, veredito]
            self._sujo = True

    def veredito(self, foto: Path) -> str:
        v = self._lembrado(foto)
        if v is None:
            v = _julgar(foto)
            self._guardar(foto, v)
        return v

    # --- endereços ---

    def morto(self, url: str) -> bool:
        return time.time() - self._mortos.get(url, 0.0) < TENTAR_DE_NOVO_S

    def morreu(self, url: str) -> None:
        self._mortos[url] = time.time()
        self._sujo = True

    def salvar(self) -> None:
        if not self._sujo or not self.pasta.is_dir():
            return
        tmp = self.pasta / (ARQUIVO + ".tmp")
        try:
            tmp.write_text(
                json.dumps({"regra": REGRA, "fotos": self._fotos, "mortos": self._mortos}),
                encoding="utf-8",
            )
            tmp.replace(self.pasta / ARQUIVO)
            self._sujo = False
        except OSError:
            pass  # sem o registro, confere tudo de novo na próxima
