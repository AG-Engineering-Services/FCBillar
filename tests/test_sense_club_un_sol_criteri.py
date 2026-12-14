"""«Cap» no és un club, i tot el projecte ho decideix amb el mateix conjunt.

`publish_opens` pujava el `club_text` tal qual, i `publish_player_clubs` tenia el
seu propi conjunt (amb «Independent» inclòs) al costat de `opens_club.NO_CLUB`.
Si un dels dos canvia i l'altre no, el mateix jugador surt amb club en una pàgina
i sense en una altra: MORUNO RAYA, amb «Cap» a l'Open Costa Daurada.
"""

from __future__ import annotations

from fcbillar import cloud_sync, opens_club
from fcbillar.db.migrations import ensure_schema
from tests.test_publish_lliga_retirada import ClientFals


def test_el_conjunt_es_cap_i_el_buit() -> None:
    assert opens_club.NO_CLUB == {"CAP", ""}
    assert opens_club.real_club(" cap ") is None
    assert opens_club.real_club(None) is None
    assert opens_club.real_club("Independent") == "Independent"


def test_publish_opens_no_puja_cap_com_a_club(tmp_path, monkeypatch) -> None:
    conn = ensure_schema(tmp_path / "t.db")
    conn.execute("INSERT INTO temporades (id, nom) VALUES (1, '2025-2026')")
    conn.execute(
        "INSERT INTO torneigs_individuals (id, torneig_id_extern, divisio_id_extern, nom, "
        "temporada_id) VALUES (10, 10, 10, 'OPEN COSTA DAURADA', 1)"
    )
    for pid, fcb, nom, club in (
        (1, "1", "MORUNO RAYA, X", "Cap"),
        (2, "2", "UN ALTRE, Y", "C.B.BANYOLES"),
        (3, "3", "I UN ALTRE, Z", "Independent"),
    ):
        conn.execute("INSERT INTO players (id, fcb_id, nom) VALUES (?,?,?)", (pid, fcb, nom))
        conn.execute(
            "INSERT INTO torneig_participants (torneig_id, player_id, club_text, posicio) "
            "VALUES (10, ?, ?, ?)",
            (pid, club, pid),
        )
    conn.commit()
    conn.close()
    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))

    cloud_sync.publish_opens(db_path=tmp_path / "t.db")

    clubs = {f["player_fcb_id"]: f["club"] for f in magatzem["open_classifications"]}
    assert clubs == {"1": None, "2": "C.B.BANYOLES", "3": "Independent"}
