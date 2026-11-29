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
