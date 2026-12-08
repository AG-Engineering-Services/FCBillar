"""La FCB de vegades escriu «COGNOMS,NOM» sense espai (setzens de Sant Adrià, 2026-12-08)."""

from fcb_opens.scraper.open_live import _norm_name


def test_la_coma_sense_espai_es_el_mateix_nom():
    assert _norm_name("CORPAS NATOLI,FERNANDO") == _norm_name("CORPAS NATOLI, FERNANDO")
    assert _norm_name("garcia alarcón ,  ricardo") == "GARCIA ALARCÓN, RICARDO"
