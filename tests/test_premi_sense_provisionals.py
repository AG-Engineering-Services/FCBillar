"""Els provisionals no guanyen «Millor 61-180» ni «Millor 181+» (Art. XIX.10).

Cas real: a un open de tres bandes, el millor classificat de la banda 181+ tenia
mitjana provisional. El premi era seu al web, però el reglament el dona al
següent amb rànquing definitiu.
"""

from __future__ import annotations

from fcbillar.cloud_sync import _assigna_premis_per_banda, _definitiva_de_extras


def _fila(nom: str, pos: int) -> dict:
    return {"player_name": nom, "position": pos}


IDS = {"A": "1", "B": "2", "C": "3", "D": "4", "E": "5"}
RANK = {"1": 100, "2": 120, "3": 200, "4": 250}  # E no té posició


def _premis(files: list[dict]) -> dict[str, str]:
    return {f["player_name"]: f["prize"] for f in files if "prize" in f}


def test_provisional_ben_classificat_no_guanya_cap_banda() -> None:
    files = [_fila("A", 1), _fila("B", 2), _fila("C", 3), _fila("D", 4)]
    _assigna_premis_per_banda(files, IDS, RANK, {"1": False, "3": False})
    assert _premis(files) == {"B": "Millor 61-180", "D": "Millor 181+"}


def test_sense_definitiva_es_comporta_com_abans() -> None:
    files = [_fila("A", 1), _fila("B", 2), _fila("C", 3)]
    _assigna_premis_per_banda(files, IDS, RANK, {})
    assert _premis(files) == {"A": "Millor 61-180", "C": "Millor 181+"}


def test_definitiva_null_no_exclou() -> None:
    files = [_fila("A", 1), _fila("C", 2)]
    _assigna_premis_per_banda(files, IDS, RANK, {"1": None, "3": None})  # type: ignore[dict-item]
    assert _premis(files) == {"A": "Millor 61-180", "C": "Millor 181+"}


def test_definitiu_sense_posicio_continua_a_181() -> None:
    files = [_fila("E", 1), _fila("C", 2)]
    _assigna_premis_per_banda(files, IDS, RANK, {"5": True, "3": True})
    assert _premis(files) == {"E": "Millor 181+"}


def test_provisional_sense_posicio_no_guanya() -> None:
    files = [_fila("E", 1), _fila("C", 2)]
    _assigna_premis_per_banda(files, IDS, RANK, {"5": False})
    assert _premis(files) == {"C": "Millor 181+"}


def test_definitiva_de_extras() -> None:
    assert _definitiva_de_extras('{"definitiva": false}') is False
    assert _definitiva_de_extras('{"definitiva": true}') is True
    assert _definitiva_de_extras("{}") is None
    assert _definitiva_de_extras(None) is None
