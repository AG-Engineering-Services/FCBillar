"""Dia, billar i hora a les partides de la Fase Final (`_horari_fase_final`)."""

from fcb_opens.scraper.horaris_pdf import _corregeix_anys
from fcb_opens.scraper.open_live import _desdobla
from fcbillar.cloud_sync import (
    _HORARIS_KO_CORREGITS,
    _QUADRES_OFICIALS,
    _aplica_quadre_oficial,
    _franges_oficials,
    _horari_fase_final,
    _horari_ko_vigent,
    hi_ha_competicio_avui,
    hi_ha_partida_prevista,
)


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


def test_l_horari_de_la_ronda_hi_es_encara_que_no_hi_hagi_emparellaments():
    ph = {"kind": "ko", "label": "VUITENS", "ko_matches": [], "provisional_matches": []}
    _horari_fase_final([ph], HORARI, {})
    assert ph["horari"] == HORARI[16]


def test_ronda_llistada_sense_pdf_casa_pels_caps_de_serie():
    ph = {
        "kind": "ko",
        "label": "VUITENS",
        "provisional_players": [{"name": f"JUGADOR {i}, X"} for i in range(1, 17)],
        "ko_matches": [_m("JUGADOR 16, X", "JUGADOR 1, X"), _m("JUGADOR 2, X", "JUGADOR 15, X")],
    }
    _horari_fase_final([ph], HORARI, {})
    assert ph["ko_matches"][0]["schedule"] == {"date": "2026-12-12", "time": "12:00", "billar": 1}
    assert ph["ko_matches"][1]["schedule"]["time"] is None


def test_l_horari_corregit_mana_fins_que_la_federacio_en_pengi_un_de_nou():
    vell = {16: [{"date": "2026-12-29", "time": "17:30", "billar": 2, "seeds": [5, 12]}]}
    vigent = _horari_ko_vigent(225, "02/12/2026", vell)
    assert next(c["time"] for c in vigent[16] if c["seeds"] == [5, 12]) == "16:00"
    assert {mida: len(c) for mida, c in vigent.items()} == {32: 16, 16: 8, 8: 4, 4: 2, 2: 1}
    assert _horari_ko_vigent(225, "28/12/2026", vell) is vell
    assert _horari_ko_vigent(225, None, {}) == vigent
    assert _horari_ko_vigent(1, "02/12/2026", vell) is vell


def test_un_any_copiat_d_un_altre_full_es_corregeix():
    dates = {0: [(10.0, "2026-12-28")], 1: [(10.0, "2024-12-29"), (50.0, "2024-12-30")]}
    _corregeix_anys(dates)
    assert dates[1] == [(10.0, "2026-12-29"), (50.0, "2026-12-30")]
    # D'un any a l'altre no hi ha res a corregir.
    cap_d_any = {0: [(1.0, "2026-12-30"), (2.0, "2027-01-03")]}
    _corregeix_anys(cap_d_any)
    assert cap_d_any == {0: [(1.0, "2026-12-30"), (2.0, "2027-01-03")]}


def test_una_ronda_sense_emparellaments_avui_tambe_es_competicio():
    ph = {"kind": "ko", "label": "VUITENS", "ko_matches": [], "provisional_matches": []}
    _horari_fase_final([ph], HORARI, {})
    assert hi_ha_competicio_avui([{"phases": [ph]}], "2026-12-12")
    assert not hi_ha_competicio_avui([{"phases": [ph]}], "2026-12-13")
    ph["ko_matches"] = [{**_m("A", "B"), "is_played": True}]
    assert not hi_ha_competicio_avui([{"phases": [ph]}], "2026-12-12")


def test_el_seguiment_no_afluixa_si_les_partides_van_tard_ni_al_comenc_d_una_ronda():
    from datetime import UTC, datetime

    grup = {
        "n_matches_played": 2,
        "n_matches_total": 3,
        "schedule": {"date": "2026-12-28", "matches": [{"type": "1-G", "time": "19:00"}]},
    }
    prev = [{"phases": [{"groups": [grup]}]}]
    # 21:07 i 23:30 a Banyoles, amb la partida de les 19:00 per acabar.
    assert hi_ha_partida_prevista(prev, datetime(2026, 12, 28, 20, 7, tzinfo=UTC))
    assert not hi_ha_partida_prevista(prev, datetime(2026, 12, 28, 22, 30, tzinfo=UTC))
    ph = {"kind": "ko", "label": "VUITENS", "ko_matches": [], "provisional_matches": []}
    _horari_fase_final([ph], HORARI, {})
    assert hi_ha_partida_prevista([{"phases": [ph]}], datetime(2026, 12, 12, 11, tzinfo=UTC))
    assert not hi_ha_partida_prevista([{"phases": [ph]}], datetime(2026, 12, 12, 8, tzinfo=UTC))


def test_quadre_oficial_dels_setzens_de_llinars():
    horari = _HORARIS_KO_CORREGITS[225][1]
    franges = _franges_oficials(225, horari)[32]
    assert len(franges) == 16 and len(set(_QUADRES_OFICIALS[225][32])) == 32
    eduard = next(f for f in franges if f["player_a"].startswith("RODRIGUEZ JIM"))
    assert (eduard["player_b"], eduard["time"], eduard["billar"]) == (
        "GRIS PERALBA, TONI",
        "09:30",
        2,
    )
    assert _franges_oficials(1, horari) == {}


def _estat_amb_quatre_grups():
    from fcb_opens.scraper.open_live import (
        Group,
        GroupStanding,
        OpenLiveState,
        PhaseDetail,
        PhaseRef,
        ProvisionalQualifier,
    )

    def st(nom, punts, mitjana):
        return GroupStanding(player_name=nom, club="", punts=punts, mitjana=mitjana)

    grups, quals = [], []
    for i, lletra in enumerate("ABCD"):
        g = Group(
            label=f"Grup {lletra}",
            url="",
            standings=(
                st(f"PRIMER {lletra}, X", 4, 0.9 - i / 10),
                st(f"SEGON {lletra}, X", 2, 0.3),
            ),
        )
        grups.append(g)
        quals.append(
            ProvisionalQualifier(
                group_label=g.label,
                position_in_group=1,
                player_name=g.standings[0].player_name,
                club="",
                punts=4,
                mitjana=g.standings[0].mitjana,
                serie_major=3,
            )
        )
    previa = PhaseDetail(
        ref=PhaseRef(label="PRÈVIA", kind="group", url=""),
        groups=tuple(grups),
        provisional_qualifiers=tuple(quals),
    )
    semis = PhaseDetail(ref=PhaseRef(label="SEMIFINALS", kind="ko", url=""))
    return OpenLiveState(structure=None, phases=[previa, semis])


def test_el_quadre_oficial_mana_sobre_els_classificats_calculats():
    # Al quadre hi falta el primer del grup D i hi ha el segon del B.
    franges = [
        {"player_a": "PRIMER A, X", "player_b": "SEGON B, X", "seed_a": "1", "seed_b": "4"},
        {"player_a": "PRIMER C, X", "player_b": "PRIMER B, X", "seed_a": "2", "seed_b": "3"},
    ]
    state = _estat_amb_quatre_grups()
    assert _aplica_quadre_oficial(state, {4: franges})
    previa, semis = state.phases
    assert {q.player_name for q in previa.provisional_qualifiers} == {
        "PRIMER A, X",
        "PRIMER B, X",
        "PRIMER C, X",
        "SEGON B, X",
    }
    assert [(m.player_a, m.player_b) for m in semis.provisional_matches] == [
        ("PRIMER A, X", "SEGON B, X"),
        ("PRIMER C, X", "PRIMER B, X"),
    ]
    assert "SEGON B, X" in state.quadre_oficial and "PRIMER D, X" not in state.quadre_oficial
    # Un quadre amb un nom desconegut no toca res.
    altre = _estat_amb_quatre_grups()
    abans = list(altre.phases)
    franges[0] = {**franges[0], "player_b": "FORASTER, Z"}
    assert not _aplica_quadre_oficial(altre, {4: franges})
    assert altre.phases == abans


def test_l_hora_del_pdf_de_la_ronda_pot_no_dur_la_h():
    from fcb_opens.scraper.open_live import _PDF_MATCH_LINE_B

    for linia in ("9:30 ##### 20 GRIS PERALBA, TONI", "9:30 h. ##### 20 GRIS PERALBA, TONI"):
        m = _PDF_MATCH_LINE_B.match(linia)
        assert m and m.group(1, 2, 3) == ("9:30", "20", "GRIS PERALBA, TONI")
