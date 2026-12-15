"""Dues fitxes amb el mateix nom normalitzat: la numèrica guanya la `name:`.

CUARTAS CÁRDENAS, MARINO és el 2516 i també `name:CUARTAS CARDENAS, MARINO`. Es
quedava l'última que sortia de la consulta, i `player_clubs` publicava el club de
la 2026-2027 a la fitxa `name:` en lloc de la 2516.
"""

from __future__ import annotations

import sqlite3

from fcbillar.cloud_sync import _fcb_id_per_nom, _players_by_norm


def _conn(files: list[tuple[str, str]]) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE players (fcb_id TEXT, nom TEXT)")
    c.executemany("INSERT INTO players VALUES (?, ?)", files)
    return c


def test_la_fitxa_numerica_guanya_la_name_en_qualsevol_ordre() -> None:
    numerica = ("2516", "CUARTAS CÁRDENAS, MARINO")
    name = ("name:CUARTAS CARDENAS, MARINO", "CUARTAS CARDENAS, MARINO")
    for files in ([numerica, name], [name, numerica]):
        by_norm = _players_by_norm(_conn(files))
        assert _fcb_id_per_nom(by_norm, "CUARTAS CARDENAS, MARINO") == "2516"
