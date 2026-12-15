"""La ronda següent, projectada mentre la federació no la publiqui.

Quan s'acaba una pre-prèvia ja se sap qui passa —la regla és al PDF del sorteig i
l'ordre entre grups es calcula— però la federació tarda dies a publicar com queden
repartits. Això es projecta, i la publicació oficial el substitueix.

El que és exacte i el que no:

    qui passa    la regla del PDF + la classificació publicada    EXACTE
    quin bombo   del nombre de places i la mida de grup           EXACTE
    quin grup    el repartiment que fem aquí                      PROJECCIÓ

L'última no es pot encertar: el sorteig de la federació és geogràfic. Per això la
prova d'aquest fitxer és que **els bombos** quedin bé, no el grup concret.
"""

from __future__ import annotations

import sqlite3

import pytest

from fcbillar import projeccio_ronda as PR
from fcbillar.db.migrations import ensure_schema
from fcbillar.individuals import projecta_ronda_seguent


def test_de_quina_ronda_ve_cadascuna() -> None:
    assert PR.ronda_seguent("PRE-PRÈVIA") == "PRÈVIA"
    assert PR.ronda_seguent("PRÈVIA") == "FINAL"
    assert PR.ronda_seguent("PRE-PRE-PRÈVIA") == "PRE-PRÈVIA"
    # De la final no en ve cap altra, i d'una fase que no és cap ronda tampoc.
    assert PR.ronda_seguent("FINAL") is None
    assert PR.ronda_seguent("FASE VUITENS") is None


def test_cada_grup_rep_un_de_cada_bombo() -> None:
    """És l'única cosa del sorteig que es pot saber abans que es faci."""
    files = PR.projecta([f"J{i:02}" for i in range(1, 19)])
    assert len(files) == 18
    per_grup: dict[str, list[int]] = {}
    for f in files:
        per_grup.setdefault(f.grup_projectat, []).append(f.bombo)
    assert len(per_grup) == 6, "18 jugadors de tres en tres són sis grups"
    for grup, bombos in per_grup.items():
        assert sorted(bombos) == [1, 2, 3], f"{grup} no té un de cada bombo: {bombos}"


def test_els_bombos_son_trams_del_ranquing() -> None:
    files = PR.projecta([f"J{i:02}" for i in range(1, 19)])
    per_bombo: dict[int, list[int]] = {}
    for f in files:
        per_bombo.setdefault(f.bombo, []).append(f.posicio)
    assert per_bombo[1] == list(range(1, 7))
    assert per_bombo[2] == list(range(7, 13))
    assert per_bombo[3] == list(range(13, 19))


def test_el_primer_de_cada_bombo_acompanya_l_ultim_de_l_anterior() -> None:
    """El bombo 1 va A→F i tots els altres tornen F→A.

    Sense girar-los, el grup A s'enduria el millor de cada bombo i el F el pitjor de
    cada un: sis grups de dificultat molt diferent.

    I NO és la serpentina d'un calendari, que aniria A→F, F→A, A→F i tornaria a
    deixar el 13 al grup A al costat de l'1. El que fa de contrapès al millor
    classificat és el pitjor de cada tram: al grup A hi van l'1, el 12 i el 18.
    """
    files = {f.posicio: f.grup_projectat for f in PR.projecta([f"J{i:02}" for i in range(1, 19)])}
    assert files[1] == "Grup A" and files[6] == "Grup F"
    assert files[7] == "Grup F" and files[12] == "Grup A"
    assert files[13] == "Grup F" and files[18] == "Grup A"


def test_els_que_sobren_no_queden_fora() -> None:
    """Amb 20 i grups de tres surten sis grups i dos de quatre, no ningú al carrer."""
    files = PR.projecta([f"J{i:02}" for i in range(1, 21)])
    assert len(files) == 20
    assert len({f.grup_projectat for f in files}) == 6


@pytest.fixture
def conn(tmp_path) -> sqlite3.Connection:
    c = ensure_schema(tmp_path / "t.db")
    c.execute("INSERT INTO temporades (id, nom) VALUES (1, '2026-2027')")
    c.execute(
        "INSERT INTO torneigs_individuals (id, torneig_id_extern, divisio_id_extern, nom, "
        "temporada_id) VALUES (1, 216, 455, 'TRES BANDES INDIVIDUAL - 1A DIVISIÓ', 1)"
    )
    c.commit()
    return c


def _fase(c, fase_id, nom, ordre, regla=None, places=None, tipus="grups"):
    c.execute(
        "INSERT INTO torneig_fases (id, torneig_id, fase_id_extern, nom, tipus, ordre, regla, places) "
        "VALUES (?, 1, ?, ?, ?, ?, ?, ?)",
        (fase_id, 800 + fase_id, nom, tipus, ordre, regla, places),
    )


def _membres(c, fase_id, quants, complet=True):
    """`quants` jugadors repartits de tres en tres, amb la seva posició de grup."""
    for i in range(quants):
        grup = f"Grup {chr(ord('A') + i // 3)}"
        pos = (i % 3) + 1 if complet else None
        c.execute(
            "INSERT INTO torneig_fase_grups (fase_id, grup_nom, jugador_nom, ordre, "
            "posicio_grup, punts, mitjana, serie_major) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (fase_id, grup, f"JUGADOR {i:02}", i, pos, 4 - (i % 3) * 2, 1.0 - i / 100, 5),
        )
    c.commit()


def test_projecta_quan_la_fase_esta_jugada_i_te_regla(conn) -> None:
    _fase(
        conn,
        1,
        "PRE-PRÈVIA",
        1,
        regla="els primers de cada grup i els set millors segons",
        places=18,
    )
    _membres(conn, 1, 33)

    resum = projecta_ronda_seguent(conn, 1)
    assert resum["estat"] == "projectada"
    assert resum["ronda"] == "PRÈVIA"
    assert resum["jugadors"] == 18
    assert resum["grups"] == 6
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 18


def test_no_projecta_una_fase_a_mitges(conn) -> None:
    """Una llista de classificats que demà canviarà no serveix de res."""
    _fase(conn, 1, "PRE-PRÈVIA", 1, regla="els primers de cada grup", places=11)
    _membres(conn, 1, 33, complet=False)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "fase a mitges"
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0


def test_sense_la_regla_no_s_inventa_quantes_places_hi_ha(conn) -> None:
    _fase(conn, 1, "PRE-PRÈVIA", 1)  # sense regla ni places
    _membres(conn, 1, 33)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "sense regla"
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0


def test_quan_la_federacio_publica_la_ronda_la_projeccio_se_retira(conn) -> None:
    """És així com se substitueix: no cal esborrar-la a mà.

    La ingesta desa els grups de debò a `torneig_fase_grups` i la projecció, que
    només valia mentre no hi fossin, se'n va tota sola a la passada següent.
    """
    _fase(
        conn,
        1,
        "PRE-PRÈVIA",
        1,
        regla="els primers de cada grup i els set millors segons",
        places=18,
    )
    _membres(conn, 1, 33)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "projectada"

    # La federació publica la PRÈVIA.
    _fase(conn, 2, "PRÈVIA", 2)
    _membres(conn, 2, 18)

    resum = projecta_ronda_seguent(conn, 1)
    # La projecció de la PRÈVIA se'n va perquè ja hi ha els grups de debò.
    assert resum["retirades"] == 18
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0
    # I `estat` diu què passa amb la ronda que ve ARA, que és la FINAL: no es
    # projecta perquè el seu PDF de sorteig encara no existeix. Les dues coses són
    # certes i totes dues s'han de poder llegir.
    assert resum["estat"] == "sense regla"


def test_es_projecta_la_ronda_nova_quan_te_regla(conn) -> None:
    """Publicada la PRÈVIA i llegit el seu PDF, el que es projecta és la FINAL."""
    _fase(
        conn,
        1,
        "PRE-PRÈVIA",
        1,
        regla="els primers de cada grup i els set millors segons",
        places=18,
    )
    _membres(conn, 1, 33)
    projecta_ronda_seguent(conn, 1)

    _fase(conn, 2, "PRÈVIA", 2, regla="els dos primers de cada grup", places=12)
    _membres(conn, 2, 18)

    resum = projecta_ronda_seguent(conn, 1)
    assert resum["retirades"] == 18, "la de la PRÈVIA, que ja és publicada"
    assert resum["estat"] == "projectada"
    assert resum["ronda"] == "FINAL"
    assert resum["jugadors"] == 12
    rondes = {r[0] for r in conn.execute("SELECT DISTINCT ronda FROM torneig_ronda_projectada")}
    assert rondes == {"FINAL"}, "no hi pot quedar cap projecció de la PRÈVIA"


def test_en_un_grup_de_quatre_hi_ha_quatre_bombos() -> None:
    """El nombre de bombos és el del grup més gran, no la mida demanada.

    La final de la 26/27 de 3a divisió té 8 places i, amb grups de tres, en surten
    dos de quatre. Amb el bombo topat a `mida_grup` hi havia dos jugadors al bombo
    3 del mateix grup i cap al 4, que no vol dir res: el bombo és el tram del
    rànquing d'on surt cadascú i en un grup de quatre n'hi ha quatre.
    """
    files = PR.projecta([f"J{i}" for i in range(1, 9)])
    per_grup: dict[str, list[int]] = {}
    for f in files:
        per_grup.setdefault(f.grup_projectat, []).append(f.bombo)
    assert len(per_grup) == 2
    for grup, bombos in per_grup.items():
        assert sorted(bombos) == [1, 2, 3, 4], f"{grup}: {bombos}"


def test_com_escriu_la_federacio_el_nom_de_cada_ronda() -> None:
    """Els noms no són iguals a tot arreu, i «aquí s'acaba» té dues formes.

    La ronda final d'un campionat es diu «FASE FINAL» i no «FINAL». I n'hi ha que
    acaben amb «QUALIFICACIÓ» o «GRUP UNIC», que no són cap ronda de la seqüència:
    els campionats de tres bandes de la 2025-26 acaben així, i si la seva última
    fase semblés una prèvia es donarien per no acabats.
    """
    assert PR.ronda_de_fase("PRE-PRÈVIA") == "PRE-PRÈVIA"
    assert PR.ronda_de_fase("PRE-PREVIA") == "PRE-PRÈVIA", "sense accents també"
    assert PR.ronda_de_fase("PRE-PRE-PRÈVIA") == "PRE-PRE-PRÈVIA"
    assert PR.ronda_de_fase("PRÈVIA") == "PRÈVIA"
    assert PR.ronda_de_fase("FASE FINAL") == "FINAL"
    assert PR.ronda_de_fase("QUALIFICACIÓ") is None
    assert PR.ronda_de_fase("GRUP UNIC") is None
    assert PR.ronda_de_fase("PREVIES") is None, "el plural de la 2a divisió no és cap ronda"

    # I el que ve després: la final no en té, i el que no és ronda tampoc.
    assert PR.ronda_seguent("PRE-PRÈVIA") == "PRÈVIA"
    assert PR.ronda_seguent("PRÈVIA") == "FINAL"
    assert PR.ronda_seguent("FASE FINAL") is None
    assert PR.ronda_seguent("QUALIFICACIÓ") is None


def _grups(files: list[PR.Projectat]) -> list[tuple[int, ...]]:
    per_grup: dict[str, list[int]] = {}
    for f in files:
        per_grup.setdefault(f.grup_projectat, []).append(f.posicio)
    return sorted(tuple(sorted(v)) for v in per_grup.values())


def test_la_final_de_8_es_projecta_com_el_sorteig_real_del_3164() -> None:
    """Open 3164 (Honor 26/27), sense convidat: la final real és A {1,4,5,8}, B {2,3,6,7}.

    És la serpentina que va i torna (A B B A A B B A). Amb «tots els bombos tornen»
    sortia A {1,4,6,8}, B {2,3,5,7}: el 5 i el 6, canviats.
    """
    files = PR.projecta([f"J{i}" for i in range(1, 9)], ronda="FINAL")
    assert _grups(files) == [(1, 4, 5, 8), (2, 3, 6, 7)]
    assert {f.grup_projectat for f in files if f.posicio == 1} == {"Grup A"}


def test_les_finals_son_de_quatre_i_no_de_tres() -> None:
    """Les 12 finals de 2026-27 amb grups són 2x4 (10) o un grup de 5 o de 3+4.

    Amb 7 classificats (3162, 3163, 3197, 3449) la final real és 4+4 perquè hi
    entra un convidat: amb `len // 3` en sortien dos grups per casualitat, però
    amb 12 en sortirien quatre. La mida de la final és 4, i amb 7 en surten dos.
    """
    assert PR.mida_de_ronda("FINAL") == 4
    assert PR.mida_de_ronda("PRÈVIA") == PR.MIDA_GRUP == 3
    assert PR.mida_de_ronda(None) == 3
    assert len(_grups(PR.projecta([f"J{i}" for i in range(1, 8)], ronda="FINAL"))) == 2
    assert len(_grups(PR.projecta([f"J{i}" for i in range(1, 7)], ronda="FINAL"))) == 2
    assert len(_grups(PR.projecta([f"J{i}" for i in range(1, 5)], ronda="FINAL"))) == 1


def test_les_previes_de_3_bombos_no_canvien() -> None:
    """3162, 3197 i 3449 reprodueixen el sorteig real amb «tots els bombos tornen»."""
    files = PR.projecta([f"J{i:02}" for i in range(1, 19)], ronda="PRÈVIA")
    assert _grups(files)[0] == (1, 12, 18)


def test_la_projeccio_es_retira_encara_que_la_fase_real_no_tingui_accents(conn) -> None:
    """Open 3239: la PRÈVIA projectada (11 jugadors) i la fase real «PREVIA» (15)."""
    _fase(conn, 1, "PRE-PREVIA", 1, regla="els primers de cada grup", places=11)
    _membres(conn, 1, 33)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "projectada"

    _fase(conn, 2, "PREVIA", 2)
    _membres(conn, 2, 15)
    assert PR.ja_publicada(conn, 1, "PRÈVIA")
    assert PR.ja_sortejada(conn, 1, "PRÈVIA")
    assert projecta_ronda_seguent(conn, 1)["retirades"] == 11
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0


def test_fase_final_i_final_son_la_mateixa_ronda(conn) -> None:
    _fase(conn, 1, "FASE FINAL", 3)
    _membres(conn, 1, 12)
    assert PR.ja_publicada(conn, 1, "FINAL")


def test_el_full_oficial_es_compara_sense_accents(conn) -> None:
    PR.desa_sorteig_oficial(conn, 1, "PREVIA", [("A", "Grup A", None)], "pdf")
    assert PR.ja_sortejada(conn, 1, "PRÈVIA")


def test_no_es_projecta_una_final_si_la_seguent_real_es_una_altra(conn) -> None:
    """PRÈVIA -> QUALIFICACIÓ: la FINAL de la llista no és la ronda que ve."""
    _fase(conn, 1, "PRÈVIA", 1, regla="els primers de cada grup", places=18)
    _membres(conn, 1, 33)
    _fase(conn, 2, "QUALIFICACIÓ", 2)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "res a projectar"
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0


def test_semifinals_no_es_la_final() -> None:
    assert PR.ronda_de_fase("SEMIFINALS") is None
    assert PR.ronda_de_fase("FASE VUITENS") is None


def test_una_fase_final_ja_llistada_no_impedeix_projectar_la_previa(conn) -> None:
    """El portal llista les fases per endavant: la FASE FINAL hi és abans que la PRÈVIA."""
    _fase(conn, 1, "PRE-PRÈVIA", 1, regla="els primers de cada grup", places=6)
    _membres(conn, 1, 18)
    _fase(conn, 3, "FASE FINAL", 3)
    assert projecta_ronda_seguent(conn, 1)["estat"] == "projectada"


def test_els_quarts_buits_del_portal_no_impedeixen_retirar_la_projeccio(conn) -> None:
    """Al 3159 hi ha QUARTS, SEMIFINALS i FINAL sense jugadors des del principi."""
    _fase(conn, 1, "PRE-PRÈVIA", 1, regla="els primers de cada grup", places=6)
    _membres(conn, 1, 18)
    _fase(conn, 4, "QUARTS", 4, tipus="ko")
    _fase(conn, 5, "SEMIFINALS", 5, tipus="ko")
    assert projecta_ronda_seguent(conn, 1)["estat"] == "projectada"

    _fase(conn, 2, "PRÈVIA", 2)
    _membres(conn, 2, 6)
    assert projecta_ronda_seguent(conn, 1)["retirades"] == 6
    assert conn.execute("SELECT COUNT(*) FROM torneig_ronda_projectada").fetchone()[0] == 0
