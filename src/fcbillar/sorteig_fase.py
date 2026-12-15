"""El sorteig d'una fase del campionat individual, en PDF: grups, jugadors i clubs.

Abans de cada ronda del campionat de Catalunya la federació penja un PDF amb el
sorteig: quins grups hi ha, on es juguen, qui hi juga i **amb quin club**.

## Per què fa falta

Perquè és l'única font que diu el club amb què cadascú juga el **campionat
individual** d'aquesta temporada. Les pàgines del portal no el diuen enlloc: ni
la de divisions, ni la de fases, ni la de grups, ni la de participants; i
`individuals/inscripcions/{torneig}` del campionat de tres bandes 2026-27 està
buida («0 registres»).

I el club de l'individual **no** és el de la lliga. Un jugador pot anar fitxat a
la lliga per un club i jugar l'individual pel seu; i pot anar fitxat a la lliga
de tres bandes per un club i a la de 4 Modalitats per un altre. Al sorteig de la
prèvia d'Honor de 2026-27, MORENO CORTÉS juga l'individual per LLEIDA i PARERAS
MÉNDEZ per GRANOLLERS, i no és el que diria la plantilla de cap dels dos.

## Com és el PDF

**Dues columnes**, i això no es pot ignorar: llegit per línies, cada línia
barreja un jugador del grup de l'esquerra amb un del grup de la dreta, i els
clubs es creuen. La columna es reconeix per la coordenada `x`, no pel text.

```
Grup I (Granollers)                    Grup J (Matadepera)
MAS CANADELL, JOSEP Mª   GRANOLLERS    JIMÉNEZ GALERA, SERGI    GRANOLLERS
BENITEZ REINA, PAU       MATARÓ        PÉREZ ANDREU, ALEJANDRO  MATADEPERA
```

El club de cada fila comença sempre a la mateixa `x` dins de la seva columna —196
i 468 en aquell fitxer—, i el nom del jugador l'ocupa tot el que hi ha a
l'esquerra. Aquella `x` no es pot escriure al codi, perquè canvia de fitxer a
fitxer (175/436 al de 2a divisió), i per tant es *deduix*: és la que es repeteix
a totes les files de jugador de la columna.

El text entre parèntesis del títol d'un grup és el club que **acull** el grup, no
el de cap jugador. És el mateix parany que als PDF de rànquing: la seu no és el
club.

## La regla de classificació, que hi és escrita

Cada PDF diu qui passa de ronda, i no sempre és el mateix:

- «Es classificaran per a la final els dos primers de cada grup.» (Honor, prèvia)
- «…els primers de cada grup i els set millors segons.» (1a, pre-prèvia)
- «…el primer de cada grup i els quatre millors segons.» (2a, pre-prèvia)

Es desa tal com està escrita i no s'interpreta. Interessa perquè «els set millors
segons» vol dir que els segons s'han de poder comparar entre grups, que és el que
fa `individuals.ranquing_fase`.

## El full d'una final és un altre document

No té grups amb els jugadors a sota ni cap regla, perquè d'una final no se'n
classifica ningú: porta l'horari de les partides i una taula «Rànquing inicial»
amb el club i el grup (A o B) dels vuit finalistes. Es llegeix a part
(`_llegeix_final`) i es reconeix perquè la lectura de sempre no hi troba cap
jugador. El club hi ve amb el prefix («C.B.MONFORTE»), no curt.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

#: Marge en punts per repartir les paraules entre cel·les. Ample: una paraula que
#: comenci una mica abans de l'ancoratge ha de caure a la seva cel·la.
_MARGE_X = 6.0

#: Marge per dir que una paraula comença JUSTAMENT en una ancoratge. Estret a
#: posta: les files de jugador hi comencen exactes, i l'única cosa que ha
#: d'absorbir és l'arrodoniment. Amb sis punts, una línia del peu de pàgina del
#: sorteig de 1a («degudament@26 uniformats@115 és@194…») passava per jugador,
#: perquè 26 és a sis punts de 20 i 194 a dos de 196.
_MARGE_ANCORA = 2.5

#: Buit mínim, en punts, entre la cel·la del nom i la del club d'una final.
_BUIT_COLUMNA = 12.0

#: Un títol de grup: «Grup I (Granollers)», «Grup A (Sant Adrià)».
_RE_GRUP = re.compile(r"^Grup\s+([A-ZÀ-Ú0-9]+)\s*(?:\(([^)]*)\))?\s*$", re.IGNORECASE)

#: La línia que diu qui passa de ronda.
_RE_REGLA = re.compile(r"^Es\s+classificar", re.IGNORECASE)

#: «DATA: 19 de setembre (16 hores) 40 caramboles / 50 entrades»
_RE_DISTANCIA = re.compile(r"(\d+)\s+caramboles\s*/\s*(\d+)\s+entrades", re.IGNORECASE)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").upper())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]", "", s)


@dataclass(frozen=True)
class JugadorSortejat:
    """Un jugador d'un grup, amb el club amb què hi juga."""

    jugador: str  # 'COGNOMS, NOM', tal com l'escriu la federació
    club: str  # tal com el PDF l'escriu: sovint sense prefix ('GRANOLLERS')
    grup: str  # 'I', 'A'…
    #: El club que acull el grup. NO és el club de cap jugador.
    seu: str | None = None


@dataclass
class SorteigFase:
    """El sorteig sencer d'una fase."""

    titol: str  # 'Pre-Prèvies 3 bandes 1a Divisió'
    #: Qui passa de ronda, tal com ho escriu la federació. `None` si no ho diu.
    regla: str | None = None
    caramboles: int | None = None
    entrades: int | None = None
    jugadors: list[JugadorSortejat] = field(default_factory=list)
    #: 'FINAL' quan el PDF és el full d'una final. Una final no classifica per a
    #: res, o sigui que no porta regla i no se n'ha d'esperar cap.
    ronda: str | None = None

    @property
    def grups(self) -> dict[str, list[JugadorSortejat]]:
        out: dict[str, list[JugadorSortejat]] = defaultdict(list)
        for j in self.jugadors:
            out[j.grup].append(j)
        return dict(out)


def _linies(page) -> list[list[dict]]:
    """Les paraules de la pàgina agrupades per línia, d'esquerra a dreta."""
    per_top: dict[int, list[dict]] = defaultdict(list)
    for w in page.extract_words():
        per_top[round(w["top"])].append(w)
    return [sorted(per_top[t], key=lambda w: w["x0"]) for t in sorted(per_top)]


def _text(paraules: list[dict]) -> str:
    return " ".join(w["text"] for w in paraules).strip()


def _blocs(fila: list[dict], buit: float = 14.0) -> list[list[dict]]:
    """Parteix una línia allà on hi ha un buit gros. Per als títols de grup.

    Serveix per a les línies de títol, on els dos grups estan separats per mig
    full. **No** serveix per a les files de jugador: el nom pot arribar a tocar
    el club («ANGARITA CRISTANCHO, ALEXANDER MONT-ROIG», vuit punts de
    separació) i llavors el buit no es veu. Aquelles es parteixen per `x` fixa,
    vegeu `_ancoratges`.
    """
    if not fila:
        return []
    out: list[list[dict]] = [[fila[0]]]
    for w in fila[1:]:
        if w["x0"] - out[-1][-1]["x1"] > buit:
            out.append([w])
        else:
            out[-1].append(w)
    return out


def _ancoratges(files: list[list[dict]]) -> list[float]:
    """Les `x` on comencen les cel·les d'una fila de jugador.

    El PDF dibuixa cada fila com quatre cel·les a `x` fixes —nom i club de la
    columna esquerra, nom i club de la dreta— i aquelles `x` són les mateixes a
    totes les files del fitxer, però canvien d'un fitxer a l'altre: (20, 176,
    304, 451) al sorteig d'Honor i (19, 175, 258, 436) al de 2a divisió. Per això
    es dedueixen i no s'escriuen al codi.

    Es reconeixen perquè es repeteixen: una `x` que surt a la meitat de les files
    és una cel·la, i una que surt a una fila sola és una paraula qualsevol del
    mig d'un nom. Amb un sol grup a la dreta buit —quan el nombre de grups és
    senar— les dues `x` de la dreta surten a menys files, i per això el llindar
    és baix.
    """
    if not files:
        return []
    compte = Counter(round(w["x0"]) for fila in files for w in fila)
    llindar = max(2, int(len(files) * 0.4))
    return sorted(float(x) for x, n in compte.items() if n >= llindar)


def _comenca(fila: list[dict], x: float) -> bool:
    """Hi ha alguna paraula que comenci justament en aquesta `x`?"""
    return any(abs(w["x0"] - x) <= _MARGE_ANCORA for w in fila)


def _cel_les(fila: list[dict], ancoratges: list[float]) -> list[str]:
    """El text de cada cel·la de la fila, una per ancoratge (buida si no n'hi ha)."""
    out = [""] * len(ancoratges)
    for k, x in enumerate(ancoratges):
        fi = ancoratges[k + 1] if k + 1 < len(ancoratges) else float("inf")
        dins = [w for w in fila if x - _MARGE_X <= w["x0"] < fi - _MARGE_X]
        out[k] = _text(dins)
    return out


def llegeix(pdf_path: str | Path) -> SorteigFase:
    """Llegeix el PDF del sorteig d'una fase."""
    import pdfplumber

    out = SorteigFase(titol="")
    paraules_per_pagina: list[list[dict]] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for i, page in enumerate(pdf.pages):
            paraules_per_pagina.append(page.extract_words())
            files = _linies(page)
            if not files:
                continue
            if i == 0:
                out.titol = _text(files[0])
                for fila in files[:6]:
                    text = _text(fila)
                    if out.regla is None and _RE_REGLA.match(text):
                        out.regla = text
                    m = _RE_DISTANCIA.search(text)
                    if m and out.caramboles is None:
                        out.caramboles, out.entrades = int(m.group(1)), int(m.group(2))
            out.jugadors.extend(_llegeix_pagina(files))
    if not out.jugadors:
        # Cap «Grup X (seu)» amb files a sota: no és el full d'una prèvia. El de
        # una final és un altre document, i es llegeix d'una altra manera.
        for paraules in paraules_per_pagina:
            final = _llegeix_final(paraules)
            if final is None:
                continue
            titol, out.jugadors = final
            # És una final si el full en porta l'horari: «Semifinal A», «Final».
            es_final = any(
                _norm(w["text"]) in {"FINAL", "SEMIFINAL"}
                for pagina in paraules_per_pagina
                for w in pagina
            )
            out.titol = f"Final {titol}" if es_final else titol
            out.ronda = "FINAL" if es_final else None
            break
    return out


# --------------------------- el full d'una final ---------------------------

#: La capçalera de la taula de jugadors d'una final: «RÀNKING INICIAL QUADRE 47/2
#: HONOR TEMPORADA 2026/27», «Rànquing inicial Campionat de Catalunya Tres Bandes
#: 2a Divisió Temporada 2026/2027». La federació l'escriu de les dues maneres.
_RE_RANQUING_INICIAL = re.compile(
    r"^R[ÀA]N(?:K|QU)ING\s+INICIAL\s+(.*?)(?:\s+TEMPORADA\b.*)?$", re.IGNORECASE
)

#: El grup d'un finalista: «1-A» (primer cap de sèrie del grup A) o «A - 1».
_RE_GRUP_FINAL = re.compile(r"^(?:\d+\s*-\s*([A-Z])|([A-Z])\s*-\s*\d+)$")


def _centre_y(w: dict) -> float:
    return (w["top"] + w["bottom"]) / 2


def _llegeix_final(paraules: list[dict]) -> tuple[str, list[JugadorSortejat]] | None:
    """Els jugadors d'una final, d'una pàgina. `None` si la pàgina no ho és.

    El full d'una final no s'assembla al d'una prèvia. No hi ha «Grup X (seu)»
    amb els jugadors a sota: hi ha un horari de partides («Grup B 2-3», «Grup A
    Guany.») i, al final, una taula «Rànquing inicial» amb una fila per jugador:

    ```
    RÀNKING INICIAL            TRES BANDES HONOR             TEMPORADA 2026/27
            Nom                          Club                           Grup
     1  GARCÍA ALARCÓN, RICARDO          C.B.MONFORTE                   1-A
     2  PARERAS MÉNDEZ, JOAN CARLES      C.B.GRANOLLERS                 1-B
    ```

    Tampoc no es pot llegir per línies. Les cel·les d'una mateixa fila no cauen
    a la mateixa alçada —el nom i el club surten uns punts més amunt que el
    número i el grup, i no sempre— o sigui que agrupant per `top` una fila es
    parteix en dues: «GARCÍA ALARCÓN, RICARDO C.B.MONFORTE» i, a sota, «1 1-A».

    El que sí que és fix és el **número d'ordre** de l'esquerra: n'hi ha un per
    fila. Cada paraula va a la fila del número que té més a prop en vertical, i
    dins de la fila es reparteix per `x`: el grup és el que hi ha a la dreta, el
    club comença a la `x` que es repeteix a totes les files, i el nom és el que
    queda entremig. Aquella `x` no s'escriu al codi perquè canvia de fitxer a
    fitxer (436, 481, 506), igual que als fulls de les prèvies.

    El club ve aquí amb el prefix («C.B.MONFORTE»), no curt com a les prèvies.
    """
    per_top: dict[int, list[dict]] = defaultdict(list)
    for w in paraules:
        per_top[round(w["top"])].append(w)
    linies = [sorted(per_top[t], key=lambda w: w["x0"]) for t in sorted(per_top)]

    titol = None
    capcalera: list[dict] | None = None
    for k, linia in enumerate(linies):
        m = _RE_RANQUING_INICIAL.match(_text(linia))
        if m is None:
            continue
        titol = m.group(1).strip()
        # La capçalera de columnes és la línia següent que diu «Nom … Club … Grup».
        for seguent in linies[k + 1 : k + 4]:
            if {"NOM", "CLUB", "GRUP"} <= {_norm(w["text"]) for w in seguent}:
                capcalera = seguent
                break
        break
    if titol is None or capcalera is None:
        return None

    sota = max(w["bottom"] for w in capcalera)
    cos = [w for w in paraules if w["top"] >= sota - 1]
    numeros = [w for w in cos if re.fullmatch(r"\d{1,2}", w["text"])]
    if not numeros:
        return None
    esquerra = min(w["x0"] for w in numeros)
    ordres = sorted(
        (w for w in numeros if w["x0"] - esquerra <= _MARGE_ANCORA),
        key=_centre_y,
    )
    if len(ordres) < 2:
        return None
    salts = sorted(_centre_y(b) - _centre_y(a) for a, b in pairwise(ordres))
    mig_salt = salts[len(salts) // 2] / 2

    files: list[list[dict]] = [[] for _ in ordres]
    for w in cos:
        if any(w is o for o in ordres):
            continue
        k = min(range(len(ordres)), key=lambda i: abs(_centre_y(ordres[i]) - _centre_y(w)))
        # El que hi ha massa lluny de qualsevol número no és de cap fila: el peu
        # de pàgina, que també cau sota la capçalera.
        if abs(_centre_y(ordres[k]) - _centre_y(w)) < mig_salt:
            files[k].append(w)
    files = [sorted(f, key=lambda w: w["x0"]) for f in files]

    # El grup: les últimes paraules de la fila, fins a tres («A», «-», «1»).
    partides: list[tuple[list[dict], str]] = []
    for fila in files:
        for n in (1, 2, 3):
            m = _RE_GRUP_FINAL.match(_text(fila[-n:])) if len(fila) > n else None
            if m is not None:
                partides.append((fila[:-n], m.group(1) or m.group(2)))
                break
    if len(partides) < 2:
        return None

    # On comença el club: la `x` més a la dreta que es repeteix a gairebé totes
    # les files. El nom també s'hi repeteix quan va alineat a l'esquerra, però
    # sempre queda abans.
    llindar = max(2, int(len(partides) * 0.6))
    candidates = sorted({round(w["x0"]) for resta, _g in partides for w in resta})

    def _continua_paraula(x: int) -> bool:
        """La paraula d'aquesta `x` és la segona d'un club («B.C. GRANOLLERS»)?

        Entre el nom i el club hi ha un buit de columna; entre dues paraules del
        club, només un espai. Si a la majoria de files el que hi ha just abans és
        enganxat, la `x` no és l'inici del club sinó el seu segon mot.
        """
        enganxades = total = 0
        for resta, _g in partides:
            for k, w in enumerate(resta):
                if k and abs(w["x0"] - x) <= _MARGE_ANCORA:
                    total += 1
                    enganxades += w["x0"] - resta[k - 1]["x1"] < _BUIT_COLUMNA
        return total > 0 and enganxades > total / 2

    x_club = max(
        (
            x
            for x in candidates
            if sum(any(abs(w["x0"] - x) <= _MARGE_ANCORA for w in resta) for resta, _g in partides)
            >= llindar
            and not _continua_paraula(x)
        ),
        default=None,
    )
    if x_club is None:
        return None

    jugadors: list[JugadorSortejat] = []
    for resta, grup in partides:
        nom = _text([w for w in resta if w["x0"] < x_club - _MARGE_ANCORA])
        club = _text([w for w in resta if w["x0"] >= x_club - _MARGE_ANCORA])
        if nom and club:
            jugadors.append(JugadorSortejat(jugador=nom, club=club, grup=grup.upper()))
    if not jugadors:
        return None
    return titol, jugadors


def _titols(fila: list[dict]) -> list[tuple[float, str, str | None]]:
    """Els títols de grup d'una línia: `(centre, nom, seu)`, d'esquerra a dreta."""
    out = []
    for bloc in _blocs(fila):
        m = _RE_GRUP.match(_text(bloc))
        if m is None:
            return []  # una línia amb res més que títols, o no és de títols
        centre = (bloc[0]["x0"] + bloc[-1]["x1"]) / 2
        out.append((centre, m.group(1).upper(), (m.group(2) or "").strip() or None))
    return out


def _llegeix_pagina(files: list[list[dict]]) -> list[JugadorSortejat]:
    """Els jugadors d'una pàgina: títols de grup i, a sota, dues columnes de files."""
    titols = {k: t for k, fila in enumerate(files) if (t := _titols(fila))}
    if not titols:
        return []
    primer = min(titols)
    cos = [fila for k, fila in enumerate(files) if k > primer and k not in titols]
    ancoratges = _ancoratges(cos)
    if len(ancoratges) < 2:
        return []
    # Quatre ancoratges = dues columnes; la frontera és entre el club de
    # l'esquerra i el nom de la dreta. Dos = una columna sola.
    n_columnes = 2 if len(ancoratges) >= 4 else 1
    # La frontera entre columnes: entre el club de l'esquerra i el nom de la
    # dreta. Serveix per saber de quina columna és cada títol de grup, que va
    # centrat i per tant no cau a cap ancoratge.
    frontera = (ancoratges[1] + ancoratges[2]) / 2 if n_columnes == 2 else float("inf")

    out: list[JugadorSortejat] = []
    for k in sorted(titols):
        # Les files d'aquest bloc: de sota el títol fins al títol següent.
        seguents = [x for x in titols if x > k]
        fi = min(seguents) if seguents else len(files)
        del_grup = [files[x] for x in range(k + 1, fi) if x not in titols]
        for centre, nom_grup, seu in titols[k]:
            n_col = 0 if centre < frontera else 1
            if n_col >= n_columnes:
                continue
            i_nom, i_club = 2 * n_col, 2 * n_col + 1
            for fila in del_grup:
                # Es parteix amb TOTS els ancoratges: si es passés només els dos
                # de la columna, l'últim s'estendria fins al final del full i el
                # club de l'esquerra s'enduria la columna de la dreta sencera.
                # Una fila de jugador COMENÇA a les dues ancoratges de la seva
                # columna: hi ha una paraula justament on va el nom i una altra
                # justament on va el club. No n'hi ha prou amb que les dues
                # cel·les tinguin text: el peu de pàgina —vestimenta, horaris,
                # l'avís de l'entrenament— travessa el full de banda a banda i
                # n'omple totes quatre. D'aquí sortien dotze jugadors inventats
                # al sorteig d'Honor.
                if not (_comenca(fila, ancoratges[i_nom]) and _comenca(fila, ancoratges[i_club])):
                    continue
                cel_les = _cel_les(fila, ancoratges)
                if not cel_les[i_nom] or not cel_les[i_club]:
                    continue
                out.append(
                    JugadorSortejat(
                        jugador=cel_les[i_nom],
                        club=cel_les[i_club],
                        grup=nom_grup,
                        seu=seu,
                    )
                )
    return out


# --------------------------- descobriment al WordPress ---------------------------

WEB = "https://fcbillar.cat"
#: Sitemap de Yoast amb una pàgina per document publicat.
SITEMAP = f"{WEB}/wpfd_file-sitemap.xml"

#: Els PDF del campionat individual viuen a una categoria `individual…-` del
#: gestor de fitxers; els dels opens, a `opens`. És l'única cosa que els
#: distingeix de manera fiable: pel nom del fitxer no es pot, perquè n'hi ha que
#: es diuen «grups-previa-open-…» i n'hi ha que es diuen «previes-3-bandes-…».
#:
#: Amb essa o sense: la de tres bandes es diu `individuals-tres-bandes` i la del
#: quadre, `individual-quadre-47-2`. Demanant la essa, del quadre no se'n llegia
#: cap document.
_RE_PDF_INDIVIDUAL = re.compile(
    r"https://fcbillar\.cat/download/\d+/(individuals?-[a-z0-9-]+)/\d+/([^\"'<> ]+\.pdf)"
)

#: La modalitat, del nom de la categoria del gestor de fitxers sense el prefix.
_MODALITAT_DE_CATEGORIA = {
    "tres-bandes": "Tres bandes",
    "lliure": "Lliure",
    "banda": "Banda",
    "quadre-47-2": "Quadre 47/2",
    "quadre-71-2": "Quadre 71/2",
}

#: Les pàgines del sitemap que poden portar un sorteig: les de les prèvies i les
#: dels grups, i també les de les **finals**, que es deien «final-tres-bandes-…»
#: i quedaven fora perquè només es mirava `previ|grups`.
_RE_PAGINA_DE_SORTEIG = re.compile(r"previ|grups|final", re.IGNORECASE)

#: I les que no en porten encara que parlin d'una final: la classificació final
#: d'un campionat és a la mateixa categoria que els seus sortejos.
_RE_PAGINA_QUE_NO_HO_ES = re.compile(r"classificacio", re.IGNORECASE)


def modalitat_de_categoria(categoria: str) -> str:
    """«individual-quadre-47-2» → «Quadre 47/2». Buit si no es coneix."""
    return _MODALITAT_DE_CATEGORIA.get(re.sub(r"^individuals?-", "", categoria), "")


def es_pagina_de_sorteig(url: str) -> bool:
    """Aquesta pàgina del sitemap pot portar el sorteig d'una fase?"""
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return bool(_RE_PAGINA_DE_SORTEIG.search(slug)) and not _RE_PAGINA_QUE_NO_HO_ES.search(slug)


@dataclass(frozen=True)
class SorteigPublicat:
    """Un PDF de sorteig publicat al web, abans de baixar-lo."""

    url: str
    nom_fitxer: str
    categoria: str  # 'individuals-tres-bandes'
    modalitat: str  # 'Tres bandes'


def descobreix(client=None) -> list[SorteigPublicat]:
    """Els PDF de sorteig de fase del campionat individual publicats al web.

    Es va pel sitemap i s'entra a les pàgines que parlen de prèvies, de grups o
    de finals (`es_pagina_de_sorteig`). De cada pàgina s'agafen només els PDF
    d'una categoria `individual…-`: la pàgina també enllaça el calendari de la
    temporada des de la barra lateral, i els sortejos dels opens són a la
    categoria `opens`.
    """
    import httpx

    from fcbillar.scraper.client import USER_AGENT

    propi = client is None
    client = client or httpx.Client(
        follow_redirects=True, timeout=60.0, headers={"User-Agent": USER_AGENT}
    )
    try:
        sitemap = client.get(SITEMAP).text
        pagines = [u for u in re.findall(r"<loc>([^<]+)</loc>", sitemap) if es_pagina_de_sorteig(u)]
        vistos: dict[str, SorteigPublicat] = {}
        for pagina in pagines:
            for m in _RE_PDF_INDIVIDUAL.finditer(client.get(pagina).text):
                categoria = m.group(1)
                vistos[m.group(0)] = SorteigPublicat(
                    url=m.group(0),
                    nom_fitxer=m.group(2),
                    categoria=categoria,
                    modalitat=modalitat_de_categoria(categoria),
                )
        return sorted(vistos.values(), key=lambda s: s.nom_fitxer)
    finally:
        if propi:
            client.close()


# --------------------------- quants se'n classifiquen ---------------------------

#: Els nombres escrits amb lletra que surten a les regles. La federació no passa
#: de deu, però costa el mateix tenir-los tots.
_NOMBRES = {
    "un": 1,
    "una": 1,
    "dos": 2,
    "dues": 2,
    "tres": 3,
    "quatre": 4,
    "cinc": 5,
    "sis": 6,
    "set": 7,
    "vuit": 8,
    "nou": 9,
    "deu": 10,
    "onze": 11,
    "dotze": 12,
    "tretze": 13,
    "catorze": 14,
    "quinze": 15,
    "setze": 16,
}

#: Les posicions dins d'un grup, escrites com les escriu la regla.
_POSICIONS = {
    "primer": 1,
    "primers": 1,
    "segon": 2,
    "segons": 2,
    "tercer": 3,
    "tercers": 3,
    "quart": 4,
    "quarts": 4,
}

#: «els dos primers de cada grup», «el primer de cada grup», «els primers de cada grup».
#:
#: L'article és opcional i pot venir mal escrit: el PDF de la prèvia de 1a de
#: 2026-27 diu «e primer de cada grup». El que compta és el nombre, si n'hi ha, i
#: «de cada grup».
_RE_PER_GRUP = re.compile(
    r"\b(?:(\w+)\s+)?(primers?|segons?|tercers?)\s+de\s+cada\s+grup",
    re.IGNORECASE,
)

#: «els set millors segons», «els quatre millors tercers».
_RE_MILLORS = re.compile(
    r"\b(?:els?|les)\s+(\w+)\s+millors\s+(primers?|segons?|tercers?|quarts?)",
    re.IGNORECASE,
)

#: «el millor segon»: un de sol, en singular i sense nombre.
_RE_EL_MILLOR = re.compile(r"\bel\s+millor\s+(primer|segon|tercer|quart)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Classificats:
    """Quants passen de ronda, segons la regla escrita al PDF.

    `per_grup` són els que passen de cada grup i `millors` els que s'agafen a
    banda d'entre els que han quedat a la posició `posicio_millors` del seu grup.
    De «els primers de cada grup i els set millors segons» en surt
    `per_grup=1, millors=7, posicio_millors=2`.

    És la raó de ser del rànquing de fase: sense un ordre entre grups, «els set
    millors segons» no es pot resoldre.
    """

    per_grup: int
    millors: int = 0
    posicio_millors: int | None = None

    def places(self, n_grups: int) -> int:
        """Quantes places hi ha, amb aquest nombre de grups.

        La pre-prèvia de 1a de 2026-27 té 11 grups i la regla «els primers de
        cada grup i els set millors segons»: 11 + 7 = 18. La de 2a té 14 grups i
        «el primer de cada grup i els quatre millors segons»: 14 + 4 = 18. La
        prèvia d'Honor té 4 grups i «els dos primers»: 8. Les tres xifres quadren
        amb el que diu la federació.

        Els jugadors que la regla anomena («el millor segon i Manuel Bonaluque»)
        no hi compten, encara que la final en tingui 8: són places de la ronda
        següent, no d'aquesta fase, i la projecció talla la llista de la fase per
        aquest número. Sumant-los-hi, hi entrava un segon que no passa.
        """
        return self.per_grup * n_grups + self.millors


def classificats(regla: str | None) -> Classificats | None:
    """Llegeix la regla d'un PDF de sorteig. `None` si no se'n surt.

    No s'inventa res: una regla que no encaixi amb cap dels dos patrons torna
    `None`, i llavors la fase no ensenya cap tall. Val més no dir res que dir un
    nombre de places que ningú no ha escrit.
    """
    if not regla:
        return None
    m = _RE_PER_GRUP.search(regla)
    if m is None:
        return None
    # La paraula del davant només compta si és un nombre: «els dos primers» = dos
    # de cada grup; «els primers», «el primer» o «e primer» = un de cada grup.
    quants = _NOMBRES.get((m.group(1) or "").lower(), 1) if m.group(1) else 1
    per_grup = quants
    millors, posicio = 0, None
    mm = _RE_MILLORS.search(regla)
    un = _RE_EL_MILLOR.search(regla)
    if mm is not None:
        millors = _NOMBRES.get(mm.group(1).lower(), 0)
        posicio = _POSICIONS.get(mm.group(2).lower())
    elif un is not None:
        millors = 1
        posicio = _POSICIONS.get(un.group(1).lower())
    return Classificats(per_grup=per_grup, millors=millors, posicio_millors=posicio)


def _norm_titol(s: str) -> str:
    """Per casar el títol d'un PDF amb el nom d'una divisió i d'una fase.

    Treu accents, puja a majúscules i **iguala el plural**: la federació titula
    el PDF «Pre-Prèvies 3 bandes 1a Divisió» i la fase al portal es diu
    «PRE-PRÈVIA». Sense això no casen mai.
    """
    t = unicodedata.normalize("NFKD", (s or "").upper())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^A-Z0-9]+", " ", t)
    t = re.sub(r"\bPREVIES\b", "PREVIA", t)
    t = re.sub(r"\bDIVISIONS\b", "DIVISIO", t)
    return f" {t.strip()} "


def _modalitat(s: str) -> str | None:
    """«Tres bandes» o «Quadre 47/2», si el text en parla (el PDF diu «Q 47/2»)."""
    t = _norm_titol(s)
    if " Q 47 2 " in t or " QUADRE 47 2 " in t:
        return "Q47"
    if " 3 BANDES " in t or " TRES BANDES " in t:
        return "3B"
    return None


def casa_amb_fase(titol: str, divisio_nom: str, fase_nom: str, torneig_nom: str = "") -> bool:
    """El títol d'un PDF de sorteig parla d'aquesta divisió i d'aquesta fase?

    Es demana que el títol contingui les dues coses. «Pre-Prèvies 3 bandes 1a
    Divisió» casa amb la divisió «1a DIVISIÓ» i la fase «PRE-PRÈVIA», i no amb la
    fase «PRÈVIA» d'aquella mateixa divisió.

    Comparar paraules senceres no n'hi ha prou per a això últim, i durant un temps
    es va creure que sí: «PRE-PRÈVIA» normalitzat és «PRE PREVIA», que conté la
    paraula «PREVIA». El PDF de la pre-prèvia escrivia la seva regla també a la
    prèvia, amb les places calculades amb els grups d'aquella: a la 1a de 2026-27
    hi van quedar 13 places on n'hi ha 7. Per això el nom de la fase no pot venir
    precedit d'un «PRE».

    Si es dona `torneig_nom`, també ha de coincidir la modalitat: «2a Divisió» hi
    és a Tres Bandes i a Quadre 47/2, i el PDF de Tres Bandes 2a s'havia desat a
    l'open 3239 (Quadre 47/2 2a). Si el títol o el torneig no diuen la modalitat,
    no es fa servir per descartar.
    """
    mt, mf = _modalitat(titol), _modalitat(torneig_nom)
    if mt and mf and mt != mf:
        return False
    t = _norm_titol(titol)
    div = _norm_titol(divisio_nom).strip()
    fase = _norm_titol(fase_nom).strip()
    if not div or not fase:
        return False
    return div in t and re.search(rf"(?<!\bPRE) {re.escape(fase)} ", t) is not None


# --------------------------- el sorteig d'una final, lligat al seu torneig ---------------


def _desa_sorteig_de_final(conn, sorteig: SorteigFase, temporada: str | None, nom_fitxer: str):
    """Desa el sorteig d'una final al torneig que li toca. Torna un avís, o `None`.

    El torneig es troba pels **jugadors** i no pel títol. El títol diu la divisió
    i prou («Final TRES BANDES HONOR»), i «HONOR» n'hi ha a tres bandes i al
    quadre; i la fase FINAL, que és amb el que es lliguen les prèvies, encara no
    existeix al portal quan surt el full. Els finalistes, en canvi, venen tots de
    la ronda anterior del seu torneig: és el torneig de la temporada on n'hi ha
    més, i n'hi ha d'haver més de la meitat perquè es doni per bo. No hi són tots
    perquè la final pot portar convidats del club que l'organitza.
    """
    from fcbillar import projeccio_ronda as PR

    noms = {_norm(j.jugador) for j in sorteig.jugadors}
    if not noms:
        return f"{nom_fitxer}: és el full d'una final i no hi trobo cap jugador"
    recompte: Counter = Counter()
    for torneig_id, jugador in conn.execute(
        """
        SELECT ti.id, g.jugador_nom
          FROM torneig_fase_grups g
          JOIN torneig_fases f ON f.id = g.fase_id
          JOIN torneigs_individuals ti ON ti.id = f.torneig_id
          JOIN temporades te ON te.id = ti.temporada_id
         WHERE te.nom = COALESCE(?, (SELECT nom FROM temporades ORDER BY nom DESC LIMIT 1))
         GROUP BY ti.id, g.jugador_nom
        """,
        (temporada,),
    ):
        if _norm(jugador) in noms:
            recompte[torneig_id] += 1
    millors = recompte.most_common(2)
    if not millors or millors[0][1] * 2 <= len(noms):
        return f"{sorteig.titol}: no sé de quin torneig és aquesta final"
    if len(millors) > 1 and millors[1][1] == millors[0][1]:
        return f"{sorteig.titol}: aquesta final casa igual amb dos torneigs; no la lligo a cap"
    PR.desa_sorteig_oficial(
        conn,
        millors[0][0],
        "FINAL",
        [(j.jugador, j.grup, j.club) for j in sorteig.jugadors],
        font=nom_fitxer,
    )
    return None


# --------------------------- la regla, lligada a la seva fase ---------------------------


def desa_regles(conn, client=None, temporada: str | None = None) -> tuple[int, list[str]]:
    """Llegeix els PDF de sorteig publicats i desa la regla a la seva fase.

    És el que fa que la projecció de la ronda següent es pugui calcular sola: sense
    la regla no se sap quantes places hi ha, i la regla només és al PDF.

    El lligam PDF → fase va pel títol, que porta la divisió i la ronda
    («Pre-Prèvies 3 bandes 1a Divisió» → divisió «1a DIVISIÓ», fase «PRE-PRÈVIA»).
    Vegeu `casa_amb_fase`, que iguala el plural i no confon «PRÈVIA» amb
    «PRE-PRÈVIA».

    Les places es calculen de la regla i del nombre de grups que té la fase, i es
    desen: el nombre de grups pot canviar després i la xifra que valia el dia del
    sorteig és la que manava.

    Retorna (quantes fases actualitzades, avisos).
    """
    import httpx

    from fcbillar.scraper.client import USER_AGENT

    propi = client is None
    client = client or httpx.Client(
        follow_redirects=True, timeout=60.0, headers={"User-Agent": USER_AGENT}
    )
    avisos: list[str] = []
    n = 0
    try:
        from fcbillar.config import get_settings

        cache = get_settings().cache_dir
        for pub in descobreix(client):
            desti = cache / pub.nom_fitxer
            if not desti.exists():
                desti.parent.mkdir(parents=True, exist_ok=True)
                desti.write_bytes(client.get(pub.url).content)
            sorteig = llegeix(desti)
            if sorteig.ronda == "FINAL":
                # Una final no classifica per a cap ronda: no porta regla i no
                # n'hi ha d'haver. El que sí que porta és el sorteig, i es desa:
                # mentre la fase no surti al portal és l'única cosa que diu que
                # la final ja està sortejada, i la projecció s'ha de retirar.
                avis = _desa_sorteig_de_final(conn, sorteig, temporada, pub.nom_fitxer)
                if avis:
                    avisos.append(avis)
                continue
            if not sorteig.regla:
                avisos.append(f"{pub.nom_fitxer}: no hi trobo la regla de classificació")
                continue
            regla_llegida = classificats(sorteig.regla)
            if regla_llegida is None:
                avisos.append(f"{sorteig.titol}: la regla no encaixa amb cap patró conegut")

            # Quina fase és: es comparen el títol del PDF amb la divisió i la fase.
            # Només les fases de la temporada en curs.
            #
            # El PDF del sorteig és d'enguany, i les divisions es diuen igual cada
            # any: sense filtrar, «Pre-Prèvies 3 bandes 1a Divisió» casava també
            # amb la 1a divisió de la temporada passada i li escrivia la regla
            # d'ara a sobre —amb un nombre de places calculat dels SEUS grups, que
            # eren dotze i no onze, i per tant 19 en lloc de 18.
            fases = conn.execute(
                """
                SELECT f.id, f.nom, ti.nom AS torneig,
                       (SELECT COUNT(DISTINCT grup_nom) FROM torneig_fase_grups g
                         WHERE g.fase_id = f.id) AS grups
                  FROM torneig_fases f
                  JOIN torneigs_individuals ti ON ti.id = f.torneig_id
                  JOIN temporades te ON te.id = ti.temporada_id
                 WHERE f.tipus = 'grups'
                   AND te.nom = COALESCE(
                         ?, (SELECT nom FROM temporades ORDER BY nom DESC LIMIT 1))
                """,
                (temporada,),
            ).fetchall()

            # Del nom del torneig se n'agafa la DIVISIÓ i no el nom sencer:
            # `torneigs_individuals.nom` és «TRES BANDES INDIVIDUAL - 2A DIVISIÓ» i
            # el títol del PDF, «Pre-Prèvia 3 Bandes 2a Divisió». Comparant-los
            # sencers no casen mai, perquè el PDF no diu «INDIVIDUAL».
            def _divisio(nom_torneig: str) -> str:
                return nom_torneig.rsplit(" - ", 1)[-1] if " - " in nom_torneig else nom_torneig

            casades = [
                f
                for f in fases
                if casa_amb_fase(
                    sorteig.titol,
                    _divisio(f["torneig"] or ""),
                    f["nom"] or "",
                    f["torneig"] or "",
                )
            ]
            if not casades:
                avisos.append(f"{sorteig.titol}: no sé a quina fase correspon")
                continue
            for f in casades:
                # Una regla que no s'ha sabut llegir es desa igualment, sense
                # places: així no hi queda un nombre d'una lectura anterior.
                places = (
                    regla_llegida.places(f["grups"] or 0)
                    if regla_llegida is not None and f["grups"]
                    else None
                )
                conn.execute(
                    "UPDATE torneig_fases SET regla = ?, places = ? WHERE id = ?",
                    (sorteig.regla, places, f["id"]),
                )
                n += 1
        conn.commit()
    finally:
        if propi:
            client.close()
    return n, avisos
