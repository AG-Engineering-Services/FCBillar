"""El que la federació entra a mà i no quadra amb el que s'ha jugat.

Dos llocs, la mateixa causa. Els punts d'un encontre de lliga i els punts d'un
jugador dins d'un grup d'un open o d'un campionat no els calcula el portal:
algú els escriu en introduir l'acta, i de tant en tant escriu una altra cosa.

A la lliga hi ha encontres amb 3-2, 2-0, 2-2 o 4-4 en una lliga on només hi pot
haver 3-0, 1-1 i 0-3. La classificació oficial no se'ls creu: compta la victòria,
l'empat o la derrota. Comprovat amb les temporades 2021-22, 2024-25, 2025-26 i
2026-27: sumant els punts tal com estan entrats no surt l'oficial, i comptant el
resultat sí. Les sancions, en canvi, la federació les resta a la classificació i
no a l'encontre, o sigui que una sanció és el que falta DESPRÉS d'haver comptat
bé cada encontre.

Als individuals, la taula d'un grup pot dir -3 punts per a qui ha perdut dues
partides (Ramírez, Open 600 de Llinars 2026) o 6 per a qui n'ha guanyades dues.
Quan el grup s'ha jugat sencer, els punts surten de les partides.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

#: El que val guanyar un encontre si la lliga no ho deixa veure (cap victòria
#: encara). És el que val des de la 2021-22; abans en valia 2.
VICTORIA_PER_DEFECTE = 3


def punts_per_victoria(resultats: Iterable[tuple[int | None, int | None]]) -> int:
    """Quants punts de matx val guanyar un encontre en aquesta lliga.

    Surt dels mateixos encontres: el valor que més es repeteix entre els que
    acaben amb un zero a l'altra banda. Una lliga de 3 punts amb dos encontres
    entrats amb un 2 continua sent de 3.
    """
    vots: Counter[int] = Counter()
    for a, b in resultats:
        if a is None or b is None or a == b or min(a, b) != 0:
            continue
        vots[max(a, b)] += 1
    return vots.most_common(1)[0][0] if vots else VICTORIA_PER_DEFECTE


def punts_d_encontre(local: int, visitant: int, victoria: int) -> tuple[int, int]:
    """Els punts de matx d'un encontre, tal com els compta la classificació.

    Si la parella és una de les tres possibles, es deixa. Si no, mana qui en té
    més: victòria per a ell i zero per a l'altre, o un punt cadascun si en tenen
    els mateixos. El 0-0 es deixa: és un encontre que no ha puntuat ningú.
    """
    if local == visitant == 0:
        return local, visitant
    if (local, visitant) in ((victoria, 0), (0, victoria), (1, 1)):
        return local, visitant
    if local > visitant:
        return victoria, 0
    if visitant > local:
        return 0, victoria
    return 1, 1


def punts_de_grup(
    oficials: dict[str, int | None],
    partides: Iterable[tuple[str, int | None, str, int | None, int | None]],
) -> dict[str, int | None]:
    """Els punts de cada jugador d'un grup, contrastats amb les seves partides.

    `oficials` és el que diu la taula de la federació, per jugador; `partides`,
    les del grup: (jugador, caramboles, rival, caramboles, entrades). Dues per
    victòria i una per empat.

    Amb el grup jugat sencer —cada parella, una partida— manen les partides. Si
    no, no se sap què falta: una partida que la federació encara no ha publicat,
    un rival que no s'ha presentat i ha donat els punts sense jugar. Llavors es
    deixa el que diu la federació, tret que sigui menys del que les partides ja
    donen, que és com es veuen un negatiu o un grup que encara té la taula a zero.
    """
    calculats = dict.fromkeys(oficials, 0)
    parelles: Counter[frozenset[str]] = Counter()
    for a, ca, b, cb, entrades in partides:
        if a not in calculats or b not in calculats or a == b:
            continue
        if ca is None or cb is None or (not ca and not cb and not entrades):
            continue  # la fila hi és, la partida no s'ha jugat
        parelles[frozenset((a, b))] += 1
        if ca > cb:
            calculats[a] += 2
        elif cb > ca:
            calculats[b] += 2
        else:
            calculats[a] += 1
            calculats[b] += 1

    n = len(oficials)
    sencer = n >= 2 and len(parelles) == n * (n - 1) // 2 and set(parelles.values()) == {1}
    if sencer:
        return dict(calculats)
    if not parelles:
        return dict(oficials)
    return {
        jugador: calculats[jugador] if (punts or 0) < calculats[jugador] else punts
        for jugador, punts in oficials.items()
    }
