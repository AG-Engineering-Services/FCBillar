"""Marcadors en directe dels opens, llegits de les emissions de YouTube dels billars.

Prova (novembre de 2026). Cada billar del club organitzador emet la seva taula en
un canal propi, amb el marcador sobreimprès sempre al mateix lloc. Cada passada:

1. Per a cada canal, mira quina emissió és en directe ara (llistat del canal
   amb yt-dlp: no baixa vídeo, i per això YouTube no el bloqueja com bloqueja
   la descàrrega des d'un servidor).
2. En baixa un fotograma actual per Cloudflare WARP (`fotograma`) o, si no hi ha
   proxy o falla, la miniatura en directe (`maxresdefault_live.jpg`, 1280x720),
   que YouTube només renova cada pocs minuts.
3. Retalla el marcador i en llegeix les xifres comparant-les amb les del rètol
   (`plantilles_marcador.json`) i els cognoms amb Tesseract.
4. Lliga l'emissió al grup de l'open pel títol («.../ Grupo R/ E. Corominas VS
   M. Lozano») i els cognoms als noms complets del grup.
5. Ho desa a `fcbillar.open_live_scores`, que la pàgina de l'open en directe ja
   mostra al bloc «En joc ara».

Estats de la pantalla (els descriu qui segueix els opens a la sala):
- quadre vermell petit al mig del marcador: pausa. Les entrades queden tapades i
  es conserven les de l'última lectura.
- vermell a tota la pantalla: escalfament. No hi ha marcador per llegir.
- una gràfica en lloc del marcador: la partida s'ha acabat (estat «acabada»).
- sense emissió en directe: no hi ha partida en aquell billar.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import threading
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

# Canals de YouTube de cada billar, per club organitzador. Sant Adrià: «Club Billar
# Sant Adrià - BILLAR n» (trobats el 2026-11-29 amb la cerca d'emissions en directe).
CANALS: dict[str, dict[int, str]] = {
    "SANT ADRIA": {
        1: "UC8TiwIIzS1vNHd1W0Z1lpuQ",
        2: "UC9xHdBNYXuj5CtbpXz28EiQ",
        3: "UCnxFpglOqmIXLKPv6tf_q-g",
        4: "UC4QKXDKnDqnQ31_YG5yvdDg",
    },
}

# Clubs que emeten tots els billars en un sol canal, una emissió per partida, amb el
# grup i els dos jugadors al títol («II TORNEIG 600 - GRUP G - X vs Y»). El rètol és
# un altre: vegeu `llegeix_marcador_llinars`.
CANAL_UNIC: dict[str, str] = {"LLINARS": "UCccfwKIQC1pcvG9ijxVKSIA"}

CLUBS = (*CANALS, *CANAL_UNIC)

#: Caramboles d'una partida de grups. L'Open 600 de Llinars va a 25.
DISTANCIA: dict[str, int] = {"LLINARS": 25}

# Zones del marcador a la miniatura de 1280x720: (x0, y0, x1, y1).
# Les de xifres no toquen el quadre de pausa (156-340) ni el text «Ultima entrada»
# de sota les entrades: tots dos hi afegien xifres de més.
ZONES = {
    "car_a": (50, 568, 151, 654),
    "car_b": (345, 568, 456, 654),
    "entrades": (205, 596, 292, 643),
    "nom_a": (8, 518, 214, 556),
    "nom_b": (282, 518, 490, 556),
}
CAIXA_PAUSA = (156, 572, 340, 666)
MARCADOR = (0, 480, 495, 720)


@dataclass
class Lectura:
    billar: int
    video_id: str
    titol: str
    estat: str  # joc | pausa | escalfament | sense_marcador | sense_imatge
    nom_a: str = ""
    nom_b: str = ""
    car_a: int | None = None
    car_b: int | None = None
    entrades: int | None = None
    capturat: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    # Quan es va comprovar per última vegada quin vídeo és en directe en aquest
    # billar (vegeu `REVISA_EMISSIO_S`).
    llistat: str = ""
    club: str = ""
    # Canal únic: quin dels dos jugadors del títol és a l'esquerra (1 o 2; 0, no se sap).
    esquerra: int = 0


#: Una emissió dura tota la partida, fins a les 50 entrades (com a mínim una hora):
#: mentre la partida és en joc es fa servir el vídeo de l'última vegada, sense
#: tornar a mirar el canal, que és la consulta més lenta de la passada. Es torna a
#: mirar si la partida s'ha acabat, si el vídeo no respon i, per si de cas, cada
#: tants segons.
REVISA_EMISSIO_S = 900


def _partida_en_curs(x: Lectura) -> bool:
    if x.estat not in ("joc", "pausa"):
        return False  # escalfament, gràfica de final o sense marcador
    return (x.entrades or 0) < 50 and max(x.car_a or 0, x.car_b or 0) < 30


# --- Emissions en directe ------------------------------------------------------


def emissio_en_directe(canal: str, ytdlp: str = "yt-dlp") -> tuple[str, str] | None:
    """(video_id, títol) de l'emissió en directe del canal, o None."""
    p = subprocess.run(
        [
            *ytdlp.split(),
            "--flat-playlist",
            "--playlist-end",
            "3",
            "--print",
            "%(id)s|%(live_status)s|%(title)s",
            f"https://www.youtube.com/channel/{canal}/streams",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    for linia in p.stdout.splitlines():
        vid, estat, titol = (linia.split("|", 2) + ["", ""])[:3]
        if estat == "is_live":
            return vid, titol
    return None


def emissions_en_directe(canal: str, ytdlp: str = "yt-dlp") -> list[tuple[str, str]]:
    """[(video_id, títol)] de totes les emissions en directe d'un canal."""
    p = subprocess.run(
        [
            *ytdlp.split(),
            "--flat-playlist",
            "--playlist-end",
            "20",
            "--print",
            "%(id)s|%(live_status)s|%(title)s",
            f"https://www.youtube.com/channel/{canal}/streams",
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    # Una fallada no és «cap emissió»: amb la llista buida el bucle s'espaiaria.
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[-300:] or f"yt-dlp ha sortit amb {p.returncode}")
    out = []
    for linia in p.stdout.splitlines():
        vid, estat, titol = (linia.split("|", 2) + ["", ""])[:3]
        if estat == "is_live":
            out.append((vid, titol))
    return out


def miniatura(video_id: str) -> bytes:
    url = f"https://i.ytimg.com/vi/{video_id}/maxresdefault_live.jpg"
    r = httpx.get(url, params={"t": int(datetime.now(UTC).timestamp())}, timeout=20)
    r.raise_for_status()
    return r.content


#: Temps màxim per al fotograma. Si no arriba, la miniatura: amb 60 segons una
#: passada que fallava passava del minut.
FOTOGRAMA_S = 20


def fotograma(video_id: str, ytdlp: str = "yt-dlp", proxy: str | None = None) -> bytes:
    """Un fotograma actual de l'emissió (JPEG). Des d'un servidor YouTube bloqueja
    la descàrrega («Sign in to confirm you're not a bot»): cal sortir per un proxy
    com Cloudflare WARP, com fa el workflow del traductor. La miniatura només es
    renova cada pocs minuts; això dona una lectura per minut."""
    baixa = subprocess.Popen(
        [
            *ytdlp.split(),
            *(["--proxy", proxy] if proxy else []),
            "--quiet",
            "--no-warnings",
            "-f",
            # Només cal la imatge. «best[height<=720]» (vídeo i àudio junts) no hi
            # és en aquestes emissions: «Requested format is not available» a
            # totes les passades de la segona prova (2026-11-29).
            # HLS (m3u8): és el que es pot passar a ffmpeg mentre arriba. Amb el
            # vídeo sol yt-dlp triava la variant DASH, i ffmpeg esperava el primer
            # fotograma fins al límit a totes les passades.
            "b[protocol^=m3u8][height<=720]/bv*[protocol^=m3u8][height<=720]/b[protocol^=m3u8]",
            # Sense això yt-dlp escriu l'emissió en directe en un format que ffmpeg
            # no sap llegir mentre arriba: «Invalid data found when processing
            # input» a totes les passades de la primera prova (2026-11-29).
            "--hls-use-mpegts",
            "-o",
            "-",
            f"https://www.youtube.com/watch?v={video_id}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        p = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-frames:v",
                "1",
                "-f",
                "image2",
                "-c:v",
                "mjpeg",
                "pipe:1",
            ],
            stdin=baixa.stdout,
            capture_output=True,
            timeout=FOTOGRAMA_S,
        )
    finally:
        baixa.kill()
    if p.returncode != 0 or not p.stdout:
        # L'error de yt-dlp diu més que el de ffmpeg («Invalid data…»), que només
        # veu que no li ha arribat vídeo.
        try:
            _, err = baixa.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            err = b""
        motiu = err.decode(errors="replace").strip() or p.stderr.decode(errors="replace").strip()
        raise RuntimeError(motiu[-300:] or "sense fotograma")
    return p.stdout


_PANY_ENLLAC = threading.Lock()


def _curl(url: str, proxy: str | None, limit_s: int) -> bytes:
    p = subprocess.run(
        [
            "curl",
            "-sSfL",
            "--max-time",
            str(limit_s),
            *(["--proxy", proxy.replace("socks5://", "socks5h://")] if proxy else []),
            url,
        ],
        capture_output=True,
        timeout=limit_s + 5,
    )
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip()[-200:])
    return p.stdout


#: Si YouTube diu «confirma que no ets un robot», quant s'espera a demanar-li res més.
PAUSA_BLOQUEIG_S = 600


def _posa_pausa(enllacos: dict[str, str]) -> None:
    fins = datetime.now(UTC) + timedelta(seconds=PAUSA_BLOQUEIG_S)
    enllacos["_pausa"] = fins.isoformat()


def _enllac(video_id: str, ytdlp: str, proxy: str | None, enllacos: dict[str, str]) -> str:
    """L'adreça de l'emissió. Es demana un sol cop per vídeo i es guarda: val unes sis
    hores. Demanant-la a cada passada per a les sis taules, a la mitja hora YouTube
    ens va tancar la porta (Llinars, 2026-12-27)."""
    if video_id in enllacos:
        return enllacos[video_id]
    with _PANY_ENLLAC:
        pausa = enllacos.get("_pausa")
        if pausa and datetime.now(UTC) < datetime.fromisoformat(pausa):
            raise RuntimeError(f"YouTube ens ha frenat; no li demano res fins a {pausa[11:16]} UTC")
        p = subprocess.run(
            [
                *ytdlp.split(),
                *(["--proxy", proxy] if proxy else []),
                "--quiet",
                "--no-warnings",
                "-f",
                "bv*[protocol^=m3u8][height<=720]/b[protocol^=m3u8][height<=720]",
                "-g",
                f"https://www.youtube.com/watch?v={video_id}",
            ],
            capture_output=True,
            text=True,
            timeout=40,
        )
        if p.returncode != 0 or not p.stdout.strip():
            if "not a bot" in p.stderr or "429" in p.stderr:
                _posa_pausa(enllacos)
            raise RuntimeError(f"enllaç: {p.stderr.strip()[:200] or 'buit'}")
        enllacos[video_id] = p.stdout.split()[0]
        return enllacos[video_id]


def fotograma_del_tros(
    video_id: str,
    ytdlp: str = "yt-dlp",
    proxy: str | None = None,
    enllacos: dict[str, str] | None = None,
) -> bytes:
    """Un fotograma de l'últim tros publicat de l'emissió (JPEG).

    `fotograma` deixa la baixada a l'ffmpeg de yt-dlp, que no sap passar per un
    proxy SOCKS: demana els trossos des d'una altra IP que la de l'enllaç, i YouTube
    els rebutja (Llinars, 2026-12-27: cap fotograma a cap passada). Aquí l'enllaç, la
    llista i el tros van tots pel mateix proxy."""
    enllacos = {} if enllacos is None else enllacos
    nou = video_id not in enllacos
    enllac = _enllac(video_id, ytdlp, proxy, enllacos)
    try:
        llista = _curl(enllac, proxy, 15).decode()
    except RuntimeError as exc:
        # Caducat o d'una altra IP: a la passada següent se'n demana un de nou.
        if re.search(r"error: (403|404|410)", str(exc)):
            enllacos.pop(video_id, None)
            # Si l'enllaç és acabat de demanar, no ha caducat: és que YouTube no ens
            # vol servir el vídeo, i insistir cada minut no hi ajuda.
            if nou and "error: 403" in str(exc):
                _posa_pausa(enllacos)
        raise
    trossos = [x for x in llista.splitlines() if x.startswith("http")]
    if not trossos:
        raise RuntimeError("llista sense trossos")
    video = _curl(trossos[-1], proxy, 20)
    f = subprocess.run(
        [
            *("ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-frames:v", "1"),
            *("-f", "image2", "-c:v", "mjpeg", "pipe:1"),
        ],
        input=video,
        capture_output=True,
        timeout=20,
    )
    if not f.stdout:
        raise RuntimeError(f"ffmpeg: {f.stderr.decode(errors='replace').strip()[-200:]}")
    return f.stdout


# --- Lectura del marcador ------------------------------------------------------


_PLANTILLES: dict | None = None


def _plantilles() -> dict:
    """Com és cada xifra (0-9) al rètol del marcador, feta amb fotogrames reals de
    Sant Adrià (2026-11-29). Tesseract confonia el 5 d'aquest rètol: un 25 sortia
    29 o 295, un 5 sol 3 i un 50, 90."""
    global _PLANTILLES
    if _PLANTILLES is None:
        _PLANTILLES = json.loads(
            (Path(__file__).parent / "plantilles_marcador.json").read_text(encoding="utf-8")
        )
    return _PLANTILLES


def _xifres(crop) -> list[list[int]]:
    """Cada xifra del retall, d'esquerra a dreta, com a mapa de bits de mida fixa
    amb la proporció respectada (un 1 estirat semblava un altre número)."""
    from PIL import Image, ImageOps

    p = _plantilles()
    ample, alt, llindar = p["amplada"], p["alcada"], p["llindar"]
    g = ImageOps.grayscale(crop)
    w, h = g.size
    px = g.load()
    columnes = [any(px[x, y] > llindar for y in range(h)) for x in range(w)]
    trams, x = [], 0
    while x < w:
        if columnes[x]:
            x0 = x
            while x < w and columnes[x]:
                x += 1
            trams.append((x0, x))
        else:
            x += 1
    out = []
    for x0, x1 in trams:
        files = [y for y in range(h) if any(px[xx, y] > llindar for xx in range(x0, x1))]
        if not files or (max(files) + 1 - min(files)) < 0.45 * h:
            continue  # punts i soroll, no xifres
        b = g.crop((x0, min(files), x1, max(files) + 1)).point(lambda v: 255 if v > llindar else 0)
        b = b.resize((min(ample, max(1, round(b.width * alt / b.height))), alt))
        fons = Image.new("L", (ample, alt), 0)
        fons.paste(b, ((ample - b.width) // 2, 0))
        out.append([1 if v > 127 else 0 for v in fons.get_flattened_data()])
    return out


def _numero(crop) -> int | None:
    models = _plantilles()["xifres"]
    text = ""
    for bits in _xifres(crop):
        text += min(models, key=lambda d: sum(abs(a - b) for a, b in zip(bits, models[d])))
    return int(text) if text else None


def _ocr(im, digits: bool, llindar: int) -> str:
    from PIL import ImageOps

    g = ImageOps.grayscale(im).point(lambda p: 0 if p > llindar else 255)
    g = ImageOps.expand(g.resize((g.width * 3, g.height * 3)), border=20, fill=255)
    buf = io.BytesIO()
    g.save(buf, "PNG")
    for psm in ("7", "8", "10") if digits else ("7",):
        cfg = ["--psm", psm]
        if digits:
            cfg += ["-c", "tessedit_char_whitelist=0123456789"]
        p = subprocess.run(
            ["tesseract", "stdin", "stdout", *cfg], input=buf.getvalue(), capture_output=True
        )
        text = p.stdout.decode().strip()
        if text:
            return text
    return ""


def _proporcio_clara(im, caixa) -> float:
    """Part de la zona quasi blanca: la gràfica de final de partida té fons blanc,
    i el marcador, negre."""
    px = list(im.crop(caixa).convert("L").get_flattened_data())
    return sum(1 for v in px if v > 200) / max(len(px), 1)


def _proporcio_vermell(im, caixa) -> float:
    px = list(im.crop(caixa).convert("RGB").get_flattened_data())
    return sum(1 for r, g, b in px if r > 140 and g < 60 and b < 60) / max(len(px), 1)


def llegeix_marcador(jpg: bytes) -> dict:
    """Camps del marcador d'una miniatura. Cada camp prova dos llindars i es queda
    la primera lectura que té sentit: el text del jugador sense torn és gris, i el
    llindar que el capta pot afegir-hi soroll en els altres camps."""
    from PIL import Image

    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    if im.size != (1280, 720):
        im = im.resize((1280, 720))
    out: dict = {
        "pausa": _proporcio_vermell(im, CAIXA_PAUSA) > 0.4,
        "escalfament": _proporcio_vermell(im, MARCADOR) > 0.5,
        "grafica": _proporcio_clara(im, MARCADOR) > 0.5,
    }
    if out["escalfament"] or out["grafica"]:
        out.update(car_a=None, car_b=None, entrades=None, nom_a="", nom_b="")
        return out
    for camp in ("car_a", "car_b", "entrades"):
        n = _numero(im.crop(ZONES[camp]))
        out[camp] = n if n is not None and n <= (50 if camp == "entrades" else 40) else None
    for camp in ("nom_a", "nom_b"):
        valor = ""
        for llindar in (95, 60):
            text = re.sub(r"[^A-ZÀ-Ý. ]", "", _ocr(im.crop(ZONES[camp]), False, llindar).upper())
            if len(text.strip(" .").replace(" ", "")) >= 3:
                valor = text.strip(" .")
                break
        out[camp] = valor
    return out


def estat_de(camps: dict) -> str:
    if camps["escalfament"]:
        return "escalfament"
    if camps.get("grafica"):
        return "acabada"  # la gràfica de final substitueix el marcador
    if camps["car_a"] is None and camps["car_b"] is None:
        return "sense_marcador"  # gràfica de final, o pantalla sense marcador
    return "pausa" if camps["pausa"] else "joc"


# --- El rètol de Llinars --------------------------------------------------------

# Zones dins del marcador, com a fracció de la seva amplada i alçada. El marcador no
# és al mateix lloc a tots els billars, i al descans i a l'escalfament es mou.
ZONES_LLINARS = {
    "car_a": (0.08, 0.255, 0.355, 0.54),
    "car_b": (0.66, 0.255, 0.935, 0.54),
    "entrades": (0.41, 0.555, 0.59, 0.69),
    "nom_a": (0.01, 0.12, 0.31, 0.26),
    "nom_b": (0.635, 0.12, 0.94, 0.26),
    "quadre": (0.37, 0.24, 0.63, 0.44),
    "sota_quadre": (0.38, 0.48, 0.62, 0.57),
}


def _es_fons(p: tuple[int, int, int]) -> bool:
    """El verd blavós que envolta el marcador."""
    r, g, b = p
    return r < 80 and 100 < g < 165 and 95 < b < 160 and g - r > 45 and abs(g - b) < 25


def _troba_marcador(im) -> tuple[int, int, int, int] | None:
    """La caixa del marcador: el primer bloc sense fons, de la mida que toca, a la
    columna de l'esquerra."""
    px = im.load()
    files = [sum(_es_fons(px[x, y]) for x in range(20, 220, 4)) < 8 for y in range(im.height)]
    y = 60
    while y < 330:
        y0 = y
        while y < im.height and files[y]:
            y += 1
        if 95 <= y - y0 <= 260:
            ys = range(y0 + 5, y - 5, 5)
            part = [sum(_es_fons(px[x, v]) for v in ys) / len(ys) for x in range(500)]
            x0 = next((x + 1 for x in range(60) if part[x] > 0.7 >= part[x + 1]), 0)
            # A la dreta, al billar 2, el fons només fa dos o tres píxels d'ample.
            x1 = next((x for x in range(200, 500) if part[x] > 0.35), None)
            # En plena transició entre pantalles la caixa surt tallada (2,5 a 1): les
            # zones no caurien on toca i es llegirien xifres del compte enrere.
            if x1 is not None and 1.2 < (x1 - x0) / (y - y0) < 2:
                return x0, y0, x1, y
        y += 1
    return None


def llegeix_marcador_llinars(jpg: bytes) -> dict:
    """Els mateixos camps que `llegeix_marcador`, del rètol de Llinars. Al descans
    hi ha un compte enrere que tapa les entrades: valen les de l'última lectura."""
    from PIL import Image

    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    if im.size != (1280, 720):
        im = im.resize((1280, 720))
    out: dict = {
        "pausa": False,
        "escalfament": False,
        "grafica": False,
        "car_a": None,
        "car_b": None,
        "entrades": None,
        "nom_a": "",
        "nom_b": "",
    }
    caixa = _troba_marcador(im)
    if caixa is None:
        return out
    m = im.crop(caixa)

    def zona(nom: str):
        x0, y0, x1, y1 = ZONES_LLINARS[nom]
        return m.crop(
            (round(x0 * m.width), round(y0 * m.height), round(x1 * m.width), round(y1 * m.height))
        )

    def part(nom: str, cond) -> float:
        px = list(zona(nom).get_flattened_data())
        return sum(1 for p in px if cond(*p)) / max(len(px), 1)

    if part("quadre", lambda r, g, b: b > 90 and r < 60 and g < 60) > 0.3:
        # Groc o vermell a sota del compte enrere: escalfament. Negre: descans.
        if part("sota_quadre", lambda r, g, b: r > 180 and b < 80) > 0.5:
            out["escalfament"] = True
            return out
        out["pausa"] = True
    for camp in ("car_a", "car_b", "entrades"):
        if camp == "entrades" and out["pausa"]:
            continue
        # Les xifres són del mateix tipus de lletra que a Sant Adrià, més petites.
        z = zona(camp)
        n = _numero(z.resize((z.width * 3, z.height * 3), Image.Resampling.BICUBIC))
        # Una partida comença a l'entrada 1: un 0 és una lectura a mig canvi.
        if n is not None and n <= 50 and not (camp == "entrades" and n == 0):
            out[camp] = n
    for camp in ("nom_a", "nom_b"):
        text = _ocr(zona(camp), False, 130).upper()
        out[camp] = re.sub(r"[^A-ZÀ-Ý. ]", "", text).strip(" .")
    return out


def jugadors_del_titol(titol: str) -> tuple[str, str] | None:
    """«II TORNEIG 600 - GRUP G - EDUARD RODRIGUEZ vs EMILIO JUSTICIA» → els dos noms."""
    m = re.search(r"([^-/]+?)\s+vs\.?\s+([^-/]+)$", titol.strip(), re.I)
    return (m.group(1).strip(), m.group(2).strip()) if m else None


def _paraules(nom: str) -> set[str]:
    return {p for p in re.findall(r"[A-Z]+", _pla(nom)) if len(p) >= 3}


def _nom_del_grup(nom: str, jugadors: list[str]) -> str | None:
    """El jugador del grup que comparteix més paraules amb «Nom Cognom»; None si no
    n'hi ha cap o si n'hi ha dos d'igualats."""
    punts = sorted(((len(_paraules(nom) & _paraules(j)), j) for j in jugadors), reverse=True)
    if not punts or punts[0][0] == 0 or (len(punts) > 1 and punts[1][0] == punts[0][0]):
        return None
    return punts[0][1]


def qui_es_a_l_esquerra(lectura: Lectura) -> int:
    """1 o 2, segons quin jugador del títol s'assembla al nom de l'esquerra; 0 si no
    es distingeix."""
    from difflib import SequenceMatcher

    parella = jugadors_del_titol(lectura.titol)
    if parella is None:
        return 0

    def semblanca(a: str, b: str) -> float:
        return SequenceMatcher(None, _pla(a), _pla(b)).ratio() if a else 0.0

    dret = semblanca(lectura.nom_a, parella[0]) + semblanca(lectura.nom_b, parella[1])
    girat = semblanca(lectura.nom_a, parella[1]) + semblanca(lectura.nom_b, parella[0])
    if max(dret, girat) < 0.7 or abs(dret - girat) < 0.3:
        return 0
    return 1 if dret > girat else 2


def fila_pel_titol(
    lectura: Lectura, division_id: int, grups: dict[str, tuple[str, list[str]]], distancia: int
) -> dict | None:
    """La fila de `open_live_scores` quan el títol diu qui juga. Els noms surten del
    títol; el marcador només diu quin dels dos és a l'esquerra, que no sempre és el
    primer del títol. Si no se sap, no hi ha fila: val més cap marcador que un de
    girat."""
    parella = jugadors_del_titol(lectura.titol)
    sense_imatge = lectura.estat == "sense_imatge"
    if parella is None or (not sense_imatge and None in (lectura.car_a, lectura.car_b)):
        return None
    # El grup surt dels noms i no de la lletra del títol: a la tarda del 2026-12-27
    # Llinars hi va deixar les del matí, i cap partida no es casava amb el seu grup.
    trobats = []
    for lletra, (_fase, jugadors) in grups.items():
        noms = [_nom_del_grup(n, jugadors) for n in parella]
        if noms[0] and noms[1] and noms[0] != noms[1]:
            punts = sum(len(_paraules(n) & _paraules(j)) for n, j in zip(parella, noms))
            trobats.append((punts, lletra, noms))
    # Un nom de pila repetit no fa grup: ha de guanyar el que comparteix més paraules.
    millor = max((p for p, _, _ in trobats), default=0)
    trobats = [(lletra, noms) for p, lletra, noms in trobats if p == millor]
    if len(trobats) > 1:
        # Dues vegades els mateixos: un grup i una eliminatòria, o l'empat que
        # desfà la lletra del títol.
        m = re.search(r"\bGRUP\s+([A-Z]{1,2})\b", _pla(lectura.titol))
        trobats = [t for t in trobats if (t[0] == m.group(1) if m else t[0].startswith(PREFIX_KO))]
    if len(trobats) != 1 or millor < 3:
        return None
    lletra, (primer, segon) = trobats[0]

    esquerra = 1 if sense_imatge else lectura.esquerra or qui_es_a_l_esquerra(lectura)
    if not esquerra:
        return None
    a, b = (primer, segon) if esquerra == 1 else (segon, primer)
    ko = lletra.startswith(PREFIX_KO)
    mes_alt = max(lectura.car_a or 0, lectura.car_b or 0)
    if not ko and mes_alt > distancia:
        return None  # lectura impossible
    fase = grups[lletra][0]
    return {
        "video_id": lectura.video_id,
        "fcb_division_id": division_id,
        "club": None,
        "title": lectura.titol,
        "phase": fase,
        "group_label": fase if ko else f"Grup {lletra}",
        "player_a": a,
        "player_b": b,
        "car_a": lectura.car_a,
        "car_b": lectura.car_b,
        "entrades": lectura.entrades,
        "finished": (lectura.entrades or 0) >= 50 or (not ko and mes_alt >= distancia),
        "captured_at": lectura.capturat,
    }


# --- Lligar l'emissió a l'open ------------------------------------------------


def grup_del_titol(titol: str) -> str | None:
    """«X OPEN SANT ADRIÀ/ PPP/ Grupo R/ ...» → «R»; «.../ G-F/ ...» → «F»."""
    m = re.search(r"/\s*(?:Grupo|Grup|G-)\s*([A-Z]{1,2})\s*/", titol, re.I)
    return m.group(1).upper() if m else None


def _pla(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.upper())
    return "".join(c for c in text if not unicodedata.combining(c))


def nom_complet(cognom_ocr: str, candidats: list[str]) -> str | None:
    """El nom del grup que comença pel cognom llegit («YANEZ» → «YÁÑEZ ACUÑA,
    ENRIQUE»). Només si n'hi ha un: dins d'un grup de tres gairebé sempre."""
    primer = _pla(cognom_ocr).split()[0] if cognom_ocr.strip() else ""
    if len(primer) < 3:
        return None
    trobats = [c for c in candidats if _pla(c).split(",")[0].split()[0].startswith(primer[:5])]
    return trobats[0] if len(trobats) == 1 else None


def _l_altre(conegut: str, jugadors: list[str], titol: str) -> str | None:
    """L'adversari de `conegut` dins el grup: el que surt al títol de l'emissió,
    o l'únic altre jugador del grup."""
    altres = [j for j in jugadors if j != conegut]
    titol_pla = _pla(titol)
    # El títol de vegades escurça el cognom: «J. Pelegrí» per PELEGRÍN (grup X de
    # Sant Adrià, 2026-11-29). Només el tros dels noms, després de l'última «/»:
    # «SANT» de «SANT ADRIÀ» casaria amb SANTOS.
    noms_titol = titol_pla.rsplit("/", 1)[-1]
    paraules = [p for p in re.findall(r"[A-Z]+", noms_titol) if len(p) >= 4]

    def surt_al_titol(jugador: str) -> bool:
        cognom = _pla(jugador).split(",")[0].split()[0]
        return cognom in titol_pla or any(cognom.startswith(p) for p in paraules)

    al_titol = [j for j in altres if surt_al_titol(j)]
    if len(al_titol) == 1:
        return al_titol[0]
    return altres[0] if len(altres) == 1 else None


def grup_del_titol_o_dels_noms(
    lectura: Lectura, grups: dict[str, tuple[str, list[str]]]
) -> str | None:
    """El grup on hi ha els dos jugadors llegits al marcador; si no se'n pot triar
    un, el del títol de l'emissió. El club no sempre canvia el títol quan comença
    una altra partida al mateix billar: a Sant Adrià deia «Corominas VS Lozano»
    mentre ja jugaven Corominas i Limones."""
    pel_nom = [
        lletra
        for lletra, (_fase, jugadors) in grups.items()
        if nom_complet(lectura.nom_a, jugadors) and nom_complet(lectura.nom_b, jugadors)
    ]
    if len(pel_nom) == 1:
        return pel_nom[0]
    # Una parella K.O. amb els dos noms mana sobre els grups on també hi són.
    ko = [lletra for lletra in pel_nom if lletra.startswith(PREFIX_KO)]
    if len(ko) == 1:
        return ko[0]
    lletra = grup_del_titol(lectura.titol)
    return lletra if lletra in grups else None


def fila_per_al_grup(lectura: Lectura, division_id: int, grups: dict[str, tuple[str, list[str]]]):
    """La fila de `open_live_scores`, o None si l'emissió no és de cap grup de l'open.
    `grups`: {lletra → (fase, jugadors)} de l'open en directe."""
    lletra = grup_del_titol_o_dels_noms(lectura, grups)
    if lletra is None:
        return None
    fase, jugadors = grups[lletra]
    ko = lletra.startswith(PREFIX_KO)
    a = nom_complet(lectura.nom_a, jugadors)
    b = nom_complet(lectura.nom_b, jugadors)
    # Un nom il·legible (el jugador sense torn surt en gris i de vegades no es
    # llegeix): si l'altre sí, es dedueix del títol de l'emissió o, si al grup
    # només en queda un, d'aquest (Deibis, grup U de Sant Adrià, 2026-11-29).
    if a and not b:
        b = _l_altre(a, jugadors, lectura.titol)
    elif b and not a:
        a = _l_altre(b, jugadors, lectura.titol)
    a = a or lectura.nom_a or None
    b = b or lectura.nom_b or None
    # Els grups es juguen a 30 caramboles; la Fase Final, a més (als setzens de
    # Sant Adrià un 36–18 encara es jugava). Sense saber-ne la distància, a la
    # K.O. només les 50 entrades la donen per acabada.
    acabada = (lectura.entrades or 0) >= 50 or (
        not ko and max(lectura.car_a or 0, lectura.car_b or 0) >= 30
    )
    return {
        "video_id": lectura.video_id,
        "fcb_division_id": division_id,
        "club": None,
        "title": lectura.titol,
        "phase": fase,
        "group_label": fase if ko else f"Grup {lletra}",
        "player_a": a,
        "player_b": b,
        "car_a": lectura.car_a,
        "car_b": lectura.car_b,
        "entrades": lectura.entrades,
        "finished": acabada,
        "captured_at": lectura.capturat,
    }


def fila(
    club: str, lectura: Lectura, division_id: int, grups: dict[str, tuple[str, list[str]]]
) -> dict | None:
    if club in CANAL_UNIC:
        return fila_pel_titol(lectura, division_id, grups, DISTANCIA[club])
    return fila_per_al_grup(lectura, division_id, grups)


# Les partides K.O. van a `grups` com un «grup» de dos jugadors amb aquest prefix:
# el marcador es casa pels dos noms, i la fila no porta grup.
PREFIX_KO = "KO:"

_RONDES_KO = {32: "SETZENS", 16: "VUITENS", 8: "QUARTS", 4: "SEMIFINALS", 2: "FINAL"}


def grups_del_payload(payload: dict) -> dict[str, tuple[str, list[str]]]:
    """{lletra → (fase, jugadors)} del `payload_json` d'`open_live`.

    També les partides K.O. pendents, amb clau «KO:n» i la ronda com a fase: fins
    al desembre de 2026 només hi havia grups, i els setzens de Sant Adrià no es
    llegien."""
    out: dict[str, tuple[str, list[str]]] = {}
    n_ko = 0
    for fase in payload.get("phases") or []:
        for g in fase.get("groups") or []:
            # Un grup acabat ja no pot tenir cap partida en joc. Si s'hi deixava,
            # els seus noms feien ambigu el marcador d'una altra partida: un Pérez
            # i un Sánchez d'un grup de la prèvia contra els dels setzens (Sant
            # Adrià, 2026-12-08).
            partides = g.get("matches") or []
            if partides and all(m.get("is_played") for m in partides):
                continue
            lletra = (g.get("label") or "").replace("Grup", "").strip().upper()
            jugadors = [s.get("player_name") or "" for s in g.get("standings") or []]
            out[lletra] = (fase.get("label") or "", jugadors)
        if fase.get("kind") != "ko":
            continue
        partides = list(fase.get("ko_matches") or []) + list(fase.get("provisional_matches") or [])
        label = fase.get("label") or ""
        ronda = _RONDES_KO.get(2 * len(partides), label) if "FASE FINAL" in label.upper() else label
        for m in partides:
            if m.get("is_played") or (m.get("punts_a") or 0) + (m.get("punts_b") or 0) > 0:
                continue
            n_ko += 1
            out[f"{PREFIX_KO}{n_ko}"] = (ronda, [m.get("player_a") or "", m.get("player_b") or ""])
    return out


# --- Passada ------------------------------------------------------------------


def _llegeix_billar(
    billar: int,
    canal: str,
    anterior: Lectura | None,
    anteriors: dict[str, Lectura],
    ytdlp: str,
    proxy: str | None,
    prog,
) -> Lectura | None:
    ara = datetime.now(UTC)
    vid = titol = None
    llistat = ""
    if anterior is not None and anterior.llistat and _partida_en_curs(anterior):
        try:
            if (ara - datetime.fromisoformat(anterior.llistat)).total_seconds() < REVISA_EMISSIO_S:
                vid, titol, llistat = anterior.video_id, anterior.titol, anterior.llistat
        except ValueError:
            pass
    if vid is None:
        try:
            emissio = emissio_en_directe(canal, ytdlp)
        except Exception as exc:  # noqa: BLE001
            prog("warn", f"billar {billar}: no s'ha pogut llistar el canal: {exc}")
            return None
        if emissio is None:
            prog("ok", f"billar {billar}: sense emissió en directe")
            return None
        (vid, titol), llistat = emissio, ara.isoformat()
    imatge = None
    if proxy:
        try:
            imatge = fotograma(vid, ytdlp, proxy)
        except Exception as exc:  # noqa: BLE001
            prog("warn", f"billar {billar}: sense fotograma ({exc}); faig servir la miniatura")
    try:
        camps = llegeix_marcador(imatge or miniatura(vid))
    except Exception as exc:  # noqa: BLE001
        # Potser l'emissió ja s'ha acabat: a la passada següent es torna a mirar.
        prog("warn", f"billar {billar}: no s'ha pogut llegir el marcador: {exc}")
        return None
    lectura = Lectura(
        billar=billar,
        video_id=vid,
        titol=titol,
        estat=estat_de(camps),
        nom_a=camps["nom_a"],
        nom_b=camps["nom_b"],
        car_a=camps["car_a"],
        car_b=camps["car_b"],
        entrades=camps["entrades"],
        llistat=llistat,
    )
    previa = anteriors.get(vid)
    if lectura.entrades is None and previa is not None:
        lectura.entrades = previa.entrades
    prog("ok", f"billar {billar}: {json.dumps(asdict(lectura), ensure_ascii=False)}")
    return lectura


#: Fins quan val l'última lectura d'una emissió si la d'ara falla.
LECTURA_VIGENT_S = 600


def _es_pantalla_final(lectura: Lectura, previa: Lectura) -> bool:
    """En acabar la partida el marcador deixa pas a una altra pantalla, i on hi havia
    les xifres s'hi llegeix qualsevol cosa: a Llinars, un 19-24 a l'entrada 42 va
    passar a 9-9 a l'entrada 9 (2026-12-27). Es coneix perquè el compte recula i els
    noms ja no hi són; amb els noms al lloc, és una correcció de l'àrbitre."""
    if lectura.estat not in ("joc", "pausa") or previa.estat not in ("joc", "pausa"):
        return False
    parells = (
        (lectura.car_a, previa.car_a),
        (lectura.car_b, previa.car_b),
        (lectura.entrades, previa.entrades),
    )
    recula = any(a is not None and b is not None and a < b for a, b in parells)
    return recula and qui_es_a_l_esquerra(lectura) == 0


def _desa_mostra(video_id: str, imatge: bytes) -> None:
    """La primera imatge de cada emissió que no s'ha sabut llegir, si MARCADORS_MOSTRES
    diu on: és l'única manera de veure què hi havia a la pantalla."""
    carpeta = os.environ.get("MARCADORS_MOSTRES")
    if not carpeta:
        return
    fitxer = Path(carpeta) / f"{video_id}.jpg"
    if not fitxer.exists():
        fitxer.parent.mkdir(parents=True, exist_ok=True)
        fitxer.write_bytes(imatge)


def _llegeix_emissio(
    n: int,
    vid: str,
    titol: str,
    previa: Lectura | None,
    ytdlp: str,
    proxy: str | None,
    prog,
    enllacos: dict[str, str] | None = None,
) -> Lectura | None:
    """Una emissió d'un canal únic. La miniatura no serveix de res: és la caràtula
    del billar, sense marcador. Si no hi ha fotograma, val l'última lectura."""
    lectura = None
    try:
        imatge = fotograma_del_tros(vid, ytdlp, proxy, enllacos)
        camps = llegeix_marcador_llinars(imatge)
        lectura = Lectura(
            billar=n,
            video_id=vid,
            titol=titol,
            estat=estat_de(camps),
            **{k: camps[k] for k in ("nom_a", "nom_b", "car_a", "car_b", "entrades")},
        )
        if lectura.estat == "sense_marcador":
            prog("ok", f"{titol}: sense marcador")
            _desa_mostra(vid, imatge)
    except Exception as exc:  # noqa: BLE001
        prog("warn", f"{titol}: sense fotograma ({exc})")
    if lectura is not None and previa is not None and _es_pantalla_final(lectura, previa):
        prog("ok", f"{titol}: les xifres no lliguen amb la lectura anterior; no es desen")
        _desa_mostra(vid, imatge)
        return previa
    if previa is not None and previa.estat == "sense_imatge":
        previa = None
    il_legible = lectura is None or (
        lectura.estat != "escalfament" and None in (lectura.car_a, lectura.car_b)
    )
    if il_legible:
        if previa is not None:
            edat = datetime.now(UTC) - datetime.fromisoformat(previa.capturat)
            if edat.total_seconds() < LECTURA_VIGENT_S:
                return previa
        # Sense imatge no hi ha xifres, però el títol diu qui juga i l'emissió és en
        # directe: la pàgina n'ensenya els noms i l'enllaç al vídeo.
        return lectura or Lectura(n, vid, titol, "sense_imatge")
    if lectura.entrades is None and previa is not None:
        lectura.entrades = previa.entrades
    # Els jugadors canvien de costat entre l'escalfament i la partida, però no durant
    # la partida: si els noms no es llegeixen, val el costat de l'última lectura.
    if lectura.estat in ("joc", "pausa"):
        lectura.esquerra = qui_es_a_l_esquerra(lectura) or (previa.esquerra if previa else 0)
    prog("ok", json.dumps(asdict(lectura), ensure_ascii=False))
    return lectura


def _passada_canal_unic(
    canal: str,
    anteriors: dict[str, Lectura],
    ytdlp: str,
    proxy: str | None,
    prog,
    enllacos: dict[str, str],
) -> list[Lectura]:
    from concurrent.futures import ThreadPoolExecutor

    emissions = [(v, t) for v, t in emissions_en_directe(canal, ytdlp) if es_d_open(t)]
    if not emissions:
        prog("ok", "cap emissió d'open en directe")
        return []
    vius = {v for v, _ in emissions}
    for v in [v for v in enllacos if v != "_pausa" and v not in vius]:
        del enllacos[v]
    with ThreadPoolExecutor(max_workers=len(emissions)) as pool:
        futurs = [
            pool.submit(_llegeix_emissio, i, v, t, anteriors.get(v), ytdlp, proxy, prog, enllacos)
            for i, (v, t) in enumerate(emissions, 1)
        ]
        return [x for f in futurs if (x := f.result()) is not None]


def es_d_open(titol: str) -> bool:
    """Llinars en diu «TORNEIG 600» de l'open que la federació té com a «OPEN 600»."""
    return bool(re.search(r"OPEN|TORNEIG", _pla(titol)))


def passada(
    club: str,
    *,
    anteriors: dict[str, Lectura] | None = None,
    ytdlp: str = "yt-dlp",
    proxy: str | None = None,
    prog=lambda nivell, msg: None,
    enllacos: dict[str, str] | None = None,
) -> list[Lectura]:
    """Una lectura per billar amb emissió en directe, els quatre billars alhora (un
    darrere l'altre la passada passava del minut). A la pausa les entrades són
    tapades: es fan servir les de la lectura anterior del mateix vídeo."""
    from concurrent.futures import ThreadPoolExecutor

    if shutil.which("tesseract") is None:
        raise RuntimeError("cal tesseract-ocr instal·lat")
    anteriors = anteriors or {}
    if club in CANAL_UNIC:
        return _passada_canal_unic(
            CANAL_UNIC[club], anteriors, ytdlp, proxy, prog, {} if enllacos is None else enllacos
        )
    per_billar = {x.billar: x for x in anteriors.values()}
    canals = CANALS[club]
    with ThreadPoolExecutor(max_workers=len(canals)) as pool:
        futurs = [
            pool.submit(_llegeix_billar, b, c, per_billar.get(b), anteriors, ytdlp, proxy, prog)
            for b, c in canals.items()
        ]
        lectures = [f.result() for f in futurs]
    return [x for x in lectures if x is not None]
