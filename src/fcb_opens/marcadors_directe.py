"""Marcadors en directe dels opens, llegits de les emissions de YouTube dels billars.

Prova (novembre de 2026). Cada billar del club organitzador emet la seva taula en
un canal propi, amb el marcador sobreimprès sempre al mateix lloc. Cada passada:

1. Per a cada canal, mira quina emissió és en directe ara (llistat del canal
   amb yt-dlp: no baixa vídeo, i per això YouTube no el bloqueja com bloqueja
   la descàrrega des d'un servidor).
2. En baixa un fotograma actual per Cloudflare WARP (`fotograma`) o, si no hi ha
   proxy o falla, la miniatura en directe (`maxresdefault_live.jpg`, 1280x720),
   que YouTube només renova cada pocs minuts.
3. Retalla el marcador i en llegeix caramboles, entrades i cognoms amb Tesseract.
4. Lliga l'emissió al grup de l'open pel títol («.../ Grupo R/ E. Corominas VS
   M. Lozano») i els cognoms als noms complets del grup.
5. Ho desa a `fcbillar.open_live_scores`, que la pàgina de l'open en directe ja
   mostra al bloc «En joc ara».

Estats de la pantalla (els descriu qui segueix els opens a la sala):
- quadre vermell petit al mig del marcador: pausa. Les entrades queden tapades i
  es conserven les de l'última lectura.
- vermell a tota la pantalla: escalfament. No hi ha marcador per llegir.
- una gràfica en lloc del marcador: la partida s'ha acabat.
- sense emissió en directe: no hi ha partida en aquell billar.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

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

# Zones del marcador a la miniatura de 1280x720: (x0, y0, x1, y1).
ZONES = {
    "car_a": (50, 570, 175, 652),
    "car_b": (318, 570, 452, 652),
    "entrades": (205, 598, 292, 648),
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
    estat: str  # joc | pausa | escalfament | sense_marcador
    nom_a: str = ""
    nom_b: str = ""
    car_a: int | None = None
    car_b: int | None = None
    entrades: int | None = None
    capturat: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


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


def miniatura(video_id: str) -> bytes:
    url = f"https://i.ytimg.com/vi/{video_id}/maxresdefault_live.jpg"
    r = httpx.get(url, params={"t": int(datetime.now(UTC).timestamp())}, timeout=20)
    r.raise_for_status()
    return r.content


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
            "-f",
            "best[height<=720]",
            "-o",
            "-",
            f"https://www.youtube.com/watch?v={video_id}",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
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
            timeout=60,
        )
    finally:
        baixa.kill()
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(p.stderr.decode(errors="replace").strip()[:200] or "sense fotograma")
    return p.stdout


# --- Lectura del marcador ------------------------------------------------------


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
    }
    for camp, zona in ZONES.items():
        nom = camp.startswith("nom")
        maxim = 50 if camp == "entrades" else 40
        valor: str | int | None = "" if nom else None
        for llindar in (95, 60):
            text = _ocr(im.crop(zona), not nom, llindar)
            if nom:
                text = re.sub(r"[^A-ZÀ-Ý. ]", "", text.upper()).strip(" .")
                if len(text.replace(" ", "")) >= 3:
                    valor = text
                    break
            elif text.isdigit() and int(text) <= maxim:
                valor = int(text)
                break
        out[camp] = valor
    return out


def estat_de(camps: dict) -> str:
    if camps["escalfament"]:
        return "escalfament"
    if camps["car_a"] is None and camps["car_b"] is None:
        return "sense_marcador"  # gràfica de final, o pantalla sense marcador
    return "pausa" if camps["pausa"] else "joc"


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


def fila_per_al_grup(lectura: Lectura, division_id: int, grups: dict[str, tuple[str, list[str]]]):
    """La fila de `open_live_scores`, o None si l'emissió no és de cap grup de l'open.
    `grups`: {lletra → (fase, jugadors)} de l'open en directe."""
    lletra = grup_del_titol(lectura.titol)
    if lletra is None or lletra not in grups:
        return None
    fase, jugadors = grups[lletra]
    a = nom_complet(lectura.nom_a, jugadors) or lectura.nom_a or None
    b = nom_complet(lectura.nom_b, jugadors) or lectura.nom_b or None
    acabada = (lectura.entrades or 0) >= 50 or max(lectura.car_a or 0, lectura.car_b or 0) >= 30
    return {
        "video_id": lectura.video_id,
        "fcb_division_id": division_id,
        "club": None,
        "title": lectura.titol,
        "phase": fase,
        "group_label": f"Grup {lletra}",
        "player_a": a,
        "player_b": b,
        "car_a": lectura.car_a,
        "car_b": lectura.car_b,
        "entrades": lectura.entrades,
        "finished": acabada,
        "captured_at": lectura.capturat,
    }


def grups_del_payload(payload: dict) -> dict[str, tuple[str, list[str]]]:
    """{lletra → (fase, jugadors)} del `payload_json` d'`open_live`."""
    out: dict[str, tuple[str, list[str]]] = {}
    for fase in payload.get("phases") or []:
        for g in fase.get("groups") or []:
            lletra = (g.get("label") or "").replace("Grup", "").strip().upper()
            jugadors = [s.get("player_name") or "" for s in g.get("standings") or []]
            out[lletra] = (fase.get("label") or "", jugadors)
    return out


# --- Passada ------------------------------------------------------------------


def passada(
    club: str,
    *,
    anteriors: dict[str, Lectura] | None = None,
    ytdlp: str = "yt-dlp",
    proxy: str | None = None,
    prog=lambda nivell, msg: None,
) -> list[Lectura]:
    """Una lectura per billar amb emissió en directe. A la pausa les entrades són
    tapades: es fan servir les de la lectura anterior del mateix vídeo."""
    if shutil.which("tesseract") is None:
        raise RuntimeError("cal tesseract-ocr instal·lat")
    anteriors = anteriors or {}
    out: list[Lectura] = []
    for billar, canal in CANALS[club].items():
        try:
            emissio = emissio_en_directe(canal, ytdlp)
        except Exception as exc:  # noqa: BLE001
            prog("warn", f"billar {billar}: no s'ha pogut llistar el canal: {exc}")
            continue
        if emissio is None:
            prog("ok", f"billar {billar}: sense emissió en directe")
            continue
        vid, titol = emissio
        imatge = None
        if proxy:
            try:
                imatge = fotograma(vid, ytdlp, proxy)
            except Exception as exc:  # noqa: BLE001
                prog("warn", f"billar {billar}: sense fotograma ({exc}); faig servir la miniatura")
        try:
            camps = llegeix_marcador(imatge or miniatura(vid))
        except Exception as exc:  # noqa: BLE001
            prog("warn", f"billar {billar}: no s'ha pogut llegir el marcador: {exc}")
            continue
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
        )
        anterior = anteriors.get(vid)
        if lectura.entrades is None and anterior is not None:
            lectura.entrades = anterior.entrades
        out.append(lectura)
        prog("ok", f"billar {billar}: {json.dumps(asdict(lectura), ensure_ascii=False)}")
    return out
