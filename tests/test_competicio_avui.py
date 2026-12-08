"""Si avui hi ha competició (`hi_ha_competicio_avui`): llança o no el bucle entre setmana."""

from fcbillar.cloud_sync import hi_ha_competicio_avui

AVUI = "2026-12-08"


def _ko(dia, **extra):
    m = {"player_a": "A", "player_b": "B", "punts_a": 0, "punts_b": 0, "is_played": False}
    if dia:
        m["schedule"] = {"date": dia, "time": "10:00", "billar": 1}
    return {"phases": [{"kind": "ko", "label": "Fase Final (K.O.)", "ko_matches": [m], **extra}]}


def test_partida_ko_d_avui():
    assert hi_ha_competicio_avui([_ko(AVUI)], AVUI)


def test_partida_ko_d_un_altre_dia():
    assert not hi_ha_competicio_avui([_ko("2026-12-12")], AVUI)


def test_ko_sense_dia_nomes_si_la_ronda_es_activa():
    assert not hi_ha_competicio_avui([_ko(None)], AVUI)
    assert hi_ha_competicio_avui([_ko(None, is_active=True)], AVUI)


def test_grup_per_acabar_d_avui():
    g = {"label": "Grup A", "n_matches_total": 3, "n_matches_played": 1, "schedule": {"date": AVUI}}
    assert hi_ha_competicio_avui([{"phases": [{"kind": "group", "groups": [g]}]}], AVUI)
    g["n_matches_played"] = 3
    assert not hi_ha_competicio_avui([{"phases": [{"kind": "group", "groups": [g]}]}], AVUI)
