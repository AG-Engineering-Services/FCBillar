"""Live-tournament scraper for Opens currently being played.

Unlike `classificacio.py` which scrapes the final classification once the
Open is closed, this module walks the in-progress structure:

    divisions/{t}                          → top-level Open page
    fases/{t}/{div}                        → list of group-phases + KO rounds
    grups/{t}/{div}/{fase}                 → list of groups in a phase
    partides-grup/{t}/{div}/{fase}/{grup}  → one group's standings + matches
    partides-eliminatories/{t}/{div}/{ko}  → one KO round's matches

Des de l'agost de 2026 la federació serveix tot això amb taules Bootstrap, i
qui les llegeix és `fcbillar.scraper.parsers`, el mateix lector que fa servir
la ingesta nocturna (`ingest-individuals`). Aquí només es tradueix el que en
surt a les dataclasses d'aquest mòdul, que són les que entén tota la resta
(classificats provisionals, quadre calculat, classificació de l'open).

Fins a l'octubre de 2026 aquest mòdul encara buscava el marcatge antic
(`a.button`, `div.row.padded`) i les rutes velles (`partidesgrups`,
`partideseliminatoria`): no en treia ni el nom ni cap fase, i com que un open
sense fases se saltava sense dir res, `publish-live-opens` va estar setmanes
dient «live_opens=0, errors=0» amb el job en verd. Per això ara una pàgina que
no té la forma esperada fa saltar `EstructuraInesperada` en comptes de tornar
buit: «no hi ha res» i «no ho sé llegir» han deixat de ser el mateix.

We reuse the shared HTTP cache from `scraper/http.py`.
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from bs4 import BeautifulSoup

from fcbillar.scraper import parsers as _portal
from fcbillar.scraper.taules import Taula, normalitza, taula_amb, taules, taules_amb

from ..player_matching import normalize_for_matching
from .http import fetch, fetch_binary

# El frontal public de competicions viu a intranet.fcbillar.cat des del canvi
# de web de l'agost de 2026, i els camins porten «frontend/» al davant. El
# domini antic ja no te ni certificat valid: `publish-live-opens` petava amb un
# error d'SSL i, com que peta abans de mirar res, tampoc no podia retirar els
# opens que ja no estan en curs. Per aixo el Mataro del juliol va estar dos
# mesos sortint com a «en directe» a /opens, tapant el ranquing oficial.
BASE = "https://intranet.fcbillar.cat/frontend"
LLISTAT_URL = f"{BASE}/individuals/llistat"
# Els documents d'un open (rànquing inicial, horaris, grups de cada fase) ja no
# pengen de cap llistat navegable: són al gestor de fitxers del WordPress i
# l'únic índex que en queda és el sitemap. El llistat antic
# (`…/docs/s/1/Carambola/c/68/15`) va morir amb el web vell.
SITEMAP_DOCS = "https://fcbillar.cat/wpfd_file-sitemap.xml"

# Live tournament data changes as matches are played. 60 s is a good trade-off
# between "fresh" and "not hammering the FCB on every client poll". Static
# metadata (division/fases layout, docs listings) keeps the default 1 h TTL.
LIVE_TTL_S = 60


class EstructuraInesperada(RuntimeError):
    """Una pàgina de la federació no té la forma que aquest mòdul sap llegir.

    No és «no hi ha dades»: una fase sense grups o un open sense sorteig tornen
    buit i prou. Això salta quan falta la taula que hi hauria d'haver, o quan
    una fila porta un enllaç que no es reconeix — que és el que passa el dia
    que la federació torna a canviar el web. Qui publica ho ha de comptar com a
    error i fer-ho visible; empassar-s'ho és el que va deixar el seguiment en
    directe mort i en verd de l'agost a l'octubre de 2026.
    """


# --------------------------------------------------------------------------- #
# Dataclasses
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PhaseRef:
    """Reference to a group-phase (grups) or a KO round (partides-eliminatories)."""

    label: str  # e.g. "PRÈVIA", "SETZENS"
    kind: str  # "group" | "ko"
    url: str  # absolute URL of the phase page
    group_ids: tuple[int, ...] = ()  # populated for kind="group" after fetch_phase_detail
    # Dia de la fase (ISO), de la columna «Data» de la pàgina de fases. Per a
    # una eliminatòria és l'única data que publica el portal.
    date: str | None = None


@dataclass(frozen=True)
class DocEntry:
    """Un document de la categoria d'opens del gestor de fitxers de la federació.

    Abans sortien d'un llistat amb títol i data; ara només hi ha el sitemap, que
    en dona l'adreça i la data de modificació. El «títol» és el nom de la pàgina
    (el *slug*) amb espais: «HORARIS OPEN BANDA B C GRANOLLERS». La federació
    no els posa nom de manera uniforme («2627-openlliurepuntatac-horaris»), i
    per això casar un document amb un open es fa amb `filter_docs_for_division`
    i no comparant títols a mà.
    """

    doc_id: int  # estable per a un mateix slug (crc32); el web nou no en dona cap
    title: str  # slug amb espais i en majúscules
    date: str  # "DD/MM/YYYY" (darrera modificació segons el sitemap)
    view_url: str  # pàgina del document; a dins hi ha l'enllaç al PDF
    slug: str = ""


_RE_SITEMAP_URL = re.compile(
    r"<url>\s*<loc>\s*(https?://[^<\s]*/wpfd_file/([^/<\s]+)/?)\s*</loc>"
    r"(?:\s*<lastmod>\s*(\d{4})-(\d{2})-(\d{2})[^<]*</lastmod>)?",
    re.IGNORECASE,
)
# Documents que parlen d'opens en general i no d'UN open: els rànquings del
# circuit i el reglament. Porten «open» al nom i no han d'entrar.
_RE_DOC_GENERIC = re.compile(r"^(?:ranquing|ranking)-(?:catala|opens)|^reglament", re.IGNORECASE)


def _aixafa(text: str) -> str:
    """Sense accents, en majúscules i només lletres i xifres, tot enganxat.

    «PUNT D'ATAC», «punt-datac» i «PuntAtac» no s'assemblen fins que se'ls
    treu tot el que no és lletra; i ni així del tot, que és per això que els
    documents es casen per paraules i no pel nom sencer.
    """
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def parse_opens_docs(xml: str) -> tuple[DocEntry, ...]:
    """Els documents d'opens que llista el sitemap del gestor de fitxers."""
    out: list[DocEntry] = []
    vistos: set[str] = set()
    for m in _RE_SITEMAP_URL.finditer(xml):
        url, slug = m.group(1), m.group(2).lower()
        if slug in vistos or "open" not in slug or _RE_DOC_GENERIC.search(slug):
            continue
        vistos.add(slug)
        data = f"{m.group(5)}/{m.group(4)}/{m.group(3)}" if m.group(3) else ""
        out.append(
            DocEntry(
                doc_id=zlib.crc32(slug.encode("utf-8")),
                title=slug.replace("-", " ").upper(),
                date=data,
                view_url=url,
                slug=slug,
            )
        )
    return tuple(out)


_DOC_PDF_RE = re.compile(
    r"""https?://[^"'\s<>]*/download/\d+/([^/"'\s<>]*)/\d+/([^"'\s<>/]*\.pdf)""",
    re.IGNORECASE,
)


def parse_doc_pdf_url(html: str, slug: str | None = None) -> str | None:
    """L'adreça del PDF dins de la pàgina d'un document.

    La pàgina n'enllaça més d'un: el del document i el calendari de la
    capçalera, que hi és a totes. El bo es diu com la pàgina (`{slug}.pdf`); si
    cap no s'hi diu, el primer que no sigui de la categoria `calendari`.
    """
    candidats = [
        (m.group(0), m.group(1).lower(), m.group(2).lower()) for m in _DOC_PDF_RE.finditer(html)
    ]
    if not candidats:
        return None
    if slug:
        for url, _categoria, fitxer in candidats:
            if fitxer == f"{slug.lower()}.pdf":
                return url
    for url, categoria, _fitxer in candidats:
        if categoria != "calendari":
            return url
    return None


def fetch_doc_pdf(doc: DocEntry | int, *, force: bool = False) -> tuple[bytes, str]:
    """Fetch a document's PDF as bytes + filename.

    Two-step fetch: first the document page (cached), then the PDF itself
    (cached separately as a .pdf file). `doc` pot ser l'entrada o el seu
    `doc_id`, que es resol contra el sitemap.
    """
    from urllib.parse import unquote

    if isinstance(doc, int):
        trobat = next((d for d in fetch_opens_docs() if d.doc_id == doc), None)
        if trobat is None:
            raise ValueError(f"No hi ha cap document d'opens amb id {doc}")
        doc = trobat
    html = fetch(doc.view_url, force=force)
    pdf_url = parse_doc_pdf_url(html, doc.slug)
    if pdf_url is None:
        raise ValueError(f"No PDF link found in view page for doc {doc.slug}")
    filename = unquote(pdf_url.rsplit("/", 1)[-1])
    pdf_bytes = fetch_binary(pdf_url, force=force, suffix=".pdf")
    return pdf_bytes, filename


def fetch_opens_docs(*, pages: int = 3, force: bool = False) -> tuple[DocEntry, ...]:
    """Els documents d'opens publicats, pel sitemap del WordPress.

    `pages` ja no vol dir res (el sitemap és una sola pàgina) i es manté perquè
    qui el cridava no hagi de canviar. `force` tampoc no s'aplica: el seguiment
    en directe el demana cada dos minuts, i un document de la federació no
    canvia a aquell ritme. Es fia de la memòria cau d'una hora.
    """
    del pages, force
    return parse_opens_docs(fetch(SITEMAP_DOCS))


# --------------------------------------------------------------------------- #
# Doc linking: associate docs to Open divisions via title keywords
# --------------------------------------------------------------------------- #

# Alias tokens that identify a specific Open in doc titles. The official
# "OPEN TRES BANDES X" name doesn't always appear — some Opens use memorial /
# sponsor names (e.g. Sants 2026 = "30e Memorial Joaquim Domingo"). We match
# case-insensitively using `token in title.upper()`.
OPEN_TITLE_ALIASES: dict[int, tuple[str, ...]] = {
    206: ("SANTS", "JOAQUIM DOMINGO"),
    204: ("MANRESA", "JAUME ARNAU"),
    196: ("SANT ADRIA", "SANT ADRIÀ"),
    189: ("LLINARS", "XAVI MARTINEZ"),
    187: ("MATARO", "MATARÓ", "LES SANTES"),
    186: ("COSTA DAURADA",),
}

# Paraules del nom d'un open que no diuen QUIN open és.
_PARAULES_GENERIQUES = frozenset(
    {
        "OPEN",
        "TRES",
        "BANDES",
        "BANDA",
        "LLIURE",
        "QUADRE",
        "FEMENI",
        "MEMORIAL",
        "CLUB",
        "BILLAR",
        "TROFEU",
    }
)


def _modalitat_del_text(aixafat: str) -> str:
    """Modalitat que anomena un text ja passat per `_aixafa`, o "" si cap."""
    if "3BANDES" in aixafat or "TRESBANDES" in aixafat:
        return "3B"
    if "QUADRE" in aixafat:
        return "Q"
    if "BANDA" in aixafat:
        return "B"
    if "LLIURE" in aixafat:
        return "L"
    return ""


def _paraules_de_l_open(nom: str) -> list[str]:
    """Les paraules que identifiquen un open: «OPEN LLIURE PUNT D'ATAC» → PUNT, ATAC."""
    s = unicodedata.normalize("NFD", nom or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").upper()
    return [p for p in re.split(r"[^A-Z0-9]+", s) if len(p) >= 4 and p not in _PARAULES_GENERIQUES]


def doc_parla_de(doc: DocEntry, *paraules: str) -> bool:
    """Si el nom d'un document porta alguna d'aquestes paraules.

    Es compara tot aixafat perquè la federació tant escriu «ranking-inicial-…»
    com «…-ranquinginicial».
    """
    nom = _aixafa(doc.slug or doc.title)
    return any(_aixafa(p) in nom for p in paraules)


def filter_docs_for_division(
    docs: Iterable[DocEntry],
    division_id: int,
    division_name: str,
) -> tuple[DocEntry, ...]:
    """Return the subset of docs that belong to the given Open.

    Un document és d'un open si el seu nom porta TOTES les paraules que
    identifiquen l'open (o un dels àlies d'`OPEN_TITLE_ALIASES`) i no anomena
    una altra modalitat. Totes i no alguna: «SANT ADRIA» i «SANTS» comparteixen
    quatre lletres, i un club pot organitzar un open de banda i un de tres
    bandes la mateixa temporada.
    """
    paraules = _paraules_de_l_open(division_name)
    alies = [_aixafa(a) for a in OPEN_TITLE_ALIASES.get(division_id, ()) if a]
    modalitat = _modalitat_del_text(_aixafa(division_name))
    matched: list[DocEntry] = []
    for d in docs:
        nom = _aixafa(d.slug or d.title)
        modalitat_doc = _modalitat_del_text(nom)
        if modalitat and modalitat_doc and modalitat != modalitat_doc:
            continue
        casa = bool(paraules) and all(p in nom for p in paraules)
        if casa or any(a in nom for a in alies):
            matched.append(d)
    return tuple(matched)


@dataclass(frozen=True)
class CompetitionIndexEntry:
    """Entry from the /individuals/llistat index page.

    The FCB lists current-season competitions in reverse-chronological order
    (most recent first). Not all are Tres Bandes Opens — includes other
    disciplines (QUADRE, SNOOKER, etc.) and modalities (FEMENI, JUNIOR).
    """

    division_id: int
    name: str
    index: int  # position in the list, 0 = most recent
    # Columna «Estat» del llistat: «Inscripció» o «Activa». Buit si no hi és.
    estat: str = ""


_DIVISION_LINK_RE = re.compile(r"/individuals/divisions/(\d+)")


def parse_individuals_llistat(html: str) -> tuple[CompetitionIndexEntry, ...]:
    """Parse the /individuals/llistat page into an ordered list of competitions."""
    soup = BeautifulSoup(html, "lxml")
    out: list[CompetitionIndexEntry] = []
    seen: set[int] = set()

    # L'estat de cada torneig, de la taula del web nou. Les pàgines velles no
    # en tenen i es queden amb l'estat buit.
    estats: dict[int, str] = {}
    taula = taula_amb(html, "Torneig", "Estat")
    for fila in taula or ():
        for h in fila.enllacos():
            m = _DIVISION_LINK_RE.search(h)
            if m:
                estats[int(m.group(1))] = fila["Estat"]

    # Qualsevol enllaç cap a una divisio, no nomes els que porten
    # class="button": al web nou el nom del torneig es un enllaç dins de la
    # taula i demanant la classe no en sortia cap.
    for link in soup.find_all("a", href=_DIVISION_LINK_RE):
        href = link.get("href") or ""
        m = _DIVISION_LINK_RE.search(href)
        if not m:
            continue
        div_id = int(m.group(1))
        if div_id in seen:
            continue
        seen.add(div_id)
        name = link.get_text(strip=True)
        out.append(
            CompetitionIndexEntry(
                division_id=div_id,
                name=name,
                index=len(out),
                estat=estats.get(div_id, ""),
            )
        )
    return tuple(out)


def fetch_individuals_llistat(*, force: bool = False) -> tuple[CompetitionIndexEntry, ...]:
    html = fetch(LLISTAT_URL, force=force)
    entries = parse_individuals_llistat(html)
    # Un llistat buit pot ser veritat (l'agost, entre temporades) i llavors la
    # taula hi és, sense files. Sense taula i sense cap torneig, el que ha
    # canviat és la pàgina.
    if not entries and taula_amb(html, "Torneig") is None:
        raise EstructuraInesperada("llistat d'individuals: no hi ha la taula de torneigs")
    return entries


@dataclass(frozen=True)
class OpenStructure:
    """Top-level layout of a single Open competition."""

    division_id: int
    name: str
    phase_id: int | None  # e.g. 443 for Sants — the "fases" id, if any
    phases: tuple[PhaseRef, ...]


@dataclass(frozen=True)
class GroupStanding:
    """One row in a group's standings table."""

    player_name: str
    club: str
    punts: int  # match points (2 per win)
    mitjana: float  # group-level average


@dataclass(frozen=True)
class ProvisionalQualifier:
    """A player we COMPUTE to be advancing from a group, based on current
    standings. This is an internal projection, not FCB-official data —
    the UI must visually distinguish it from data fetched from the FCB site.
    """

    group_label: str
    position_in_group: int  # 1 = group winner, 2 = runner-up, ...
    player_name: str
    club: str
    punts: int
    mitjana: float
    serie_major: int = 0  # max SM across the player's group matches
    # Sèrie major de cada partida jugada, de més gran a més petita: a igualtat de
    # punts, mitjana i sèrie major, desempata la 2a sèrie major, i així.
    series: tuple[int, ...] = ()


@dataclass(frozen=True)
class MatchResult:
    """One match within a group or KO round."""

    player_a: str
    player_b: str
    punts_a: int
    punts_b: int
    caramboles_a: int
    caramboles_b: int
    serie_major_a: int
    serie_major_b: int
    entrades: int | None
    arbitre: str | None
    # Free-text "Observacions" cell — typically used by FCB to record
    # tie-break results in KO matches when the scoreboard ends 1-1. El web nou
    # (agost de 2026) ja no la publica: sempre és None.
    observations: str | None = None
    # Columna «Estat» del web nou: «Pendent» o «Finalitzada». None quan la
    # partida no ve del portal (un quadre llegit d'un PDF, una de calculada).
    estat: str | None = None
    # «Pendent» al portal però amb el marcador posat: és el resultat, i
    # «Finalitzada» només tanca les correccions (vegeu `_resultats`).
    pendent_amb_resultat: bool = False

    @property
    def tancada(self) -> bool:
        """El portal la dona per acabada, s'hagi jugat o no."""
        if self.pendent_amb_resultat:
            return True
        return self.estat is not None and self.estat.strip().upper() == "FINALITZADA"

    @property
    def is_played(self) -> bool:
        # Amb «Estat», una partida «Pendent» sense marcador encara no s'ha jugat.
        if self.estat is not None and not self.tancada:
            return False
        return self.entrades is not None and self.entrades > 0


@dataclass(frozen=True)
class Group:
    """One group: standings + matches."""

    label: str  # e.g. "Grup A"
    url: str
    venue: str | None = None
    standings: tuple[GroupStanding, ...] = ()
    matches: tuple[MatchResult, ...] = ()
    # Dia del grup (ISO) segons la columna «Data partits» del portal. Compte: hi
    # posa el dia que comença la FASE, i un grup de diumenge hi surt amb la data
    # de dissabte. Ni hora ni billar: tot això només surt al PDF d'horaris.
    date: str | None = None
    # La taula del portal no quadrava amb els marcadors de les seves partides i
    # s'ha refet amb els marcadors (vegeu `_seed_unplayed_groups`).
    taula_corregida: bool = False


@dataclass(frozen=True)
class AdvancingPlayer:
    """A player advancing INTO a KO round, with the seeding stats used to
    sort them. Surfaced on PhaseDetail.provisional_players so the UI can
    list expected participants even when we can't compute the bracket yet
    (e.g. unresolved ties in the previous round)."""

    name: str
    club: str = ""
    mitjana: float = 0.0
    serie_major: int = 0
    source: str = "winner"  # "winner" | "reservat" | "previous_winner"


@dataclass(frozen=True)
class PhaseDetail:
    """A phase with its resolved content."""

    ref: PhaseRef
    groups: tuple[Group, ...] = ()  # for kind="group"
    ko_matches: tuple[MatchResult, ...] = ()  # for kind="ko"
    provisional_qualifiers: tuple[ProvisionalQualifier, ...] = ()  # computed
    provisional_matches: tuple[MatchResult, ...] = ()  # computed KO pairings
    provisional_players: tuple[AdvancingPlayer, ...] = ()  # advancers list


@dataclass
class OpenLiveState:
    """Full snapshot of an ongoing Open."""

    structure: OpenStructure
    phases: list[PhaseDetail] = field(default_factory=list)
    # `{nom normalitzat → posició al Rànquing Català d'Opens}` (1 = millor), el
    # mateix seeding que ordena els grups no jugats. L'usa la classificació per
    # ordenar el bloc de jugadors encara vius (els 16 primers llocs del quadre).
    seeding: dict[str, int] = field(default_factory=dict)
    # Dia de l'última fase que té data (ISO). Serveix per deixar de donar per
    # «en directe» un open que la federació no tanca mai: al web nou l'open
    # s'acaba quan ella crea la classificació final, i la de Mataró del juliol
    # de 2026 no la va crear.
    last_date: str | None = None
    # Caps de sèrie (grup "JUGADORS RESERVATS"): entren directament al primer KO
    # sense jugar la prèvia. Es guarden a part dels grups regulars perquè no
    # comptin com a jugadors de la prèvia; ocupen els llocs 1..N de dalt del
    # quadre, ordenats pel `seeding`.
    reservats: tuple[GroupStanding, ...] = ()
    # Quants millors 2ns passen de la prèvia (vegeu `MILLORS_SEGONS_PREVIA`).
    segons_previa: int = 0
    # Noms (com a la prèvia) del quadre oficial del primer K.O., si ja se sap: són els
    # classificats definitius, encara que no siguin els que en surten calculant.
    quadre_oficial: frozenset[str] = frozenset()


# Opens amb un format propi on de la PRÈVIA també passen els millors 2ns, per
# `division_id`. Als altres no en passa cap (vegeu `_hi_passen_segons`).
MILLORS_SEGONS_PREVIA: dict[int, int] = {
    # Open 600 Llinars 2026-2027: 30 grups i cap reservat. Els 30 primers i els
    # dos millors 2ns omplen els 32 llocs dels setzens.
    225: 2,
}


# --------------------------------------------------------------------------- #
# URL helpers
# --------------------------------------------------------------------------- #


def division_url(division_id: int) -> str:
    return f"{BASE}/individuals/divisions/{division_id}"


def _abs(path: str) -> str:
    """Turn a relative FCB path (e.g. 'ca/individuals/...') into an absolute URL."""
    path = path.lstrip("/")
    if path.startswith("http"):
        return path
    if path.startswith("ca/"):
        return f"https://www.fcbillar.cat/{path}"
    if path.startswith("frontend/"):
        return f"{BASE}/{path[len('frontend/') :]}"
    return f"{BASE}/{path}"


# --------------------------------------------------------------------------- #
# Parsers
# --------------------------------------------------------------------------- #
#
# Les pàgines les llegeix `fcbillar.scraper.parsers`; aquí es tradueixen a les
# dataclasses d'aquest mòdul i es comprova que la pàgina té la forma esperada.


_KO_LABELS = {
    "SETZENS",
    "VUITENS",
    "QUARTS",
    "SEMIFINALS",
    "FINAL",
    "32ENS",
    "16ENS",
}


def _enllacos_desconeguts(taula: Taula, regex: re.Pattern[str]) -> list[str]:
    """Enllaços d'una taula que haurien de menar a algun lloc conegut i no ho fan.

    Una fila sense enllaç no és cap problema (encara no hi ha res a ensenyar).
    Una fila amb un enllaç que no es reconeix sí: és la federació canviant el
    nom d'una ruta, que és exactament el que va trencar aquest mòdul.
    """
    return [
        h for fila in taula for h in fila.enllacos() if "/individuals/" in h and not regex.search(h)
    ]


_FINAL_CLF_RE = re.compile(r"individuals/divisio-classificacio-final/(\d+)/(\d+)")
_DIVISIO_LINK_OK_RE = re.compile(r"individuals/(?:fases|divisio-classificacio-final)/\d+/\d+")


def parse_division_page(html: str, division_id: int) -> OpenStructure:
    """Parse the Open's landing page to extract name and the `fases` phase id.

    El nom és el títol de la targeta que porta la taula de divisions. Un open té
    una sola divisió («ÚNICA»), i el seu id és el que aquí es diu `phase_id`.
    Sense la taula de divisions, o amb files que porten enllaços que no es
    reconeixen, salta `EstructuraInesperada`: abans tornava «UNKNOWN» i cap
    fase, i ningú no se n'assabentava.
    """
    taula = taula_amb(html, "Divisió")
    if taula is None:
        raise EstructuraInesperada(f"divisions/{division_id}: no hi ha la taula de divisions")
    name = (taula.titol or "").strip()
    if not name:
        raise EstructuraInesperada(
            f"divisions/{division_id}: la taula de divisions no porta el nom del torneig"
        )
    desconeguts = _enllacos_desconeguts(taula, _DIVISIO_LINK_OK_RE)
    if desconeguts:
        raise EstructuraInesperada(
            f"divisions/{division_id}: enllaç de divisió que no reconec ({desconeguts[0]})"
        )

    divisions = _portal.parse_individuals_divisions(html)
    phase_id = divisions[0].divisio_id_extern if divisions else None

    return OpenStructure(
        division_id=division_id,
        name=name,
        phase_id=phase_id,
        phases=(),
    )


def parse_final_classification_url(html: str) -> str | None:
    """Adreça de la classificació final, de la pàgina de divisions de l'open.

    L'enllaç «Classificació» hi és SEMPRE, també abans que es jugui res: que hi
    sigui ja no vol dir que l'open s'hagi acabat (al web vell sí). Cal entrar-hi
    i mirar si té files — `parse_has_final_classification`.
    """
    m = re.search(r"""https?://[^"'\s<>]*""" + _FINAL_CLF_RE.pattern, html)
    if m:
        return m.group(0)
    m = _FINAL_CLF_RE.search(html)
    return _abs(m.group(0)) if m else None


def parse_has_final_classification(html: str) -> bool:
    """Si la pàgina de CLASSIFICACIÓ FINAL d'una divisió ja té la classificació.

    Compte: l'argument és la pàgina `divisio-classificacio-final/{t}/{d}`, no la
    de divisions. Mentre la federació no l'ha creada, la taula hi és amb una
    sola fila que diu «No s'ha creat la classificació». Un open és tancat quan
    hi ha almenys una fila amb posició.
    """
    taula = taula_amb(html, "Posició", "Jugador")
    if taula is None:
        raise EstructuraInesperada("classificació final: no hi ha la taula de posicions")
    # Les files les llegeix el mateix lector que desa la classificació oficial
    # a la ingesta nocturna: «tancat» aquí i «té classificació» allà són el mateix.
    return bool(_portal.parse_individuals_classificacio_final(html))


def parse_final_classification_id(html: str) -> int | None:
    """Id de la divisió que porta l'enllaç de classificació final, o None.

    Es manté per a `scrape-current-opens`, que encara baixa la classificació
    amb el lector del web vell (`classificacio.py`). Segueix buscant la ruta
    antiga a posta: fer-lo casar amb la nova faria que aquella ordre demanés
    cada nit una pàgina que no sap llegir. Portar-la al web nou és una altra
    feina (la classificació oficial torna a existir i no la llegeix ningú).
    """
    m = re.search(r"/individuals/classificaciofinal/\d+/(\d+)", html)
    return int(m.group(1)) if m else None


def fetch_has_final_classification(division_id: int, *, force: bool = False) -> bool:
    """Si l'open ja té la classificació final publicada (és a dir, s'ha acabat)."""
    html = fetch(division_url(division_id), force=force)
    url = parse_final_classification_url(html)
    if url is None:
        return False
    return parse_has_final_classification(fetch(url, force=force, cache_ttl_s=LIVE_TTL_S))


def fetch_final_classification_id(division_id: int, *, force: bool = False) -> int | None:
    html = fetch(division_url(division_id), force=force)
    return parse_final_classification_id(html)


_FASE_LINK_OK_RE = re.compile(
    r"individuals/(?:grups/\d+/\d+/\d+|partides-eliminatories/\d+/\d+/\d+)"
)


def parse_fases_page(html: str) -> tuple[PhaseRef, ...]:
    """Parse the fases page to extract the ordered list of group and KO phases.

    La pàgina porta dues taules, «FASE GRUPS» i «ELIMINATÒRIES», que hi són
    encara que estiguin buides (un open sense sorteig). Si no n'hi ha cap, o si
    una fila enllaça a una ruta que no es reconeix, el web ha canviat.
    """
    de_fases = [
        t for t in taules(html) if {"fase", "eliminatoria"} & {normalitza(c) for c in t.capcaleres}
    ]
    if not de_fases:
        raise EstructuraInesperada("fases: no hi ha ni la taula de fases ni la d'eliminatòries")
    for t in de_fases:
        desconeguts = _enllacos_desconeguts(t, _FASE_LINK_OK_RE)
        if desconeguts:
            raise EstructuraInesperada(f"fases: enllaç de fase que no reconec ({desconeguts[0]})")

    return tuple(
        PhaseRef(
            label=f.nom,
            kind="group" if f.tipus == "grups" else "ko",
            url=_abs(f.href),
            date=f.data.isoformat() if f.data else None,
        )
        for f in _portal.parse_individuals_fases(html)
    )


_GROUP_LINK_OK_RE = re.compile(r"individuals/partides-grup/\d+/\d+/\d+/\d+")
_GRUP_LABEL_RE = re.compile(r"(?:GRUP|Grup)\s+([A-Z]+)")


def _etiqueta_de_grup(nom: str) -> str:
    """«GRUP G» → «Grup G»; «JUGADORS RESERVATS» → «RESERVATS».

    La federació escriu el mateix grup de les dues maneres segons l'open, i la
    resta del codi compta amb «Grup X» (majúscules a la lletra) per saber que és
    un grup de debò i amb «RESERVATS» per als caps de sèrie. Un grup fet a mà
    amb la lletra en minúscules («Grup ww») es deixa com ve: no compta.
    """
    net = " ".join((nom or "").split())
    if "RESERVAT" in net.upper():
        return "RESERVATS"
    m = _GRUP_LABEL_RE.fullmatch(net)
    return f"Grup {m.group(1)}" if m else net


def parse_grups_page(html: str) -> tuple[Group, ...]:
    """Parse a /grups/{t}/{div}/{fase} page: the groups of a phase.

    De cada grup en surt l'etiqueta, l'adreça de les seves partides, la seu (el
    club organitzador), el dia que es juga i qui hi juga, en l'ordre de la taula
    de participants. Aquesta composició és l'única que hi ha fins que el grup
    té classificació; `parse_group_page` la substitueix quan n'hi ha.
    """
    taula = taula_amb(html, "Grup", "Data partits")
    if taula is None:
        raise EstructuraInesperada("grups: no hi ha la taula de grups de la fase")
    desconeguts = _enllacos_desconeguts(taula, _GROUP_LINK_OK_RE)
    if desconeguts:
        raise EstructuraInesperada(f"grups: enllaç de grup que no reconec ({desconeguts[0]})")

    membres: dict[str, list[GroupStanding]] = {}
    for m in _portal.parse_individuals_grups_membership(html):
        membres.setdefault(_etiqueta_de_grup(m.grup_nom), []).append(
            GroupStanding(player_name=m.jugador_nom, club="", punts=0, mitjana=0.0)
        )

    href_per_id = {
        int(h.rstrip("/").rsplit("/", 1)[-1]): h
        for fila in taula
        for h in fila.enllacos()
        if _GROUP_LINK_OK_RE.search(h)
    }
    groups: list[Group] = []
    for g in _portal.parse_individuals_grups(html):
        label = _etiqueta_de_grup(g.nom)
        groups.append(
            Group(
                label=label,
                url=_abs(href_per_id[g.grup_id_extern]),
                venue=g.club_organitzador,
                standings=tuple(membres.get(label, ())),
                date=g.data.isoformat() if g.data else None,
            )
        )
    return tuple(groups)


def parse_group_page(
    html: str,
    label: str,
    url: str,
    venue: str | None = None,
    *,
    date: str | None = None,
    membres: tuple[GroupStanding, ...] = (),
) -> Group:
    """Parse a /partides-grup page: standings + match results.

    `membres` és la composició del grup segons la pàgina de la fase; es fa
    servir quan el grup encara no té classificació.
    """
    te_classificacio = taula_amb(html, "Jugador", "Punts") is not None
    te_partides = taula_amb(html, "Local", "Visitant", "Entrades") is not None
    if not te_classificacio and not te_partides:
        raise EstructuraInesperada(
            f"{label}: la pàgina del grup no té ni classificació ni partides"
        )

    standings = (
        tuple(
            GroupStanding(
                player_name=r.jugador_nom,
                # El web nou no escriu el club del jugador a cap pàgina del torneig.
                club="",
                punts=r.punts or 0,
                mitjana=r.mitjana or 0.0,
            )
            for r in _portal.parse_individuals_grup_classificacio(html)
        )
        or membres
    )
    matches = _resultats(_portal.parse_individuals_partides(html))
    matches = _reparteix_incompareixences(matches, standings)

    return Group(
        label=label,
        url=url,
        venue=venue,
        standings=standings,
        matches=matches,
        date=date,
    )


def _resultats(
    partides: list[_portal.IndividualPartidaRow],
    punts_oficials: dict[str, int] | None = None,
) -> tuple[MatchResult, ...]:
    """Les partides del portal, amb els punts de partida que el portal no escriu.

    La taula de partides porta sèrie major, caramboles, entrades, àrbitre i
    estat, però no qui ha guanyat. Es dedueix: en una partida jugada guanya qui
    fa més caramboles (2-0) i amb les mateixes és empat (1-1). A les
    eliminatòries no hi ha empat —es desfà als penals, que no es publiquen—
    però la mateixa pàgina porta una taula amb els punts de cada jugador, i és
    la que mana (`punts_oficials`, per nom normalitzat).
    """
    out: list[MatchResult] = []
    for p in partides:
        estat = p.estat or None
        entrades = p.entrades or None
        car_a, car_b = p.local_caramboles or 0, p.visitant_caramboles or 0
        sm_a, sm_b = p.local_serie_major or 0, p.visitant_serie_major or 0

        # La sèrie major no pot passar de les caramboles de la partida. Quan passa,
        # la sala ha posat cada xifra a la columna de l'altra: Brizzi 30 - Ruiz 3 amb
        # sèrie major de 12 per a Ruiz (pre-pre-prèvia de Sant Adrià, 2026-11): Ruiz
        # va fer 12 caramboles i una sèrie de 3.
        # Només si no canvia qui guanya: si el canviés, l'error seria un altre i
        # val més el resultat publicat.
        def _signe(x: int, y: int) -> int:
            return (x > y) - (x < y)

        if sm_a > car_a and _signe(sm_a, car_b) == _signe(car_a, car_b):
            car_a, sm_a = sm_a, car_a
        if sm_b > car_b and _signe(car_a, sm_b) == _signe(car_a, car_b):
            car_b, sm_b = sm_b, car_b
        # El portal només publica marcadors acabats. «Pendent» vol dir que encara
        # s'hi poden fer correccions, i la federació pot trigar hores a passar-la
        # a «Finalitzada»: el resultat es dona per bo. Excepte un empat a una
        # eliminatòria (`punts_oficials` només hi és a les eliminatòries): es
        # desfà amb un tie break que no es publica.
        pendent = (
            estat is not None
            and normalitza(estat) != "finalitzada"
            and bool(entrades)
            and (car_a != car_b or punts_oficials is None)
        )
        acabada = estat is None or normalitza(estat) == "finalitzada" or pendent
        punts_a = punts_b = 0
        if acabada and entrades:
            if car_a > car_b:
                punts_a = 2
            elif car_b > car_a:
                punts_b = 2
            else:
                punts_a = punts_b = 1
        if punts_oficials is not None and acabada:
            oa = punts_oficials.get(_norm_name(p.local_nom))
            ob = punts_oficials.get(_norm_name(p.visitant_nom))
            if oa is not None and ob is not None and (oa or ob):
                punts_a, punts_b = oa, ob
        out.append(
            MatchResult(
                player_a=p.local_nom,
                player_b=p.visitant_nom,
                punts_a=punts_a,
                punts_b=punts_b,
                caramboles_a=car_a,
                caramboles_b=car_b,
                serie_major_a=sm_a,
                serie_major_b=sm_b,
                entrades=entrades,
                arbitre=p.arbitre,
                estat=estat,
                pendent_amb_resultat=pendent,
            )
        )
    return tuple(out)


def _reparteix_incompareixences(
    matches: tuple[MatchResult, ...],
    standings: tuple[GroupStanding, ...],
) -> tuple[MatchResult, ...]:
    """Dona els punts de les partides de grup tancades sense jugar-se.

    Una incompareixença surt «Finalitzada» amb tot a zero: no diu qui l'ha
    guanyada. La classificació del grup sí que ho sap, perquè hi compta els
    punts. El que li sobra a cada jugador un cop descomptades les partides
    jugades són els punts de les no jugades, i es reparteixen només quan no hi
    ha dubte: un dels dos en té per cobrar i l'altre no. Si no es pot dir (dos
    absents, o tots dos amb punts pendents), la partida es queda 0-0.
    """
    pendents = [
        i
        for i, m in enumerate(matches)
        if m.tancada and not m.is_played and m.punts_a == m.punts_b == 0
    ]
    if not pendents:
        return matches
    sobren = {_norm_name(s.player_name): s.punts for s in standings}
    for m in matches:
        if m.is_played:
            for nom, punts in ((m.player_a, m.punts_a), (m.player_b, m.punts_b)):
                clau = _norm_name(nom)
                if clau in sobren:
                    sobren[clau] -= punts
    out = list(matches)
    for i in pendents:
        m = out[i]
        a, b = _norm_name(m.player_a), _norm_name(m.player_b)
        sa, sb = sobren.get(a, 0), sobren.get(b, 0)
        if sa >= 2 and sb < 2:
            out[i] = replace(m, punts_a=2, punts_b=0)
            sobren[a] = sa - 2
        elif sb >= 2 and sa < 2:
            out[i] = replace(m, punts_a=0, punts_b=2)
            sobren[b] = sb - 2
    return tuple(out)


_KO_LABEL_TO_MATCHES = {
    "TRENTADOSENS": 32,
    "SETZENS": 16,
    "VUITENS": 8,
    "QUARTS": 4,
    "SEMIFINALS": 2,
    "FINAL": 1,
}


def _is_round_fully_scheduled(phase: "PhaseDetail") -> bool:
    """A round is "fully scheduled" when FCB has published the expected
    number of pairings for its label (8 for vuitens, 4 for quarts, …).
    Used to decide whether we can safely chain projections to the next
    round: if prev's schedule is partial, we don't yet know all winners."""
    expected = _KO_LABEL_TO_MATCHES.get(phase.ref.label.upper())
    if expected is None:
        return True  # unknown label, assume complete
    return len(phase.ko_matches) >= expected


def _expected_ko_slots(ref: PhaseRef, played_count: int) -> int:
    """Expected number of player slots going INTO a KO round.

    Uses the round label when known (setzens → 32, vuitens → 16, ...).
    Falls back to 2× the number of matches already scraped.
    """
    n_matches = _KO_LABEL_TO_MATCHES.get(ref.label.upper())
    if n_matches is None:
        n_matches = played_count
    return n_matches * 2 if n_matches else 0


def _norm_name(name: str) -> str:
    """Collapse whitespace + upper-case, to match a player across phases
    regardless of incidental spacing/case differences in the source HTML.

    També la coma: la pàgina dels setzens de Sant Adrià (2026-12-08) deia
    «CORPAS NATOLI,FERNANDO» i la prèvia «CORPAS NATOLI, FERNANDO», i el quadre
    calculat hi afegia una partida que no existeix."""
    return " ".join(re.sub(r"\s*,\s*", ", ", name).split()).upper()


def _phase_player_names(phase: PhaseDetail) -> frozenset[str]:
    """Normalised set of every player named in a phase — group standings or
    KO pairings. Used to detect who advanced INTO the phase."""
    names: set[str] = set()
    for g in phase.groups:
        for s in g.standings:
            if s.player_name:
                names.add(_norm_name(s.player_name))
    for m in phase.ko_matches:
        for nm in (m.player_a, m.player_b):
            if nm:
                names.add(_norm_name(nm))
    for p in phase.provisional_players:
        if p.name:
            names.add(_norm_name(p.name))
    return frozenset(names)


def _phase_player_names_all(details: Iterable[PhaseDetail]) -> frozenset[str]:
    names: frozenset[str] = frozenset()
    for d in details:
        names = names | _phase_player_names(d)
    return names


def _clau_nom(nom: str) -> tuple[str, tuple[str, ...]]:
    """(cognoms, paraules del nom) sense accents ni puntuació."""
    sense = unicodedata.normalize("NFKD", nom.upper())
    sense = "".join(c for c in sense if not unicodedata.combining(c))
    cognoms, _, pila = sense.partition(",")
    return (
        " ".join(re.sub(r"[^A-Z0-9 ]", " ", cognoms).split()),
        tuple(re.sub(r"[^A-Z0-9 ]", " ", pila).split()),
    )


def _concilia_noms_ranquing(
    rank_by_name: dict[str, int], noms_open: Iterable[str]
) -> dict[str, int]:
    """Torna el rànquing amb els noms de l'open que no hi casen exactes.

    Un nom de l'open (ja normalitzat amb `_norm_name`) es dona per trobat quan hi
    ha UNA sola entrada del rànquing amb els mateixos cognoms (sense accents) i
    amb un nom de pila que comença per les mateixes paraules que l'altre: la
    federació escriu «CHUECOS ENRIQUEZ, LUIS» al grup i «CHUECOS ENRIQUEZ, LUIS
    CARLOS» al rànquing. Si n'hi ha dues o cap, es deixa sense rànquing."""
    per_cognoms: dict[str, list[tuple[tuple[str, ...], int]]] = {}
    for nom, pos in rank_by_name.items():
        cognoms, pila = _clau_nom(nom)
        per_cognoms.setdefault(cognoms, []).append((pila, pos))

    out = dict(rank_by_name)
    for nom in noms_open:
        if nom in out:
            continue
        cognoms, pila = _clau_nom(nom)
        if not pila:
            continue
        candidats = {
            pos
            for altre, pos in per_cognoms.get(cognoms, ())
            if altre and altre[: len(pila)] == pila or pila[: len(altre)] == altre
        }
        if len(candidats) == 1:
            out[nom] = candidats.pop()
    return out


def _taula_no_quadra(group: Group) -> bool:
    """Els punts de la taula del portal no són els que surten dels marcadors de
    les partides del mateix grup. Al grup AC de Sant Adrià (2026-11-28) el portal
    donava 4 punts a Gil i 2 a Chuecos amb un Chuecos 30 - Gil 29."""
    punts: dict[str, int] = {}
    for m in group.matches:
        if not (m.is_played or m.punts_a or m.punts_b):
            continue
        punts[m.player_a] = punts.get(m.player_a, 0) + m.punts_a
        punts[m.player_b] = punts.get(m.player_b, 0) + m.punts_b
    return any(punts.get(s.player_name, 0) != s.punts for s in group.standings)


def _classificacio_de_les_partides(group: Group, rank_by_name: dict[str, int]) -> Group:
    """Refà la taula del grup amb les partides, quan n'hi ha alguna que el portal
    encara no ha tancat però ja té resultat (`pendent_amb_resultat`).

    La taula del portal no compta una partida fins que és «Finalitzada»: amb
    aquestes partides diria 0 punts a tothom, i el guanyador quedaria on el
    posés l'ordre del sorteig. Ordre: punts, mitjana del grup i, entre iguals,
    el rànquing d'Opens."""
    punts: dict[str, int] = {}
    car: dict[str, int] = {}
    entr: dict[str, int] = {}
    for m in group.matches:
        if not (m.is_played or m.punts_a or m.punts_b):
            continue
        for nom, p, c in (
            (m.player_a, m.punts_a, m.caramboles_a),
            (m.player_b, m.punts_b, m.caramboles_b),
        ):
            punts[nom] = punts.get(nom, 0) + p
            car[nom] = car.get(nom, 0) + c
            entr[nom] = entr.get(nom, 0) + (m.entrades or 0)
    files = [
        replace(
            s,
            punts=punts.get(s.player_name, 0),
            mitjana=round(car[s.player_name] / entr[s.player_name], 3)
            if entr.get(s.player_name)
            else s.mitjana,
        )
        for s in group.standings
    ]
    big = 10**9
    files.sort(
        key=lambda s: (-s.punts, -s.mitjana, rank_by_name.get(_norm_name(s.player_name), big))
    )
    return replace(group, standings=tuple(files))


def _seed_unplayed_groups(
    groups: tuple[Group, ...],
    earlier_names: frozenset[str],
    rank_by_name: dict[str, int] | None = None,
    corregeix_taula: bool = False,
) -> tuple[Group, ...]:
    """Ordena els jugadors dels grups encara NO jugats segons l'ordre de sorteig.

    Mentre no s'hagi jugat cap partida d'un grup, l'ordre dels jugadors és
    informatiu (tots van 0-0), així que el fixem nosaltres:

      • Per RÀNQUING D'OPENS: `rank_by_name` mapeja nom normalitzat → posició al
        Rànquing Català d'Opens (1 = millor). Els jugadors sense rànquing
        conserven l'ordre relatiu de la federació, darrere dels classificats.
      • EXCEPCIÓ — advancers de fase anterior: els qui vénen d'una fase prèvia
        (p.ex. els qualificats de la pre-prèvia) són SEMPRE l'últim cap de sèrie
        del seu grup (el 3r en un grup de 3), passi el que passi al rànquing.

    Sense `rank_by_name` mantenim l'ordre de la federació i només recol·loquem
    els advancers al final (comportament anterior). Els grups ja començats es
    deixen tal qual: l'ordre ja reflecteix els resultats."""

    def cal_refer(g: Group) -> bool:
        # Partides «Pendent» que el portal encara no compta, o bé (mentre la ronda
        # següent no sigui sortejada) una taula que no quadra amb els marcadors.
        return any(m.pendent_amb_resultat for m in g.matches) or (
            corregeix_taula and _taula_no_quadra(g)
        )

    if not rank_by_name and not earlier_names and not any(cal_refer(g) for g in groups):
        return groups
    big = 10**9

    def _rank(s: GroupStanding) -> int:
        return (rank_by_name or {}).get(_norm_name(s.player_name), big)

    out: list[Group] = []
    for g in groups:
        if cal_refer(g):
            refet = _classificacio_de_les_partides(g, rank_by_name or {})
            out.append(replace(refet, taula_corregida=_taula_no_quadra(g)))
            continue
        if not g.standings or any(m.is_played for m in g.matches):
            out.append(g)
            continue
        direct = [s for s in g.standings if _norm_name(s.player_name) not in earlier_names]
        adv = [s for s in g.standings if _norm_name(s.player_name) in earlier_names]
        if rank_by_name:
            # `sorted` és estable: els jugadors sense rànquing (clau `big`)
            # queden al final conservant l'ordre original de la federació.
            direct = sorted(direct, key=_rank)
            adv = sorted(adv, key=_rank)
        new_standings = tuple(direct + adv)
        if new_standings == g.standings:
            out.append(g)
            continue
        out.append(replace(g, standings=new_standings))
    return tuple(out)


def _group_sm_by_player(group: Group) -> dict[str, int]:
    """Max sèrie-major per player across a group's matches. The standings
    table doesn't carry SM, so we derive it from the match results."""
    sm: dict[str, int] = {}
    for m in group.matches:
        if m.player_a:
            sm[m.player_a] = max(sm.get(m.player_a, 0), m.serie_major_a)
        if m.player_b:
            sm[m.player_b] = max(sm.get(m.player_b, 0), m.serie_major_b)
    return sm


def _group_series_by_player(group: Group) -> dict[str, tuple[int, ...]]:
    """Sèrie major de cada partida JUGADA del grup per jugador, de més gran a més
    petita. Desempata quan punts, mitjana i sèrie major són iguals."""
    series: dict[str, list[int]] = {}
    for m in group.matches:
        if not m.is_played:
            continue
        if m.player_a:
            series.setdefault(m.player_a, []).append(m.serie_major_a)
        if m.player_b:
            series.setdefault(m.player_b, []).append(m.serie_major_b)
    return {n: tuple(sorted(v, reverse=True)) for n, v in series.items()}


def series_key(series: tuple[int, ...]) -> tuple[int, ...]:
    """Clau d'ordenació ascendent per a `series` (la millor primer). S'omple amb
    zeros perquè qui té menys partides no guanyi per tenir la tupla més curta."""
    return tuple(-x for x in series) + (0,) * (16 - len(series))


def _is_regular_group(label: str) -> bool:
    """A 'regular' group label is 'Grup X' where X is one or more uppercase
    letters. RESERVATS and lowercase ad-hoc groups (like 'Grup ww') are not
    counted for qualifier arithmetic."""
    import re as _re

    return bool(_re.fullmatch(r"Grup [A-Z]+", label.strip()))


def compute_provisional_qualifiers(
    current: PhaseDetail,
    next_phase_names: frozenset[str] | None = None,
) -> tuple[ProvisionalQualifier, ...]:
    """Compute who advances from a group phase.

    FCB opens rule (per the user): the 1st of EVERY group advances, and then
    — to fill the next round's groups — the BEST runners-up advance too, as
    many 2nds as there are free seats ("es classifiquen tots els primers i
    tants 2ns com calgui per omplir tots els grups").

    We don't guess the seat count: the federation publishes the NEXT round's
    draw with the actual advancing players, so the players of THIS phase that
    already appear in the next phase (`next_phase_names`) ARE the qualifiers.
    We therefore mark:
      • every group winner (a sure qualifier), plus
      • anyone the federation has already placed in the next round (the best
        2nds), tagged with their real standings position.
    When the next round isn't drawn yet (`next_phase_names` empty) we only
    surface the sure qualifiers (the group winners).

    Group order is the federation's official standings order (it already
    applies their tie-breaks and the no-show convention); we never re-sort.
    Returns an empty tuple if the phase has no groups or no standings.
    """
    out: list[ProvisionalQualifier] = []
    for group in current.groups:
        # Only regular groups (Grup A..P) feed the next phase. RESERVATS and
        # ad-hoc lowercase groups (like 'Grup ww') are excluded.
        if not _is_regular_group(group.label):
            continue
        if not group.standings:
            continue
        # Si encara no s'ha jugat cap partida del grup, no hi ha base per dir
        # qui passa (tothom va 0-0): no marquem cap classificat provisional.
        if not any(m.is_played for m in group.matches):
            continue
        sm = _group_sm_by_player(group)
        ser = _group_series_by_player(group)
        for idx, s in enumerate(group.standings):
            is_winner = idx == 0
            advanced = bool(next_phase_names) and (_norm_name(s.player_name) in next_phase_names)
            if not (is_winner or advanced):
                continue
            out.append(
                ProvisionalQualifier(
                    group_label=group.label,
                    position_in_group=idx + 1,
                    player_name=s.player_name,
                    club=s.club,
                    punts=s.punts,
                    mitjana=s.mitjana,
                    serie_major=sm.get(s.player_name, 0),
                    series=ser.get(s.player_name, ()),
                )
            )
    return tuple(out)


@dataclass
class _PlayerStats:
    """Cumulative caramboles / entrades / best-serie across every played
    match a player has appeared in. Used to seed deeper KO rounds."""

    name: str
    caramboles: int = 0
    entrades: int = 0
    serie_major: int = 0  # max across the player's matches

    @property
    def mitjana(self) -> float:
        return (self.caramboles / self.entrades) if self.entrades else 0.0


def _accumulate_match(
    stats: dict[str, _PlayerStats],
    name: str,
    caramboles: int,
    entrades: int | None,
    serie_major: int,
) -> None:
    if not name:
        return
    s = stats.get(name) or _PlayerStats(name=name)
    s.caramboles += int(caramboles or 0)
    s.entrades += int(entrades or 0)
    s.serie_major = max(s.serie_major, int(serie_major or 0))
    stats[name] = s


def _collect_player_stats_in_phase(phase: "PhaseDetail") -> dict[str, _PlayerStats]:
    """Aggregate per-player stats from the played matches of a SINGLE phase.

    This is the seeding key for the next KO round: per FCB practice the
    qualifiers of a KO round are re-seeded by the mitjana they made IN THAT
    ROUND ONLY (not the cumulative one across the whole Open). Since a player
    plays exactly one match per KO round, this is effectively that match's
    caramboles/entrades and its sèrie major."""
    stats: dict[str, _PlayerStats] = {}
    for g in phase.groups:
        for m in g.matches:
            if not m.is_played:
                continue
            _accumulate_match(stats, m.player_a, m.caramboles_a, m.entrades, m.serie_major_a)
            _accumulate_match(stats, m.player_b, m.caramboles_b, m.entrades, m.serie_major_b)
    for m in phase.ko_matches:
        if not m.is_played:
            continue
        _accumulate_match(stats, m.player_a, m.caramboles_a, m.entrades, m.serie_major_a)
        _accumulate_match(stats, m.player_b, m.caramboles_b, m.entrades, m.serie_major_b)
    return stats


def _strip_diacritics(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _winner_from_observations(obs: str | None, name_a: str, name_b: str) -> str | None:
    """When a KO match ends 1-1, FCB writes the tie-break winner in the
    Observacions cell (e.g. 'GANA JIMÉNEZ POR 1-0…'). Heuristic: count how
    many tokens of each player's normalized name appear in the (also
    normalized) observations text. Whichever player has more matches wins.
    Returns None when the heuristic can't decide.
    """
    if not obs:
        return None
    norm = _strip_diacritics(obs.upper())

    def hits(name: str) -> int:
        tokens = [t for t in _strip_diacritics(name.upper()).split() if len(t) > 2]
        return sum(1 for t in tokens if t in norm)

    a_hits = hits(name_a)
    b_hits = hits(name_b)
    if a_hits > b_hits:
        return name_a
    if b_hits > a_hits:
        return name_b
    return None


def _is_walkover(m: "MatchResult") -> bool:
    """Partida DECIDIDA sense jugar-se: incompareixença (W.O.).

    La FCB la publica amb els punts del guanyador (2-0) i tota la resta a zero:
    ni caramboles ni entrades. `is_played` és False —no hi ha entrades— però el
    resultat és ferm i el guanyador passa de ronda. Cas real: UCEDA-JUÁREZ als
    setzens de l'Open de Mataró (2026-07-25)."""
    return (
        not m.is_played
        and bool(m.player_a)
        and bool(m.player_b)
        and m.punts_a != m.punts_b
        and m.caramboles_a == 0
        and m.caramboles_b == 0
    )


def _is_decided(m: "MatchResult") -> bool:
    """La partida té resultat ferm: jugada, guanyada per incompareixença, o
    tancada pel portal sense jugar-se (cap dels dos s'ha presentat)."""
    return m.is_played or _is_walkover(m) or m.tancada


def _walkover_absentee(m: "MatchResult") -> str | None:
    """Qui NO s'ha presentat, en una partida guanyada per incompareixença.

    És el que hi consta amb menys punts: la FCB dóna el 2-0 al que sí que hi era.
    None si la partida no és una incompareixença."""
    if not _is_walkover(m):
        return None
    return m.player_b if m.punts_a > m.punts_b else m.player_a


def _ko_winner(m: "MatchResult") -> str | None:
    """Winner of a single KO match, or None if it can't be decided.

    FCB isn't consistent about the PUNTS column in KO rounds (sometimes a
    1-0 / 2-0 win marker, sometimes left at 0-0 with only the CARAMBOLES
    filled). We therefore decide in this order, each step strictly safer
    than the previous one:
      1. more PUNTS wins (when FCB fills the win marker);
      2. else more CARAMBOLES wins (a three-cushion match is won by
         scoring more caramboles, so this never picks the loser);
      3. else fall back to the Observacions tie-break text (1-1 endings).
    Returns None for an undecided match or a genuine, unresolvable tie. Una
    incompareixença (`_is_walkover`) SÍ que es decideix: la resol el pas 1."""
    if not _is_decided(m):
        return None
    if m.punts_a != m.punts_b:
        return m.player_a if m.punts_a > m.punts_b else m.player_b
    if m.caramboles_a != m.caramboles_b:
        return m.player_a if m.caramboles_a > m.caramboles_b else m.player_b
    return _winner_from_observations(m.observations, m.player_a, m.player_b)


def _winners_of(matches: tuple["MatchResult", ...]) -> list[str] | None:
    """Return the list of winners of a resolved KO round, or None if any
    match is still undecided or has an unresolvable tie."""
    winners: list[str] = []
    for m in matches:
        if not _is_decided(m):
            return None
        w = _ko_winner(m)
        if w is None:
            return None
        winners.append(w)
    return winners


def compute_next_ko_round(phases: list["PhaseDetail"], idx: int) -> tuple["MatchResult", ...]:
    """Provisional bracket for KO phase `phases[idx]` derived from the
    immediately preceding KO phase's winners.

    Re-seeding rule (per FCB practice): the qualifiers are sorted by the
    mitjana they made IN THE PREVIOUS ROUND DESC, then sèrie major DESC,
    then name. They then play 1st-vs-Nth, 2nd-vs-(N-1)th, … 1-vs-N pyramid.

    Returns () if the previous round can't be resolved (any match
    unplayed or tied) or if the index doesn't fit (no previous KO).
    """
    if idx <= 0 or idx >= len(phases):
        return ()
    prev = phases[idx - 1]
    if prev.ref.kind != "ko":
        return ()
    winners = _winners_of(prev.ko_matches)
    if winners is None or len(winners) < 2:
        return ()
    stats = _collect_player_stats_in_phase(prev)

    def sort_key(name: str) -> tuple[float, int, str]:
        s = stats.get(name) or _PlayerStats(name=name)
        return (-s.mitjana, -s.serie_major, name)

    seeded = sorted(winners, key=sort_key)
    return _pair_pyramid(seeded)


def compute_advancing_players(
    phases: list["PhaseDetail"],
    idx: int,
    last_group_idx: int,
) -> tuple[AdvancingPlayer, ...]:
    """Return the players advancing INTO `phases[idx]` (a KO round),
    sorted by mitjana DESC, sèrie major DESC, name.

    Used for display when we CAN'T form the pairings (e.g. the previous
    round has unresolved ties). When we CAN form pairings, this list is
    still populated so the UI can render both the bracket and the seeded
    participants list.

    Sources:
      • First KO after the last group phase → group winners + RESERVATS.
      • Any subsequent KO → winners of the previous KO (real or computed),
        seeded by the mitjana they made in that previous round only.
    """
    if idx <= last_group_idx or idx >= len(phases):
        return ()

    # First KO right after the group phase.
    if idx == last_group_idx + 1:
        last_group = phases[last_group_idx]
        out: list[AdvancingPlayer] = []
        # Winners come with their PRÈVIA group mitjana + sèrie major.
        for q in last_group.provisional_qualifiers:
            if q.position_in_group != 1:
                continue
            out.append(
                AdvancingPlayer(
                    name=q.player_name,
                    club=q.club,
                    mitjana=q.mitjana,
                    serie_major=q.serie_major,
                    source="winner",
                )
            )
        # Reservats: pull their mitjana from the RESERVATS standings, and
        # their sèrie major from any RESERVATS-group matches if available.
        reservats_group = next(
            (g for g in last_group.groups if g.label.upper() == "RESERVATS"),
            None,
        )
        if reservats_group is not None:
            sm_by_player: dict[str, int] = {}
            for m in reservats_group.matches:
                if m.player_a:
                    sm_by_player[m.player_a] = max(sm_by_player.get(m.player_a, 0), m.serie_major_a)
                if m.player_b:
                    sm_by_player[m.player_b] = max(sm_by_player.get(m.player_b, 0), m.serie_major_b)
            for s in reservats_group.standings:
                out.append(
                    AdvancingPlayer(
                        name=s.player_name,
                        club=s.club,
                        mitjana=s.mitjana,
                        serie_major=sm_by_player.get(s.player_name, 0),
                        source="reservat",
                    )
                )
        out.sort(key=lambda p: (-p.mitjana, -p.serie_major, p.name))
        return tuple(out)

    # Subsequent KO: collect every known winner from the previous round,
    # even if that round is partial / incomplete. A "known winner" is one
    # whose match is DECIDED — jugada amb un resultat clar (o desempatada per
    # observacions) o guanyada per INCOMPAREIXENÇA. The third pass uses
    # pool-size to decide whether to actually form pairings or just expose the
    # list of qualifiers.
    prev = phases[idx - 1]
    if prev.ref.kind != "ko":
        return ()
    source_matches = prev.ko_matches if prev.ko_matches else prev.provisional_matches
    winners: list[str] = []
    for m in source_matches:
        if not _is_decided(m):
            continue
        w = _ko_winner(m)
        if w is not None:
            winners.append(w)
    if not winners:
        return ()
    stats = _collect_player_stats_in_phase(prev)
    # Posició que cada jugador ocupava al rànquing de la ronda anterior: és
    # l'ordre dels qui hi passen per incompareixença (no hi tenen mitjana).
    prev_pos = {p.name: i + 1 for i, p in enumerate(prev.provisional_players)}
    # El lloc és el de la partida, no només el seu: si qui no s'ha presentat era
    # el cap de sèrie més alt dels dos, qui passa n'hereta el número.
    for m in source_matches:
        absent, present = _walkover_absentee(m), _ko_winner(m)
        if absent and present and prev_pos.get(absent, _NO_SEED) < prev_pos.get(present, _NO_SEED):
            prev_pos[present] = prev_pos[absent]
    ranked: list[AdvancingPlayer] = []
    walkovers: list[tuple[int, AdvancingPlayer]] = []
    for name in winners:
        s = stats.get(name)
        ap = AdvancingPlayer(
            name=name,
            mitjana=s.mitjana if s else 0.0,
            serie_major=s.serie_major if s else 0,
            source="previous_winner" if s else "walkover",
        )
        if s is None:
            walkovers.append((prev_pos.get(name, _NO_SEED), ap))
        else:
            ranked.append(ap)
    ranked.sort(key=lambda p: (-p.mitjana, -p.serie_major, p.name))
    return _place_walkovers(ranked, walkovers, len(winners))


_NO_SEED = 10**9


def _place_walkovers(
    ranked: list[AdvancingPlayer],
    walkovers: list[tuple[int, AdvancingPlayer]],
    total: int,
) -> tuple[AdvancingPlayer, ...]:
    """Ordre d'entrada a la ronda següent amb qui hi ha passat per INCOMPAREIXENÇA.

    Qui guanya per incompareixença no fa mitjana i no es pot ordenar amb els
    altres: **manté la posició que ocupava al rànquing de la ronda anterior**
    (el 7è dels setzens hi entra com a 7è, el 16è com a 16è), o la del rival que
    no s'ha presentat si era més alta. Es reserven aquests
    llocs i la resta de classificats, ordenats per mitjana, omplen els forats.

    Una posició fora de rang —el pool encara és parcial, o el que passa és un
    classificat de la prèvia amb número alt— cau al final de la llista; quan la
    ronda es completi, el recàlcul ja el posarà al seu lloc.
    """
    if not walkovers:
        return tuple(ranked)
    slots: dict[int, AdvancingPlayer] = {}
    tail: list[AdvancingPlayer] = []
    for pos, ap in sorted(walkovers, key=lambda t: (t[0], t[1].name)):
        if 1 <= pos <= total and pos not in slots:
            slots[pos] = ap
        else:
            tail.append(ap)
    rest = iter(ranked + tail)
    out: list[AdvancingPlayer] = []
    for i in range(1, total + 1):
        ap = slots.get(i) or next(rest, None)
        if ap is None:
            break
        out.append(ap)
    return tuple(out)


def _seeded_first_ko_pool(
    last_group_phase: PhaseDetail,
    reservats: tuple[GroupStanding, ...],
    seeding: dict[str, int],
) -> tuple[AdvancingPlayer, ...]:
    """Pool del PRIMER KO en ordre de SEEDING (1..N), pensat per a l'aparellament
    piràmide 1-N, 2-(N-1), … de `_pair_pyramid`:

      • PRIMER els RESERVATS (caps de sèrie que no juguen la prèvia), pel
        RÀNQUING D'OPENS (`seeding`; 1 = millor, sense rànquing al final);
      • DESPRÉS els classificats de la prèvia, per ORDRE DE CLASSIFICACIÓ a la
        següent fase (1rs abans que 2ns; després punts/mitjana/sèrie major).

    Reservats al davant (millors seeds, llocs 1..16) i classificats al darrere
    (17..32): la piràmide empara així el millor reservat amb el pitjor classificat.
    Sense reservats publicats recau només en els classificats de la prèvia."""
    big = 10**9
    out: list[AdvancingPlayer] = []
    seen: set[str] = set()
    for s in sorted(
        reservats,
        key=lambda r: (seeding.get(_norm_name(r.player_name), big), r.player_name),
    ):
        k = _norm_name(s.player_name)
        if not s.player_name or k in seen:
            continue
        seen.add(k)
        out.append(
            AdvancingPlayer(
                name=s.player_name,
                club=s.club,
                mitjana=s.mitjana,
                serie_major=0,
                source="reservat",
            )
        )
    for q in sorted(
        last_group_phase.provisional_qualifiers,
        # Amb la mateixa mitjana mana la sèrie major, i després la segona: així surt als
        # quadres de Sant Adrià (Sánchez davant de Mula) i de Llinars (Martínez, Gálvez).
        key=lambda q: (
            q.position_in_group,
            -q.punts,
            -q.mitjana,
            -q.serie_major,
            series_key(q.series),
            q.player_name,
        ),
    ):
        k = _norm_name(q.player_name)
        if not q.player_name or k in seen:
            continue
        seen.add(k)
        out.append(
            AdvancingPlayer(
                name=q.player_name,
                club=q.club,
                mitjana=q.mitjana,
                serie_major=q.serie_major,
                source="winner",
            )
        )
    return tuple(out)


def _pair_pyramid(names: list[str]) -> tuple[MatchResult, ...]:
    """Pyramid pairing: 1st vs Nth, 2nd vs (N-1)th, … Returns () if the
    pool has fewer than 2 names."""
    n = len(names)
    if n < 2:
        return ()
    pairs = n // 2
    return tuple(
        MatchResult(
            player_a=names[i],
            player_b=names[n - 1 - i],
            punts_a=0,
            punts_b=0,
            caramboles_a=0,
            caramboles_b=0,
            serie_major_a=0,
            serie_major_b=0,
            entrades=None,
            arbitre=None,
        )
        for i in range(pairs)
    )


def compute_provisional_ko_matches(
    last_group_phase: PhaseDetail,
) -> tuple[MatchResult, ...]:
    """Generate the provisional first-KO-round pairings from the last group
    phase's winners and the RESERVATS group.

    Unified pyramid pairing: pool group winners + reservats, sort by
    (mitjana DESC, sèrie major DESC, name ASC), then pair 1st-vs-Nth,
    2nd-vs-(N-1)th, …  Returns () if the pool has fewer than 2 players.
    """
    pool: list[tuple[float, int, str]] = []  # (mitjana, sm, name)
    for q in last_group_phase.provisional_qualifiers:
        if q.position_in_group != 1:
            continue
        pool.append((q.mitjana, q.serie_major, q.player_name))

    reservats_group = next(
        (g for g in last_group_phase.groups if g.label.upper() == "RESERVATS"),
        None,
    )
    if reservats_group is not None:
        sm_by_player: dict[str, int] = {}
        for m in reservats_group.matches:
            if m.player_a:
                sm_by_player[m.player_a] = max(sm_by_player.get(m.player_a, 0), m.serie_major_a)
            if m.player_b:
                sm_by_player[m.player_b] = max(sm_by_player.get(m.player_b, 0), m.serie_major_b)
        for s in reservats_group.standings:
            pool.append(
                (
                    s.mitjana,
                    sm_by_player.get(s.player_name, 0),
                    s.player_name,
                )
            )

    if len(pool) < 2:
        return ()
    pool.sort(key=lambda t: (-t[0], -t[1], t[2]))
    return _pair_pyramid([t[2] for t in pool])


# --------------------------------------------------------------------------- #
# Open classification (eliminated-players ranking with Art. XVII points)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class OpenClassificationRow:
    """One row of the Open's eliminated-players classification.

    `position` follows FCB convention: the deeper a player progressed, the
    lower their position number. Within an elimination round, players are
    ordered by (mitjana DESC, sèrie major DESC). Points come from Art. XVII
    via `reglament.puntuacio.points_for_position`.

    `is_provisional_position` flags rows whose position is doubly tentative
    — projected finalists for instance: the final hasn't been played yet,
    so we don't know who will be 1st vs 2nd. We display them tied at 1-2
    but mark them so the UI can render a "provisional" badge per row.
    """

    position: int
    player_name: str
    club: str
    round_label: str
    mitjana: float
    serie_major: int
    open_points: int
    is_provisional_position: bool = False
    # Totals de TOT l'open (no de la ronda): els omple `_tournament_totals` al
    # final de `compute_open_classification`. `mitjana`/`serie_major` continuen
    # sent els de la RONDA on cau el jugador —criteri d'ordre dins del tram—,
    # mentre que la classificació que publica la federació dóna la mitjana del
    # torneig sencer, que és `mitjana_open`.
    partides: int = 0
    caramboles: int = 0
    entrades: int = 0
    serie_major_open: int = 0

    @property
    def mitjana_open(self) -> float:
        """Mitjana de TOT l'open (caramboles/entrades de totes les partides)."""
        return (self.caramboles / self.entrades) if self.entrades else 0.0


def _phase_player_stats(
    phase: PhaseDetail,
) -> dict[str, tuple[float, int, str]]:
    """Per-player (mitjana, sèrie major, club) for a single phase.

    For groups: mitjana from standings (caramboles/entrades summed over
    the round's matches), sèrie major = max across the player's group
    matches, club from standings.

    For KO rounds: mitjana = caramboles/entrades for the match, sèrie
    major = the player's SM in that match, club is unknown at this layer
    (resolved later via cross-phase lookup). Only DECIDED matches
    contribute; pending pairings don't count. Els dos jugadors d'una
    INCOMPAREIXENÇA hi entren amb estadístiques a zero: la partida no s'ha
    jugat, però la ronda els compta com a disputada —si no, el qui no s'hi
    presenta no consta a la ronda i la classificació el deixa com a "encara
    en competició" quan en realitat ja és eliminat.
    """
    out: dict[str, tuple[float, int, str]] = {}
    if phase.ref.kind == "group":
        for g in phase.groups:
            sm_by_name: dict[str, int] = {}
            for m in g.matches:
                if m.player_a:
                    sm_by_name[m.player_a] = max(sm_by_name.get(m.player_a, 0), m.serie_major_a)
                if m.player_b:
                    sm_by_name[m.player_b] = max(sm_by_name.get(m.player_b, 0), m.serie_major_b)
            for s in g.standings:
                out[s.player_name] = (
                    s.mitjana,
                    sm_by_name.get(s.player_name, 0),
                    s.club,
                )
    else:  # ko
        for m in phase.ko_matches:
            if not m.is_played or not m.entrades:
                if _is_walkover(m):
                    for nm in (m.player_a, m.player_b):
                        if nm:
                            out.setdefault(nm, (0.0, 0, ""))
                continue
            avg_a = m.caramboles_a / m.entrades
            avg_b = m.caramboles_b / m.entrades
            if m.player_a:
                out[m.player_a] = (avg_a, m.serie_major_a, "")
            if m.player_b:
                out[m.player_b] = (avg_b, m.serie_major_b, "")
    return out


def _phase_punts_lookup(phase: PhaseDetail) -> dict[str, int]:
    """Per-player match-points within a group phase (used for sorting
    eliminated group players)."""
    if phase.ref.kind != "group":
        return {}
    out: dict[str, int] = {}
    for g in phase.groups:
        for s in g.standings:
            out[s.player_name] = s.punts
    return out


def _phase_position_in_group_lookup(phase: PhaseDetail) -> dict[str, int]:
    """Per-player position WITHIN their FCB group standings (1-based).

    The standings table at FCB is already ordered by the round's tiebreak
    rules — including special-case handling for no-shows in 3-player
    groups (the no-show is placed 2nd, the other non-winner 3rd). Trust
    that order when ranking eliminated players: 2nds first, then 3rds,
    then 4ths, …
    """
    if phase.ref.kind != "group":
        return {}
    out: dict[str, int] = {}
    for g in phase.groups:
        for idx, s in enumerate(g.standings, start=1):
            out[s.player_name] = idx
    return out


def _phase_capacity(phase: PhaseDetail) -> int:
    """Number of player slots a phase has (or is expected to have).

    KO rounds use the round-label's expected match count when known,
    falling back to the actual number of pairings. Group phases sum
    standings sizes across all groups.
    """
    if phase.ref.kind == "ko":
        n = _KO_LABEL_TO_MATCHES.get(phase.ref.label.upper())
        if n is not None:
            return n * 2
        return len(phase.ko_matches) * 2
    return sum(len(g.standings) for g in phase.groups)


def _confirmed_advancers(
    phase: PhaseDetail,
    later_known: set[str],
) -> set[str]:
    """Players who DEFINITELY advanced past `phase`.

    For KO phases: winners of every DECIDED match — jugada o guanyada per
    incompareixença — (with tie-break-resolved ties counted as wins for the
    named player). For group phases: 1st-of-each-group from
    `provisional_qualifiers`, plus anyone whose name shows up in a later
    phase's data (handles pre-prèvia → prèvia where multiple players advance
    per group)."""
    if phase.ref.kind == "ko":
        # `_ko_winner` també decideix per caramboles: la FCB de vegades deixa els
        # punts a 0-0 a les rondes K.O., i el guanyador sortia eliminat.
        return {w for m in phase.ko_matches if (w := _ko_winner(m))}
    # group
    adv: set[str] = set()
    for q in phase.provisional_qualifiers:
        if q.position_in_group == 1:
            adv.add(q.player_name)
    # Cross-reference with later phases (catches multi-advance group phases).
    return adv | later_known


def _group_closed(group: Group) -> bool:
    """El grup té les places DECIDIDES: o bé totes les partides estan jugades,
    o bé —grup de 3 amb un jugador que NO es presenta— les partides jugades són
    totes del MATEIX parell (els 2 presents juguen dos cops i el grup es tanca amb
    2 partides, encara que el calendari en previa 3)."""
    played = [m for m in group.matches if m.is_played and m.player_a and m.player_b]
    total = len(group.matches)
    if total > 0 and len(played) == total:
        return True
    if len(played) >= 2 and len({frozenset((m.player_a, m.player_b)) for m in played}) == 1:
        return True
    return False


# Inici del tram de classificació de cada fase de GRUPS (esquema estàndard FCB):
# prèvia 33-64, pre-prèvia 65-94, pre-pre-prèvia 95+. Permet situar els eliminats
# d'una fase de grups encara que la ronda KO següent no estigui sortejada (i per
# tant no en sapiguem la capacitat per la via de _phase_capacity).
_GROUP_ROUND_BAND_START: dict[str, int] = {
    "PREVIA": 33,
    "PREVIES": 33,
    "PREPREVIA": 65,
    "PREPREPREVIA": 95,
}


def _group_band_start(label: str) -> int | None:
    key = (
        "".join(
            c
            for c in unicodedata.normalize("NFD", label.upper())
            if unicodedata.category(c) != "Mn"
        )
        .replace("-", "")
        .replace(" ", "")
    )
    return _GROUP_ROUND_BAND_START.get(key)


def _fondaria_fase(label: str) -> int:
    """0 = prèvia, 1 = pre-prèvia, 2 = pre-pre-prèvia (compta els «pre-»)."""
    n = normalitza(label)
    i = n.find("previa")
    return n[:i].count("pre") if i >= 0 else 0


def _hi_passen_segons(label: str, state: "OpenLiveState") -> bool:
    """Passen també els millors 2ns només de la fase de grups MÉS FONDA de l'open
    (`generator.phase_plan`: les de dalt són de 16 grups i 16 classificats, la més
    fonda és la que absorbeix els eliminats que sobren, i amb un nombre senar
    deixa passar un 2n). Es deriva de les fases de l'open, no del nom: a un open de
    dues fases (N 65-96) la fonda és la pre-prèvia; a un de tres, la pre-pre-prèvia.
    De la prèvia no passen 2ns, tret dels opens de `MILLORS_SEGONS_PREVIA`."""
    mine = _fondaria_fase(label)
    if mine == 0:
        return False
    labels = [p.ref.label for p in state.phases if p.ref.kind == "group"]
    labels += [r.label for r in state.structure.phases if r.kind == "group"]
    return all(_fondaria_fase(other) <= mine for other in labels)


def _segons_encara_vius(phase: PhaseDetail, n: int, later_known: set[str]) -> set[str]:
    """Els 2ns de grups tancats que encara poden ser un dels `n` que passen.

    Un 2n ja és fora quan `n` segons de grups tancats el superen: els grups que
    falten només en poden afegir més. Si la ronda següent ja porta els `n` segons,
    mana el sorteig i no en queda cap de pendent."""
    from ..next_round import RoundWinner, rank_winners

    grups = [g for g in phase.groups if _is_regular_group(g.label) and len(g.standings) > 1]
    if n <= 0 or sum(g.standings[1].player_name in later_known for g in grups) >= n:
        return set()
    segons = [
        RoundWinner(
            player_name=g.standings[1].player_name,
            club=g.standings[1].club,
            group_label=g.label,
            punts=g.standings[1].punts,
            mitjana=g.standings[1].mitjana,
            serie_major=_group_sm_by_player(g).get(g.standings[1].player_name, 0),
            series=_group_series_by_player(g).get(g.standings[1].player_name, ()),
        )
        for g in grups
        if _group_closed(g)
    ]
    return {w.player_name for w in rank_winners(segons)[:n]}


def compute_open_classification(
    state: "OpenLiveState",
) -> tuple[OpenClassificationRow, ...]:
    """Build the eliminated-players classification of an in-progress Open.

    Always provisional — FCB publishes the canonical PDF only when the
    Open has finished. While running, we identify confirmed advancers
    (KO match winners + group 1st / cross-referenced) and confirmed
    eliminated (everyone else in that phase whose name doesn't appear in
    any later phase). Players in still-pending matches contribute to
    neither set yet.

    Position numbering is structural: each round occupies a fixed band
    (final loser = 2nd, semis = 3-4, quarts = 5-8, vuitens = 9-16, …),
    which means a partial round can be "closed" for its known losers
    even if some matches are still pending.

    Sort within a band:
      • Group phases (PRÈVIA and earlier): (punts DESC, mitjana DESC,
        sèrie major DESC, name).
      • KO phases: (mitjana DESC, sèrie major DESC, name) — only one
        match per player, so punts is always 0.

    Club: groups carry it explicitly; KO rows resolve it from the most
    recent group phase where the player appears. Points come from Art.
    XVII via `points_for_position`.
    """
    from ..reglament.puntuacio import points_for_position

    phases = state.phases
    if not phases:
        return ()
    segons_previa = getattr(state, "segons_previa", 0)

    phase_stats: list[dict[str, tuple[float, int, str]]] = [_phase_player_stats(p) for p in phases]

    # Cross-phase club lookup: for KO players we don't have a club in the
    # match data, so reach back to the deepest group phase where the
    # player has standings.
    #
    # Els RESERVATS (caps de sèrie que entren directes al primer KO) NO juguen cap
    # grup i, per tant, no surten a cap `standings`: sense aquesta primera passada
    # es quedaven sense club a la classificació —els 16 de dalt del quadre, just
    # els més visibles— tot i que el grup "RESERVATS" sí que el porta.
    club_by_player: dict[str, str] = {
        s.player_name: s.club for s in state.reservats if s.player_name and s.club
    }
    for phase in phases:
        if phase.ref.kind != "group":
            continue
        for g in phase.groups:
            for s in g.standings:
                if s.club:
                    club_by_player[s.player_name] = s.club

    # Pre-compute eliminated + sorted name list per phase. Sort key differs
    # for KO (mitjana/SM only — single match) vs group (punts first).
    eliminated_per_phase: list[list[str]] = []
    noshow_names: set[str] = set()  # no-presentats: punts d'open = 0 (de moment)
    for i, phase in enumerate(phases):
        later_known: set[str] = set()
        for j in range(i + 1, len(phases)):
            later_known.update(phase_stats[j].keys())
        if phase.ref.kind == "group" and _fondaria_fase(phase.ref.label) == 0:
            later_known |= getattr(state, "quadre_oficial", frozenset())
        advancers = _confirmed_advancers(phase, later_known)
        if phase.ref.kind == "group":
            # NOMÉS eliminats CONFIRMATS: cal que el grup estigui TANCAT (places
            # decidides). Així no llistem jugadors de grups encara pendents.
            closed_players: set[str] = set()
            played_count: dict[str, int] = {}
            for g in phase.groups:
                if _group_closed(g):
                    closed_players.update(s.player_name for s in g.standings)
                for m in g.matches:
                    if not m.is_played:
                        continue
                    for nm in (m.player_a, m.player_b):
                        if nm:
                            played_count[nm] = played_count.get(nm, 0) + 1

            # No-presentat: jugador d'un grup tancat que no ha jugat cap partida.
            def _noshow(n: str) -> bool:
                return n in closed_players and played_count.get(n, 0) == 0

            position_lookup = _phase_position_in_group_lookup(phase)
            if later_known:
                # La ronda següent ja està sortejada → els avançats són definitius.
                # Eliminats = jugadors de grups tancats que no avancen ni hi apareixen.
                elim = [
                    n
                    for n in phase_stats[i]
                    if n in closed_players and n not in advancers and n not in later_known
                ]
            elif _hi_passen_segons(phase.ref.label, state):
                # Fase FRONTERA de la qual passen també els millors 2ns (la fase de
                # grups més fonda; a Sant Adrià 2026 hi va passar el 2n del grup AH), i
                # quants no se sap fins al sorteig. Només els 3rs i següents són fora
                # segur. De les fases de dalt només passen els 1rs.
                elim = [
                    n
                    for n in phase_stats[i]
                    if n in closed_players
                    and n not in advancers
                    and position_lookup.get(n, 999) >= 3
                ]
            else:
                # Fase FRONTERA (KO encara no sortejat): TOTS els no-avançats d'un
                # grup TANCAT estan eliminats. A la darrera fase de grups només
                # avancen els 1rs (els altres llocs del KO els ocupen reservats), de
                # manera que 2ns i 3rs queden tots fora. `advancers` aquí són els 1rs.
                elim = [n for n in phase_stats[i] if n in closed_players and n not in advancers]
            if _fondaria_fase(phase.ref.label) == 0:
                vius = _segons_encara_vius(phase, segons_previa, later_known)
                elim = [n for n in elim if n not in vius]
            punts_lookup = _phase_punts_lookup(phase)
            # Ordena: els NO-PRESENTATS van SEMPRE al final del seu tram (0 punts,
            # mantenen plaça però darrers); després per posició al grup, punts i
            # mitjana (criteri de l'usuari).
            elim.sort(
                key=lambda n: (
                    1 if _noshow(n) else 0,
                    position_lookup.get(n, 999),
                    -punts_lookup.get(n, 0),
                    -phase_stats[i][n][0],
                    -phase_stats[i][n][1],
                    n,
                )
            )
            noshow_names.update(n for n in elim if _noshow(n))
        else:
            # No-presentats del KO: mateixa regla que als grups —mantenen la
            # plaça però es queden sense punts d'open— i sempre al final del tram.
            ko_noshow = {a for a in (_walkover_absentee(m) for m in phase.ko_matches) if a}
            elim = [n for n in phase_stats[i] if n not in advancers and n not in later_known]
            elim.sort(
                key=lambda n: (
                    1 if n in ko_noshow else 0,
                    -phase_stats[i][n][0],
                    -phase_stats[i][n][1],
                    n,
                )
            )
            noshow_names.update(n for n in elim if n in ko_noshow)
        eliminated_per_phase.append(elim)

    rows: list[OpenClassificationRow] = []

    # KO bands keep their structural depth-based positions: a final loser
    # is always 2nd, semis losers 3-4, quarts 5-8, vuitens 9-16, setzens
    # 17-32, regardless of how many group phases came before.
    for i, phase in enumerate(phases):
        if phase.ref.kind != "ko":
            continue
        # Els llocs de dalt són dels qui guanyen aquesta ronda: tants com
        # partides té (setzens → 16, i els eliminats van del 17 al 32). Abans es
        # mirava la capacitat de la fase següent i, si la FCB encara no l'havia
        # llistada, els eliminats de setzens sortien a partir del 2n lloc.
        n_above = max(1, _phase_capacity(phase) // 2)
        for rank, name in enumerate(eliminated_per_phase[i], start=1):
            mg, sm, club = phase_stats[i][name]
            if not club:
                club = club_by_player.get(name, "")
            position = n_above + rank
            # No-presentat: 0 punts, com als grups (manté la plaça, sense punts).
            pts = 0 if name in noshow_names else points_for_position(position)
            rows.append(
                OpenClassificationRow(
                    position=position,
                    player_name=name,
                    club=club,
                    round_label=phase.ref.label,
                    mitjana=mg,
                    serie_major=sm,
                    open_points=pts,
                )
            )

    # Trams de GRUP, sota el KO. El primer lloc de cada tram = posicions ja ocupades
    # (KO + trams de grup més profunds) + 1. S'ADAPTA A LA MODALITAT: el KO de 3
    # bandes entra a SETZENS (32 jugadors) i el de QUADRE a VUITENS (16), de manera
    # que la prèvia comença a 33 o a 17 respectivament.
    group_idxs = [k for k, p in enumerate(phases) if p.ref.kind == "group"]
    ko_idxs = [k for k, p in enumerate(phases) if p.ref.kind == "ko"]
    deepest_group = max(group_idxs) if group_idxs else None
    if ko_idxs:
        ko_size = _phase_capacity(phases[min(ko_idxs)])  # capacitat del primer KO
    elif deepest_group is not None:
        # Frontera (KO no sortejat): 1rs de cada grup + igual nombre de reservats.
        ko_size = 2 * len(phases[deepest_group].groups)
    else:
        ko_size = 1
    running = ko_size  # llocs 1..ko_size ocupats pel quadre KO
    for i in range(len(phases) - 1, -1, -1):
        phase = phases[i]
        if phase.ref.kind != "group":
            continue
        band = running + 1
        if i == deepest_group and normalitza(phase.ref.label).startswith("pre-"):
            # La fase de grups més avançada és una pre-prèvia: la prèvia encara no
            # és publicada i ocupa els llocs que hi ha entre el KO i aquesta fase.
            # Sense això els eliminats de la pre-prèvia sortien a partir del 33, el
            # tram de la prèvia (Sant Adrià 2026-11-28).
            band = max(band, _group_band_start(phase.ref.label) or band)
        # Els classificats d'una fase TANCADA (tots els grups decidits) són
        # DEFINITIUS; si encara hi ha grups oberts, la posició és provisional.
        phase_closed = bool(phase.groups) and all(_group_closed(g) for g in phase.groups)
        pos = band
        for name in eliminated_per_phase[i]:
            mg, sm, club = phase_stats[i][name]
            if not club:
                club = club_by_player.get(name, "")
            # No-presentat: 0 punts (de moment; el reglament en preveu possible -20).
            pts = 0 if name in noshow_names else points_for_position(pos)
            rows.append(
                OpenClassificationRow(
                    position=pos,
                    player_name=name,
                    club=club,
                    round_label=phase.ref.label,
                    mitjana=mg,
                    serie_major=sm,
                    open_points=pts,
                    is_provisional_position=not phase_closed,
                )
            )
            pos += 1
        # Avança pel TOTAL d'eliminats de la fase (no només els confirmats fins ara),
        # perquè el tram de la fase superior quedi ben col·locat. Avançats: a la
        # darrera fase de grups només els 1rs (els altres llocs del KO són reservats);
        # a les fases anteriors, els que apareixen en fases posteriors.
        if i == deepest_group:
            advancers_total = len(phase.groups) + (
                segons_previa if _fondaria_fase(phase.ref.label) == 0 else 0
            )
        else:
            later: set[str] = set()
            for j in range(i + 1, len(phases)):
                later |= set(phase_stats[j].keys())
            advancers_total = len(set(phase_stats[i].keys()) & later)
        elim_total = max(len(phase_stats[i]) - advancers_total, len(eliminated_per_phase[i]))
        running = band - 1 + elim_total

    # Final-phase head: position 1 (and 2) get filled by, in priority order:
    #   1. Champion if the final has been played.
    #   2. Confirmed semi-winners going to the final (1 or 2 of them) marked
    #      as provisional. This covers the in-progress case where the final
    #      pairing isn't fully known yet but at least one finalist is.
    last = phases[-1]
    if last.ref.kind == "ko" and last.ref.label.upper() == "FINAL":
        if last.ko_matches and _is_decided(last.ko_matches[0]):
            fm = last.ko_matches[0]
            winner_name = _ko_winner(fm)
            if winner_name:
                if fm.entrades:
                    won_by_a = winner_name == fm.player_a
                    car = fm.caramboles_a if won_by_a else fm.caramboles_b
                    sm_w = fm.serie_major_a if won_by_a else fm.serie_major_b
                    mg_w = car / fm.entrades
                else:
                    mg_w = 0.0
                    sm_w = 0
                rows.append(
                    OpenClassificationRow(
                        position=1,
                        player_name=winner_name,
                        club=club_by_player.get(winner_name, ""),
                        round_label="CAMPIÓ",
                        mitjana=mg_w,
                        serie_major=sm_w,
                        open_points=points_for_position(1),
                    )
                )

    # --- Jugadors encara VIUS (capçalera provisional del quadre) --------------
    # Tots els qui han entrat al quadre KO i encara NO han estat eliminats ocupen,
    # PROVISIONALMENT, els llocs de dalt (1..K) fins que la federació publiqui la
    # classificació definitiva. Per petició de l'usuari l'ordre del bloc és:
    #   • PRIMER els RESERVATS (caps de sèrie que no juguen la prèvia), pel
    #     RÀNQUING INICIAL d'opens → ocupen els 16 primers llocs;
    #   • DESPRÉS els classificats de la prèvia, per l'ORDRE DE CLASSIFICACIÓ a la
    #     següent fase (1rs abans que 2ns; després punts/mitjana) → llocs 17..32.
    # Substitueix l'antiga capçalera que només col·locava els finalistes coneguts.
    # També abans que la federació publiqui el quadre, si la fase de grups més
    # avançada ja és la prèvia (la frontera del KO): a Sant Adrià, amb la prèvia
    # jugada i els setzens encara sense penjar, els 32 que hi entren no sortien a
    # la classificació i el rànquing calculat els hi donava 0 punts. Amb una
    # pre-prèvia com a fase més avançada, no: la prèvia té els seus propis caps
    # de sèrie i el quadre encara és lluny.
    frontera_ko = deepest_group is not None and not normalitza(
        phases[deepest_group].ref.label
    ).startswith("pre-")
    if ko_idxs or frontera_ko:
        rows.extend(
            _alive_classification_rows(
                phases=phases,
                group_idxs=group_idxs,
                phase_stats=phase_stats,
                club_by_player=club_by_player,
                ko_size=ko_size,
                placed_names={_norm_name(r.player_name) for r in rows},
                used_positions={r.position for r in rows},
                seeding=getattr(state, "seeding", None) or {},
                reservats=getattr(state, "reservats", ()) or (),
                # Sense quadre, els llocs de dalt són dels caps de sèrie, encara que
                # la federació no els hagi llistats: un per cada classificat.
                reservat_slots=0 if ko_idxs else ko_size - len(phases[deepest_group].groups),
            )
        )

    # Totals de TOT l'open per jugador (PJ/caramboles/entrades/millor sèrie). La
    # `mitjana` de cada fila és la de la RONDA on ha caigut —és el criteri d'ordre
    # dins del tram i s'ha de mantenir—, però la classificació final de la
    # federació dóna la mitjana del TORNEIG, totes les partides sumades. Els dos
    # valors conviuen: l'ordre no canvia i el payload pot publicar el del torneig.
    totals = _tournament_totals(phases)
    rows = [
        replace(
            r,
            partides=totals.get(r.player_name, (0, 0, 0, 0))[0],
            caramboles=totals.get(r.player_name, (0, 0, 0, 0))[1],
            entrades=totals.get(r.player_name, (0, 0, 0, 0))[2],
            serie_major_open=totals.get(r.player_name, (0, 0, 0, 0))[3],
        )
        for r in rows
    ]
    rows.sort(key=lambda r: r.position)
    return tuple(rows)


def _tournament_totals(
    phases: list[PhaseDetail],
) -> dict[str, tuple[int, int, int, int]]:
    """`{jugador → (PJ, caramboles, entrades, millor sèrie)}` de TOT l'open.

    Suma les partides JUGADES de totes les fases, grups i KO. Les guanyades per
    incompareixença no hi compten: no s'han jugat i no tenen ni caramboles ni
    entrades (comptar-les rebaixaria la mitjana de qui ha passat sense jugar)."""
    out: dict[str, list[int]] = {}

    def add(name: str, car: int, ent: int, sm: int) -> None:
        if not name or not ent:
            return
        x = out.setdefault(name, [0, 0, 0, 0])
        x[0] += 1
        x[1] += int(car or 0)
        x[2] += int(ent or 0)
        x[3] = max(x[3], int(sm or 0))

    for ph in phases:
        matches = [m for g in ph.groups for m in g.matches] + list(ph.ko_matches)
        for m in matches:
            if not m.is_played:
                continue
            add(m.player_a, m.caramboles_a, m.entrades or 0, m.serie_major_a)
            add(m.player_b, m.caramboles_b, m.entrades or 0, m.serie_major_b)
    return {k: (v[0], v[1], v[2], v[3]) for k, v in out.items()}


def _nom_tou(name: str) -> str:
    """Clau tolerant d'un nom: primer cognom i primer nom, sense accents."""
    base = "".join(
        c for c in unicodedata.normalize("NFD", _norm_name(name)) if unicodedata.category(c) != "Mn"
    )
    cognoms, _, nom = base.partition(",")
    primer = (cognoms.split() or [""])[0]
    return f"{primer}|{(nom.split() or [''])[0]}"


def _alive_classification_rows(
    *,
    phases: list[PhaseDetail],
    group_idxs: list[int],
    phase_stats: list[dict[str, tuple[float, int, str]]],
    club_by_player: dict[str, str],
    ko_size: int,
    placed_names: set[str],
    used_positions: set[int],
    seeding: dict[str, int],
    reservats: tuple[GroupStanding, ...] = (),
    reservat_slots: int = 0,
) -> list[OpenClassificationRow]:
    """Files provisionals dels jugadors encara VIUS (vegeu el bloc que crida).

    Viu = ha entrat al quadre KO (cap de sèrie RESERVAT, classificat d'una fase de
    grups, o present en una ronda KO) i encara no té lloc assignat (ni eliminat ni
    campió). Els RESERVATS van primer, ordenats pel `seeding` (rànquing d'opens);
    després els classificats de la prèvia, per l'ordre de classificació a la
    següent fase. Tot marcat `is_provisional_position`."""
    from ..reglament.puntuacio import points_for_position

    BIG = 10**9

    # Caps de sèrie reservats: nom + club (no juguen la prèvia → mitjana/SM 0).
    reservat_info: dict[str, tuple[str, str]] = {}
    for s in reservats:
        if s.player_name:
            reservat_info.setdefault(_norm_name(s.player_name), (s.player_name, s.club))
    reservat_norms = set(reservat_info)

    # Estadístiques (mitjana, SM, club) de la fase més profunda on apareix cadascú.
    latest_stats: dict[str, tuple[float, int, str]] = {}
    for ps in phase_stats:
        for nm, val in ps.items():
            latest_stats[_norm_name(nm)] = val
    club_by_norm = {_norm_name(k): v for k, v in club_by_player.items()}

    # Ordre de classificació a la següent fase, de la fase de grups més profunda
    # que en tingui: clau menor = millor (1rs abans que 2ns; després punts/mitjana).
    qual_key: dict[str, tuple[int, int, float]] = {}
    for gi in reversed(group_idxs):
        if phases[gi].provisional_qualifiers:
            for q in phases[gi].provisional_qualifiers:
                qual_key[_norm_name(q.player_name)] = (q.position_in_group, -q.punts, -q.mitjana)
            break

    # Pool del quadre KO: reservats + classificats de grups + noms a una ronda KO.
    alive: dict[str, str] = {}  # norm → nom a mostrar
    for norm, (name, _club) in reservat_info.items():
        alive[norm] = name
    for gi in group_idxs:
        for q in phases[gi].provisional_qualifiers:
            if q.player_name:
                alive.setdefault(_norm_name(q.player_name), q.player_name)
    for phase in phases:
        if phase.ref.kind != "ko":
            continue
        for m in (*phase.ko_matches, *phase.provisional_matches):
            for nm in (m.player_a, m.player_b):
                if nm:
                    alive.setdefault(_norm_name(nm), nm)
        for p in phase.provisional_players:
            if p.name:
                alive.setdefault(_norm_name(p.name), p.name)
    # Treu els que ja tenen lloc (eliminats confirmats o campió).
    alive = {k: v for k, v in alive.items() if k not in placed_names}
    # La FCB no escriu igual el nom a totes les llistes («GARCÍA ALARCÓN» i
    # «GARCIA ALARCÓN», «HERNÁNDEZ HDEZ» i «HERNÁNDEZ HERNÁNDEZ»): el mateix
    # jugador sortia dues vegades, o viu i eliminat alhora. Es comparen també
    # sense accents, pel primer cognom i el primer nom.
    placed_soft = {_nom_tou(n) for n in placed_names}
    ko_names = {
        _norm_name(nm)
        for ph in phases
        if ph.ref.kind == "ko"
        for m in ph.ko_matches
        for nm in (m.player_a, m.player_b)
        if nm
    }
    per_soft: dict[str, str] = {}
    # Els noms del quadre oficial manen sobre les altres llistes.
    for k in sorted(alive, key=lambda k: (k not in ko_names, k)):
        soft = _nom_tou(k)
        if soft in placed_soft or soft in per_soft:
            continue
        per_soft[soft] = k
    alive = {k: alive[k] for k in per_soft.values()}
    if not alive:
        return []

    def _qkey(norm: str) -> tuple[int, int, float, str]:
        pg, npunts, nmitj = qual_key.get(norm, (9, 0, 0.0))
        return (pg, npunts, nmitj, alive[norm])

    # Qui ja ha guanyat una ronda K.O. va al davant: com més avançada la ronda,
    # més amunt, i dins la ronda per la mitjana que hi ha fet (és l'ordre amb què
    # la FCB col·loca els classificats a la ronda següent). Els guanyadors de
    # setzens ocupen així els llocs 1-16; els eliminats, del 17 al 32.
    ko_rank: dict[str, tuple[int, float, int, str]] = {}
    for k, phase in enumerate(phases):
        if phase.ref.kind != "ko":
            continue
        for m in phase.ko_matches:
            w = _ko_winner(m)
            if not w:
                continue
            mg, sm, _club = phase_stats[k].get(w, (0.0, 0, ""))
            ko_rank[_norm_name(w)] = (-k, -mg, -sm, w)
    ko_alive = sorted((k for k in alive if k in ko_rank), key=lambda k: ko_rank[k])

    # RESERVATS primer (per seeding); després la resta (per ordre de classificació).
    res_alive = sorted(
        (k for k in alive if k in reservat_norms and k not in ko_rank),
        key=lambda k: (seeding.get(k, BIG), alive[k]),
    )
    oth_alive = sorted(
        (k for k in alive if k not in reservat_norms and k not in ko_rank), key=_qkey
    )
    free = [p for p in range(1, ko_size + 1) if p not in used_positions]
    # Llocs dels caps de sèrie que encara no coneixem: es deixen buits perquè els
    # classificats de la prèvia no hi pugin (Sant Adrià: sense la llista de
    # reservats, els 1rs de grup sortien del 1r al 16è amb punts de campió).
    buits = max(0, reservat_slots - len(res_alive))
    n_ko = len(ko_alive)
    free = free[: n_ko + len(res_alive)] + free[n_ko + len(res_alive) + buits :]
    ordered = ko_alive + res_alive + oth_alive
    out: list[OpenClassificationRow] = []
    for norm, pos in zip(ordered, free):
        name = alive[norm]
        if norm in reservat_info and norm not in ko_rank:
            mg, sm, club = 0.0, 0, reservat_info[norm][1]
        else:
            mg, sm, club = latest_stats.get(norm, (0.0, 0, ""))
            if not club:
                club = club_by_norm.get(norm, "")
        out.append(
            OpenClassificationRow(
                position=pos,
                player_name=name,
                club=club,
                round_label="EN JOC",
                mitjana=mg,
                serie_major=sm,
                open_points=points_for_position(pos),
                is_provisional_position=True,
            )
        )
    return out


_PDF_MATCH_LINE_A = re.compile(
    r"^Billar\s+(\d+)\s+#+\s+(\S+)\s+(.+?)\s*$",
    re.IGNORECASE,
)
# La «h.» de l'hora no hi és sempre: als setzens de Llinars (2026), 6 partides de 16
# deien només «9:30» i es perdien.
_PDF_MATCH_LINE_B = re.compile(
    r"^(\d{1,2}:\d{2})\s*(?:h\.?)?\s+#+\s+(\S+)\s+(.+?)\s*$",
    re.IGNORECASE,
)


def _desdobla(linia: str) -> str:
    """Desfà una línia que el PDF ha escrit amb cada caràcter repetit.

    Les lletres en negreta d'alguns quadres surten dues vegades a l'extreure'n el
    text («BBiillllaarr 33 ########## 33 HHEERRNNÁÁNNDDEEZZ»). Només es toca la línia
    si la primera paraula ja ho és, perquè un «11» de debò no es faci «1».
    """
    paraules = linia.split()

    def doble(w: str) -> bool:
        return (
            len(w) >= 2 and len(w) % 2 == 0 and all(w[i] == w[i + 1] for i in range(0, len(w), 2))
        )

    if not paraules or not doble(paraules[0]):
        return linia
    return " ".join(w[::2] if doble(w) else w for w in paraules)


def parse_ko_pdf_slots(pdf_bytes: bytes) -> list[dict]:
    """Llegeix el PDF d'una ronda KO amb el billar i l'hora de cada partida.

    Cada partida ocupa dues línies:

        Billar 8 ##### 16 GARCIA ALARCÓN, RICARDO
        10:00 h. ##### 1-P MAS CANADELL, JOSEP Mª

    Torna ``[{player_a, player_b, billar, time}]`` en l'ordre del PDF.
    """
    import io

    import pdfplumber

    slots: list[dict] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            raw = page.extract_text() or ""
            lines = [_desdobla(ln.strip()) for ln in raw.splitlines() if ln.strip()]
            i = 0
            while i < len(lines) - 1:
                m_a = _PDF_MATCH_LINE_A.match(lines[i])
                m_b = _PDF_MATCH_LINE_B.match(lines[i + 1]) if m_a else None
                if m_a and m_b:
                    hh, mm = m_b.group(1).split(":")
                    slots.append(
                        {
                            "player_a": _nom_pdf_ko(m_a.group(3)),
                            "player_b": _nom_pdf_ko(m_b.group(3)),
                            "billar": int(m_a.group(1)),
                            "time": f"{int(hh):02d}:{mm}",
                            "seed_a": m_a.group(2),
                            "seed_b": m_b.group(2),
                        }
                    )
                    i += 2
                else:
                    i += 1
    return slots


def _nom_pdf_ko(text: str) -> str:
    # «MARTÍNEZ AVILÉS, SERGIO 2»: si la partida ja té marcador, el PDF hi
    # enganxa les boles al final.
    nom = re.sub(r"(\s+\d+)+\s*$", "", text.strip())
    return nom.rstrip(",").strip()


def parse_ko_pdf(pdf_bytes: bytes) -> tuple[MatchResult, ...]:
    """Parse an Opens KO-round PDF (SETZENS, VUITENS, …) into matches.

    FCB publishes the bracket as a PDF some time before match day. Vegeu
    `parse_ko_pdf_slots`; aquí només calen els dos noms de cada partida.
    """
    return tuple(
        MatchResult(
            player_a=s["player_a"],
            player_b=s["player_b"],
            punts_a=0,
            punts_b=0,
            caramboles_a=0,
            caramboles_b=0,
            serie_major_a=0,
            serie_major_b=0,
            entrades=None,
            arbitre=None,
        )
        for s in parse_ko_pdf_slots(pdf_bytes)
    )


# Terms that signal a NARROWER round label and must be absent from the title
# for a looser round to match. Example: "SETZENS DE FINAL" contains "FINAL",
# so when we're looking for the final round we must exclude setzens/vuitens/etc.
_ROUND_EXCLUSIONS: dict[str, tuple[str, ...]] = {
    "FINAL": ("SETZENS", "VUITENS", "QUARTS", "SEMIFINALS", "DE FINAL"),
    "SEMIFINALS": ("SETZENS", "VUITENS", "QUARTS"),
    "QUARTS": ("SETZENS", "VUITENS"),
    "VUITENS": ("SETZENS",),
}


def _find_ko_doc_for_round(
    docs: Iterable[DocEntry],
    aliases: set[str] | None,
    round_label: str,
) -> int | None:
    """Return the doc id of a published KO-round PDF for this Open.

    Title conventions seen on FCB:
        "SETZENS DE FINAL <OPEN NAME>"
        "VUITENS DE FINAL <OPEN NAME>"
        "QUARTS DE FINAL <OPEN NAME>"
        "SEMIFINALS <OPEN NAME>"
        "FINAL <OPEN NAME>"

    Because narrower round labels include the token "FINAL", matching must
    exclude narrower labels when looking for a looser one.
    """
    label_upper = round_label.upper()
    exclusions = _ROUND_EXCLUSIONS.get(label_upper, ())
    # `aliases=None`: els documents ja venen triats per a l'open
    # (`filter_docs_for_division`) i només cal trobar-hi la ronda.
    alias_upper = None if aliases is None else {a.upper() for a in aliases if a}
    for d in docs:
        title_upper = d.title.upper()
        if label_upper not in title_upper:
            continue
        if any(excl in title_upper for excl in exclusions):
            continue
        if "FEMENI" in title_upper:
            continue
        if alias_upper is not None and not any(a in title_upper for a in alias_upper):
            continue
        return d.doc_id
    return None


def _dedupe_ko_matches(matches: tuple[MatchResult, ...]) -> tuple[MatchResult, ...]:
    """Drop duplicate KO pairings. FCB occasionally enters the same match
    twice (mirrored A/B, e.g. once per arbitre), which would otherwise yield
    duplicate winners and a garbled next round. In a single-elimination round
    each player plays at most once, so any repeated unordered {A, B} pairing is
    a duplicate: keep the first occurrence, upgrading to a decided row (jugada
    o per incompareixença) if the first copy was still undecided."""
    best: dict[frozenset[str], MatchResult] = {}
    order: list[frozenset[str]] = []
    for m in matches:
        if not m.player_a or not m.player_b:
            continue
        key = frozenset({_norm_name(m.player_a), _norm_name(m.player_b)})
        prev = best.get(key)
        if prev is None:
            best[key] = m
            order.append(key)
        elif _is_decided(m) and not _is_decided(prev):
            best[key] = m
    return tuple(best[k] for k in order)


def parse_ko_page(html: str) -> tuple[MatchResult, ...]:
    """Parse a KO round page: the pairings of the round, played or not.

    La pàgina porta dues taules: les partides i la «classificació de
    l'eliminatòria», amb els punts de cada jugador. D'aquesta segona en surt
    qui ha guanyat quan les caramboles no ho diuen: un empat desfet als penals
    o una incompareixença. Torna () si la ronda encara no té emparellaments.
    """
    if not taules_amb(html, "Local", "Visitant", "Entrades"):
        raise EstructuraInesperada("eliminatòria: no hi ha la taula de partides")
    punts = {
        _norm_name(r.jugador_nom): r.punts
        for r in _portal.parse_individuals_grup_classificacio(html)
        if r.punts is not None
    }
    return _dedupe_ko_matches(_resultats(_portal.parse_individuals_partides(html), punts))


def _attach_ko_provisional_players(
    phases: list[PhaseDetail],
    reservats: tuple[GroupStanding, ...],
    seeding: dict[str, int],
) -> list[PhaseDetail]:
    """Deriva els quadres KO PROVISIONALS quan la FCB encara no els ha penjat —
    inclosa la publicació PARCIAL (uns emparellaments llistats, d'altres no). Per
    cada ronda KO:
      • calcula el pool d'avançats esperat (guanyadors de grup + RESERVATS al primer
        KO; guanyadors de la ronda anterior després);
      • en fa la PIRÀMIDE SENCERA (1-vs-N, 2-vs-(N-1), …) sobre tot el pool;
      • en descarta els emparellaments que toquen jugadors que la FCB ja ha
        emparellat a `ko_matches` oficials.
    La piràmide es fa sobre el pool COMPLET i no sobre "els que queden": el quadre
    és 1-N sobre els N sembrats, i tornar-lo a fer amb els sobrants desplaça tots
    els emparellaments (el 2026-07-25, als setzens de Mataró, donava PASTOR(16)
    contra el 21è quan el quadre real era PASTOR(16)-MAS(17)).
    Si la FCB ha emparellat algú fora de la piràmide, la seva parella teòrica queda
    orfe: els orfes es tornen a emparellar entre ells, mantenint l'ordre de sembra.
    `provisional_matches` només conté els emparellaments que falten, perquè la UI els
    pinti al costat dels oficials amb marca "calculat". Idempotent: recalculable amb
    un `reservats` ampliat (p.ex. completant els que la FCB encara no ha llistat)."""
    final = list(phases)
    last_group_idx = next(
        (i for i in range(len(final) - 1, -1, -1) if final[i].ref.kind == "group"),
        None,
    )
    if last_group_idx is None:
        return final
    for i in range(last_group_idx + 1, len(final)):
        d = final[i]
        if d.ref.kind != "ko":
            continue

        # Primer KO: pool sembrat reservats(rànquing) + classificats(classif.),
        # perquè la piràmide doni l'aparellament 1-N, 2-(N-1), … demanat (caps
        # de sèrie contra els pitjors classificats). La resta de rondes: guanyadors
        # de la ronda anterior.
        if i == last_group_idx + 1:
            advancing = _seeded_first_ko_pool(final[last_group_idx], reservats, seeding)
        else:
            advancing = compute_advancing_players(final, i, last_group_idx)
        # Normalitzats: la FCB no sempre escriu igual el nom a la K.O. i a la
        # prèvia («CORPAS NATOLI,FERNANDO»), i un emparellat de debò sortia com a
        # sense partida. També sense accents i amb les abreviatures desplegades:
        # els caps de sèrie surten del PDF del rànquing inicial, que escriu
        # «HERNÁNDEZ HDEZ, FRANCESC» i «GARCIA ALARCÓN», i el quadre oficial
        # «HERNÁNDEZ HERNÁNDEZ» i «GARCÍA»; el càlcul els emparellava entre ells
        # (setzens de Sant Adrià, 2026-12-08).
        paired: set[str] = set()
        for m in d.ko_matches:
            if m.player_a:
                paired.add(normalize_for_matching(m.player_a))
            if m.player_b:
                paired.add(normalize_for_matching(m.player_b))

        def _free(n: str) -> bool:
            return normalize_for_matching(n) not in paired

        # Only form pairings when the full expected pool is known;
        # for partial pools we keep `advancing` (so the UI shows the
        # already-qualified players) but skip pairing.
        expected_n_matches = _KO_LABEL_TO_MATCHES.get(d.ref.label.upper())
        expected_pool_size = expected_n_matches * 2 if expected_n_matches else None
        pool_complete = expected_pool_size is None or len(advancing) >= expected_pool_size
        if advancing and pool_complete:
            names = [p.name for p in advancing]
            prov = tuple(m for m in _pair_pyramid(names) if _free(m.player_a) and _free(m.player_b))
            covered = {n for m in prov for n in (m.player_a, m.player_b)}
            orphans = [n for n in names if _free(n) and n not in covered]
            prov = prov + _pair_pyramid(orphans)
        else:
            prov = ()

        if prov or advancing:
            final[i] = PhaseDetail(
                ref=d.ref,
                groups=d.groups,
                ko_matches=d.ko_matches,
                provisional_qualifiers=d.provisional_qualifiers,
                provisional_matches=prov,
                provisional_players=advancing,
            )
    return final


def augment_state_reservats(state: "OpenLiveState", extra: list[GroupStanding]) -> None:
    """Afegeix caps de sèrie RESERVATS extres a l'estat en viu i recalcula el pool
    del primer KO, in-place. Pensat per COMPLETAR els reservats que la federació
    encara no ha llistat al grup "RESERVATS" en viu (sovint en falta algun fins que
    penja el sorteig del primer KO) a partir de la projecció (RÀNQUING INICIAL).

    No afegeix res si `extra` és buit. Els noms extres es normalitzen amb l'espai
    després de la coma perquè casin amb el `seeding` (rànquing d'Opens) i el reservat
    quedi ben ordenat entre els altres caps de sèrie."""
    if not extra:
        return
    state.reservats = tuple(state.reservats) + tuple(extra)
    state.phases = _attach_ko_provisional_players(
        state.phases, state.reservats, state.seeding or {}
    )


# --------------------------------------------------------------------------- #
# Orchestrator
# --------------------------------------------------------------------------- #


def fetch_live_state(
    division_id: int,
    *,
    force: bool = False,
    rank_by_name: dict[str, int] | None = None,
) -> OpenLiveState:
    """Fetch the complete live state of an ongoing Open.

    Args:
        division_id: FCB division id, e.g. 206 for Sants.
        force: bypass the HTTP cache for every page.
        rank_by_name: optional `{normalised name → Opens-ranking position}`
            (1 = top). When provided, the players of every NOT-yet-played group
            are ordered by that ranking (advancers from a previous phase always
            last; see `_seed_unplayed_groups`). When omitted, the federation's
            draw order is kept and only advancers are pushed to the end.

    Returns:
        OpenLiveState with phases fully populated. KO rounds that haven't
        been played yet will have empty ko_matches.

    Raises:
        EstructuraInesperada: alguna pàgina no té la forma esperada. Un open
            sense sorteig torna un estat sense fases, no una excepció.
    """
    # 1) Landing page → name + phase_id
    div_html = fetch(division_url(division_id), force=force)
    structure = parse_division_page(div_html, division_id)
    if structure.phase_id is None:
        return OpenLiveState(structure=structure, phases=[])

    # 2) Fases page → list of phase refs
    fases_url = f"{BASE}/individuals/fases/{division_id}/{structure.phase_id}"
    fases_html = fetch(fases_url, force=force)
    phase_refs = parse_fases_page(fases_html)
    structure_full = OpenStructure(
        division_id=division_id,
        name=structure.name,
        phase_id=structure.phase_id,
        phases=phase_refs,
    )

    # 3) For each phase ref, fetch details. Use a short TTL for the match-
    #    level pages (group standings, KO pairings) since those change as
    #    matches are played. The phase list itself is stable during a day.
    # KO rounds have TWO potential sources: the /partides-eliminatories HTML
    # and a published PDF bracket (available days before match day). We prefer
    # HTML; fall back to PDF.
    ko_docs_cache: tuple[DocEntry, ...] | None = None
    details: list[PhaseDetail] = []
    reservats_standings: tuple[GroupStanding, ...] = ()
    for ref in phase_refs:
        if ref.kind == "group":
            grups_html = fetch(ref.url, force=force)
            group_stubs = parse_grups_page(grups_html)
            groups: list[Group] = []
            for stub in group_stubs:
                group_html = fetch(stub.url, force=force, cache_ttl_s=LIVE_TTL_S)
                group = parse_group_page(
                    group_html,
                    label=stub.label,
                    url=stub.url,
                    venue=stub.venue,
                    date=stub.date or ref.date,
                    membres=stub.standings,
                )
                if group.label.upper() == "RESERVATS":
                    # Caps de sèrie: es guarden a part. NO entren als grups
                    # regulars perquè no contin com a jugadors de la prèvia
                    # (afectaria el càlcul de trams d'eliminats de la classif.).
                    if group.standings:
                        reservats_standings = group.standings
                    continue
                groups.append(group)
            details.append(PhaseDetail(ref=ref, groups=tuple(groups)))
        else:  # ko
            ko_html = fetch(ref.url, force=force, cache_ttl_s=LIVE_TTL_S)
            matches = parse_ko_page(ko_html)
            if not matches:
                # Try to find and parse a published PDF bracket for this round.
                # Docs list is fetched once and reused across all KO rounds.
                if ko_docs_cache is None:
                    try:
                        ko_docs_cache = fetch_opens_docs(force=force)
                    except Exception:  # noqa: BLE001
                        ko_docs_cache = ()
                # Els documents d'AQUEST open, i d'entre ells el de la ronda.
                open_docs = filter_docs_for_division(ko_docs_cache, division_id, structure.name)
                doc_id = _find_ko_doc_for_round(open_docs, None, ref.label)
                if doc_id is not None:
                    try:
                        pdf_bytes, _ = fetch_doc_pdf(doc_id, force=force)
                        matches = parse_ko_pdf(pdf_bytes)
                    except Exception:  # noqa: BLE001
                        matches = ()
            details.append(PhaseDetail(ref=ref, ko_matches=matches))

    # Resultats apuntats a mà (correccions/opens_partides.csv) de partides que el
    # portal encara té sense resultat.
    from ..correccions_opens import aplica as aplica_correccions

    aplica_correccions(division_id, details)

    # El rànquing d'Opens i les pàgines de l'open no sempre escriuen igual el
    # mateix jugador. S'hi afegeixen els noms de l'open que no hi casen exactes.
    if rank_by_name:
        noms_open = set(_phase_player_names_all(details))
        noms_open.update(_norm_name(s.player_name) for s in reservats_standings)
        rank_by_name = _concilia_noms_ranquing(rank_by_name, noms_open)

    # 4) Second pass: compute provisional qualifiers per group phase.
    #    Rule (per the user): the 1st of every regular group advances, plus
    #    the best runners-up needed to fill the next round's groups. We read
    #    that seat count straight from the next round's published draw — the
    #    players of this phase that already appear in the next phase ARE the
    #    advancers (group winners + best 2nds). When the next round isn't
    #    drawn yet we only surface the sure qualifiers (the group winners).
    enriched: list[PhaseDetail] = []
    earlier_names: frozenset[str] = frozenset()  # jugadors de fases anteriors
    for i, d in enumerate(details):
        if d.ref.kind != "group":
            enriched.append(d)
            earlier_names = earlier_names | _phase_player_names(d)
            continue
        # The next round's published draw tells us who advanced from this
        # phase: all group winners + the best 2nds the federation placed
        # there to fill the next round's groups.
        next_names = _phase_player_names(details[i + 1]) if i + 1 < len(details) else None
        # Ordre de sorteig dels grups encara no jugats: per rànquing d'Opens
        # (si el tenim) i amb els advancers de fase anterior sempre al final (3r
        # en grups de 3). Els classificats surten de la taula ja refeta: la del
        # portal no compta les partides «Pendent» i hi deixa el primer del sorteig.
        # Si la federació s'equivoca a la taula, es corregeix amb els marcadors fins
        # que sortegi la ronda següent: llavors mana qui hi hagi posat.
        groups = _seed_unplayed_groups(
            d.groups, earlier_names, rank_by_name, corregeix_taula=not next_names
        )
        qualifiers = compute_provisional_qualifiers(replace(d, groups=groups), next_names)
        enriched.append(
            PhaseDetail(
                ref=d.ref,
                groups=groups,
                ko_matches=d.ko_matches,
                provisional_qualifiers=qualifiers,
            )
        )
        earlier_names = earlier_names | _phase_player_names(d)

    # 5) Third pass: derive provisional KO brackets when the FCB hasn't
    #    published them yet — including PARTIAL publication (some pairings
    #    listed, others missing).  See `_attach_ko_provisional_players`.
    final = _attach_ko_provisional_players(enriched, reservats_standings, rank_by_name or {})

    return OpenLiveState(
        structure=structure_full,
        phases=final,
        seeding=dict(rank_by_name or {}),
        reservats=reservats_standings,
        last_date=max((r.date for r in phase_refs if r.date), default=None),
        segons_previa=MILLORS_SEGONS_PREVIA.get(division_id, 0),
    )
