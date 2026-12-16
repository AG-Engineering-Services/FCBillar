"""El rànquing d'opens només compta Opens Catalans i els ordena per data.

L'art. XVIII del reglament parla dels «últims cinc Opens Catalans disputats».
La publicació agafava tot torneig que digués OPEN i no fos d'una altra
modalitat, i hi entraven l'OPEN ZONA 2, l'OPEN ZONA 1 i l'OPEN JUNIOR SANTS.
A més, l'ordre era el número de divisió de la federació, que no segueix el
calendari: a la temporada 2015-16 hi havia opens abans d'un de més antic.
"""

from __future__ import annotations

import pytest

from fcbillar.cloud_sync import es_open_del_ranquing, ordre_cronologic


@pytest.mark.parametrize(
    "nom",
    [
        "OPEN TRES BANDES MATARO",
        "OPEN MATARO",
        "OPEN COSTA DAURADA",
        "OPEN 3 BANDES MOLINS - I OPEN VILA DE MOLINS",
        'V OPEN MATARÓ "LES SANTES"',
        "OPEN TRES BANDES SANT ADRIÀ - ÚNICA",
    ],
)
def test_opens_catalans_hi_puntuen(nom):
    assert es_open_del_ranquing(nom)


@pytest.mark.parametrize(
    "nom",
    [
        "OPEN ZONA 2 3 BANDES - DIVISIÓ A",
        "OPEN ZONA 2 3 BANDES - DIVISIÓ B",
        "X OPEN PROVINCIAL - OPEN ZONA 1",
        "3 BANDES - OPEN JUNIOR SANTS",
        "OPEN FEMENI TRES BANDES MATARO",
        "OPEN LLIURE PUNT D'ATAC",
        "OPEN QUADRE 47/2 SANTS",
        "CAMPIONAT DE CATALUNYA 3 BANDES",
        None,
    ],
)
def test_proves_que_no_son_opens_catalans_no_hi_puntuen(nom):
    assert not es_open_del_ranquing(nom)


def test_ordena_per_data_i_no_per_numero_de_divisio():
    # El 7 (agost) té un número de divisió més alt que el 6 (octubre).
    dates = {1: "2015-06-29", 6: "2015-10-20", 7: "2015-08-30"}
    divisio = {1: 35, 6: 59, 7: 60}
    assert ordre_cronologic([6, 1, 7], dates, divisio) == [1, 7, 6]


def test_un_open_sense_data_hereta_la_de_l_anterior_per_divisio():
    dates = {1: "2020-03-08", 3: "2021-08-01"}
    divisio = {1: 10, 2: 20, 3: 30}
    # El 2 no té data: queda just després de l'1, no abans de tot.
    assert ordre_cronologic([3, 2, 1], dates, divisio) == [1, 2, 3]


def test_sense_cap_data_queda_l_ordre_de_divisio():
    assert ordre_cronologic([2, 1], {}, {1: 5, 2: 9}) == [1, 2]
