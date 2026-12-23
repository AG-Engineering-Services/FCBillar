"""El millor 2n entra al llistat de classificats provisionals abans que la
federació publiqui el sorteig de la ronda següent (Sant Adrià, pre-pre-prèvia)."""

from __future__ import annotations

from fcb_opens.scraper.open_live import (
    MILLORS_SEGONS_PREVIA,
    Group,
    GroupStanding,
    MatchResult,
    OpenLiveState,
    OpenStructure,
    PhaseDetail,
    PhaseRef,
    compute_open_classification,
    compute_provisional_qualifiers,
)
from fcbillar.cloud_sync import _add_best_seconds_to_qualifiers, _afegeix_segons_de_la_previa


def _match(a: str, b: str, *, played: bool = True) -> MatchResult:
    return MatchResult(
        player_a=a,
        player_b=b,
        punts_a=0,
        punts_b=0,
        caramboles_a=0,
        caramboles_b=0,
        serie_major_a=0,
        serie_major_b=0,
        entrades=10 if played else None,
        arbitre=None,
    )


def _group(label: str, rows: list[tuple[str, int, float]], *, closed: bool = True) -> Group:
    names = [r[0] for r in rows]
    matches = (
        _match(names[0], names[1]),
        _match(names[0], names[2]),
        _match(names[1], names[2], played=closed),
    )
    return Group(
        label=label,
        url="",
        standings=tuple(
            GroupStanding(player_name=n, club="", punts=p, mitjana=m) for n, p, m in rows
        ),
        matches=matches,
    )


def _state(*groups: Group) -> OpenLiveState:
    ph = PhaseDetail(ref=PhaseRef(label="PRE-PRE-PRÈVIA", kind="group", url=""), groups=groups)
    ph = PhaseDetail(
        ref=ph.ref, groups=groups, provisional_qualifiers=compute_provisional_qualifiers(ph)
    )
    return OpenLiveState(
        structure=OpenStructure(division_id=223, name="OPEN", phase_id=1, phases=()),
        phases=[ph],
    )


def _quals(state: OpenLiveState) -> list[tuple[str, int]]:
    return [(q.player_name, q.position_in_group) for q in state.phases[0].provisional_qualifiers]


def test_best_second_joins_the_qualifiers_when_every_group_is_closed():
    state = _state(
        _group("Grup AG", [("A1", 4, 0.9), ("A2", 2, 0.7), ("A3", 0, 0.5)]),
        _group("Grup AH", [("B1", 4, 0.9), ("B2", 2, 0.8), ("B3", 0, 0.5)]),
    )
    assert _add_best_seconds_to_qualifiers(state, {"PPP": 1})
    assert _quals(state) == [("A1", 1), ("B1", 1), ("B2", 2)]
    # Una segona passada no el torna a afegir.
    assert not _add_best_seconds_to_qualifiers(state, {"PPP": 1})


def test_provisional_best_second_while_groups_are_still_playing():
    # Sant Adrià: AL acabat, AK a mig jugar, AG sense començar.
    state = _state(
        _group(
            "Grup AL", [("LOZANO", 2, 0.8676), ("MAGDALENO", 2, 0.6508), ("AMETLLER", 2, 0.6024)]
        ),
        _group(
            "Grup AK",
            [("MUÑOZ", 2, 0.5), ("MARTÍNEZ", 2, 0.45), ("SISTANÉ", 0, 0.14)],
            closed=False,
        ),
        Group(label="Grup AG", url="", standings=(), matches=()),
    )
    assert _add_best_seconds_to_qualifiers(state, {"PPP": 1})
    assert _quals(state) == [("LOZANO", 1), ("MUÑOZ", 1), ("MAGDALENO", 2)]


def test_no_best_second_when_the_phase_has_none():
    state = _state(_group("Grup AG", [("A1", 4, 0.9), ("A2", 2, 0.7), ("A3", 0, 0.5)]))
    assert not _add_best_seconds_to_qualifiers(state, {"PP": 1})
    assert _quals(state) == [("A1", 1)]


def test_tie_on_points_and_average_goes_to_the_best_serie():
    def grp(label: str, second: str, sm: int) -> Group:
        g = _group(label, [(f"{label}1", 4, 0.9), (second, 2, 0.7), (f"{label}3", 0, 0.5)])
        m = g.matches[2]
        played = MatchResult(**{**m.__dict__, "serie_major_a": sm})
        return Group(label=g.label, url="", standings=g.standings, matches=(*g.matches[:2], played))

    state = _state(grp("Grup AG", "SM3", 3), grp("Grup AH", "SM5", 5))
    assert _add_best_seconds_to_qualifiers(state, {"PPP": 1})
    assert _quals(state)[-1] == ("SM5", 2)


def test_tie_on_best_serie_goes_to_the_second_best_serie():
    # Mateixos punts, mitjana i sèrie major (5): passa qui té la 2a sèrie més alta.
    def grp(label: str, second: str, sm2: int) -> Group:
        g = _group(label, [(f"{label}1", 4, 0.9), (second, 2, 0.7), (f"{label}3", 0, 0.5)])
        m0, m1, m2 = g.matches
        m0 = MatchResult(**{**m0.__dict__, "serie_major_b": 5})
        m2 = MatchResult(**{**m2.__dict__, "serie_major_a": sm2})
        return Group(label=g.label, url="", standings=g.standings, matches=(m0, m1, m2))

    state = _state(grp("Grup AG", "S2A", 2), grp("Grup AH", "S2B", 4))
    assert _add_best_seconds_to_qualifiers(state, {"PPP": 1})
    q = state.phases[0].provisional_qualifiers[-1]
    assert (q.player_name, q.series) == ("S2B", (5, 4))


# --- Open 600 Llinars: de la prèvia passen els 1rs i els dos millors 2ns --------


def _previa(*groups: Group, segons: int = 2) -> OpenLiveState:
    ph = PhaseDetail(ref=PhaseRef(label="PRÈVIA", kind="group", url=""), groups=groups)
    ph = PhaseDetail(
        ref=ph.ref, groups=groups, provisional_qualifiers=compute_provisional_qualifiers(ph)
    )
    ko = PhaseDetail(ref=PhaseRef(label="SETZENS", kind="ko", url=""))
    return OpenLiveState(
        structure=OpenStructure(division_id=225, name="OPEN 600", phase_id=1, phases=()),
        phases=[ph, ko],
        segons_previa=segons,
    )


def _quatre_grups(*, ultim_tancat: bool = True) -> list[Group]:
    return [
        _group("Grup A", [("A1", 4, 0.9), ("A2", 2, 0.4), ("A3", 0, 0.1)]),
        _group("Grup B", [("B1", 4, 0.9), ("B2", 2, 0.7), ("B3", 0, 0.1)]),
        _group("Grup C", [("C1", 4, 0.9), ("C2", 2, 0.6), ("C3", 0, 0.1)]),
        _group("Grup D", [("D1", 4, 0.9), ("D2", 1, 0.8), ("D3", 0, 0.1)], closed=ultim_tancat),
    ]


def _eliminats(state: OpenLiveState) -> set[str]:
    return {r.player_name for r in compute_open_classification(state) if r.round_label == "PRÈVIA"}


def test_l_open_600_de_llinars_passa_dos_segons_de_la_previa():
    assert MILLORS_SEGONS_PREVIA[225] == 2


def test_els_dos_millors_segons_de_la_previa_van_als_setzens():
    state = _previa(*_quatre_grups())
    assert _afegeix_segons_de_la_previa(state)
    assert [n for n, pos in _quals(state) if pos == 2] == ["B2", "C2"]
    assert {p.name for p in state.phases[1].provisional_players} == {
        "A1", "B1", "C1", "D1", "B2", "C2",
    }  # fmt: skip
    assert _eliminats(state) == {"A2", "D2", "A3", "B3", "C3", "D3"}
    assert not _afegeix_segons_de_la_previa(state)


def test_amb_grups_oberts_nomes_cau_el_segon_que_ja_no_pot_passar():
    # El grup D és obert: B2 i C2 encara poden passar, A2 ja en té dos al davant.
    state = _previa(*_quatre_grups(ultim_tancat=False))
    _afegeix_segons_de_la_previa(state)
    assert _eliminats(state) == {"A2", "A3", "B3", "C3"}


def test_sense_la_regla_de_la_previa_no_passa_cap_segon():
    state = _previa(*_quatre_grups(), segons=0)
    assert not _afegeix_segons_de_la_previa(state)
    assert {"A2", "B2", "C2", "D2"} <= _eliminats(state)
