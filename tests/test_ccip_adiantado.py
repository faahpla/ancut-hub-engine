"""os rostos do CCIP calculados por tras dao os MESMOS vetores do fim.

O veto e a repescagem embedavam os rostos so no fim da analise (a "travada no
99%"). O _CcipAdiantado calcula durante a previa; aqui se confere que:

- os vetores que o veto consulta sao os mesmos que ele calcularia recortando
  na hora (`_crops_de` + embed), cena por cena;
- os 2 maiores rostos de cada cena (os da repescagem) tambem estao la;
- sem CCIP (motor indisponivel) a espera nao trava e nada e inventado.

O modelo e trocado por um falso deterministico: o vetor e funcao dos BYTES do
recorte, entao vetor igual = recorte igual.

Rodar da pasta do motor:
    python -m unittest discover -s tests -p "test_ccip_adiantado.py"
"""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from app.matching.feature_cache import FeatureCache
from app.matching.repescagem import ROSTOS_POR_CENA, _chave
from app.pipeline import Pipeline, _CcipAdiantado

PAD = 0.25
MAX_FACES = 3


class _MotorFalso:
    disponivel = True

    def __init__(self) -> None:
        self.chamadas = 0

    def embed(self, imagens, batch: int = 8):
        self.chamadas += len(imagens)
        saida = []
        for im in imagens:
            semente = int.from_bytes(hashlib.sha1(np.ascontiguousarray(im).tobytes()).digest()[:4], "little")
            saida.append(np.random.default_rng(semente).standard_normal(768).astype(np.float32))
        return np.stack(saida) if saida else np.zeros((0, 768), np.float32)


class _PorTrasFalso:
    def __init__(self, disponivel: bool = True) -> None:
        self.principal = _MotorFalso()
        self.principal.disponivel = disponivel
        self.extras = [_MotorFalso(), _MotorFalso()]

    def engine(self):
        return self.principal

    def motores(self, principal):
        return [principal, *self.extras]


class CcipAdiantadoTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        raiz = Path(self.tmp.name)
        (raiz / "keyframes").mkdir()
        self.cache = FeatureCache(raiz / "face_cache.npz", {"v": 1})
        rng = np.random.default_rng(7)
        self.cenas: list[list[Path]] = []
        for idx in range(6):
            kfs = []
            for k in range(3):
                p = raiz / "keyframes" / f"{idx:04d}_{k}.jpg"
                cv2.imwrite(str(p), rng.integers(0, 255, (240, 320, 3), dtype=np.uint8))
                n = int(rng.integers(0, 5))  # 0 a 4 rostos
                boxes = np.array(
                    [[int(rng.integers(0, 250)), int(rng.integers(0, 170)),
                      int(rng.integers(20, 70)), int(rng.integers(20, 70))] for _ in range(n)],
                    dtype=np.int32,
                ).reshape(-1, 4)
                self.cache.put(p, "boxes", boxes)
                if n:
                    self.cache.put(p, "embs", rng.standard_normal((n, 8)).astype(np.float32))
                kfs.append(p)
            self.cenas.append(kfs)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _adiantar(self, por_tras) -> _CcipAdiantado:
        a = _CcipAdiantado(por_tras, PAD, MAX_FACES, ROSTOS_POR_CENA)
        for kfs in self.cenas:
            a.cena(kfs, self.cache, {p: cv2.imread(str(p)) for p in kfs})
        a.esperar()
        return a

    def _face_refs(self, kfs):
        refs = []
        for p in kfs:
            boxes = self.cache.get(p, "boxes")
            embs = self.cache.get(p, "embs")
            if boxes is None or not len(boxes) or embs is None or not embs.size:
                continue
            refs.extend((p, bi) for bi in range(len(embs)))
        return refs

    def test_veto_consulta_os_mesmos_vetores(self) -> None:
        por_tras = _PorTrasFalso()
        a = self._adiantar(por_tras)
        referencia = _MotorFalso()
        conferidas = 0
        for kfs in self.cenas:
            refs = self._face_refs(kfs)
            esperado = referencia.embed(Pipeline._crops_de(self.cache, refs, PAD, MAX_FACES), batch=1)
            obtido = Pipeline._vetores_adiantados(a, self.cache, refs, MAX_FACES)
            if not len(esperado):
                self.assertIsNone(obtido)
                continue
            self.assertIsNotNone(obtido)
            np.testing.assert_array_equal(obtido, esperado)
            conferidas += 1
        self.assertGreater(conferidas, 0)
        # O trabalho foi dividido entre as sessoes.
        self.assertGreater(sum(m.chamadas for m in [por_tras.principal, *por_tras.extras]), 0)

    def test_maiores_rostos_da_repescagem_estao_la(self) -> None:
        a = self._adiantar(_PorTrasFalso())
        referencia = _MotorFalso()
        chaves_rep = {_chave(n, b) for (n, b) in a.vet}
        for kfs in self.cenas:
            rostos = []
            for p in kfs:
                boxes = self.cache.get(p, "boxes")
                if boxes is not None and self.cache.get(p, "embs") is not None:
                    rostos.extend((p, b) for b in boxes)
            maiores = sorted(rostos, key=lambda r: -(float(r[1][2]) * float(r[1][3])))[:ROSTOS_POR_CENA]
            for p, b in maiores:
                self.assertIn(_chave(p.name, b), chaves_rep)
                from app.matching.face_detector import crops_from_boxes

                crop = crops_from_boxes(cv2.imread(str(p)), [tuple(int(v) for v in b)], PAD)[0][0]
                np.testing.assert_array_equal(a.vetor(p, b), referencia.embed([crop])[0])

    def test_sem_ccip_nao_trava_nem_inventa(self) -> None:
        a = self._adiantar(_PorTrasFalso(disponivel=False))
        self.assertEqual(a.vet, {})
        refs = self._face_refs(next(k for k in self.cenas if self._face_refs(k)))
        self.assertIsNone(Pipeline._vetores_adiantados(a, self.cache, refs, MAX_FACES))


if __name__ == "__main__":
    unittest.main()
