"""Els punts que la federació entra a mà, contrastats amb el que s'ha jugat.

Els casos són de debò. A la lliga 2026-27, Punt d'Atac 3 - Sant Adrià E 2 feia
sortir el Sant Adrià amb una sanció de dos punts que no té. A l'Open 600 de
Llinars, Ramírez perd les dues partides del grup i la taula li dona -3.
"""

from __future__ import annotations

import pytest

from fcbillar import cloud_sync
from fcbillar.consistencia import punts_d_encontre, punts_de_grup, punts_per_victoria
from fcbillar.db.migrations import ensure_schema
from tests.test_publish_lliga_4m import _encontre
from tests.test_publish_lliga_retirada import ClientFals, _classificacio


@pytest.mark.parametrize(
    ("entrat", "victoria", "compta"),
    [
        ((3, 0), 3, (3, 0)),
        ((1, 1), 3, (1, 1)),
        ((3, 2), 3, (3, 0)),  # Punt d'Atac - Sant Adrià E, 2026-27
        ((2, 0), 3, (3, 0)),  # Monforte C - Prat A, 2025-26
        ((0, 2), 3, (0, 3)),
        ((4, 4), 3, (1, 1)),  # els parcials, on anaven els punts
        ((2, 2), 3, (1, 1)),
        ((2, 0), 2, (2, 0)),  # fins a la 2020-21 guanyar valia 2
        ((0, 0), 3, (0, 0)),
    ],
)
def test_punts_d_encontre(entrat, victoria, compta) -> None:
    assert punts_d_encontre(*entrat, victoria) == compta


def test_el_que_val_una_victoria_surt_de_la_lliga() -> None:
    assert punts_per_victoria([(3, 0), (0, 3), (2, 0), (1, 1), (None, None)]) == 3
    assert punts_per_victoria([(2, 0), (0, 2), (1, 1)]) == 2
    assert punts_per_victoria([(1, 1)]) == 3


def test_grup_sencer_manen_les_partides() -> None:
    # Grup V de l'Open 600 de Llinars: la federació hi té 4, 2 i -3.
    punts = punts_de_grup(
        {"GOMEZ": 4, "VILLACAMPA": 2, "RAMIREZ": -3},
        [
            ("GOMEZ", 25, "RAMIREZ", 17, 38),
            ("GOMEZ", 25, "VILLACAMPA", 17, 30),
            ("RAMIREZ", 22, "VILLACAMPA", 23, 50),
        ],
    )
    assert punts == {"GOMEZ": 4, "VILLACAMPA": 2, "RAMIREZ": 0}


def test_grup_sencer_amb_un_empat() -> None:
    punts = punts_de_grup(
        {"A": 6, "B": 3, "C": -1},
        [("A", 40, "B", 36, 31), ("B", 40, "C", 40, 40), ("A", 40, "C", 37, 50)],
    )
    assert punts == {"A": 4, "B": 1, "C": 1}


def test_grup_a_mitges_es_deixa_el_que_diu_la_federacio() -> None:
    # Un rival que no es presenta dona els punts sense partida: no es treuen.
    partides = [("A", 30, "B", 20, 40), ("A", 0, "C", 0, 0), ("B", 0, "C", 0, 0)]
    assert punts_de_grup({"A": 4, "B": 2, "C": 0}, partides) == {"A": 4, "B": 2, "C": 0}
    # Però mai menys del que les partides jugades ja donen.
    assert punts_de_grup({"A": 0, "B": -3, "C": None}, partides) == {"A": 2, "B": 0, "C": None}


def test_grup_sense_cap_partida_no_es_toca() -> None:
    assert punts_de_grup({"A": None, "B": None}, []) == {"A": None, "B": None}


def test_un_encontre_mal_entrat_no_es_una_sancio(tmp_path, monkeypatch) -> None:
    db = tmp_path / "t.db"
    conn = ensure_schema(db)
    conn.execute("INSERT INTO temporades (id, nom) VALUES (1, '2026-2027')")
    for i, nom in enumerate(("PUNT D'ATAC", "SANT ADRIÀ", "SANT FELIU"), start=1):
        conn.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (?,?,?)", (i, nom, nom))
        conn.execute("INSERT INTO equips (id, club_id, lletra) VALUES (?,?,'A')", (i, i))
    for g, nom in ((0, "5A"), (351, "GRUP A")):
        conn.execute(
            "INSERT INTO lliga_noms (lliga_id, divisio_id, grup_id, nom) VALUES (38,163,?,?)",
            (g, nom),
        )
    # El 3-2 mal entrat, una victòria del Sant Adrià i un empat del Sant Feliu.
    _encontre(conn, 1, 38, 163, 351, 10, 12110, 1, (3, 2, 6, 2), local=1, visitant=2)
    _encontre(conn, 2, 38, 163, 351, 11, 12111, 1, (0, 3, 2, 6), local=3, visitant=2)
    _encontre(conn, 3, 38, 163, 351, 12, 12112, 1, (1, 1, 4, 4), local=1, visitant=3)
    conn.commit()
    conn.close()

    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))
    monkeypatch.setattr(cloud_sync, "LLIGA_3B_ID", 38)
    # La federació: 4, 3 i 0. Al Sant Feliu n'hi tocava 1 pel seu empat.
    monkeypatch.setattr(
        cloud_sync,
        "_fetch_official_lliga_standings",
        lambda claus, prog, lliga=38: {
            c: [
                _classificacio(1, "PUNT D'ATAC A", 4),
                _classificacio(2, "SANT ADRIÀ A", 3),
                _classificacio(3, "SANT FELIU A", 0),
            ]
            for c in claus
        },
    )

    cloud_sync.publish_lliga(db_path=db)
    cloud_sync.publish_lliga_encontres(db_path=db)

    files = {f["equip"]: f for f in magatzem["lliga_standings"]}
    adria = files["SANT ADRIÀ A"]
    assert (adria["punts"], adria["pf"], adria["penalitzacio"]) == (3, 3, None)
    # La sanció de debò es continua veient: és el que falta a la classificació.
    assert files["SANT FELIU A"]["penalitzacio"] == 1
    jornada = next(f for f in magatzem["lliga_encontres"] if f["equip_visitant"] == "SANT ADRIÀ A"
                   and f["equip_local"] == "PUNT D'ATAC A")  # fmt: skip
    assert (jornada["gols_local"], jornada["gols_visitant"]) == (3, 0)
