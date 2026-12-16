"""Un club, un nom a les taules publicades.

`open_classifications.club` i `player_clubs.club` publicaven el text que el PDF o
el web de cada campionat havia escrit, i `PlayerProfile` agrupa els trams d'una
fitxa per cadena exacta: «S.B.FOMENT MOLINS» a un open i «S.B.F.MOLINS» a un altre
eren dos clubs. Ara es passen pel resolutor de `clubs`/`club_aliases` i es
publica `clubs.nom`. Només canvia com s'escriu, mai quin club és.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fcbillar import cloud_sync
from fcbillar.clubs import normalitza
from fcbillar.db.migrations import ensure_schema
from fcbillar.scraper.parsers import parse_clubs_listing
from tests.test_publish_lliga_retirada import ClientFals

ARREL = Path(__file__).resolve().parents[1]


@pytest.fixture
def entorn(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    c = ensure_schema(db)
    c.execute("INSERT INTO temporades (id, nom) VALUES (1, '2025-2026')")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (1, 'S.B.F.MOLINS', 'S.B.F.MOLINS')")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (2, 'CASINO OLOTÍ', 'CASINO OLOTÍ')")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (3, 'C.B. BORGES', 'C.B. BORGES')")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (4, 'INDEPENDENT', 'INDEPENDENT')")
    c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (5, 'DANY-ELLS C.B.', 'DANY-ELLS C.B.')")
    # L'àlies que registra `fcbillar clubs unifica`.
    c.execute("INSERT INTO club_aliases (alias_nom, club_id) VALUES ('SB FOMENT MOLINS', 1)")
    for pid, fcb in ((1, "11"), (2, "12"), (3, "13"), (4, "14"), (5, "15")):
        c.execute("INSERT INTO players (id, fcb_id, nom) VALUES (?,?,?)", (pid, fcb, f"J{pid}"))
    for tid in (10, 11):
        c.execute(
            "INSERT INTO torneigs_individuals "
            "(id, torneig_id_extern, divisio_id_extern, nom, temporada_id) "
            "VALUES (?,?,?,'OPEN TRES BANDES', 1)",
            (tid, tid, tid),
        )
    for tid, pid, club in (
        (10, 1, "S.B.FOMENT MOLINS"),
        (11, 1, "S.B.F.MOLINS"),
        (10, 2, "C.B.BORGES"),
        # Sense cap alias a la base: l'ha de resoldre `clubs.ALIES`.
        (10, 3, "C.B. CASINO OLOTÍ"),
        # El guionet no el normalitza el resolutor: també ho cobreix `clubs.ALIES`.
        (11, 2, "DANY'ELLS C.B."),
        (10, 4, "Cap"),
        (10, 5, "CLUB DESCONEGUT"),
    ):
        c.execute(
            "INSERT INTO torneig_participants (torneig_id, player_id, club_text, posicio) "
            "VALUES (?,?,?,1)",
            (tid, pid, club),
        )
    c.commit()
    c.close()
    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))
    return db, magatzem


def test_open_classifications_publica_el_nom_de_la_taula_clubs(entorn) -> None:
    db, magatzem = entorn
    cloud_sync.publish_opens(db_path=db)
    club = {(f["open_id"], f["player_fcb_id"]): f["club"] for f in magatzem["open_classifications"]}
    assert club[(10, "11")] == "S.B.F.MOLINS"
    assert club[(11, "11")] == "S.B.F.MOLINS"
    assert club[(10, "12")] == "C.B. BORGES"
    assert club[(10, "13")] == "CASINO OLOTÍ"
    assert club[(11, "12")] == "DANY-ELLS C.B."


def test_el_que_no_es_resol_es_publica_tal_com_ve(entorn) -> None:
    """«Cap» és «sense club»; un club que no coneixem es toquen."""
    db, magatzem = entorn
    cloud_sync.publish_opens(db_path=db)
    club = {f["player_fcb_id"]: f["club"] for f in magatzem["open_classifications"]}
    assert club["14"] is None  # «Cap» és «sense club» (real_club)
    assert club["15"] == "CLUB DESCONEGUT"


def test_player_clubs_publica_el_nom_de_la_taula_clubs(entorn) -> None:
    db, magatzem = entorn
    cloud_sync.publish_player_clubs(db_path=db)
    club = {f["player_fcb_id"]: f["club"] for f in magatzem["player_clubs"]}
    assert club["11"] == "S.B.F.MOLINS"
    assert club["13"] == "CASINO OLOTÍ"


def _apostrof(s: str) -> str:
    return s.replace("\u2019", "'")


def test_clubs_list_no_apunta_a_una_grafia_que_no_es_la_oficial() -> None:
    """Si el destí s'escriu com un club del cens, ha de ser exactament com el cens."""
    html = (ARREL / "tests" / "fixtures" / "nou" / "wp_clubs.html").read_text("utf-8")
    oficials = {normalitza(c.nom): _apostrof(c.nom) for c in parse_clubs_listing(html)}
    # Als clubs que el cens no porta (taula `clubs`, no el llistat oficial).
    oficials.update({normalitza(n): n for n in ("DANY-ELLS C.B.", "CASINO OLOTÍ")})
    dolents = []
    for linia in (ARREL / "clubs_list.txt").read_text("utf-8").splitlines():
        if "=" not in linia:
            continue
        desti = linia.split("=", 1)[1].strip()
        oficial = oficials.get(normalitza(desti))
        if oficial is not None and oficial != desti:
            dolents.append(f"{linia.strip()}  ->  {oficial}")
    assert not dolents, dolents


def _publica_player_clubs(tmp_path, monkeypatch, clubs, aliases, filles):
    db = tmp_path / "o.db"
    c = ensure_schema(db)
    c.execute("INSERT INTO temporades (id, nom) VALUES (1, '2025-2026')")
    c.execute("INSERT INTO temporades (id, nom) VALUES (2, '2024-2025')")
    for cid, nom in clubs:
        c.execute("INSERT INTO clubs (id, fcb_id, nom) VALUES (?,?,?)", (cid, nom, nom))
    for alias, cid in aliases:
        c.execute("INSERT INTO club_aliases (alias_nom, club_id) VALUES (?,?)", (alias, cid))
    c.execute("INSERT INTO players (id, fcb_id, nom) VALUES (1, '11', 'J1')")
    for tid, (club, temp) in enumerate(filles, start=10):
        c.execute(
            "INSERT INTO torneigs_individuals "
            "(id, torneig_id_extern, divisio_id_extern, nom, temporada_id) "
            "VALUES (?,?,?,'OPEN TRES BANDES', ?)",
            (tid, tid, tid, temp),
        )
        c.execute(
            "INSERT INTO torneig_participants (torneig_id, player_id, club_text, posicio) "
            "VALUES (?,1,?,1)",
            (tid, club),
        )
    c.commit()
    c.close()
    magatzem: dict[str, list[dict]] = {}
    monkeypatch.setattr(cloud_sync, "get_client", lambda: ClientFals(magatzem))
    cloud_sync.publish_opens(db_path=db)
    return magatzem


def test_olesa_dues_files_no_canvia_de_club_entre_temporades(tmp_path, monkeypatch) -> None:
    """`clubs` té «BC OLESA» (46) i «C.B.OLESA» (293), i l'àlies «C.B.OLESA» va a 46.

    La fitxa 293 és buida i el cens 2026-27 diu «BC OLESA»: `clubs.ALIES` ho
    decideix, i les quatre grafies es publiquen com a «BC OLESA».
    """
    grafies = ["C.B.OLESA", "BC OLESA", "B.C.OLESA", "C.B. OLESA"]
    magatzem = _publica_player_clubs(
        tmp_path,
        monkeypatch,
        [(46, "BC OLESA"), (293, "C.B.OLESA")],
        [("C.B.OLESA", 46)],
        [(g, 1 + i % 2) for i, g in enumerate(grafies)],
    )
    publicats = {f["open_id"]: f["club"] for f in magatzem["open_classifications"]}
    assert publicats[10] == "BC OLESA"
    assert publicats[11] == "BC OLESA"
    assert publicats[13] == "BC OLESA"


def test_l_amistat_mollerussa_es_mollerussa(tmp_path, monkeypatch) -> None:
    magatzem = _publica_player_clubs(
        tmp_path,
        monkeypatch,
        [(1, "MOLLERUSSA")],
        [("C.B.L'AMISTAT MOLLERUSSA", 1)],
        [("C.B.L'AMISTAT MOLLERUSSA", 1)],
    )
    assert magatzem["open_classifications"][0]["club"] == "MOLLERUSSA"
