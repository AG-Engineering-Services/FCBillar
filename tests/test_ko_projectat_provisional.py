"""La Fase Final projectada es mostra amb els classificats provisionals de la prèvia.

Desembre del 2026, Sant Adrià: amb la prèvia a mig jugar, la Fase Final
projectada seguia dient «Guanyador 1r de Prèvies» a cada setzè, tot i que el web
ja llistava qui anava primer de cada grup.
"""

from __future__ import annotations

from fcbillar.cloud_sync import _omple_ko_projectat


def _q(nom: str, pos: int, punts: int, mitjana: float) -> dict:
    return {
        "group_label": "Grup A",
        "position_in_group": pos,
        "player_name": nom,
        "club": "",
        "punts": punts,
        "mitjana": mitjana,
        "serie_major": 0,
        "series": [],
    }


def _m(a: str, b: str) -> dict:
    return {"player_a": a, "player_b": b, "is_played": False}


def _fases(quals: list[dict]) -> list[dict]:
    return [
        {"label": "PRÈVIA", "kind": "group", "provisional_qualifiers": quals},
        {
            "label": "Fase Final (K.O.)",
            "kind": "ko",
            "projected": True,
            "ko_matches": [
                _m("SEED 16", "Guanyador 1r de Prèvies"),
                _m("SEED 15", "Guanyador 2n de Prèvies"),
                _m("SEED 14", "Guanyador 3r de Prèvies"),
            ],
            "provisional_matches": [],
        },
    ]


def test_els_setzens_s_omplen_en_ordre_de_classificats() -> None:
    fases = _fases([_q("SEGON", 2, 4, 0.9), _q("PRIMER B", 1, 4, 0.7), _q("PRIMER A", 1, 4, 0.8)])

    assert _omple_ko_projectat(fases) == 3

    ko = fases[1]
    assert [(m["player_a"], m["player_b"]) for m in ko["provisional_matches"]] == [
        ("SEED 16", "PRIMER A"),
        ("SEED 15", "PRIMER B"),
        ("SEED 14", "SEGON"),
    ]
    assert ko["ko_matches"] == []


def test_sense_prou_classificats_la_resta_queda_pendent() -> None:
    fases = _fases([_q("PRIMER A", 1, 4, 0.8)])

    _omple_ko_projectat(fases)

    ko = fases[1]
    assert [m["player_b"] for m in ko["provisional_matches"]] == ["PRIMER A"]
    assert [m["player_b"] for m in ko["ko_matches"]] == [
        "Guanyador 2n de Prèvies",
        "Guanyador 3r de Prèvies",
    ]


def test_la_passada_seguent_torna_a_repartir_des_de_zero() -> None:
    """El payload anterior es reaprofita de plantilla: el líder pot canviar."""
    fases = _fases([_q("PRIMER A", 1, 4, 0.8)])
    _omple_ko_projectat(fases)

    fases[0]["provisional_qualifiers"] = [_q("PRIMER A", 1, 4, 0.8), _q("PRIMER B", 1, 6, 0.7)]
    _omple_ko_projectat(fases)

    ko = fases[1]
    assert [m["player_b"] for m in ko["provisional_matches"]] == ["PRIMER B", "PRIMER A"]
    assert [m["player_b"] for m in ko["ko_matches"]] == ["Guanyador 3r de Prèvies"]


def test_si_la_previa_tambe_es_projectada_no_es_toca_res() -> None:
    fases = _fases([_q("PRIMER A", 1, 4, 0.8)])
    fases[0]["projected"] = True

    assert _omple_ko_projectat(fases) == 0
    assert len(fases[1]["ko_matches"]) == 3
