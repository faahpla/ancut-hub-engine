"""Nomes fora do padrão "S01E04".

Caso do FAAH (12/2026): "Jujutsu Kaisen - E04.mkv", "- E05" e "- E06" foram os
três lidos como S01E01, e um gravou por cima do outro.

    python -m unittest discover -s tests -p "test_nome_sem_padrao.py"
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.video_ingest import parse_filename


class NomesTest(unittest.TestCase):
    def confere(self, arquivo, anime: str, temporada: int, episodio: int, tipo: str = "") -> None:
        i = parse_filename(arquivo)
        self.assertEqual((i.anime, i.season, i.episode, i.kind), (anime, temporada, episodio, tipo), str(arquivo))

    def test_e_de_episodio(self) -> None:
        self.confere("Jujutsu Kaisen - E04.mkv", "Jujutsu Kaisen", 1, 4)
        self.confere("Jujutsu Kaisen E04.mkv", "Jujutsu Kaisen", 1, 4)
        self.confere("[Grupo] Jujutsu Kaisen - E12 [1080p].mkv", "Jujutsu Kaisen", 1, 12)
        self.confere("Bleach E366.mkv", "Bleach", 1, 366)

    def test_temporada_junto(self) -> None:
        self.confere("Jujutsu Kaisen T2 E04.mkv", "Jujutsu Kaisen", 2, 4)
        self.confere("Jujutsu Kaisen T2E04.mkv", "Jujutsu Kaisen", 2, 4)
        self.confere("Jujutsu Kaisen S2 E04.mkv", "Jujutsu Kaisen", 2, 4)
        self.confere("Jujutsu Kaisen - S02 - E04 - Titulo.mkv", "Jujutsu Kaisen", 2, 4)

    def test_temporada_na_pasta(self) -> None:
        for pasta in ("Season 2", "S2", "Temporada 2", "2ª Temporada", "T2"):
            self.confere(f"D:/Episódios/Jujutsu Kaisen/{pasta}/Jujutsu Kaisen - E04.mkv", "Jujutsu Kaisen", 2, 4)
        self.confere("D:/x/Jujutsu Kaisen/Season 2/Jujutsu Kaisen - 04.mkv", "Jujutsu Kaisen", 2, 4)
        # O nome do arquivo manda na pasta, e a numeração corrida também.
        self.confere("D:/x/Jujutsu/Season 1/Jujutsu Kaisen S03E02.mkv", "Jujutsu Kaisen", 3, 2)
        self.confere("D:/x/One Piece/Season 17/One Piece - 1053.mkv", "One Piece", 1, 1053)
        self.confere("D:/x/Naruto/Season 02/Naruto - 078 - Titulo.mkv", "Naruto", 1, 78)

    def test_numero_solto_com_zero(self) -> None:
        self.confere("Isekai Memories 01.mp4", "Isekai Memories", 1, 1)
        self.confere("Isekai Memories 06.mp4", "Isekai Memories", 1, 6)
        self.confere("Mob Psycho 100 04.mkv", "Mob Psycho 100", 1, 4)

    def test_numero_que_e_do_nome(self) -> None:
        for nome in ("Mob Psycho 100", "Dark Souls 3", "Cyberpunk 2077", "Steins;Gate 0", "Kaiju No 8",
                     "Zom 100", "Rocky 4", "86"):
            self.confere(f"D:/Downloads/{nome}.mkv", nome, 1, 1)
        self.confere("Cyberpunk_2077_Official_E3_Trailer.mp4", "Cyberpunk 2077 Official E3 Trailer", 1, 1)
        self.confere("86 - 04.mkv", "86", 1, 4)

    def test_so_o_numero_usa_a_pasta(self) -> None:
        self.confere("D:/Episódios/Black Clover/04.mkv", "Black Clover", 1, 4)
        self.confere("D:/Episódios/Black Clover/Season 2/E04.mkv", "Black Clover", 2, 4)
        self.confere("D:/Episódios/Black Clover/12.mkv", "Black Clover", 1, 12)
        self.confere("D:/Episódios/Black Clover/04 - O Rei Mago.mkv", "Black Clover", 1, 4)

    def test_vizinhos_da_pasta(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            serie, filmes = Path(t) / "serie", Path(t) / "filmes"
            serie.mkdir()
            filmes.mkdir()
            for n in ("09", "10", "11"):
                (serie / f"Naruto {n}.mkv").touch()
            for n in (1, 2, 3):
                (filmes / f"Rocky {n}.mkv").touch()
            self.confere(serie / "Naruto 11.mkv", "Naruto", 1, 11)
            self.confere(filmes / "Rocky 3.mkv", "Rocky 3", 1, 1)

    def test_filme_e_abertura_continuam(self) -> None:
        self.confere("Matrix (1999).mkv", "Matrix", 1, 1999, "MOVIE")
        i = parse_filename("Black Clover - NCOP 02.mkv")
        self.assertEqual((i.anime, i.kind), ("Black Clover", "OP"))


if __name__ == "__main__":
    unittest.main()
