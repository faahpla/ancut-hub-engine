"""Persistent file logging for every install.

With `console=False` in the frozen build, everything the pipeline printed
to stdout/stderr — including the diagnostics that explain WHY a run found
0 characters ("Refs por personagem", "Rostos detectados em X/Y shots",
"Ignorados (poucas refs)") — was silently discarded. This module writes a
rotating log to %LOCALAPPDATA%\\CorteCenas\\logs\\app.log and tees both
streams into it, so a user can send one file and we can see the whole run.

Setup must happen before any Qt import so early failures get captured too.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import re
import sys
import time
from pathlib import Path

_LOG_FILE = "app.log"
_installed = False

# A failing log write must never take the app down with it.
logging.raiseExceptions = False


def log_dir() -> Path:
    # Same location run.py uses for crash.log, so users find everything
    # in one folder. ANCUT_DADOS (os testes do Dangai): os logs vao junto.
    dados = os.environ.get("ANCUT_DADOS", "").strip()
    if dados:
        base = Path(dados) / "logs"
        base.mkdir(parents=True, exist_ok=True)
        return base
    try:
        from platformdirs import user_log_dir
        base = Path(user_log_dir("CorteCenas"))
    except Exception:
        base = Path.home() / "AppData" / "Local" / "CorteCenas" / "logs"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_logger() -> logging.Logger:
    return logging.getLogger("cortecenas")


#: Quanto do passado fica guardado: 6 arquivos de 5 MB. Com o andamento
#: resumido (`_resumo`) isso dá semanas de uso — antes eram 2 dias, e o erro
#: que a pessoa conta "da semana passada" já tinha sumido.
_TAMANHO, _VELHOS = 5_000_000, 5
#: Linha maior que isto é uma lista inteira de cenas indo pra tela.
_LINHA_MAX = 2000
#: De quanto em quanto o andamento repetido aparece mesmo assim (mostra onde
#: a análise ficou parada).
_RITMO_S = 30.0
_NUMEROS = re.compile(r"[\d.]+")


class _Arquivo(logging.handlers.RotatingFileHandler):
    """O rodízio de sempre, mas que aguenta dois motores abertos ao mesmo
    tempo: o Windows não deixa renomear um arquivo que o outro está usando,
    e o padrão do Python empurrava os antigos pra fora a cada tentativa."""

    _nao_antes = 0.0

    def shouldRollover(self, record) -> bool:  # noqa: N802 -- nome do Python
        return time.monotonic() >= self._nao_antes and bool(super().shouldRollover(record))

    def doRollover(self) -> None:  # noqa: N802
        if self.stream:
            self.stream.close()
            self.stream = None
        base = Path(self.baseFilename)
        saindo = base.with_name(base.name + ".saindo")
        try:
            os.replace(base, saindo)
        except OSError:
            self._nao_antes = time.monotonic() + 60
        else:
            try:
                for i in range(self.backupCount - 1, 0, -1):
                    velho = base.with_name(f"{base.name}.{i}")
                    if velho.exists():
                        os.replace(velho, base.with_name(f"{base.name}.{i + 1}"))
                os.replace(saindo, base.with_name(base.name + ".1"))
            except OSError:
                pass
        self.stream = self._open()


class _Tee:
    """File-like that forwards writes to the original stream (which is None
    in the frozen console=False build) and mirrors complete lines into the
    log. Treats '\\r' as a line break so tqdm-style progress output doesn't
    accumulate into one giant buffered line."""

    def __init__(self, original, logger: logging.Logger, level: int) -> None:
        self._original = original
        self._logger = logger
        self._level = level
        self._buf = ""
        self._andamento = ("", 0.0)

    def write(self, text) -> int:
        if not isinstance(text, str):
            text = str(text)
        if self._original is not None:
            try:
                self._original.write(text)
            except Exception:
                pass
        self._buf += text
        lines = self._buf.replace("\r", "\n").split("\n")
        self._buf = lines.pop()  # last piece has no terminator yet
        for line in lines:
            line = self._resumo(line.rstrip())
            if line:
                self._logger.log(self._level, line)
        return len(text)

    def _resumo(self, linha: str) -> str:
        """O que desta linha vale guardar. O andamento ("cena 12 de 300") era
        79% do log: fica a primeira de cada passo e uma a cada 30 s."""
        if linha.startswith('{"type": "stage"'):
            # O tempo vai em toda linha: sem os números, o que sobra é o passo.
            passo = _NUMEROS.sub("", linha)
            antes, quando = self._andamento
            agora = time.monotonic()
            if passo == antes and agora - quando < _RITMO_S:
                return ""
            self._andamento = (passo, agora)
        if len(linha) > _LINHA_MAX:
            return f"{linha[:_LINHA_MAX]}... (+{len(linha) - _LINHA_MAX} letras)"
        return linha

    def flush(self) -> None:
        if self._original is not None:
            try:
                self._original.flush()
            except Exception:
                pass

    def isatty(self) -> bool:
        return False

    def __getattr__(self, name):
        # encoding, fileno, buffer... — delegate to the real stream when
        # there is one so libraries probing the object keep working.
        if self._original is not None:
            return getattr(self._original, name)
        raise AttributeError(name)


def setup() -> Path | None:
    """Install the rotating file handler + stdout/stderr tee. Idempotent.
    Returns the log path, or None when the filesystem refused — in that
    case the app runs exactly as before, just without the log."""
    global _installed
    if _installed:
        return log_dir() / _LOG_FILE
    try:
        folder = log_dir()
        logger = get_logger()
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        handler = _Arquivo(
            folder / _LOG_FILE, maxBytes=_TAMANHO, backupCount=_VELHOS, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname).1s %(message)s", "%d/%m %H:%M:%S")
        )
        logger.addHandler(handler)

        sys.stdout = _Tee(sys.stdout, logger, logging.INFO)
        sys.stderr = _Tee(sys.stderr, logger, logging.ERROR)
        _installed = True

        from . import __version__
        logger.info("=" * 62)
        logger.info(
            "AnCut HUB v%s | frozen=%s | %s",
            __version__, getattr(sys, "frozen", False), platform.platform(),
        )
        logger.info("Python %s | exe: %s", platform.python_version(), sys.executable)
        return folder / _LOG_FILE
    except Exception:
        return None
