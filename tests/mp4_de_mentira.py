"""O menor MP4 que diz quanto dura (só os cabeçalhos): pra testar pastas de
clipes sem codificar vídeo nenhum."""
from __future__ import annotations


def _caixa(tipo: bytes, dentro: bytes = b"") -> bytes:
    return (8 + len(dentro)).to_bytes(4, "big") + tipo + dentro


def clipe(segundos: float) -> bytes:
    mdhd = _caixa(b"mdhd", b"\0" * 12 + (1000).to_bytes(4, "big")
                  + round(segundos * 1000).to_bytes(4, "big") + b"\0" * 4)
    hdlr = _caixa(b"hdlr", b"\0" * 8 + b"vide" + b"\0" * 12)
    moov = _caixa(b"moov", _caixa(b"trak", _caixa(b"mdia", mdhd + hdlr)))
    return _caixa(b"ftyp", b"isom") + moov
