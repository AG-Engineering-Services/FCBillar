"""Dia, billar i hora a les partides de la Fase Final (`_horari_fase_final`)."""

from fcb_opens.scraper.open_live import _desdobla
from fcbillar.cloud_sync import _horari_fase_final


def _m(a: str, b: str) -> dict:
    return {"player_a": a, "player_b": b, "is_played": False}


HORARI = {
    32: [
        {"date": "2026-12-08", "time": "10:00", "billar": 1, "seeds": [13, 20]},
        {"date": "2026-12-08", "time": "10:00", "billar": 4, "seeds": [16, 17]},
        {"date": "2026-12-08", "time": "18:00", "billar": 1, "seeds": [1, 32]},
    ],
    16: [{"date": "2026-12-12", "time": "12:00", "billar": 1, "seeds": [1, 16]}],
}


def _projectada() -> dict:
    setzens = [_m(f"CAP {16 - i}, X", f"Guanyador {i + 1} de Prèvies") for i in range(16)]
    return {
        "kind": "ko",
        "label": "Fase Final (K.O.)",
        "projected": True,
        "projected_setzens": setzens,
        "ko_matches": [m for m in setzens[4:]],
        "provisional_matches": [
            {**m, "player_b": f"PREVIA {i + 1}, Y"} for i, m in enumerate(setzens[:4])
        ],
    }


def test_sense_pdf_de_la_ronda_l_horari_surt_dels_creuaments():
    ph = _projectada()
    _horari_fase_final([ph], HORARI, {})
    prov = ph["provisional_matches"]
    # partida 0: cap 16 contra 1-P (17); partida 3: cap 13 contra 4-P (20)
    assert prov[0]["schedule"] == {"date": "2026-12-08", "time": "10:00", "billar": 4}
    assert prov[3]["schedule"] == {"date": "2026-12-08", "time": "10:00", "billar": 1}
    # partida 15: cap 1 contra 16-P (32), encara amb el text
    assert ph["ko_matches"][-1]["schedule"] == {"date": "2026-12-08", "time": "18:00", "billar": 1}
    assert ph["date"] == "2026-12-08"


def test_amb_pdf_de_la_ronda_els_emparellaments_son_els_del_pdf():
    ph = _projectada()
    rondes = {
        32: [
            {
                "player_a": "PRATS PERI, IVÁN",
                "player_b": "COROMINAS FRANCH, ESTEVE",
                "billar": 1,
                "time": "10:00",
            },
            {
                "player_a": "CORPAS NATOLI,FERNANDO",
                "player_b": "GARRIGA COMAS, JORDI",
                "billar": 2,
                "time": "18:00",
            },
        ]
    }
    _horari_fase_final([ph], HORARI, rondes)
    assert ph["provisional_matches"] == []
    assert [m["player_b"] for m in ph["ko_matches"]] == [
        "COROMINAS FRANCH, ESTEVE",
        "GARRIGA COMAS, JORDI",
    ]
    assert ph["ko_matches"][0]["schedule"] == {"date": "2026-12-08", "time": "10:00", "billar": 1}


def test_ronda_real_del_web_casa_per_noms():
    ph = {
        "kind": "ko",
        "label": "VUITENS",
        "ko_matches": [_m("CORPAS NATOLI, FERNANDO", "MORENO CORTÉS, ARMAND")],
    }
    rondes = {
        16: [
            {
                "player_a": "MORENO CORTES, ARMAND",
                "player_b": "CORPAS NATOLI,FERNANDO",
                "billar": 1,
                "time": "12:00",
            }
        ]
    }
    _horari_fase_final([ph], HORARI, rondes)
    assert ph["ko_matches"][0]["schedule"] == {"date": "2026-12-12", "time": "12:00", "billar": 1}


def test_desdobla_nomes_les_linies_en_negreta():
    assert _desdobla(
        "BBiillllaarr 33 ########## 33 HHEERRNNÁÁNNDDEEZZ PPAARRRRAA,, AANNTTOONNII"
    ) == ("Billar 3 ##### 3 HERNÁNDEZ PARRA, ANTONI")
    assert _desdobla("Billar 11 ##### 11 MOSS, AARON") == "Billar 11 ##### 11 MOSS, AARON"
