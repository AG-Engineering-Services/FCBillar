"""«RESERVATS» no és un grup de l'open.

A l'open de Mataró del 2026 la federació publica, a la fase 801, setze jugadors
de reserva sota el nom «RESERVATS». No juguen entre ells ni puntuen, però sortien
com un grup més a la pàgina de l'open, i les seves files s'intercalaven al
rànquing de la fase entre les dels grups de debò.
"""

from __future__ import annotations

import pytest

from fcbillar import cloud_sync
from fcbillar.db.migrations import ensure_schema
from tests.test_publish_lliga_retirada import ClientFals

OPEN = 3200


@pytest.fixture
def entorn(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    conn = ensure_schema(db)
    conn.execute("INSERT INTO temporades (id, nom) VALUES (1, '2025-2026')")
    conn.execute(
        "INSERT INTO torneigs_individuals (id, torneig_id_extern, divisio_id_extern, "
        "nom, temporada_id) VALUES (?, 211, 447, 'OPEN TRES BANDES MATARO', 1)",
        (OPEN,),
    )
    cur = conn.execute(
        "INSERT INTO torneig_fases (torneig_id, fase_id_extern, nom, tipus, ordre) "
        "VALUES (?, 801, 'FASE 2', 'grups', 1)",
        (OPEN,),
    )
    fase = cur.lastrowid
    for grup, jugador, pos in (("Grup A", "ROCA, ANNA", 1), ("RESERVATS", "PUIG, BERNAT", 1)):
        conn.execute(
            "INSERT INTO torneig_grups (fase_id, grup_nom, club_organitzador, data) "
            "VALUES (?, ?, 'C.B.MATARO', '2026-07-18')",
            (fase, grup),
        )
        conn.execute(
            "INSERT INTO torneig_fase_grups (fase_id, grup_nom, jugador_nom, posicio_grup, "
            "punts, mitjana, serie_major) VALUES (?, ?, ?, ?, 2, 0.5, 4)",
            (fase, grup, jugador, pos),
        )
    conn.commit()
    conn.close()
    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))
    return db, magatzem


def test_reservats_no_es_publica_com_a_grup(entorn) -> None:
    db, magatzem = entorn
    cloud_sync.publish_open_grups(db_path=db)
    assert [g["grup_nom"] for g in magatzem["open_grups"]] == ["Grup A"]


def test_reservats_no_compta_al_ranquing_de_la_fase(entorn) -> None:
    db, magatzem = entorn
    cloud_sync.publish_open_fases(db_path=db)
    assert [(r["jugador"], r["posicio"]) for r in magatzem["open_fase_ranquing"]] == [
        ("ROCA, ANNA", 1)
    ]


def test_el_que_ja_era_al_nuvol_se_n_va(entorn) -> None:
    db, magatzem = entorn
    magatzem["open_grups"] = [{"open_id": OPEN, "fase_id": 801, "grup_nom": "RESERVATS"}]
    magatzem["open_fase_ranquing"] = [
        {"open_id": OPEN, "fase_id": 801, "jugador": "PUIG, BERNAT", "posicio": 17}
    ]
    cloud_sync.publish_open_grups(db_path=db)
    cloud_sync.publish_open_fases(db_path=db)
    assert {g["grup_nom"] for g in magatzem["open_grups"]} == {"Grup A"}
    assert {r["jugador"] for r in magatzem["open_fase_ranquing"]} == {"ROCA, ANNA"}


@pytest.mark.parametrize(
    ("nom", "esperat"),
    [
        ("RESERVATS", False),
        (" Reservats ", False),
        ("Grup A", True),
        ("GRUP G", True),
        (None, True),
    ],
)
def test_es_grup_real(nom, esperat) -> None:
    assert cloud_sync.es_grup_real(nom) is esperat
