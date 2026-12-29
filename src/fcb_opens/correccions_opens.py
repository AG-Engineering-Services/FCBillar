"""Resultats d'opens en directe apuntats a mà mentre la federació no els publica.

Com `fcbillar.correccions` per a la lliga, però per a partides que el portal
encara té sense resultat: a Sant Adrià (2026-11-28) la segona partida
Zuleta–Martínez Cortés del grup AF, amb Torrisco no presentat, va acabar 30-13
en 41 entrades i el portal la tenia «Pendent» amb 0-0.

Viuen a `correccions/opens_partides.csv`, al repositori, amb qui ho va dir i per
què. Regles:

- **Només omplen una partida sense resultat** (cap entrada al portal) de la
  mateixa parella i grup. Si la federació ja hi ha posat el seu, mana el seu: la
  correcció deixa d'aplicar-se sola.
- Amb dues partides entre la mateixa parella (un no-presentat al grup) s'omple
  la primera que no té resultat.
- Els jugadors es reconeixen pel primer cognom, sense accents.
- **Una incompareixença en una eliminatòria** s'apunta amb el nom de la ronda a
  `grup` («SETZENS»), `jugador_a` qui s'ha presentat, `jugador_b` qui no, i zeros
  a caramboles i entrades. Queda com la publica la federació quan la publica: 2-0
  de punts i la resta a zero. Als setzens de l'Open 600 de Llinars (2026-12-29)
  Lozano no es va presentar contra Vílchez i el portal tenia la partida a 0-0.
- **Un empat d'una eliminatòria** que el portal dona per acabat sense dir qui ha
  passat: la ronda a `grup`, `jugador_a` qui passa, i el marcador tal com va
  quedar. Als mateixos setzens, Rodríguez Jiménez i Gris van fer 30-30 en 40
  entrades i va passar Gris.
"""

from __future__ import annotations

import csv
import unicodedata
from dataclasses import replace
from pathlib import Path

FITXER = Path(__file__).resolve().parents[2] / "correccions" / "opens_partides.csv"


def _pla(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").upper())
    return "".join(c for c in text if not unicodedata.combining(c)).strip()


def _cognom(nom: str) -> str:
    return _pla(nom).split(",")[0].split()[0] if _pla(nom) else ""


def llegeix(fitxer: Path = FITXER) -> list[dict]:
    if not fitxer.exists():
        return []
    with fitxer.open(encoding="utf-8", newline="") as f:
        return [r for r in csv.DictReader(f) if (r.get("fcb_division_id") or "").strip()]


def _es_incompareixenca(c: dict) -> bool:
    return not any(int(c[k] or 0) for k in ("caramboles_a", "caramboles_b", "entrades"))


def _es(nom_csv: str, nom: str) -> bool:
    """El nom del fitxer («VÍLCHEZ PARDO») és el començament del del portal."""
    return bool(_pla(nom_csv)) and _pla(nom).startswith(_pla(nom_csv))


def _nom_al_portal(nom_csv: str, details: list) -> str:
    """Com escriu el portal aquest jugador, buscat a les partides de l'open."""
    noms = {
        nom
        for fase in details
        for m in (*fase.ko_matches, *(m for g in fase.groups for m in g.matches))
        for nom in (m.player_a, m.player_b)
        if _es(nom_csv, nom)
    }
    return noms.pop() if len(noms) == 1 else nom_csv


def _incompareixenca_ko(fase, c: dict, details: list):
    """La fase amb la incompareixença posada, i si s'hi ha posat.

    Si el portal ja llista la partida sense resultat, s'hi posen els punts. Si no
    la llista —hi va afegint les partides a mesura que n'entra el resultat, i
    aquesta no es jugarà—, s'hi afegeix.
    """
    from .scraper.open_live import MatchResult

    present, absent = c["jugador_a"], c["jugador_b"]
    partides = list(fase.ko_matches)
    for k, m in enumerate(partides):
        if not (
            (_es(present, m.player_a) and _es(absent, m.player_b))
            or (_es(present, m.player_b) and _es(absent, m.player_a))
        ):
            continue
        if m.entrades or m.punts_a != m.punts_b:
            return fase, False  # la federació ja hi ha posat el seu resultat
        a = _es(present, m.player_a)
        partides[k] = replace(m, punts_a=2 if a else 0, punts_b=0 if a else 2)
        return replace(fase, ko_matches=tuple(partides)), True
    partides.append(
        MatchResult(
            player_a=_nom_al_portal(present, details),
            player_b=_nom_al_portal(absent, details),
            punts_a=2,
            punts_b=0,
            caramboles_a=0,
            caramboles_b=0,
            serie_major_a=0,
            serie_major_b=0,
            entrades=None,
            arbitre=None,
        )
    )
    return replace(fase, ko_matches=tuple(partides)), True


def _desempat_ko(fase, c: dict):
    """La fase amb el desempat d'una eliminatòria empatada, i si s'hi ha posat.

    El portal dona la partida per acabada amb l'empat i un punt a cadascú, i no
    diu qui ha passat. Els dos punts van a `jugador_a`; el marcador no es toca.
    """
    passa, rival = c["jugador_a"], c["jugador_b"]
    partides = list(fase.ko_matches)
    for k, m in enumerate(partides):
        a = _es(passa, m.player_a) and _es(rival, m.player_b)
        if not a and not (_es(passa, m.player_b) and _es(rival, m.player_a)):
            continue
        if not m.entrades or m.caramboles_a != m.caramboles_b or m.punts_a != m.punts_b:
            return fase, False  # no ha acabat en empat, o la federació ja l'ha desfet
        partides[k] = replace(m, punts_a=2 if a else 0, punts_b=0 if a else 2)
        return replace(fase, ko_matches=tuple(partides)), True
    return fase, False


def aplica(division_id: int, details: list, correccions: list[dict] | None = None, prog=None):
    """Omple, in-place a `details` (llista de PhaseDetail), les partides sense
    resultat que tenen una correcció. Torna quantes n'ha omplert."""
    correccions = llegeix() if correccions is None else correccions
    omplertes = 0
    for c in correccions:
        if int(c["fcb_division_id"]) != division_id:
            continue
        grup, ca, cb = c["grup"].strip(), _cognom(c["jugador_a"]), _cognom(c["jugador_b"])
        trobada = False
        for i, fase in enumerate(details):
            if _pla(fase.ref.label) == _pla(grup) and _es_incompareixenca(c):
                details[i], trobada = _incompareixenca_ko(fase, c, details)
                omplertes += trobada
            elif _pla(fase.ref.label) == _pla(grup):
                details[i], trobada = _desempat_ko(fase, c)
                omplertes += trobada
            if trobada:
                break
            grups = list(fase.groups)
            for j, g in enumerate(grups):
                if g.label.strip() != grup:
                    continue
                partides = list(g.matches)
                for k, m in enumerate(partides):
                    pa, pb = _cognom(m.player_a), _cognom(m.player_b)
                    if {pa, pb} != {ca, cb} or m.entrades:
                        continue
                    car = {ca: int(c["caramboles_a"]), cb: int(c["caramboles_b"])}
                    a, b = car[pa], car[pb]
                    punts = (2, 0) if a > b else (0, 2) if b > a else (1, 1)
                    partides[k] = replace(
                        m,
                        caramboles_a=a,
                        caramboles_b=b,
                        entrades=int(c["entrades"]),
                        punts_a=punts[0],
                        punts_b=punts[1],
                        # Com una «Pendent» amb marcador: la taula del grup es refà.
                        estat="Pendent",
                        pendent_amb_resultat=True,
                    )
                    grups[j] = replace(g, matches=tuple(partides))
                    details[i] = replace(fase, groups=tuple(grups))
                    omplertes += 1
                    trobada = True
                    break
                if trobada:
                    break
            if trobada:
                break
        if not trobada and prog:
            prog(
                "ok",
                f"correcció sense aplicar ({grup} {ca}-{cb}): la partida ja té resultat o no hi és",
            )
    return omplertes
