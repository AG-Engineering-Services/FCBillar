# Direcció de disseny de Resultats Billar

> **Decidit el 2026-12-14.** L'aplicació es diu **Resultats Billar** i té
> identitat pròpia, encara que surti del sistema d'AGenginyeria en els punts
> marcats. Dels quatre estils provats (paper, esportiu, editorial i marcador
> fosc), es va triar l'**esportiu**.
>
> On viu: `web/src/lib/styles/fcb-tokens.css` (colors i lletra),
> `web/src/lib/styles/fcb-aspecte.css` (targetes i xifres) i les rampes i els
> radis de `web/tailwind.config.js`.

## Per a què és la web

S'hi ve a mirar com va un jugador o una competició: comparar files, seguir una
partida mentre es juga i trobar els jugadors que segueixes enmig d'una classificació. Ja
no és només la Federació Catalana: hi ha la RFEB, la UMB, Kozoom, el palmarès
del club i els sistemes. Per això el nom no porta cap federació.

## Referència: les apps de resultats esportius

Com FotMob o The Athletic: capçalera de color amb les seccions, el contingut en
targetes blanques sobre un fons gris clar, xifres grans i gruixudes, i el
directe en primer pla. És un registre que qualsevol aficionat reconeix, i que
aguanta molta densitat de dades sense semblar un full de càlcul.

## Motiu propi: les tres boles

La carambola es juga amb tres boles: la blanca, la groga i la vermella. Són els
únics colors amb significat, i cadascun en té un de fix:

| Color | Ús | Clar | Fosc |
| --- | --- | --- | --- |
| Drap | Capçalera, enllaços, pestanya activa, botó principal | `#0F5C3A` | `#5FBF8F` |
| Groga | Fila dels jugadors que segueix qui mira (rànquing, copa, lliga, directe dels opens); pestanya activa de la capçalera | `#F6EBC4` (fons) · `#F6D55C` (línia) | `#3A3220` (fons) |
| Vermella | Només estat: en joc, error | `#B3261E` | `#F0857D` |
| Fons | Pàgina | `#F2F3F0` | `#141715` |
| Targeta | Llistes i grups | `#FFFFFF` | `#1A1F1C` |
| Tinta | Text | `#1B1F1C` | `#E6E8E4` |
| Tinta suau | Text secundari | `#5E645F` | `#9AA29C` |

Cap degradat. Les combinacions de text passen AA. La més justa és la tinta suau
sobre el fons groc fosc, amb 4,84:1. A la capçalera verda, les pestanyes
inactives van en blanc al 75 %, amb un contrast d'uns 5,5:1.

## Tipografia

- **Tota la web:** sans de sistema (`system-ui, "Segoe UI", Roboto, sans-serif`).
  No hi ha cap font web per carregar. *Contradiu AG:* allà és Verdana, que és
  massa ampla per a taules de deu columnes al mòbil.
- **Títols:** la mateixa lletra en pes 800, amb l'espaiat lleugerament ajustat.
- **Xifres:** `tabular-nums`. `font-mono` ja no vol dir monoespaiada: és la
  mateixa sans amb xifres tabulars. Per a un codi, `font-codi`.
- **Etiquetes:** majúscula inicial i pes 600. *Contradiu AG:* `.ag-et` posava
  majúscules monoespaiades i espaiades.

## Components

- **Radi:** 8px a les targetes (`rounded-xl`), 6px als controls (`rounded-lg`) i
  4px per defecte. Els punts d'estat són rodons.
- **Ombres:** cap. Les targetes es distingeixen per la vora d'1px i el blanc
  sobre el gris.
- **Taules i llistes:** línia d'1px entre files. La columna que decideix (posició,
  mitjana) va destacada. La fila del club porta el fons groc.
- **Emojis:** cap a la interfície.
- **Directe:** un punt vermell sense halo ni pulsació, i «En joc ara» només
  quan hi ha partides en joc. El marcador va en xifres de 24px.

## Comandaments

| Comandament | Valor | Per què |
| --- | --- | --- |
| Densitat | Alta | Es comparen files. |
| Ritme | Baix | Totes les pàgines són consulta. |
| Moviment | 1: només hover | Res de bucles. |
| Tema | Clar i fosc, amb el commutador que ja hi ha | Es mira al club i de nit. |

## Estat

- **Fet:** nom; colors, lletra, radis i capçalera de tota la web; el rànquing
  (`/`) i el directe dels opens (`/opens/directe/[id]`), amb marcatge propi.
- **Per repassar pàgina a pàgina:** la resta de pàgines ja agafen els colors,
  la lletra i les targetes. Encara els queden etiquetes en majúscules espaiades
  (`uppercase tracking-*`), píndoles de colors per als estats i algun ⚠.
- **No canviat:** el nom del repositori, del paquet Python i de la base de
  dades continua sent FCBillar. Són noms interns.
