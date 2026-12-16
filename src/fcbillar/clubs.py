"""Un club, un nom.

A la base de dades hi ha 57 clubs per als 39 que hi ha de debò. No és brutícia
acumulada: la federació escriu el mateix club diferent a cada document, i cada
pàgina que ingerim en crea la seva versió. El de Molins de Rei és «SB FOMENT
MOLINS» al calendari de lliga i «S.B.F.MOLINS» al llistat oficial; el de Sant
Adrià és «SANT ADRIÀ» a les classificacions i «C.B.SANT ADRIÀ» al cens.

Mentre no es resolgui, qualsevol comparació de clubs dona soroll: confrontant el
club de cada jugador al campionat individual amb el que teníem sortien 40
diferències, i tres quartes parts no eren fitxatges sinó el mateix club dues
vegades.

## Com s'ha comprovat que són el mateix

No per semblança del nom, que és el que fa equivocar.

Sis de les nou tenen el nom nou **buit** —zero jugadors, zero equips—: són les
fitxes que es van crear en importar el cens oficial i no s'hi ha enganxat mai
res. Unir un registre buit amb un de ple no pot perdre res.

La setena, «SANT ADRIÀ», ni tan sols és una fila: surt a les classificacions i
prou. Aquí no hi ha res a fusionar, només a evitar que la pròxima ingesta la
creï.

Queden les dues que tenen dades a totes dues bandes: «CORAL COLÓN» amb
«S.B.CORAL COLÓN», i «B.C.SANT FELIU DE CODINES» amb «C.B.SANT FELIU». Un
argument que vaig fer servir primer i que és FALS: que cada registre porti
l'equip d'una lliga diferent —Tres Bandes en un, 4 Modalitats en l'altre— i que
mai no coincideixin no demostra res, perquè dos clubs diferents també poden
jugar cadascun una sola de les dues lligues.

El que sí que ho demostra són les temporades. L'A i la B de «CORAL COLÓN» juguen
del 2020-21 al 2024-25; les de «S.B.CORAL COLÓN», només el 2025-26. Un club no
desapareix i n'apareix un altre amb el mateix nom i les mateixes lletres la
temporada següent: és la mateixa A partida en dos trossos. I qui hi juga ho
acaba de confirmar —hi ha en Yuri Trullás, que és del Coral Colón de sempre.

El Sant Feliu és el mateix cas i el confirma el soci del club: el «C.B.SANT
FELIU» del cens és el de Sant Feliu de Codines.

Aquesta comprovació no és de fiar-se'n i prou: `Repository.merge_clubs` es
planta si les dues fitxes es van enfrontar mai, perquè aleshores no poden ser
el mateix club.

## Això no ho arregla sol

La base de dades no llegeix aquest fitxer: la resolució de noms viu a la taula
`club_aliases`, que `resolve_club_id_by_nom` consulta abans de crear cap club.
`fcbillar clubs unifica` passa aquesta llista a la base —fusiona les fitxes que
ja s'havien partit i registra els àlies perquè no es tornin a partir. Aquí
només hi ha la llista i la comparació de noms per als scripts que no toquen la
base de dades.

## Els noms que no vénen del cens

«S.B.LA UNIÓ CORAL» no és cap fitxa duplicada: el cens oficial en diu «B.LA
UNIÓ CORAL» i prou. Qui hi posa el «S.B.» al davant és el PDF de divisions.

Sense l'àlies fa mal en un lloc que no s'endevina: `divisions_individual`
separa el nom del jugador del nom del club buscant el nom de club més llarg que
casi al final de la línia, i si el més llarg que coneix és «B.LA UNIÓ CORAL» la
«S.» sobrant se'n va a parar al nom del jugador. Sortien catorze «AGULLO
TABOAS, JOSEP S.» que no casaven amb ningú i semblaven jugadors nous; tretze ja
els teníem.

## El que NO s'unifica

Sis clubs de la base de dades no surten al cens oficial i es queden com estan:
són d'altres temporades -Montmeló, Diamond Barcelona, Casino Olotí, La Colmena,
Mollerussa- i el **B.C.Olesa** (que el cens 2026-27 escriu «BC OLESA»).

La revisió del 16/12/2026 va unificar el que encara sortia partit al núvol:
«C.B.OLESA» (fitxa buida) amb «BC OLESA»; «VILANOVA» i les «zona 1»/«Z1» de la
lliga de 4 Modalitats amb el club de debò; les tres grafies de «DANY-ELLS»; i
«L'AMISTAT» amb «MOLLERUSSA», perquè hi juguen els mateixos jugadors.

I dos que no són clubs: «FEDERACIO CATALANA DE BILLAR», que surt com a
organitzadora, «INDEPENDENT», que són els jugadors amb llicència pròpia, i
«Descans», l'equip que reposa en un grup senar.
"""

from __future__ import annotations

import re
import unicodedata

#: Nom antic → nom del cens oficial. La clau es compara normalitzada, o sigui
#: que els accents, els punts i els espais no compten.
ALIES: dict[str, str] = {
    "B. EL MASNOU": "BILLAR EL MASNOU",
    "S.B.LA UNIÓ CORAL": "B.LA UNIÓ CORAL",
    "B.C.SANT FELIU DE CODINES": "C.B.SANT FELIU",
    "C.B. CANET": "C.B.CANET DE MAR",
    "C.B. CASINO OLOTÍ": "CASINO OLOTÍ",
    "CASAL DE CERVERA": "S.E.CASAL CERVERA",
    "CORAL COLÓN": "S.B.CORAL COLÓN",
    "MATADEPERA": "C.B.MATADEPERA",
    "PUNT D'ATAC": "C.B.PUNT D'ATAC",
    "SANT ADRIÀ": "C.B.SANT ADRIÀ",
    "SB FOMENT MOLINS": "S.B.F.MOLINS",
    # Revisió del 16/12/2026, club per club, mirant qui hi apunta al núvol.
    # El «C.B.OLESA» és una fitxa buida (cap jugador, cap equip); tot el cens
    # 2026-27 -afiliacions, inscrits, jugadors- diu «BC OLESA».
    "C.B.OLESA": "BC OLESA",
    # «VILANOVA» és el nom de la classificació 2018-19 i del sorteig; el cens
    # 2026-27 (21 afiliacions, 16 inscrits, 14 jugadors) diu «C.B.VILANOVA».
    "VILANOVA": "C.B.VILANOVA",
    # La lliga de 4 Modalitats posa «zona 1» o «Z1» al nom de l'equip i el
    # resolutor en feia un club: sempre és el club de la dreta.
    "Vilanova zona 1": "C.B.VILANOVA",
    "Tarragona Z1": "C.B.TARRAGONA",
    "Mont-roig zona 1": "C.B.MONT-ROIG",
    "Punt d'Atac Z1": "C.B.PUNT D'ATAC",
    "Gran Penya zona 1": "S.B.LA GRAN PENYA",
    "La Gran Penya Z1": "S.B.LA GRAN PENYA",
    # Tres grafies d'un sol club (el guionet i l'apòstrof no compten); és la
    # que ja publicaven les afiliacions i els opens.
    "DANY-ELLS": "DANY-ELLS C.B.",
    # Les classificacions de lliga l'escriuen sense prefix.
    "FOMENT MOLINS": "S.B.F.MOLINS",
    "CASAL CERVERA": "S.E.CASAL CERVERA",
    "LA UNIÓ CORAL": "B.LA UNIÓ CORAL",
    "2000 CERDANYOLA": "C.B.2000 CERDANYOLA",
    # «L'AMISTAT» (tres bandes 2016-19) és el club de Mollerussa: cinc dels sis
    # jugadors que el 4 Modalitats posa a «MOLLERUSSA» són els mateixos que el
    # rànquing de lliga posa a «L'AMISTAT» (Cantero, Cusiné, Hernández, Polo,
    # Tolsa), i la base ja el coneix com «C.B. L'AMISTAT MOLLERUSSA».
    "L'AMISTAT": "MOLLERUSSA",
    "C.B.L'AMISTAT MOLLERUSSA": "MOLLERUSSA",
    "C.B.AMISTAT MOLLERUSSA": "MOLLERUSSA",
}

#: No són clubs, encara que ocupin una fila a la taula.
#: «Descans» és l'equip que reposa a la jornada d'un grup senar.
NO_SON_CLUBS = frozenset({"FEDERACIO CATALANA DE BILLAR", "INDEPENDENT", "Descans"})


def normalitza(nom: str) -> str:
    """'S.B. Coral Colón' -> 'SBCORALCOLON'."""
    s = unicodedata.normalize("NFKD", (nom or "").upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]", "", s)


_ALIES_NORM = {normalitza(k): v for k, v in ALIES.items()}


def canonic(nom: str) -> str:
    """El nom oficial d'un club, sigui quin sigui el que ens n'hagi arribat.

    Els que no coneixem es tornen tal com vénen: val més un nom sense unificar
    que unificar-lo amb qui no toca.
    """
    return _ALIES_NORM.get(normalitza(nom), nom)


def mateix_club(a: str, b: str) -> bool:
    """Si dos noms són el mateix club."""
    return normalitza(canonic(a)) == normalitza(canonic(b))


def es_club(nom: str) -> bool:
    """Si això és un club i no la federació ni un jugador independent."""
    return normalitza(nom) not in {normalitza(x) for x in NO_SON_CLUBS}
