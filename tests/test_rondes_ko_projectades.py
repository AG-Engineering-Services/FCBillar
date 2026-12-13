"""Rondes K.O. que la FCB encara no ha llistat, projectades (`_projecta_rondes_ko`)."""

from types import SimpleNamespace

from fcb_opens.scraper.open_live import MatchResult, PhaseDetail, PhaseRef
from fcbillar.cloud_sync import _horari_fase_final, _projecta_rondes_ko


def _m(a, b, ca=0, cb=0, ent=None):
    return MatchResult(
        player_a=a,
        player_b=b,
        punts_a=2 if ca > cb else 0,
        punts_b=2 if cb > ca else 0,
        caramboles_a=ca,
        caramboles_b=cb,
        serie_major_a=5,
        serie_major_b=5,
        entrades=ent,
        arbitre=None,
    )


def _estat(setzens):
    return SimpleNamespace(
        phases=[
            PhaseDetail(ref=PhaseRef(label="PRÈVIA", kind="group", url="u")),
            PhaseDetail(
                ref=PhaseRef(label="SETZENS", kind="ko", url="u"), ko_matches=tuple(setzens)
            ),
        ]
    )


def test_classificats_ordenats_per_la_mitjana_de_la_ronda():
    setzens = [
        _m("PRATS, IVAN", "COROMINAS, ESTEVE", 12, 40, 27),
        _m("PEREZ, RAFAEL", "SANCHEZ, JOEL", 40, 23, 31),
        _m("NAVARRO, JOAN", "LUQUE, JESUS", 22, 40, 38),
        _m("A, X", "B, Y"),
    ]
    payload = {"phases": []}
    assert _projecta_rondes_ko(_estat(setzens), payload) == 4
    assert [p["label"] for p in payload["phases"]] == ["VUITENS", "QUARTS", "SEMIFINALS", "FINAL"]
    vuitens = payload["phases"][0]
    assert vuitens["projected"] is True
    assert [p["name"] for p in vuitens["provisional_players"]] == [
        "COROMINAS, ESTEVE",
        "PEREZ, RAFAEL",
        "LUQUE, JESUS",
    ]
    # Encara no hi són tots: la piràmide sobre 16 llocs, amb els que falten buits.
    parelles = [(m["player_a"], m["player_b"]) for m in vuitens["provisional_matches"]]
    assert len(parelles) == 8
    assert parelles[:3] == [
        ("COROMINAS, ESTEVE", ""),
        ("PEREZ, RAFAEL", ""),
        ("LUQUE, JESUS", ""),
    ]
    assert parelles[3:] == [("", "")] * 5
    # La ronda següent encara no té cap classificat: sense emparellaments.
    assert payload["phases"][1]["provisional_matches"] == []


def test_vuitens_amb_12_de_16_classificats():
    # Com a Sant Adrià el 2026-12-08: 12 setzens jugats, 4 per jugar.
    setzens = [_m(f"G{i:02d}, X", f"P{i:02d}, Y", 40, 10 + i, 30 + i) for i in range(12)]
    setzens += [_m(f"A{i:02d}, X", f"B{i:02d}, Y") for i in range(4)]
    payload = {"phases": []}
    _projecta_rondes_ko(_estat(setzens), payload)
    vuitens = payload["phases"][0]
    noms = [p["name"] for p in vuitens["provisional_players"]]
    parelles = [(m["player_a"], m["player_b"]) for m in vuitens["provisional_matches"]]
    # 1–buit, 2–buit, 3–buit, 4–buit, 5–12, 6–11, 7–10, 8–9
    assert parelles == [(noms[i], "") for i in range(4)] + [
        (noms[4 + i], noms[11 - i]) for i in range(4)
    ]
    # Les partides buit–buit o amb un lloc buit també agafen el seu horari (per
    # posició, no per comparació: dues partides buit–buit són iguals).
    horari = {
        16: [
            {
                "date": "2026-12-12",
                "time": f"{10 + k}:00",
                "billar": k + 1,
                "seeds": [k + 1, 16 - k],
            }
            for k in range(8)
        ]
    }
    _horari_fase_final(payload["phases"], horari, {})
    assert [m["schedule"]["billar"] for m in vuitens["provisional_matches"]] == list(range(1, 9))


def test_ronda_completa_s_aparella_en_piramide_amb_horari():
    setzens = [_m(f"G{i:02d}, X", f"P{i:02d}, Y", 40, 10 + i, 30 + i) for i in range(16)]
    payload = {"phases": []}
    _projecta_rondes_ko(_estat(setzens), payload)
    vuitens = payload["phases"][0]
    noms = [p["name"] for p in vuitens["provisional_players"]]
    assert noms[0] == "G00, X"  # 40/30: la millor mitjana
    parelles = [(m["player_a"], m["player_b"]) for m in vuitens["provisional_matches"]]
    assert parelles[0] == (noms[0], noms[15])
    horari = {16: [{"date": "2026-12-12", "time": "12:00", "billar": 1, "seeds": [1, 16]}]}
    _horari_fase_final(payload["phases"], horari, {})
    assert vuitens["provisional_matches"][0]["schedule"] == {
        "date": "2026-12-12",
        "time": "12:00",
        "billar": 1,
    }


def test_partides_que_falten_surten_del_pdf_de_la_ronda():
    ph = {
        "kind": "ko",
        "label": "SETZENS",
        "ko_matches": [
            {
                "player_a": "PRATS PERI, IVÁN",
                "player_b": "COROMINAS FRANCH, ESTEVE",
                "is_played": True,
            }
        ],
        "provisional_matches": [{"player_a": "JIMÉNEZ, J", "player_b": "SÁNCHEZ MARTÍNEZ, P"}],
    }
    rondes = {
        32: [
            {
                "player_a": "PRATS PERI, IVÁN",
                "player_b": "COROMINAS FRANCH, ESTEVE",
                "billar": 1,
                "time": "10:00",
            },
            {"player_a": "JIMÉNEZ, J", "player_b": "MULA, F", "billar": 3, "time": "16:00"},
        ]
    }
    _horari_fase_final([ph], {}, rondes)
    assert ph["provisional_matches"] == []
    assert [(m["player_a"], m["player_b"]) for m in ph["ko_matches"]][1] == (
        "JIMÉNEZ, J",
        "MULA, F",
    )


def test_classificacio_eliminats_de_setzens_del_17_al_32():
    from fcb_opens.scraper.open_live import compute_open_classification

    setzens = [
        _m("PRATS, IVAN", "COROMINAS, ESTEVE", 12, 40, 27),
        _m("PEREZ, RAFAEL", "SANCHEZ, JOEL", 40, 23, 31),
        _m("NAVARRO, JOAN", "LUQUE, JESUS", 22, 40, 38),
        _m("A, X", "B, Y"),
    ]
    estat = _estat(setzens)
    estat.reservats = ()
    estat.seeding = {}
    rows = {r.player_name: r for r in compute_open_classification(estat)}
    assert [rows[n].position for n in ("COROMINAS, ESTEVE", "PEREZ, RAFAEL", "LUQUE, JESUS")] == [
        1,
        2,
        3,
    ]
    eliminats = sorted(rows[n].position for n in ("PRATS, IVAN", "SANCHEZ, JOEL", "NAVARRO, JOAN"))
    assert eliminats == [17, 18, 19]
    assert "A, X" in rows and rows["A, X"].round_label == "EN JOC"


def test_classificacio_sense_duplicats_per_noms_escrits_diferent():
    from fcb_opens.scraper.open_live import GroupStanding, compute_open_classification

    setzens = [
        _m("GARCÍA ALARCÓN, RICARDO", "X, Y", 40, 10, 30),
        _m("HERNÁNDEZ HERNÁNDEZ, FRANCESC", "Z, W", 20, 40, 35),
    ]
    estat = _estat(setzens)
    estat.reservats = (
        GroupStanding(player_name="GARCIA ALARCÓN, RICARDO", club="C.B. X", punts=0, mitjana=0.0),
        GroupStanding(player_name="HERNÁNDEZ HDEZ, FRANCESC", club="C.B. Y", punts=0, mitjana=0.0),
    )
    estat.seeding = {}
    noms = [r.player_name for r in compute_open_classification(estat)]
    assert sum("ALARC" in n for n in noms) == 1
    assert sum("FRANCESC" in n for n in noms) == 1
