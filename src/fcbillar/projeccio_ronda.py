"""La ronda següent d'un campionat, projectada mentre la federació no la publiqui.

## Per què

Quan s'acaba una pre-prèvia ja se sap **qui passa**: la regla és escrita al PDF
del sorteig («els primers de cada grup i els set millors segons») i l'ordre entre
grups es pot calcular (posició al grup, punts, mitjana, sèrie major). El que la
federació tarda dies a publicar és **com queden repartits** a la ronda següent.

Això es projecta, com el rànquing provisional: es calcula sol quan hi ha les dades
per fer-ho i **la publicació oficial el substitueix** el dia que arriba.

## Què és projecció i què no

| | D'on surt | Fiabilitat |
|---|---|---|
| Qui passa | la regla del PDF + la classificació publicada | **exacte** |
| En quin bombo va | del nombre de places i la mida de grup | **exacte** |
| A quin grup va | el repartiment que fem aquí | **projecció** |

L'última fila és la que no es pot encertar, i s'ha de dir per què: el sorteig de la
federació és **geogràfic**. Al PDF de la prèvia d'Honor de 2026-27, la seu de cada
grup sempre té jugadors de casa i els clubs no se separen —tres del Granollers al
mateix grup—, i les seus no es publiquen fins que surt el sorteig. Amb el que
tenim, doncs, el repartiment per bombos és l'únic criteri defensable: un jugador de
cada bombo a cada grup, en serpentina.

O sigui que d'aquesta projecció el que val de debò són **els bombos**: qui et pot
tocar és algú de cada un dels altres, i això no canviarà quan surti el sorteig. El
grup concret sí.

## Com se substitueix

No cal esborrar res a mà. La projecció d'una fase només es té en compte mentre
aquella fase **no tingui grups publicats**: el dia que la federació els penja, la
ingesta els desa a `torneig_fase_grups` i la projecció deixa de comptar (i es
retira). Per això `projecta` es crida a cada ingesta i no un sol cop.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass

log = logging.getLogger(__name__)

#: La mida de grup per defecte a les rondes de classificació. La federació juga a
#: tres o a quatre; amb 18 places, tres dona sis grups exactes.
MIDA_GRUP = 3

#: La mida de grup de la final. A les 12 fases finals amb grups que hi ha al núvol,
#: 10 són dos grups de quatre; amb 7 classificats (3162, 3163, 3197, 3449) també, per
#: un convidat. La resta de rondes són de tres.
MIDA_GRUP_FINAL = 4

#: Els noms de les rondes, de la primera a l'última. Serveix per saber quina ve
#: després d'una pre-prèvia.
ORDRE_RONDES = ("PRE-PRE-PRÈVIA", "PRE-PRÈVIA", "PRÈVIA", "FINAL")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]", "", s)


def clau_ronda(nom: str) -> str:
    """El nom d'una ronda sense accents, guions ni el «FASE» del davant.

    «PRÈVIA» i «PREVIA» són la mateixa ronda, i «FASE FINAL» és la «FINAL». SQLite
    no treu accents, i per això aquestes comparacions es fan aquí i no al SQL.
    """
    clau = _norm(nom)
    return clau[4:] if clau.startswith("FASE") and len(clau) > 4 else clau


def mateixa_ronda(a: str, b: str) -> bool:
    """Dos noms de fase o de ronda, són la mateixa ronda?"""
    return bool(clau_ronda(a)) and clau_ronda(a) == clau_ronda(b)


def ronda_de_fase(nom_fase: str) -> str | None:
    """Quina ronda de la seqüència és aquesta fase. `None` si no n'és cap.

    La federació no escriu els noms igual a tot arreu: la ronda final d'un
    campionat es diu «FASE FINAL» i no «FINAL», i n'hi ha que acaben amb
    «QUALIFICACIÓ» o «GRUP UNIC», que no són cap ronda de la seqüència.

    El nom ha de ser exactament el d'una ronda (sense accents ni «FASE»): una
    «SEMIFINALS» no és la «FINAL» només perquè en conté la paraula.
    """
    if not clau_ronda(nom_fase):
        return None
    for ronda in ORDRE_RONDES:
        if mateixa_ronda(nom_fase, ronda):
            return ronda
    return None


def ronda_seguent(nom_fase: str) -> str | None:
    """De «PRE-PRÈVIA» a «PRÈVIA». `None` si no se sap què ve després.

    Una fase que no és cap ronda de la seqüència —«QUALIFICACIÓ», «GRUP UNIC»— i
    l'última de totes —la final— no en tenen cap: les dues tornen `None`, i les dues
    volen dir «aquí s'acaba».
    """
    ronda = ronda_de_fase(nom_fase)
    if ronda is None:
        return None
    i = ORDRE_RONDES.index(ronda)
    return ORDRE_RONDES[i + 1] if i + 1 < len(ORDRE_RONDES) else None


@dataclass(frozen=True)
class Projectat:
    """Un jugador projectat a la ronda següent."""

    jugador: str
    #: L'ordre al rànquing de la ronda que acaba de jugar.
    posicio: int
    #: 1..mida_grup. És la part exacta: un de cada bombo per grup.
    bombo: int
    #: 'Grup A'… El repartiment que fem nosaltres. Projecció.
    grup_projectat: str


def mida_de_ronda(ronda: str | None) -> int:
    """La mida de grup de la ronda: 4 a la final, 3 a la resta i quan no se sap."""
    return MIDA_GRUP_FINAL if ronda == "FINAL" else MIDA_GRUP


def projecta(
    classificats: list[str], mida_grup: int | None = None, ronda: str | None = None
) -> list[Projectat]:
    """Reparteix els classificats en grups, un de cada bombo per grup.

    `classificats` ve ordenat pel rànquing de la ronda (posició al grup, punts,
    mitjana, sèrie major). Els bombos es fan per trams: amb 18 jugadors i grups de
    tres, els llocs 1-6 són el bombo 1, 7-12 el 2 i 13-18 el 3.

    El repartiment: el bombo 1 va del grup A al F i **tots els altres tornen del F
    a l'A**. Amb 18 i grups de tres, el grup A es queda l'1, el 12 i el 18.

    No és la serpentina d'un calendari, que aniria A→F, F→A, A→F i deixaria el 13
    al grup A al costat de l'1. Aquí el primer de cada bombo ha d'acompanyar
    l'últim del bombo d'abans: el que fa de contrapès al millor classificat és el
    pitjor de cada tram, no el millor.

    Tampoc no és el que fa la federació —el seu sorteig és geogràfic, vegeu la
    capçalera— i per això això és una projecció i va marcada com a tal.

    Si els classificats no són múltiple de la mida de grup no es deixa ningú fora:
    surten els grups que hi caben i els que sobren fan un bombo més, que va a parar
    als últims grups del gir. Amb 20 i grups de tres són sis grups, i el F i l'E en
    tenen quatre.

    El nombre de bombos, doncs, és el del grup més gran i no `mida_grup`: en un grup
    de quatre hi ha quatre bombos. Anar-hi amb el `mida_grup` posava dos jugadors al
    mateix bombo del mateix grup, que no vol dir res.

    ## La final

    Les finals no segueixen cap de les dues regles d'amunt. La mida és 4 (`mida_de_ronda`)
    i, com que sovint hi entra un convidat que no és als classificats, el nombre de
    grups és el de dalt: 7 classificats són dos grups de quatre i no un de tres. I amb
    dos grups el sorteig real és la serpentina que va i torna (A B B A A B B A): a
    l'open 3164, sense convidat, la final és A {1,4,5,8}, B {2,3,6,7}; amb «tots els
    bombos tornen» en sortia A {1,4,6,8}. A les altres cinc finals l'única diferència
    és on cau el convidat. Amb tres o més grups de final no hi ha dades: es deixa la
    regla de sempre.
    """
    mida_grup = mida_grup or mida_de_ronda(ronda)
    if not classificats or mida_grup < 2:
        return []
    if ronda == "FINAL":
        n_grups = max(1, -(-len(classificats) // mida_grup))
    else:
        n_grups = max(1, len(classificats) // mida_grup)
    va_i_torna = ronda == "FINAL" and n_grups == 2
    lletres = [chr(ord("A") + i) for i in range(n_grups)]

    out: list[Projectat] = []
    for i, jugador in enumerate(classificats):
        bombo = i // n_grups + 1
        dins = i % n_grups
        # El primer bombo va A→F i tots els altres tornen F→A.
        fila = i // n_grups
        if va_i_torna:
            k = dins if fila % 2 == 0 else n_grups - 1 - dins
        else:
            k = dins if fila == 0 else n_grups - 1 - dins
        out.append(
            Projectat(
                jugador=jugador,
                posicio=i + 1,
                bombo=bombo,
                grup_projectat=f"Grup {lletres[k]}",
            )
        )
    return out


def ja_publicada(conn: sqlite3.Connection, torneig_id: int, nom_ronda: str) -> bool:
    """La federació ja ha publicat els grups d'aquesta ronda?

    Mentre no els publiqui, la projecció val. El dia que ho faci, la ingesta els
    desa a `torneig_fase_grups` i això torna cert: la projecció es retira i el que
    s'ensenya és el que diu ella.
    """
    noms = conn.execute(
        """
        SELECT DISTINCT f.nom FROM torneig_fase_grups g
          JOIN torneig_fases f ON f.id = g.fase_id
         WHERE f.torneig_id = ?
        """,
        (torneig_id,),
    ).fetchall()
    return any(mateixa_ronda(n[0] or "", nom_ronda) for n in noms)


#: El sorteig oficial d'una ronda, quan se sap per una altra via que els grups del
#: portal. Avui n'hi ha una: el full de la final en PDF, que la federació penja
#: dies abans de crear la fase a la intranet.
#:
#: Es crea aquí i no amb una migració perquè no canvia res del que ja hi ha: és
#: una taula nova, petita i que es refà a cada ingesta. `schema.sql` la porta
#: igual per a les bases noves.
_DDL_SORTEIG_OFICIAL = """
CREATE TABLE IF NOT EXISTS torneig_sorteig_oficial (
    torneig_id   INTEGER NOT NULL REFERENCES torneigs_individuals(id) ON DELETE CASCADE,
    ronda        TEXT NOT NULL,
    jugador_nom  TEXT NOT NULL,
    grup         TEXT NOT NULL,
    club         TEXT,
    font         TEXT NOT NULL,
    PRIMARY KEY (torneig_id, ronda, jugador_nom)
)
"""


def desa_sorteig_oficial(
    conn: sqlite3.Connection,
    torneig_id: int,
    nom_ronda: str,
    jugadors: list[tuple[str, str, str | None]],
    font: str,
) -> int:
    """Desa el sorteig oficial d'una ronda: `(jugador, grup, club)`. Reemplaça el que hi hagués.

    Una llista buida no esborra res: vol dir que no s'ha sabut llegir el full, i
    un sorteig que ja coneixíem no deixa d'existir per això.
    """
    if not jugadors:
        return 0
    conn.execute(_DDL_SORTEIG_OFICIAL)
    conn.execute(
        "DELETE FROM torneig_sorteig_oficial WHERE torneig_id = ? AND ronda = ?",
        (torneig_id, nom_ronda),
    )
    conn.executemany(
        "INSERT OR REPLACE INTO torneig_sorteig_oficial "
        "(torneig_id, ronda, jugador_nom, grup, club, font) VALUES (?, ?, ?, ?, ?, ?)",
        [(torneig_id, nom_ronda, j, g, c, font) for j, g, c in jugadors],
    )
    conn.commit()
    return len(jugadors)


def ja_sortejada(conn: sqlite3.Connection, torneig_id: int, nom_ronda: str) -> bool:
    """Aquesta ronda ja té sorteig oficial, pel portal o pel full en PDF?

    És la pregunta que ha de fer qui projecta i qui publica la projecció, i no
    `ja_publicada` tota sola. La federació penja el full de la final abans de
    crear-ne la fase a la intranet, i durant aquells dies la projecció seguia
    sortint al costat d'un sorteig que ja existia i que la contradeia: a les
    finals de tres bandes de 2026-27, el grup projectat només coincidia amb el
    de debò en 15 jugadors de 22. Una projecció que contradiu un sorteig fet és
    pitjor que no ensenyar res.
    """
    if ja_publicada(conn, torneig_id, nom_ronda):
        return True
    try:
        files = conn.execute(
            "SELECT DISTINCT ronda FROM torneig_sorteig_oficial WHERE torneig_id = ?",
            (torneig_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return False  # una base on encara no s'ha llegit cap full
    return any(mateixa_ronda(r[0] or "", nom_ronda) for r in files)


def desa(
    conn: sqlite3.Connection,
    torneig_id: int,
    fase_origen_id: int,
    nom_ronda: str,
    files: list[Projectat],
    mida_grup: int | None = None,
) -> int:
    """Desa la projecció d'una ronda. Reemplaça la que hi hagués.

    `mida_grup` és la del grup més gran projectat, i no la constant: és el que el web
    escriu a «N places en G grups de M».
    """
    if mida_grup is None:
        per_grup: dict[str, int] = {}
        for p in files:
            per_grup[p.grup_projectat] = per_grup.get(p.grup_projectat, 0) + 1
        mida_grup = max(per_grup.values(), default=MIDA_GRUP)
    conn.execute(
        "DELETE FROM torneig_ronda_projectada WHERE torneig_id = ? AND ronda = ?",
        (torneig_id, nom_ronda),
    )
    conn.executemany(
        "INSERT INTO torneig_ronda_projectada (torneig_id, fase_origen_id, ronda, "
        "jugador_nom, posicio, bombo, grup_projectat, mida_grup) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                torneig_id,
                fase_origen_id,
                nom_ronda,
                p.jugador,
                p.posicio,
                p.bombo,
                p.grup_projectat,
                mida_grup,
            )
            for p in files
        ],
    )
    conn.commit()
    return len(files)


def retira(conn: sqlite3.Connection, torneig_id: int, nom_ronda: str) -> int:
    """Treu la projecció d'una ronda perquè la federació ja l'ha publicada."""
    cur = conn.execute(
        "DELETE FROM torneig_ronda_projectada WHERE torneig_id = ? AND ronda = ?",
        (torneig_id, nom_ronda),
    )
    conn.commit()
    return cur.rowcount or 0
