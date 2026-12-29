"""Publica la BD SQLite local al núvol (Supabase, schema `fcbillar`).

Aquesta és la meitat d'"escriptura" del model desktop→núvol: el desktop és
l'únic que baixa dades (scraping) i les desa a SQLite; aquí les puja a Supabase,
des d'on el frontend desplegat a Vercel les llegeix (només lectura, RLS).

Auth: NEON_DATA_API_URL i NEON_SERVICE_ROLE_TOKEN (la service_role salta RLS i pot
escriure; mai s'ha de publicar). Es llegeixen de l'entorn o del fitxer .env.

FASE 1: només la llesca de rànquings (modalitats, clubs, jugadors, rankings,
ranking_entries). Idempotent via upsert sobre claus naturals.
"""

from __future__ import annotations

import functools
import json
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable
from datetime import UTC
from pathlib import Path
from typing import NamedTuple

from postgrest import ReturnMethod

from fcbillar.config import PROJECT_ROOT, get_settings
from fcbillar.consistencia import punts_d_encontre, punts_per_victoria
from fcbillar.opens_club import NO_CLUB, club_master, real_club

SCHEMA = "fcbillar"
Progress = Callable[[str, str], None]

# --- App germana "Estadístiques" (schema public, mateix projecte Supabase) ---
# Mapatge entre el seu món i el federatiu, per marcar `public.partides.computa`.
EST_USERS: dict[int, str] = {1: "278", 2: "2535", 3: "332"}  # usuari_id -> fcb_id
EST_MOD_BY_FCB: dict[int, int] = {1: 1, 2: 2, 3: 4, 4: 3, 6: 5}  # codi_fcb -> modalitat_id


@functools.lru_cache(maxsize=1)
def _name_overrides() -> dict[str, str]:
    """Mapa 'nom federatiu' → 'nom a mostrar' llegit de `noms_list.txt` (arrel).

    Els noms vénen de la federació tal qual (sovint en castellà: "MÓNICA",
    "CASTAÑO"…). Aquest fitxer permet forçar la forma a mostrar sense tocar la
    dada d'origen. S'aplica al publicar, de manera que TOTES les apps que
    llegeixen el núvol (FCBillar web i campionats) reben el nom corregit.
    """
    out: dict[str, str] = {}
    f = PROJECT_ROOT / "noms_list.txt"
    if f.exists():
        for raw in f.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            left, right = line.split("=", 1)
            if left.strip() and right.strip():
                out[left.strip()] = right.strip()
    return out


def _disp(nom: str | None) -> str | None:
    """Nom de jugador a mostrar, aplicant l'override de `noms_list.txt` si n'hi ha."""
    return _name_overrides().get(nom, nom) if nom is not None else None


def _env(name: str) -> str | None:
    """Llegeix una variable de l'entorn o, si no hi és, del .env del projecte."""
    import os

    val = os.environ.get(name)
    if val:
        return val.strip()
    env = PROJECT_ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(name + "="):
                return line.partition("=")[2].strip().strip('"').strip("'") or None
    return None


def get_client():
    """Client del Data API de Neon amb la service_role, fixat al schema `fcbillar`.

    El Data API de Neon és PostgREST, igual que el de Supabase, així que el
    client de supabase-py hi val sense canvis: només canvia la URL base i que
    la clau és un JWT amb el claim `role: service_role`, signat amb la clau
    privada del JWKS que publica la web. Aquest rol té BYPASSRLS, com el de
    Supabase, i per tant pot escriure a totes les taules.
    """
    from supabase import create_client

    url = _env("NEON_DATA_API_URL")
    key = _env("NEON_SERVICE_ROLE_TOKEN")
    if not url:
        raise RuntimeError("Falta NEON_DATA_API_URL (entorn o .env).")
    if not key:
        raise RuntimeError("Falta NEON_SERVICE_ROLE_TOKEN (entorn o .env).")
    return create_client(url, key).schema(SCHEMA)


def get_public_client():
    """Client del Data API de c3b, schema `public` (app germana Estadístiques).

    Fins a la migració a Neon compartia projecte amb `fcbillar` i n'hi havia
    prou amb canviar d'schema. Ara c3b viu en un projecte Neon separat, així
    que cal una connexió pròpia: d'aquí que la URL sigui una altra variable.
    """
    from supabase import create_client

    url = _env("NEON_C3B_DATA_API_URL")
    key = _env("NEON_SERVICE_ROLE_TOKEN")
    if not url or not key:
        raise RuntimeError("Falta NEON_C3B_DATA_API_URL / NEON_SERVICE_ROLE_TOKEN (entorn o .env).")
    return create_client(url, key).schema("public")


#: Que el Data API no torni les files que s'escriuen o s'esborren. Per defecte
#: postgrest-py demana `return=representation`, i Neon retornava cada fila
#: publicada: era la meitat de la transferència del pla gratuït (5 GB al mes),
#: que l'octubre de 2026 es va esgotar. Qui necessiti el resultat (comptar què
#: s'ha esborrat, llegir un id) no l'ha de fer servir.
_MINIM = ReturnMethod.minimal


def _chunks(rows: list[dict], n: int = 500) -> Iterable[list[dict]]:
    for i in range(0, len(rows), n):
        yield rows[i : i + n]


def _upsert(sb, table: str, rows: list[dict], on_conflict: str, prog: Progress) -> int:
    total = 0
    for chunk in _chunks(rows):
        sb.table(table).upsert(chunk, on_conflict=on_conflict, returning=_MINIM).execute()
        total += len(chunk)
    prog("ok", f"{table}: {total} files")
    return total


#: Els codis amb què PostgREST diu «aquesta taula (o columna) encara no la veig».
#: PGRST205 = taula desconeguda, PGRST204 = columna desconeguda al cos.
_CODIS_ESQUEMA_NOU = ("PGRST204", "PGRST205")


def esquema_encara_no_hi_es(exc: Exception) -> bool:
    """L'error diu que el Data API encara no coneix la taula o la columna?

    El Data API de Neon reparteix les peticions entre diverses instàncies i
    cadascuna porta el seu cache d'esquemes. Just després d'un `CREATE TABLE` les
    respostes **alternen**: unes ja el veuen i les altres no, i la convergència
    triga de l'ordre de mitja hora. `NOTIFY pgrst, 'reload schema'` no hi arriba.

    No es pot distingir d'un DDL que no s'ha aplicat mai, i per això qui ho fa
    servir ho ha de dir ben fort en comptes de passar-hi de llarg.
    """
    text = str(exc)
    return any(codi in text for codi in _CODIS_ESQUEMA_NOU)


def publica_si_hi_es(nom: str, fn, prog: Progress) -> dict[str, int]:
    """Executa un publicador i, si la seva taula encara no existeix, avisa i segueix.

    Només s'empassa això: que el Data API digui que no coneix la taula o la
    columna. Qualsevol altre error puja, perquè una publicació que falla en
    silància és pitjor que una que peta.

    Hi és perquè una taula nova triga mitja hora a ser visible a totes les
    instàncies del Data API, i durant aquella mitja hora la publicació nocturna no
    s'ha d'aturar per una cosa que es cura sola. El que NO fa és donar-ho per bo:
    el compte queda a -1 i el missatge diu què cal fer.
    """
    try:
        return fn()
    except Exception as exc:
        if not esquema_encara_no_hi_es(exc):
            raise
        prog(
            "warn",
            f"{nom}: el Data API encara no coneix la taula. O el DDL no s'ha "
            f"aplicat, o el cache d'esquemes no ha convergit (triga ~30 min). "
            f"NO s'ha publicat res; torna-ho a provar.",
        )
        return {nom: -1}


def _definitiva_de_extras(extras_json: str | None) -> bool | None:
    """La mitjana és definitiva? El PDF/web de la FCB ho porta a la columna «Def»
    i el parser ho desa a `extras_json["definitiva"]`. None = no es sap."""
    try:
        v = (json.loads(extras_json or "{}")).get("definitiva")
    except (ValueError, AttributeError):
        return None
    return v if isinstance(v, bool) else None


def publish_rankings(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja la llesca de rànquings de la BD SQLite a Supabase. Retorna comptadors."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()
    counts: dict[str, int] = {}

    # 1. modalitats
    mods = [
        {"codi_fcb": r["codi_fcb"], "nom": r["nom"]}
        for r in conn.execute("SELECT codi_fcb, nom FROM modalitats")
    ]
    counts["modalitats"] = _upsert(sb, "modalitats", mods, "codi_fcb", prog)

    # 2. clubs
    destins = _destins_de_club(conn)
    clubs = [
        {"fcb_id": r["fcb_id"], "nom": r["nom"]}
        for r in conn.execute("SELECT fcb_id, nom FROM clubs")
        if r["fcb_id"] not in destins
    ]
    club_ids = {c["fcb_id"] for c in clubs}
    counts["clubs"] = _upsert(sb, "clubs", clubs, "fcb_id", prog)
    _reapunta_clubs_retirats(sb, destins, club_ids, prog)
    counts["clubs_retirats"] = _retira_clubs_fusionats(sb, club_ids, prog)

    # 3. players (club_fcb_id null si el club no és a la taula → respecta la FK)
    players = []
    for r in conn.execute(
        """
        SELECT p.fcb_id, p.nom, c.fcb_id AS club_fcb_id, p.seguiment
        FROM players p LEFT JOIN clubs c ON c.id = p.club_id
        """
    ):
        club = _club_fcb_publicat(destins, r["club_fcb_id"])
        club = club if club in club_ids else None
        players.append(
            {
                "fcb_id": r["fcb_id"],
                "nom": _disp(r["nom"]),
                "club_fcb_id": club,
                "seguiment": bool(r["seguiment"]),
            }
        )
    counts["players"] = _upsert(sb, "players", players, "fcb_id", prog)
    _avisa_de_pedacos(sb, {p["fcb_id"] for p in players}, prog)

    # 4. rankings
    rankings = [
        {
            "modalitat_codi": r["modalitat_codi"],
            "num_seq": r["num_seq"],
            "any_pub": r["any_pub"],
            "mes_pub": r["mes_pub"],
            "data_pub": r["data_pub"],
        }
        for r in conn.execute(
            """
            SELECT m.codi_fcb AS modalitat_codi, r.num_seq, r.any_pub, r.mes_pub, r.data_pub
            FROM rankings r JOIN modalitats m ON m.id = r.modalitat_id
            """
        )
    ]
    counts["rankings"] = _upsert(sb, "rankings", rankings, "modalitat_codi,num_seq", prog)

    # 5. ranking_entries
    entries = [
        {
            "modalitat_codi": r["modalitat_codi"],
            "num_seq": r["num_seq"],
            "player_fcb_id": r["player_fcb_id"],
            "posicio": r["posicio"],
            "mitjana_general": r["mitjana_general"],
            "mitjana_particular": r["mitjana_particular"],
            "partides": r["partides"],
            "definitiva": _definitiva_de_extras(r["extras_json"]),
        }
        for r in conn.execute(
            """
            SELECT m.codi_fcb AS modalitat_codi, r.num_seq,
                   p.fcb_id AS player_fcb_id, re.posicio,
                   re.mitjana_general, re.mitjana_particular, re.partides,
                   re.extras_json
            FROM ranking_entries re
            JOIN rankings r ON r.id = re.ranking_id
            JOIN modalitats m ON m.id = r.modalitat_id
            JOIN players p ON p.id = re.player_id
            """
        )
    ]
    try:
        counts["ranking_entries"] = _upsert(
            sb, "ranking_entries", entries, "modalitat_codi,num_seq,player_fcb_id", prog
        )
    except Exception as exc:
        # `definitiva` va arribar amb la migració 0047. Mentre el Data API no
        # en vegi la columna, els rànquings es publiquen sense.
        if not esquema_encara_no_hi_es(exc):
            raise
        prog(
            "warn",
            "ranking_entries: el Data API encara no veu `definitiva` (0047); es publica "
            "sense. Si dura més d'una hora, la migració no s'ha aplicat.",
        )
        entries = [{k: v for k, v in e.items() if k != "definitiva"} for e in entries]
        counts["ranking_entries"] = _upsert(
            sb, "ranking_entries", entries, "modalitat_codi,num_seq,player_fcb_id", prog
        )
    counts["ranking_entries_retirades"] = _retira_entrades_sobrants(sb, entries, prog)
    counts["players_provisionals_retirades"] = _retira_fitxes_provisionals(
        sb, {p["fcb_id"] for p in players}, prog
    )

    conn.close()
    return counts


#: Quants rànquings recents de cada modalitat es revisen per retirar-ne files.
#: La federació corregeix els rànquings dels últims mesos, no els de fa anys, i
#: mirar-los tots serien centenars de consultes cada nit.
_RANQUINGS_A_REVISAR = 3


def _retira_entrades_sobrants(sb, entries: list[dict], prog: Progress) -> int:
    """Treu del núvol les files dels rànquings recents que la base ja no té.

    La publicació només afegia: quan la federació treia un jugador d'un rànquing
    ja publicat, la fila vella es quedava al núvol i deixava dos jugadors a la
    mateixa posició (el 126, el novembre de 2026).
    """
    per_ranquing: dict[tuple[int, int], set[str]] = {}
    for e in entries:
        per_ranquing.setdefault((e["modalitat_codi"], e["num_seq"]), set()).add(
            str(e["player_fcb_id"])
        )
    recents: list[tuple[int, int]] = []
    for mod in {m for m, _ in per_ranquing}:
        nums = sorted((n for m, n in per_ranquing if m == mod), reverse=True)
        recents += [(mod, n) for n in nums[:_RANQUINGS_A_REVISAR]]
    fora = 0
    for mod, num in recents:
        locals_ = per_ranquing[(mod, num)]
        al_nuvol = _totes_amb(
            lambda mod=mod, num=num: (
                sb.table("ranking_entries")
                .select("player_fcb_id")
                .eq("modalitat_codi", mod)
                .eq("num_seq", num)
            )
        )
        sobrants = sorted({str(f["player_fcb_id"]) for f in al_nuvol} - locals_)
        # Un rànquing sencer que no quadra vol dir una base a mitges, no correccions.
        if len(sobrants) > max(20, len(locals_) // 10):
            prog(
                "warn",
                f"ranking_entries {mod}/{num}: {len(sobrants)} files del núvol no són a la base "
                "local; massa per retirar-les sense mirar: NO s'ha retirat res.",
            )
            continue
        for fcb in sobrants:
            sb.table("ranking_entries").delete(returning=_MINIM).eq("modalitat_codi", mod).eq(
                "num_seq", num
            ).eq("player_fcb_id", fcb).execute()
        fora += len(sobrants)
    if fora:
        prog("ok", f"ranking_entries: {fora} files retirades dels rànquings recents")
    return fora


def publish_provisional_ranking(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    modalitats: tuple[int, ...] | None = None,
) -> dict[str, int]:
    """Computa i puja el rànquing PROVISIONAL a `fcbillar.ranking_provisional`.

    Projecció del proper rànquing reusant la MATEIXA lògica que la fitxa (`rank15`):
    per cada jugador rankejat, mitjana = ΣC/ΣE sobre les seves `pending_games`
    (competicions en curs no a `games`) + les (15 − n_pending) partides MÉS RECENTS
    de `games` (dins la finestra de 24 mesos respecte del proper rànquing). Reordena
    els jugadors per aquesta mitjana efectiva i assigna posició projectada.

    Un jugador només "es mou" si té ≥1 partida pendent; altrament conserva la mitjana
    oficial per a l'ordre. Si ningú té pendents, les files es publiquen igualment amb
    els camps provisionals a NULL: `current_game_ids` (les partides que la federació
    compta ara mateix) és el que la fitxa de jugador fa servir per marcar-les.

    `modalitats` per defecte = totes les que tenen rànquing publicat."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()
    if modalitats is None:
        modalitats = tuple(
            r[0]
            for r in conn.execute(
                """SELECT DISTINCT m.codi_fcb FROM modalitats m
                   JOIN rankings r ON r.modalitat_id = m.id ORDER BY m.codi_fcb"""
            )
        )

    def _next_month(y: int, m: int) -> tuple[int, int]:
        m += 1
        if m == 8:  # el rànquing salta l'agost
            m = 9
        if m == 13:
            y, m = y + 1, 1
        return y, m

    def _month_offset(y: int, m: int, off: int) -> str:
        idx = y * 12 + (m - 1) + off
        return f"{idx // 12:04d}-{idx % 12 + 1:02d}-01"

    total = 0
    for mod in modalitats:
        rk = conn.execute(
            """SELECT r.id, r.num_seq, r.any_pub, r.mes_pub, r.data_pub
               FROM rankings r JOIN modalitats m ON m.id = r.modalitat_id
               WHERE m.codi_fcb = ? ORDER BY r.num_seq DESC LIMIT 1""",
            (mod,),
        ).fetchone()
        if rk is None:
            continue
        if rk["any_pub"] and rk["mes_pub"]:
            ny, nm = _next_month(rk["any_pub"], rk["mes_pub"])
            age_cutoff = _month_offset(ny, nm, -24)
        else:
            age_cutoff = "0000-00-00"

        entries = conn.execute(
            """SELECT p.fcb_id, e.posicio, e.mitjana_general, e.extras_json
               FROM ranking_entries e JOIN players p ON p.id = e.player_id
               WHERE e.ranking_id = ?""",
            (rk["id"],),
        ).fetchall()
        if not entries:
            continue

        mod_id = conn.execute("SELECT id FROM modalitats WHERE codi_fcb = ?", (mod,)).fetchone()[0]
        # Per jugador: (data, caramboles_propis, caramboles_rival, entrades, game_id).
        games_by: dict[str, list[tuple[str, int | None, int | None, int | None, str]]] = {}
        for r in conn.execute(
            """SELECT g.id gid, p1.fcb_id f1, g.caramboles1 c1, p2.fcb_id f2,
                      g.caramboles2 c2, g.entrades e, g.data_partida d
               FROM games g JOIN players p1 ON p1.id = g.player1_id
               JOIN players p2 ON p2.id = g.player2_id WHERE g.modalitat_id = ?""",
            (mod_id,),
        ):
            if r["d"] and r["d"] >= age_cutoff:
                games_by.setdefault(r["f1"], []).append(
                    (r["d"], r["c1"], r["c2"], r["e"], r["gid"])
                )
                games_by.setdefault(r["f2"], []).append(
                    (r["d"], r["c2"], r["c1"], r["e"], r["gid"])
                )

        # pending per jugador (de Supabase, publicat per publish_pending_games abans).
        pend: dict[str, list[tuple[int | None, int | None, int | None]]] = {}
        pdata = (
            sb.table("pending_games")
            .select("player_fcb_id, caramboles, caramboles_opp, entrades")
            .eq("modalitat_codi", mod)
            .execute()
            .data
            or []
        )
        for pr in pdata:
            pend.setdefault(pr["player_fcb_id"], []).append(
                (pr["caramboles"], pr["caramboles_opp"], pr["entrades"])
            )

        # IDs dels games que componen el rànquing OFICIAL vigent (per jugador): per
        # ressaltar "quins games computen" també als qui NO s'han mogut (autoritatiu,
        # de la federació via ranking_game_links).
        #
        # A més, el `rowid` d'aquests links == ordre de la pàgina `partideshome`
        # de la federació (agrupada per competició; dins d'un mateix dia, en ordre
        # de joc). Quan la finestra de 15 PARTEIX un dia, la federació conserva la
        # partida llistada MÉS TARD (rowid més alt = jugada més tard = més recent)
        # i en deixa fora l'anterior. Comprovat empíricament sobre 5 rànquings:
        # 265/267 casos de partició coincideixen (les 2 excepcions són partides del
        # mateix dia en competicions diferents, que la pròpia federació ordena de
        # forma inconsistent). Guardem l'ordre per usar-lo com a desempat al sort.
        links_by_fcb: dict[str, list[str]] = {}
        order_by_fcb: dict[str, dict[str, int]] = {}
        for lr in conn.execute(
            """SELECT p.fcb_id f, l.game_id gid, l.rowid rid FROM ranking_game_links l
               JOIN players p ON p.id = l.player_id_origen WHERE l.ranking_id = ?
               ORDER BY l.rowid""",
            (rk["id"],),
        ):
            links_by_fcb.setdefault(lr["f"], []).append(lr["gid"])
            order_by_fcb.setdefault(lr["f"], {})[lr["gid"]] = lr["rid"]

        # Mida de la finestra del rànquing: NO és 15 a totes les modalitats (a
        # tres bandes sí, però a lliure/quadres/banda la federació en compta 10).
        # La deduïm de les pròpies dades (cap jugador en pot tenir més que la
        # finestra), amb 15 com a xarxa si encara no hi ha links.
        win = max((len(v) for v in links_by_fcb.values()), default=15) or 15

        import json as _json

        computed: list[dict] = []
        for e in entries:
            fcb, off_pos, off_mj = e["fcb_id"], e["posicio"], e["mitjana_general"]
            try:
                off_def = bool((_json.loads(e["extras_json"] or "{}")).get("definitiva", True))
            except Exception:
                off_def = True
            pg = pend.get(fcb, [])
            n_pending = len(pg)
            # Definitiu = finestra sencera de partides computables (24 mesos). Mai
            # degradem un definitiu oficial (la nostra `games` pot ser incompleta);
            # però un no-definitiu que hi arribi amb les pendents SÍ que es promociona.
            computable = len(games_by.get(fcb, [])) + n_pending
            proj_def = off_def or (n_pending > 0 and computable >= win)
            if n_pending == 0:
                # Sense partides noves: ressaltem els games oficials que ja computen.
                # Com la projectada, de la més recent a la més antiga: l'última és la
                # que sortirà quan en jugui una altra, i el web la llegeix d'aquí.
                quan = {x[4]: x[0] for x in games_by.get(fcb, [])}
                rang = order_by_fcb.get(fcb, {})
                finestra = sorted(
                    links_by_fcb.get(fcb, []),
                    key=lambda gid: (quan.get(gid, ""), rang[gid]),
                    reverse=True,
                )
                computed.append(
                    {
                        "fcb": fcb,
                        "pos": off_pos,
                        "mj": off_mj,
                        "def": proj_def,
                        "proj": None,
                        "n": 0,
                        "eff": off_mj or 0.0,
                        "won": None,
                        "lost": None,
                        "tie": None,
                        "gids": finestra or None,
                        "cur_gids": links_by_fcb.get(fcb) or None,
                    }
                )
                continue
            # Finestra (`win`): pendents (les més recents) + les més recents de games.
            # Desempat intradia per ordre de la federació (vegeu order_by_fcb):
            # mateixa data → rowid més alt primer, perquè la federació conserva la
            # partida llistada més tard. Les partides fora del darrer rànquing
            # oficial (més antigues, sempre sota el tall) reben -1 i queden al
            # final del seu dia.
            order = order_by_fcb.get(fcb, {})
            recent = sorted(
                games_by.get(fcb, []),
                key=lambda x: (x[0], order.get(x[4], -1)),
                reverse=True,
            )
            # Una partida que la federació ja ha vist i no ha comptat no torna.
            #
            # La finestra oficial és «les últimes N que computen», i n'hi ha que la
            # federació es deixa: AMETLLER CONGOST té la del 21/03/2026 fora de la
            # seva -que recula fins a l'abril i el maig de 2025 per completar les
            # quinze- i ha tingut dos rànquings per comptar-la, l'1 i el 27 de juliol
            # de 2026. La seva mitjana oficial no s'ha mogut en cap dels dos.
            #
            # Agafant les més recents de `games` sense mirar res, la projecció la
            # tornava a posar i la fitxa la marcava com si hagués d'entrar al proper
            # rànquing. No hi entrarà: si la federació l'hagués de comptar ja ho
            # hauria fet.
            #
            # O sigui que d'abans de l'últim rànquing publicat només es projecta el
            # que ell mateix compta, i d'allà endavant, tot. Als jugadors sense cap
            # partida lligada -que no surten a la seva llista- no s'hi aplica: no
            # tenim cap finestra oficial per comparar i el que sabem és el que hi ha.
            seves = set(links_by_fcb.get(fcb, ()))
            if seves and rk["data_pub"]:
                recent = [x for x in recent if x[4] in seves or x[0] > rk["data_pub"]]
            recent_window = recent[: max(0, win - min(n_pending, win))]
            car = ent = won = lost = tie = 0

            def _tally(c, c_opp):
                nonlocal won, lost, tie
                if c is None or c_opp is None:
                    return
                if c > c_opp:
                    won += 1
                elif c < c_opp:
                    lost += 1
                else:
                    tie += 1

            for c, c_opp, en in pg[:win]:
                if c is not None and en is not None:
                    car += c
                    ent += en
                _tally(c, c_opp)
            gids: list[str] = []
            for _d, c, c_opp, en, gid in recent_window:
                if c is not None and en is not None:
                    car += c
                    ent += en
                _tally(c, c_opp)
                gids.append(gid)
            proj = (car / ent) if ent else None
            eff = proj if proj is not None else (off_mj or 0.0)
            computed.append(
                {
                    "fcb": fcb,
                    "pos": off_pos,
                    "mj": off_mj,
                    "def": proj_def,
                    "proj": proj,
                    "n": n_pending,
                    "eff": eff,
                    "won": won,
                    "lost": lost,
                    "tie": tie,
                    "gids": gids,
                    "cur_gids": links_by_fcb.get(fcb) or None,
                }
            )

        # La federació ordena TOTS els definitius (per mitjana) abans dels no
        # definitius. Respectem-ho: un no-definitiu amb 2 bones partides NO pot
        # avançar els definitius. (Projecció pilot: la condició definitiu/no es
        # conserva de l'oficial.)
        computed.sort(
            key=lambda c: (
                0 if c["def"] else 1,
                -c["eff"],
                c["pos"] if c["pos"] is not None else 1_000_000,
            )
        )
        active = [c for c in computed if c["n"] > 0]
        sb.table("ranking_provisional").delete(returning=_MINIM).eq("modalitat_codi", mod).execute()
        # Publiquem sempre, encara que ningú tingui partides noves: la fitxa de
        # jugador llegeix `current_game_ids` d'aquí per marcar quines partides
        # computen a la mitjana del rànquing vigent. Sense projecció, els camps
        # provisionals van a NULL (així cap consumidor no confon una "projecció"
        # buida amb l'oficial; el contracte ja diu que només valen si
        # partides_post > 0).
        rows = [
            {
                "modalitat_codi": mod,
                "num_seq": rk["num_seq"],
                "player_fcb_id": c["fcb"],
                "posicio_oficial": c["pos"],
                "mitjana_oficial": c["mj"],
                "posicio_provisional": i if active else None,
                "mitjana_provisional": round(c["proj"], 4) if c["proj"] is not None else None,
                "partides_post": c["n"],
                "proj_won": c["won"],
                "proj_lost": c["lost"],
                "proj_tie": c["tie"],
                "window_game_ids": c["gids"],
                "current_game_ids": c["cur_gids"],
            }
            for i, c in enumerate(computed, start=1)
        ]
        for chunk in _chunks(rows):
            sb.table("ranking_provisional").insert(chunk, returning=_MINIM).execute()
        total += len(rows)
        prog(
            "ok",
            f"ranking_provisional[{mod}]: {len(rows)} files ({len(active)} amb partides noves)",
        )

    conn.close()
    return {"ranking_provisional": total}


#: Les modalitats de les quals la federació publica rànquing de mitjana, pel seu
#: codi: tres bandes, lliure, quadre 47/2, banda i quadre 71/2. Són les que tenen
#: fila a `ranking_provisional`, i per tant les que poden tenir partides pendents.
MODALITATS_AMB_RANQUING: tuple[int, ...] = (1, 2, 3, 4, 6)


def publish_pending_games(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    modalitats: tuple[int, ...] = MODALITATS_AMB_RANQUING,
) -> dict[str, int]:
    """Publica `fcbillar.pending_games`: partides jugades en competicions EN CURS
    (copa via `copa_partides` local + opens via `open_live` a Supabase) encara NO
    presents a `games`. És la font de la projecció del proper rànquing (la fitxa i
    `ranking_provisional`). Una fila per jugador i partida (perspectiva del jugador).

    Dedup per signatura (parella de noms normalitzats + caramboles + entrades)
    contra `games`: quan la partida ja hi consta, deixa de ser pendent.

    **Totes les modalitats amb rànquing.** Fins a l'octubre de 2026 era un pilot
    de tres bandes (`modalitats=(1,)`), i la resta es quedava a mig camí: les
    partides de Lliure, Banda i Quadre de la temporada arribaven a `open_partides`
    i a `lliga4m_partides`, però no a la fitxa del jugador ni al rànquing
    provisional, que deia «0 amb partides noves» a quatre modalitats cada nit.
    La taula ja portava `modalitat_codi` i tots els qui la llegeixen filtren per
    ell, o sigui que no ha calgut canviar-ne la forma: per a tres bandes surten
    les mateixes files d'abans, i les altres modalitats hi tenen les seves.

    D'on surt cada modalitat:

    - la **Copa** només a tres bandes, que és l'única que s'hi juga;
    - els **torneigs individuals** de la temporada (opens i campionats), cadascun
      a la modalitat que diu el seu nom;
    - la **lliga**, per la modalitat de cada partida: la de 4 Modalitats en
      porta una de cada a cada encontre;
    - els **opens en directe**, per la modalitat de l'open.

    **Qui no té fitxa no hi surt.** Una fila és d'un jugador, i ha de ser d'un amb
    llicència: els noms que no casen amb cap fitxa (algú que s'acaba de federar i
    encara no ha sortit a cap rànquing) i les fitxes de pedaç (`name:…`) es
    queden fora, com abans. No és que no interessin: és que no hi ha on
    penjar-les. `ranking_provisional` només té files dels jugadors del rànquing
    vigent, l'app del club i c3b van per número de llicència, i una fitxa de
    pedaç canvia d'identificador el dia que arriba la llicència —al núvol en
    quedaria una de duplicada, que és un problema que ja coneixem
    (`_avisa_de_pedacos`). El que sí que es fa ara és DIR-HO: quantes partides i
    de quants jugadors s'han quedat fora, a cada modalitat. I la partida no es
    perd per al rival, que la té a la seva fitxa amb el nom del contrari.
    """
    import re as _re
    import unicodedata as _ud

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    def _nm(s: str | None) -> str:
        s = "".join(c for c in _ud.normalize("NFD", s or "") if _ud.category(c) != "Mn")
        return " ".join(s.strip().lower().split())

    def _sig(na, ca, nb, cb, ent) -> str:
        a, b = sorted(
            [
                f"{_nm(na)}:{'' if ca is None else ca}",
                f"{_nm(nb)}:{'' if cb is None else cb}",
            ]
        )
        return f"{a}|{b}|{'' if ent is None else ent}"

    _MODNM = {1: "Tres Bandes", 2: "Lliure", 3: "Quadre 47/2", 4: "Banda", 6: "Quadre 71/2"}
    nom2fcb: dict[str, str] = {}
    for r in conn.execute("SELECT nom, fcb_id FROM players"):
        nom2fcb.setdefault(_nm(r["nom"]), r["fcb_id"])

    # La temporada en curs, i no un id escrit al codi.
    #
    # Aquí hi havia `ti.temporada_id = 1`, que és la 2025-26. Quan va començar la
    # 2026-27 —que porta l'id 118604— aquesta font va quedar publicant els
    # torneigs de l'any passat i cap dels d'ara, sense fallar. És el mateix error
    # que el `36` escrit a `ingest-lliga`, amb una altra cara: les dues partides
    # que SÁEZ ROMERO va jugar el 2026-09-19 a la pre-prèvia de 2a no arribaven a
    # la seva fitxa, i no hi havia manera de veure per què.
    fila_temp = conn.execute("SELECT id FROM temporades ORDER BY nom DESC LIMIT 1").fetchone()
    temporada_actual = fila_temp[0] if fila_temp else None

    # open_live es llegeix una sola vegada (Neon).
    live_rows = (
        sb.table("open_live").select("modality, payload_json, captured_at").execute().data or []
    )

    total = 0
    #: Cada fila que no s'ha pogut penjar de ningú, per dir-ne el recompte: la
    #: competició, la font, el nom del rival i la signatura. Qui no té fitxa no
    #: té cap identificador, i és el rival qui identifica la partida.
    sense_fitxa: set[tuple[str, str, str, str]] = set()
    for mod in modalitats:
        mrow = conn.execute("SELECT id FROM modalitats WHERE codi_fcb = ?", (mod,)).fetchone()
        if mrow is None:
            continue
        mod_id = mrow[0]

        game_sigs: set[str] = set()
        for r in conn.execute(
            """SELECT p1.nom n1, g.caramboles1 c1, p2.nom n2, g.caramboles2 c2, g.entrades e
               FROM games g JOIN players p1 ON p1.id = g.player1_id
               JOIN players p2 ON p2.id = g.player2_id WHERE g.modalitat_id = ?""",
            (mod_id,),
        ):
            game_sigs.add(_sig(r["n1"], r["c1"], r["n2"], r["c2"], r["e"]))

        out: dict[tuple[str, str], dict] = {}
        ja_sense_fitxa = len(sense_fitxa)

        def _add(pf, opp_nom, opp_fcb, car, car_opp, ent, serie, comp, font, sig, cap, data=None):
            # Només jugadors amb fcb_id federatiu real. Vegeu «Qui no té fitxa no
            # hi surt» a la capçalera: es compten, que és el que no es feia.
            if pf is None or str(pf).startswith("name:"):
                sense_fitxa.add((comp, font, _nm(opp_nom), sig))
                return
            out.setdefault(
                (pf, sig),
                {
                    "player_fcb_id": pf,
                    "modalitat_codi": mod,
                    "signatura": sig,
                    "competicio": comp,
                    "font": font,
                    "opponent_nom": opp_nom,
                    "opponent_fcb_id": opp_fcb,
                    "caramboles": car,
                    "caramboles_opp": car_opp,
                    "entrades": ent,
                    "serie": serie,
                    "captured_at": cap,
                    # El dia que es va jugar.
                    #
                    # Hi ha de ser. `public.partides` de c3b creua les partides
                    # federatives amb les del jugador PER DATA (signatura + cognom
                    # del rival + data més propera) i insereix les que no hi troba;
                    # una fila sense data no casa amb res i tampoc no s'hi pot
                    # inserir, o sigui que desapareixia en silància. És el que
                    # passava amb les partides de lliga jugades i encara no
                    # publicades al rànquing: sortien a la fitxa i no a c3b.
                    #
                    # A la lliga és la data de la JORNADA i no el dia exacte: el web
                    # nou no publica cap data per partida i un encontre avançat es
                    # juga dies abans. És el que tenim, i val més que no res.
                    "data": data,
                },
            )

        # --- COPA (Copa Catalana = 3 bandes → només modalitat 1) ---
        if mod == 1:
            for r in conn.execute(
                """SELECT local_nom, local_caramboles, local_serie, visitant_nom,
                          visitant_caramboles, visitant_serie, entrades FROM copa_partides"""
            ):
                if not r["entrades"] or r["entrades"] <= 0:
                    continue  # fixture no jugada (caramboles 0-0, sense entrades)
                sig = _sig(
                    r["local_nom"],
                    r["local_caramboles"],
                    r["visitant_nom"],
                    r["visitant_caramboles"],
                    r["entrades"],
                )
                if sig in game_sigs:
                    continue
                lf = nom2fcb.get(_nm(r["local_nom"]))
                vf = nom2fcb.get(_nm(r["visitant_nom"]))
                _add(
                    lf,
                    r["visitant_nom"],
                    vf,
                    r["local_caramboles"],
                    r["visitant_caramboles"],
                    r["entrades"],
                    r["local_serie"],
                    "Copa",
                    "copa",
                    sig,
                    None,
                )
                _add(
                    vf,
                    r["local_nom"],
                    lf,
                    r["visitant_caramboles"],
                    r["local_caramboles"],
                    r["entrades"],
                    r["visitant_serie"],
                    "Copa",
                    "copa",
                    sig,
                    None,
                )

        # --- TORNEIGS INDIVIDUALS de la temporada en curs (torneig_partides) ---
        # Partides reals d'opens i campionats, encara NO al rànquing oficial (dedup
        # per signatura contra `games`). Cobreix l'OPEN ja acabat però no absorbit
        # pel rànquing mensual (cas Costa Daurada): mentre open_live només té els
        # opens EN DIRECTE, aquesta font manté la pendència fins que la ingesta
        # oficial els incorpora a `games`.
        #
        # La modalitat de cada torneig viu al NOM (`torneigs_individuals.
        # modalitat_id` és NULL als de la 2026-27), i es llegeix amb la mateixa
        # funció que etiqueta els opens al web: «OPEN LLIURE PUNT D'ATAC» és
        # Lliure, «QUADRE 47/2 - HONOR» és Quadre 47/2. Un nom que no en digui cap
        # (BIATHLO, 5 QUILLES) no és de cap modalitat amb rànquing i no entra
        # enlloc. Els femenins tampoc, com fins ara.
        modname = _MODNM.get(mod)
        for r in conn.execute(
            """SELECT ti.nom comp, tp.player1_nom n1, tp.caramboles1 c1, tp.serie1 s1,
                      tp.player2_nom n2, tp.caramboles2 c2, tp.serie2 s2, tp.entrades e,
                      tp.data
               FROM torneig_partides tp
               JOIN torneigs_individuals ti
                 ON ti.torneig_id_extern = tp.torneig_id_extern
                    AND ti.divisio_id_extern = tp.divisio_id_extern
               WHERE ti.temporada_id = ? AND ti.nom NOT LIKE '%FEMENI%'""",
            (temporada_actual,),
        ):
            if _open_modality(r["comp"] or "") != modname:
                continue
            if not r["e"] or r["e"] <= 0:
                continue
            sig = _sig(r["n1"], r["c1"], r["n2"], r["c2"], r["e"])
            if sig in game_sigs:
                continue
            comp = (
                _re.sub(r"^OPEN\s+TRES BANDES\s+", "", r["comp"] or "", flags=_re.I).strip()
                or "Open"
            )
            lf = nom2fcb.get(_nm(r["n1"]))
            vf = nom2fcb.get(_nm(r["n2"]))
            _add(
                lf,
                r["n2"],
                vf,
                r["c1"],
                r["c2"],
                r["e"],
                r["s1"],
                comp,
                "open",
                sig,
                None,
                r["data"],
            )
            _add(
                vf,
                r["n1"],
                lf,
                r["c2"],
                r["c1"],
                r["e"],
                r["s2"],
                comp,
                "open",
                sig,
                None,
                r["data"],
            )

        # --- OPENS EN CURS (open_live) ---
        for ol in live_rows:
            payload = ol.get("payload_json") or {}
            if (ol.get("modality") or _open_modality(payload.get("name") or "")) != modname:
                continue
            cap = ol.get("captured_at")
            comp = _re.sub(
                r"\s*-\s*[ÚU]NICA\s*$", "", payload.get("name") or "", flags=_re.I
            ).strip()
            pids = payload.get("player_ids") or {}

            def _pid(n):
                return pids.get(n) or nom2fcb.get(_nm(n))

            def _match(m, dia=None):
                if not m.get("is_played"):
                    return
                na, nb = m.get("player_a"), m.get("player_b")
                ca, cb, ent = m.get("caramboles_a"), m.get("caramboles_b"), m.get("entrades")
                if not ent or ent <= 0:
                    return  # marcada jugada però sense entrades: descartem
                sig = _sig(na, ca, nb, cb, ent)
                if sig in game_sigs:
                    return
                fa, fb = _pid(na), _pid(nb)
                _add(
                    fa,
                    nb,
                    fb,
                    ca,
                    cb,
                    ent,
                    m.get("serie_major_a"),
                    comp,
                    "open_live",
                    sig,
                    cap,
                    dia,
                )
                _add(
                    fb,
                    na,
                    fa,
                    cb,
                    ca,
                    ent,
                    m.get("serie_major_b"),
                    comp,
                    "open_live",
                    sig,
                    cap,
                    dia,
                )
                # La mateixa partida ja pot haver entrat com a torneig, amb el primer dia
                # de l'open a totes: el dia del grup o de la ronda és el que es va jugar.
                for pf in (fa, fb):
                    if dia and (pf, sig) in out:
                        out[(pf, sig)]["data"] = dia

            for ph in payload.get("phases", []):
                # El dia, del PDF d'horaris; si no n'hi ha, el que el portal dona a la
                # fase. Sense data, c3b no les mostra (vegeu `_add`).
                for grp in ph.get("groups", []):
                    dia = (grp.get("schedule") or {}).get("date") or grp.get("date")
                    for m in grp.get("matches", []):
                        _match(m, dia)
                for m in ph.get("ko_matches", []):
                    _match(m, (m.get("schedule") or {}).get("date") or ph.get("date"))

        # --- LLIGA: partides jugades encara no al rànquing oficial (lliga_pending_partides) ---
        # Capturades per ingest_lliga_encontre (promocions/finals i jornades recents)
        # abans que partideshome les pugi a `games`. Dedup per signatura contra `games`:
        # en incorporar-les la ingesta oficial, deixen de ser pendents.
        #
        # Només les de la temporada en curs. Una partida de lliga que no arriba
        # mai a `games` (una promoció, una final, una signatura que no casa) es
        # quedava pendent per sempre: el novembre de 2026 encara es publicava un
        # JIMÉNEZ GALERA - ORTIZ ALAMILLO del 18/09/2021, i la fitxa el donava
        # per jugat el dia que els dos clubs s'havien de trobar. Sense data no es
        # pot saber de quina temporada és, i tampoc no hi entra.
        from fcbillar.calendari_fed import temporada_actual as any_temporada

        inici_temporada = f"{any_temporada()}-08-01"
        for r in conn.execute(
            """SELECT competicio, player1_nom n1, caramboles1 c1, serie1 s1,
                      player2_nom n2, caramboles2 c2, serie2 s2, entrades e, data
               FROM lliga_pending_partides WHERE modalitat_codi = ? AND data >= ?""",
            (mod, inici_temporada),
        ):
            if not r["e"] or r["e"] <= 0:
                continue
            sig = _sig(r["n1"], r["c1"], r["n2"], r["c2"], r["e"])
            if sig in game_sigs:
                continue
            lf = nom2fcb.get(_nm(r["n1"]))
            vf = nom2fcb.get(_nm(r["n2"]))
            comp = r["competicio"] or "Lliga"
            _add(
                lf,
                r["n2"],
                vf,
                r["c1"],
                r["c2"],
                r["e"],
                r["s1"],
                comp,
                "lliga",
                sig,
                None,
                r["data"],
            )
            _add(
                vf,
                r["n1"],
                lf,
                r["c2"],
                r["c1"],
                r["e"],
                r["s2"],
                comp,
                "lliga",
                sig,
                None,
                r["data"],
            )

        sb.table("pending_games").delete(returning=_MINIM).eq("modalitat_codi", mod).execute()
        rows = list(out.values())
        # Les actes mal picades apuntades a mà: vegeu `fcbillar.correccions`. Va
        # aquí perquè el rànquing provisional es calcula d'aquestes mateixes files.
        from fcbillar import correccions as _correccions

        _correccions.aplica_a_pendents(rows, _correccions.llegeix(), prog)
        for chunk in _chunks(rows):
            sb.table("pending_games").insert(chunk, returning=_MINIM).execute()
        total += len(rows)
        prog("ok", f"pending_games[{mod}]: {len(rows)} files")
        fora = len(sense_fitxa) - ja_sense_fitxa
        if fora:
            prog(
                "warn",
                f"pending_games[{mod}]: {fora} partides d'algú sense fitxa (acabat de "
                f"federar o amb fitxa de pedaç) no tenen on penjar-se; el rival sí que "
                f"la té a la seva.",
            )

    conn.close()
    return {"pending_games": total, "pending_sense_fitxa": len(sense_fitxa)}


def publish_games(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les partides (per a la fitxa de jugador) a Supabase. FASE 2."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    import re as _re
    import unicodedata as _ud

    def _nm(s):
        s = "".join(c for c in _ud.normalize("NFD", s or "") if _ud.category(c) != "Mn")
        return " ".join(s.strip().lower().split())

    # Lligues multi-modalitat (4 modalitats / Catalana) vs 3 bandes pures.
    multimod = {3, 7, 9, 13, 18, 22, 25, 27, 31, 33, 35, 37}

    # Signatura de partida d'open → nom de l'open (per etiquetar les INDIVIDUAL).
    open_nom = {
        (r["torneig_id_extern"], r["divisio_id_extern"]): r["nom"]
        for r in conn.execute(
            "SELECT torneig_id_extern, divisio_id_extern, nom FROM torneigs_individuals"
        )
    }

    def _sigkey(p1n, c1, p2n, c2, ent):
        return (frozenset({(_nm(p1n), c1), (_nm(p2n), c2)}), ent)

    open_sig: dict = {}  # key -> (nom_open, {norm_nom: serie})
    try:
        tp_rows = conn.execute("SELECT * FROM torneig_partides").fetchall()
    except sqlite3.OperationalError:
        tp_rows = []
    for r in tp_rows:
        nom = open_nom.get((r["torneig_id_extern"], r["divisio_id_extern"]))
        if not nom:
            continue
        nom = _re.sub(r"\s*-\s*[ÚU]NICA\s*$", "", nom, flags=_re.I).strip()
        key = _sigkey(
            r["player1_nom"], r["caramboles1"], r["player2_nom"], r["caramboles2"], r["entrades"]
        )
        open_sig[key] = (
            nom,
            {_nm(r["player1_nom"]): r["serie1"], _nm(r["player2_nom"]): r["serie2"]},
        )

    copa_sig: dict = {}  # key -> {norm_nom: serie}
    try:
        cp_rows = conn.execute(
            "SELECT local_nom, local_caramboles, local_serie, visitant_nom, "
            "visitant_caramboles, visitant_serie, entrades FROM copa_partides"
        ).fetchall()
    except sqlite3.OperationalError:
        cp_rows = []
    for r in cp_rows:
        key = _sigkey(
            r["local_nom"],
            r["local_caramboles"],
            r["visitant_nom"],
            r["visitant_caramboles"],
            r["entrades"],
        )
        copa_sig[key] = {
            _nm(r["local_nom"]): r["local_serie"],
            _nm(r["visitant_nom"]): r["visitant_serie"],
        }

    # Índex de participació: norm(jugador) -> {(nom_torneig, modalitat, temporada)}.
    # Permet etiquetar games INDIVIDUAL quan no hi ha la partida exacta scrapejada:
    # si A i B van participar al mateix torneig (mateixa modalitat+temporada), el
    # joc és d'aquell torneig (van jugar-hi l'un contra l'altre).
    part_idx: dict = {}
    for r in conn.execute(
        """SELECT p.nom pname, ti.nom tnom, m.codi_fcb modc, te.nom season
           FROM torneig_participants tp JOIN torneigs_individuals ti ON ti.id=tp.torneig_id
           JOIN players p ON p.id=tp.player_id JOIN modalitats m ON m.id=ti.modalitat_id
           LEFT JOIN temporades te ON te.id=ti.temporada_id"""
    ):
        tnom = _re.sub(r"\s*-\s*[ÚU]NICA\s*$", "", r["tnom"] or "", flags=_re.I).strip()
        part_idx.setdefault(_nm(r["pname"]), set()).add((tnom, r["modc"], r["season"]))

    def _season_of(ds):
        if not ds:
            return None
        y, mo = int(ds[:4]), int(ds[5:7])
        return f"{y}-{y + 1}" if mo >= 8 else f"{y - 1}-{y}"

    _MODNM = {1: "Tres Bandes", 2: "Lliure", 3: "Quadre 47/2", 4: "Banda", 6: "Quadre 71/2"}
    _CHMODS = ("TRES BANDES", "3 BANDES", "BANDA", "LLIURE", "QUADRE 47/2", "QUADRE 71/2", "QUADRE")

    def _norm_label(label, modc):
        """Unifica etiquetes equivalents (campionats de Catalunya, variants 3B)."""
        if not label or label == "INDIVIDUAL" or label.startswith("Lliga") or label == "COPA":
            return label
        u = label.upper()
        # Opens i altres torneigs propis: només normalitzar "3 BANDES" -> "TRES BANDES".
        if any(k in u for k in ("OPEN", "MEMORIAL", "CIUTAT", "TROFEU", "PROVINCIAL")):
            return label.replace("3 BANDES", "TRES BANDES").replace("3 Bandes", "Tres Bandes")
        # Campionat de Catalunya (per modalitat): unifica totes les variants.
        mn = _MODNM.get(modc)
        if mn and (
            "CAMPIONAT" in u
            or "ABSOLUT" in u
            or "CATALUNYA" in u
            or any(u == m or u.startswith(m + " ") or u.startswith(m + "-") for m in _CHMODS)
        ):
            return f"Camp. Catalunya {mn}"
        return label.replace("3 BANDES", "TRES BANDES")

    def enrich(r):
        """Retorna (etiqueta_competicio, serie1, serie2) enriquint des d'opens/copa."""
        comp, lliga_id = r["competicio"], r["lliga_id"]
        s1, s2 = r["serie_max1"], r["serie_max2"]
        label = comp
        if comp == "LLIGA":
            if lliga_id is not None:
                label = "Lliga 4 Modalitats" if lliga_id in multimod else "Lliga 3 Bandes"
            elif r["modalitat_codi"] != 1:
                # Sense encontre: un joc que NO és de 3 bandes només pot venir
                # de la lliga de 4 modalitats (la lliga 3 bandes només té 3 b).
                label = "Lliga 4 Modalitats"
            else:
                label = "Lliga 3 Bandes"
        elif comp == "INDIVIDUAL":
            hit = open_sig.get(
                _sigkey(
                    r["player1_nom"],
                    r["caramboles1"],
                    r["player2_nom"],
                    r["caramboles2"],
                    r["entrades"],
                )
            )
            # Font primària: el vincle exacte persistit a games.torneig_id
            # (linking.py). Validat localment i consistent amb la BD; substitueix
            # el recàlcul de signatura. La sèrie encara s'enriqueix des de la
            # partida de campionat exacta (open_sig) quan la tenim.
            tnom = r["torneig_nom"]
            if tnom:
                label = _re.sub(r"\s*-\s*[ÚU]NICA\s*$", "", tnom, flags=_re.I).strip()
                if hit:
                    if s1 is None:
                        s1 = hit[1].get(_nm(r["player1_nom"]))
                    if s2 is None:
                        s2 = hit[1].get(_nm(r["player2_nom"]))
            elif hit:
                label = hit[0]
                if s1 is None:
                    s1 = hit[1].get(_nm(r["player1_nom"]))
                if s2 is None:
                    s2 = hit[1].get(_nm(r["player2_nom"]))
            else:
                # Fallback (sense vincle exacte): torneig compartit. NOMÉS si és
                # INEQUÍVOC — un sol torneig de la mateixa modalitat i de la
                # TEMPORADA de la partida. Si no, es queda l'etiqueta genèrica.
                #
                # Abans agafava `cands[0]` i tenia dos forats: (a) si cap candidat
                # no era de la temporada de la partida, es quedava amb els d'ALTRES
                # temporades —336 partides mal etiquetades, p.ex. una del 18-07-2026
                # sortia com a "OPEN TRES BANDES SANTS", que aquests dos jugadors
                # havien disputat el 2023-24, en comptes del VI Open Mataró—; i
                # (b) `cands` venia d'un set, o sigui que entre diversos empatats
                # en triava un a l'atzar i podia canviar d'una publicació a l'altra.
                # Val més no dir res que dir-ho malament.
                season = _season_of(r["data_partida"])
                if season:
                    shared = part_idx.get(_nm(r["player1_nom"]), set()) & part_idx.get(
                        _nm(r["player2_nom"]), set()
                    )
                    noms = {t[0] for t in shared if t[1] == r["modalitat_codi"] and t[2] == season}
                    if len(noms) == 1:
                        label = next(iter(noms))
        elif comp == "COPA":
            sm = copa_sig.get(
                _sigkey(
                    r["player1_nom"],
                    r["caramboles1"],
                    r["player2_nom"],
                    r["caramboles2"],
                    r["entrades"],
                )
            )
            if sm:
                if s1 is None:
                    s1 = sm.get(_nm(r["player1_nom"]))
                if s2 is None:
                    s2 = sm.get(_nm(r["player2_nom"]))
        # Guàrdies de sanitat: la sèrie no pot superar les caramboles del jugador;
        # a 3 bandes és impossible superar ~20 (error de parsing si ho fa).
        cap = 20 if r["modalitat_codi"] == 1 else None
        if s1 is not None and (
            (r["caramboles1"] is not None and s1 > r["caramboles1"]) or (cap and s1 > cap)
        ):
            s1 = None
        if s2 is not None and (
            (r["caramboles2"] is not None and s2 > r["caramboles2"]) or (cap and s2 > cap)
        ):
            s2 = None
        return _norm_label(label, r["modalitat_codi"]), s1, s2

    # Mitjana de rànquing de cada jugador quan es va jugar la partida (per al
    # detall de les branques de l'aranya). Mateix càlcul que les franges.
    from fcbillar.analytics import rank_ratings_by_game

    rank_at: dict[tuple, float] = {}
    for (codi,) in conn.execute("SELECT codi_fcb FROM modalitats"):
        rank_at.update(rank_ratings_by_game(conn, codi))

    games = []
    for r in conn.execute(
        """
        SELECT g.id, g.data_partida, m.codi_fcb AS modalitat_codi,
               g.player1_id, g.player2_id,
               comp.nom AS competicio, en.lliga_id AS lliga_id,
               ti.nom AS torneig_nom,
               p1.fcb_id AS player1_fcb_id, p1.nom AS player1_nom,
               g.caramboles1, g.serie_max1,
               p2.fcb_id AS player2_fcb_id, p2.nom AS player2_nom,
               g.caramboles2, g.serie_max2,
               g.entrades, pw.fcb_id AS guanyador_fcb_id
        FROM games g
        JOIN modalitats m ON m.id = g.modalitat_id
        LEFT JOIN competicions comp ON comp.id = g.competicio_id
        LEFT JOIN encontres_lliga en ON en.id = g.encontre_lliga_id
        LEFT JOIN torneigs_individuals ti ON ti.id = g.torneig_id
        JOIN players p1 ON p1.id = g.player1_id
        JOIN players p2 ON p2.id = g.player2_id
        LEFT JOIN players pw ON pw.id = g.guanyador_id
        """
    ):
        label, s1, s2 = enrich(r)
        games.append(
            {
                "id": r["id"],
                "data_partida": r["data_partida"],
                "modalitat_codi": r["modalitat_codi"],
                "competicio": label,
                "player1_fcb_id": r["player1_fcb_id"],
                "player1_nom": _disp(r["player1_nom"]),
                "caramboles1": r["caramboles1"],
                "serie_max1": s1,
                "player2_fcb_id": r["player2_fcb_id"],
                "player2_nom": _disp(r["player2_nom"]),
                "caramboles2": r["caramboles2"],
                "serie_max2": s2,
                "entrades": r["entrades"],
                "guanyador_fcb_id": r["guanyador_fcb_id"],
                "mitjana_rank1": rank_at.get((r["id"], r["player1_id"])),
                "mitjana_rank2": rank_at.get((r["id"], r["player2_id"])),
            }
        )
    n = _upsert(sb, "games", games, "id", prog)
    conn.close()
    return {
        "games": n,
        "games_retirades": _retira_games_sobrants(sb, {g["id"] for g in games}, prog),
    }


#: Més partides de sobra que això al núvol no es retiren: vol dir que la base
#: local no és la de la reingesta (un PC amb la base a mitges), no que n'hi hagi
#: tantes d'esborrades.
_MAX_GAMES_A_RETIRAR = 200


def _retira_games_sobrants(sb, locals_: set[str], prog: Progress) -> int:
    """Treu del núvol les partides que la base local ja no té.

    La publicació només afegia i actualitzava: una partida fusionada amb una
    altra (`dedup-games`) o reidentificada es quedava al núvol per sempre, i la
    fitxa la comptava dues vegades.
    """
    if not locals_:
        return 0
    al_nuvol = {f["id"] for f in _totes_amb(lambda: sb.table("games").select("id").order("id"))}
    sobrants = sorted(al_nuvol - locals_)
    if not sobrants:
        return 0
    limit = max(_MAX_GAMES_A_RETIRAR, len(al_nuvol) // 100)
    if len(sobrants) > limit:
        prog(
            "warn",
            f"games: {len(sobrants)} partides del núvol no són a la base local; són massa "
            f"(més de {limit}) per retirar-les sense mirar: NO s'ha retirat res.",
        )
        return 0
    for i in range(0, len(sobrants), 100):
        sb.table("games").delete(returning=_MINIM).in_("id", sobrants[i : i + 100]).execute()
    prog("ok", f"games: {len(sobrants)} partides retirades (ja no són a la base local)")
    return len(sobrants)


def publish_rating_buckets(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Precomputa i puja el rendiment per nivell d'oponent (aranya de la fitxa).

    Franges d'igual amplada amb els extrems oberts + indicadors (índex ponderat,
    creuament 50%), per a **totes les modalitats** (s'adapten soles a cada escala). La
    lògica viu a `fcbillar.analytics` perquè local (API) i núvol calculin idèntic."""
    from fcbillar.analytics import rating_breakdown

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    fcb_by_pid = {r["id"]: r["fcb_id"] for r in conn.execute("SELECT id, fcb_id FROM players")}
    mods = [
        r["codi_fcb"] for r in conn.execute("SELECT codi_fcb FROM modalitats ORDER BY codi_fcb")
    ]

    bucket_rows, index_rows = [], []
    for codi in mods:
        data = rating_breakdown(conn, codi, None)
        for pid, prof in data.items():
            fid = fcb_by_pid.get(pid)
            if not fid:
                continue
            for b in prof["buckets"]:
                bucket_rows.append(
                    {
                        "player_fcb_id": fid,
                        "modalitat_codi": codi,
                        "bucket": f"b{b['order']}",
                        "bucket_order": b["order"],
                        "label": b["label"],
                        "rating_min": b["rating_min"],
                        "rating_max": b["rating_max"],
                        "wins": b["wins"],
                        "losses": b["losses"],
                        "draws": b["draws"],
                    }
                )
            index_rows.append(
                {
                    "player_fcb_id": fid,
                    "modalitat_codi": codi,
                    "weighted_index": prof["weighted_index"],
                    "crossover": prof["crossover"],
                    "total_games": prof["total"],
                }
            )
        prog("ok", f"rating modalitat {codi}: {len(data)} jugadors")
    conn.close()

    sb = get_client()
    # Recalcul complet: esborrem totes les files (totes les modalitats) abans
    # d'inserir perquè l'upsert no deixi franges/índexs orfes.
    sb.table("player_rating_buckets").delete(returning=_MINIM).gt("modalitat_codi", 0).execute()
    n = _upsert(
        sb, "player_rating_buckets", bucket_rows, "player_fcb_id,modalitat_codi,bucket", prog
    )
    sb.table("player_rating_index").delete(returning=_MINIM).gt("modalitat_codi", 0).execute()
    ni = _upsert(sb, "player_rating_index", index_rows, "player_fcb_id,modalitat_codi", prog)
    return {"player_rating_buckets": n, "player_rating_index": ni}


#: Per FORÇAR la lliga de Tres Bandes que es publica. `None`, que és el normal,
#: vol dir «la que la federació té oberta», i es resol a `lliga_a_publicar`.
#:
#: Fins a l'octubre de 2026 aquí hi deia `38`, i abans `36`. La federació estrena
#: id cada temporada i no segueix cap patró que es pugui calcular (34 va ser la
#: 2024-25, 36 la 2025-26, 38 la 2026-27; els senars del mig són les de 4
#: Modalitats), o sigui que s'havia de canviar a mà cada any. I mentre no es
#: canviava no fallava res: la ingesta ja seguia el llistat de la federació i
#: portava la temporada nova, la publicació seguia amb el número vell, i el web
#: ensenyava la temporada passada com si fos la d'ara. És exactament el que va
#: passar el setembre de 2026.
#:
#: Ara surt del mateix llistat que fa servir la ingesta (`fcbillar.en_curs`). El
#: nom es queda per a qui en vulgui publicar una de concreta des d'un script o
#: un test; des de la línia d'ordres, `FCB_LLIGA_3B_ID=<id>`.
LLIGA_3B_ID: int | None = None

#: El mateix per a la Lliga Catalana de 4 Modalitats (`FCB_LLIGA_4M_ID`).
#:
#: Es publica a les seves taules (`lliga4m_*`) i no a les de Tres Bandes: l'app
#: del club i /lliga llegeixen aquelles sense filtrar per lliga, i una segona
#: lliga a dins se'ls barrejaria amb la primera.
LLIGA_4M_ID: int | None = None


def lliga_a_publicar(mena: str, lliga_id: int | None = None, db_path: Path | None = None) -> int:
    """L'id de la lliga de Tres Bandes (`'3B'`) o de 4 Modalitats (`'4M'`) a publicar.

    Mana, per ordre: el `lliga_id` que es passa a la funció de publicació (per
    tornar a publicar una temporada passada), la constant de sobre si algú l'ha
    posada, la variable d'entorn, i si no hi ha res de tot això —que és el cas
    de cada nit— la que la federació té al seu llistat.

    Si no se'n pot determinar cap, `en_curs.NoDeterminat`. A posta no hi ha cap
    id de reserva: publicar una lliga vella sense dir-ho és pitjor que no
    publicar-ne cap i que es vegi.
    """
    from fcbillar import en_curs

    if lliga_id is not None:
        return lliga_id
    forcada = LLIGA_3B_ID if mena == en_curs.MENA_3B else LLIGA_4M_ID
    if forcada is not None:
        return forcada
    db_path = Path(db_path or get_settings().db_path)
    if not db_path.exists():
        # `sqlite3.connect` la crearia buida, i una base buida que no hi era fa
        # més mal que no tenir-ne: el següent que la troba es pensa que és la bona.
        raise en_curs.NoDeterminat(
            f"No hi ha base de dades a {db_path}: no puc saber quina lliga és la d'enguany."
        )
    conn = sqlite3.connect(str(db_path))
    try:
        return en_curs.lliga_en_curs(conn, mena)
    finally:
        conn.close()


class _TaulesLliga(NamedTuple):
    """On es publica una lliga: les quatre taules que en porten la temporada."""

    groups: str
    standings: str
    encontres: str
    partides: str


_TAULES_3B = _TaulesLliga("lliga_groups", "lliga_standings", "lliga_encontres", "lliga_partides")
#: Les mateixes quatre, amb les mateixes columnes, per a la de 4 Modalitats
#: (migració 0030).
_TAULES_4M = _TaulesLliga(
    "lliga4m_groups", "lliga4m_standings", "lliga4m_encontres", "lliga4m_partides"
)


def _fetch_official_lliga_standings(
    group_keys: list[tuple[int, int]], prog: Progress, lliga: int
) -> dict[tuple[int, int], list]:
    """Scrapeja la classificació OFICIAL (live) de cada grup d'una lliga.

    Retorna {(divisio_id, grup_id): [LligaClassificacioRow]}. És la font de
    veritat per a posició + punts (penalitzacions i desempat ja aplicats).
    Robust: si l'scraper no arrenca o un grup falla, l'omet i el caller cau a
    l'ordre calculat des dels encontres per a aquell grup.
    """
    out: dict[tuple[int, int], list] = {}
    try:
        from fcbillar.config import get_settings
        from fcbillar.scraper.client import ScraperClient
        from fcbillar.scraper.parsers import parse_lliga_classificacio
        from fcbillar.scraper.urls import lligues_classificacio
    except Exception as e:  # pragma: no cover - dependència de scraper absent
        prog("warn", f"classificació oficial: import fallit ({e}); s'usa l'ordre calculat")
        return out

    settings = get_settings()
    base = settings.base_url.rstrip("/")
    try:
        with ScraperClient(settings) as cl:
            for div, gid in group_keys:
                # La munta `urls.py` i no aquí: el camí va canviar de
                # `/ca/lligues/...` a `/frontend/lligues/...` amb el web nou, i
                # una còpia a mà d'una URL és una còpia que no se n'assabenta.
                url = lligues_classificacio(lliga, div, gid, base)
                try:
                    rows = parse_lliga_classificacio(cl.fetch_html(url))
                except Exception as e:
                    prog("warn", f"classificació oficial {div}/{gid} fallida: {e}")
                    continue
                if rows:
                    out[(div, gid)] = rows
    except Exception as e:
        prog("warn", f"scraper classificació oficial no disponible ({e}); ordre calculat")
    prog("ok", f"classificació oficial: {len(out)}/{len(group_keys)} grups")
    return out


def _equip_id_oficial(equip_text: str, equips: dict, repo) -> int | None:
    """De «C.B. BANYOLES "A"» al nostre `equips.id`, si el tenim.

    És el segon intent, per a les files de la classificació oficial que
    `_match_official_rows` no ha sabut col·locar. Sense ell aquelles files es
    publiquen amb el text de la federació —amb cometes— i, si a més en tenim
    encontres, l'equip surt DUES vegades al mateix grup: un cop com a
    «C.B. BANYOLES "A"» i un altre com a «C.B.BANYOLES A». Són el mateix equip i
    la clau de la taula és el text, o sigui que les dues files hi caben.

    El club es resol amb el mateix resolutor (exacte / normalitzat / àlies / sense
    la lletra) que fa servir la ingesta d'encontres, i la lletra amb el mateix
    partidor. Si el club té un sol equip al grup, la lletra no ha de coincidir:
    les fases FINAL la reassignen ("B" → "A").
    """
    from fcbillar.pipeline import _split_equip_nom

    club_nom, lletra = _split_equip_nom(equip_text)
    club_id = repo.resolve_club_id_by_nom(club_nom)
    if club_id is None:
        return None
    candidats = [eid for eid, meta in equips.items() if meta and meta[3] == club_id]
    if not candidats:
        return None
    lletra = (lletra or "").upper()
    for eid in candidats:
        if (equips[eid][2] or "").upper() == lletra:
            return eid
    return candidats[0] if len(candidats) == 1 else None


def _nom_equip(eid: int | None, equips: dict) -> str:
    """«C.B. MATARÓ» + «A» → «C.B. MATARÓ A». "UNICO" vol dir que no en té."""
    nom, _fcb, lletra, _club = equips.get(eid, ("?", None, "", None))
    if (lletra or "").strip().upper() in ("", "UNICO"):
        return nom
    return f"{nom} {lletra}".strip()


def _match_official_rows(off_rows, stats: dict, equips: dict, repo) -> dict:
    """Casa cada fila oficial amb un equip del grup → {eid: LligaClassificacioRow}.

    Primer per (club_id, lletra); si falla, per club_id únic dins del grup (les
    fases FINAL reasignen la lletra de l'equip, p.ex. "B"→"A"). El club s'obté
    del text oficial via el mateix resolutor (exacte/normalitzat/àlies) que fa
    servir la ingesta d'encontres, de manera que noms com "SANT ADRIÀ" casen
    amb "C.B.SANT ADRIÀ".
    """
    from fcbillar.pipeline import _split_equip_nom

    by_club_lletra: dict[tuple, int] = {}
    by_club: dict[int, list[int]] = {}
    for eid in stats:
        meta = equips.get(eid)
        if not meta:
            continue
        _nom, _fcb, lletra, club_id = meta
        by_club_lletra[(club_id, (lletra or "").upper())] = eid
        by_club.setdefault(club_id, []).append(eid)

    matched: dict[int, object] = {}
    used: set[int] = set()
    for r in off_rows:
        club_nom, lletra = _split_equip_nom(r.equip)
        club_id = repo.resolve_club_id_by_nom(club_nom)
        if club_id is None:
            continue
        eid = by_club_lletra.get((club_id, (lletra or "").upper()))
        if eid is None or eid in used:
            cands = [e for e in by_club.get(club_id, []) if e not in used]
            eid = cands[0] if len(cands) == 1 else None
        if eid is None or eid in used:
            continue
        used.add(eid)
        matched[eid] = r
    return matched


def _punts_per_victoria(conn: sqlite3.Connection, lliga: int) -> int:
    """El que val guanyar un encontre en aquesta lliga, llegit de tots els seus."""
    return punts_per_victoria(
        (r[0], r[1])
        for r in conn.execute(
            "SELECT p_match_local, p_match_visitant FROM encontres_lliga WHERE lliga_id = ?",
            (lliga,),
        )
    )


def _caramboles_per_encontre(
    conn, lliga: int, season_id, tota_la_lliga: bool = False
) -> dict[int, list[tuple[int, int, int]]]:
    """Les partides de cada encontre com a (caramboles local, caramboles visitant, entrades).

    Les mateixes dues fonts que `publish_lliga_encontres`, en el mateix ordre i
    amb la mateixa dedup: primer `games`, que és l'oficial, i després l'acta
    (`lliga_pending_partides`) del que el rànquing encara no ha publicat. Sense la
    segona, la classificació diria zero caramboles fins al rànquing següent.

    A `games` el jugador 1 és gairebé sempre el de casa, però no sempre: quan
    `equip1_id` és l'equip visitant, la partida es gira. Si no porta equip es
    pren com a local, que és com la publica `lliga_partides`.
    """
    from collections import defaultdict

    per_enc: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    vistes: dict[int, set[str]] = defaultdict(set)

    def _afegeix(eid, j1, c1, j2, c2, ent, girada=False) -> None:
        sig = _sig_partida_lliga(j1, c1, j2, c2, ent)
        if sig in vistes[eid] or c1 is None or c2 is None or not ent:
            return
        vistes[eid].add(sig)
        per_enc[eid].append((c2, c1, ent) if girada else (c1, c2, ent))

    for r in conn.execute(
        """
        SELECT g.encontre_lliga_id AS eid, p1.nom AS j1, g.caramboles1 AS c1,
               p2.nom AS j2, g.caramboles2 AS c2, g.entrades AS e,
               COALESCE(g.equip1_id = en.equip_visitant_id, 0) AS girada
        FROM games g JOIN encontres_lliga en ON en.id = g.encontre_lliga_id
        JOIN players p1 ON p1.id = g.player1_id JOIN players p2 ON p2.id = g.player2_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1)
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        _afegeix(r["eid"], r["j1"], r["c1"], r["j2"], r["c2"], r["e"], bool(r["girada"]))

    for r in conn.execute(
        """
        SELECT lp.encontre_lliga_id AS eid, lp.player1_nom AS j1, lp.caramboles1 AS c1,
               lp.player2_nom AS j2, lp.caramboles2 AS c2, lp.entrades AS e
        FROM lliga_pending_partides lp
        JOIN encontres_lliga en ON en.id = lp.encontre_lliga_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1)
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        _afegeix(r["eid"], r["j1"], r["c1"], r["j2"], r["c2"], r["e"])
    return per_enc


#: Els camps de la classificació que van arribar amb la 0026. Si el Data API
#: encara no els veu, la classificació es publica sense.
_CAMPS_CLASSIFICACIO_0026 = ("ppf", "ppc", "car_f", "car_c", "entrades")


def publish_lliga(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    use_official: bool = True,
    lliga_id: int | None = None,
    *,
    taules: _TaulesLliga = _TAULES_3B,
    temporada_id: int | None = None,
    tota_la_lliga: bool = False,
    arxiva: bool = True,
    ignora_oficial: set[tuple[int, int]] | frozenset = frozenset(),
) -> dict[str, int]:
    """Calcula i puja les classificacions de la lliga 3 bandes (temporada actual).

    `taules` i `temporada_id` hi són per a `publish_lliga_4m`, que publica una
    altra lliga a unes altres taules; sense ells fa el de sempre.

    `tota_la_lliga` i `arxiva` són per a les lligues passades
    (`fcbillar.lligues_passades`). Amb `tota_la_lliga` es compten tots els
    encontres de la lliga, sigui quin sigui el seu `temporada_id`: les fases
    d'estiu (promocions, finals) en porten el de la temporada següent, i amb el
    filtre es perdien. I `arxiva=False` perquè l'arxivat dona per passades totes
    les lligues que no són la que es publica: publicant-ne una de vella,
    arxivaria la d'ara.

    Les estadístiques de detall (PJ/G/E/P, parcials) es deriven dels encontres,
    però la POSICIÓ i els PUNTS són els de la classificació OFICIAL de la
    federació (`/frontend/lligues/classificacio/...`), que ja porta el desempat oficial
    (per parcials) i les penalitzacions federatives —que no es publiquen com a
    fet separat, només es veuen com a menys punts dels que tocarien. Quan un equip
    té menys punts oficials dels esperats per les seves victòries, la diferència
    es desa a `penalitzacio` per marcar la sanció. Si l'scraper no està disponible
    (`use_official=False` o error de xarxa), es cau a l'ordre calculat des dels
    encontres (PM, després parcials a favor), com fa la federació.

    Sense classificació oficial no es retira res de les taules en viu: aquella
    classificació és l'únic cens dels equips d'un grup —els encontres només
    diuen qui ha jugat—, i sense ella no es pot distingir un equip que ja no hi
    és d'un que encara no ha jugat.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    lliga = lliga_a_publicar("3B", lliga_id, db_path)
    sb = get_client()
    arxivades = (
        arxiva_lligues_passades(sb, Path(db_path), lliga, prog, taules=taules) if arxiva else 0
    )
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    from fcbillar.db.repository import Repository

    repo = Repository(conn)

    tr = conn.execute("SELECT id FROM temporades ORDER BY nom DESC LIMIT 1").fetchone()
    season_id = tr["id"] if tr else None
    if temporada_id is not None:
        season_id = temporada_id

    noms = {
        (r["divisio_id"], r["grup_id"]): r["nom"]
        for r in conn.execute(
            "SELECT divisio_id, grup_id, nom FROM lliga_noms WHERE lliga_id = ?",
            (lliga,),
        )
    }
    destins_club = _destins_de_club(conn)
    equips = {
        r["id"]: (r["nom"], r["fcb_id"], r["lletra"], r["club_id"])
        for r in conn.execute(
            "SELECT e.id, e.lletra, e.club_id, c.nom, c.fcb_id "
            "FROM equips e JOIN clubs c ON c.id = e.club_id"
        )
    }

    # Els grups de la lliga, no només aquells dels quals tenim encontres. Els
    # encontres no en són un cens fiable per dos motius, i tots dos s'han cobrat
    # dades: una temporada que encara no ha començat no en té cap —els
    # enfrontaments no jugats no porten enllaç a la web i per tant no tenen id,
    # o sigui que no es poden ingerir—, i de les promocions ens en falten. Amb
    # el criteri vell la web es quedava ensenyant la temporada passada tot el
    # setembre, i les promocions desapareixien de la classificació.
    #
    # La classificació oficial, en canvi, es publica de tots els grups des del
    # primer dia. Els grups sense encontres nostres en surten sencers, amb els
    # equips i les posicions de la federació.
    claus = {
        (r["divisio_id"], r["grup_id"])
        for r in conn.execute(
            """
            SELECT DISTINCT divisio_id, grup_id FROM encontres_lliga
            WHERE lliga_id = ? AND (temporada_id = ? OR ? = 1) AND grup_id <> 0
            """,
            (lliga, season_id, int(tota_la_lliga)),
        )
    } | {
        (r["divisio_id"], r["grup_id"])
        for r in conn.execute(
            "SELECT DISTINCT divisio_id, grup_id FROM lliga_noms "
            "WHERE lliga_id = ? AND grup_id <> 0",
            (lliga,),
        )
    }
    groups = [{"divisio_id": d, "grup_id": g} for d, g in sorted(claus)]

    # La temporada de la lliga, a cada grup (migració 0032): és el que permet als
    # lectors triar-ne una sense baixar tots els encontres de totes.
    from fcbillar import en_curs as _en_curs

    any_inici = _en_curs.any_d_inici_de_lliga_id(conn, lliga)
    temporada_txt = _en_curs.amb_guio(any_inici) if any_inici is not None else None

    official: dict[tuple[int, int], list] = {}
    if use_official:
        official = _fetch_official_lliga_standings(
            [(g["divisio_id"], g["grup_id"]) for g in groups], prog, lliga
        )
        # Grups on la taula oficial és d'una altra fase (`lligues_passades`):
        # s'ordenen pels encontres, com si l'oficial no hagués respost.
        for clau in ignora_oficial:
            official.pop(clau, None)

    group_rows: list[dict] = []
    standing_rows: list[dict] = []
    partides_de = _caramboles_per_encontre(conn, lliga, season_id, tota_la_lliga)
    victoria = _punts_per_victoria(conn, lliga)
    mal_entrats = 0
    for grp in groups:
        div, gid = grp["divisio_id"], grp["grup_id"]
        group_rows.append(
            {
                "lliga_id": lliga,
                "divisio_id": div,
                "grup_id": gid,
                "divisio_nom": noms.get((div, 0)),
                "grup_nom": noms.get((div, gid)),
                "temporada": temporada_txt,
            }
        )
        enc = conn.execute(
            """
            SELECT id, equip_local_id AS loc, equip_visitant_id AS vis,
                   p_match_local AS pml, p_match_visitant AS pmv,
                   p_parcials_local AS ppl, p_parcials_visitant AS ppv
            FROM encontres_lliga
            WHERE lliga_id = ? AND divisio_id = ? AND grup_id = ? AND (temporada_id = ? OR ? = 1)
            """,
            (lliga, div, gid, season_id, int(tota_la_lliga)),
        ).fetchall()
        stats: dict[int, dict] = {}

        def _s(eid):
            return stats.setdefault(
                eid,
                {
                    "pj": 0, "g": 0, "e": 0, "p": 0, "pf": 0, "pc": 0, "ppf": 0, "ppc": 0,
                    "car_f": 0, "car_c": 0, "entrades": 0,
                },
            )  # fmt: skip

        for r in enc:
            pml, pmv = r["pml"], r["pmv"]
            if pml is None or pmv is None:
                continue
            # Un 3-2 o un 2-0 són errors de qui va entrar l'acta, i la
            # classificació oficial no els compta així: vegeu `consistencia`.
            # Sumats tal qual, el que sobrava sortia com a sanció.
            entrats = (pml, pmv)
            pml, pmv = punts_d_encontre(pml, pmv, victoria)
            mal_entrats += (pml, pmv) != entrats
            sl, sv = _s(r["loc"]), _s(r["vis"])
            sl["pj"] += 1
            sv["pj"] += 1
            sl["pf"] += pml
            sl["pc"] += pmv
            sv["pf"] += pmv
            sv["pc"] += pml
            ppl, ppv = r["ppl"], r["ppv"]
            if ppl is not None and ppv is not None:
                sl["ppf"] += ppl
                sl["ppc"] += ppv
                sv["ppf"] += ppv
                sv["ppc"] += ppl
            # Les entrades d'una partida són les mateixes per als dos jugadors: cada
            # equip les suma senceres, i la seva mitjana és caramboles / entrades.
            for cl, cv, ent in partides_de.get(r["id"], ()):
                sl["car_f"] += cl
                sl["car_c"] += cv
                sv["car_f"] += cv
                sv["car_c"] += cl
                sl["entrades"] += ent
                sv["entrades"] += ent
            if pml > pmv:
                sl["g"] += 1
                sv["p"] += 1
            elif pml < pmv:
                sv["g"] += 1
                sl["p"] += 1
            else:
                sl["e"] += 1
                sv["e"] += 1

        # El cens dels equips d'un grup és la classificació OFICIAL, no els
        # encontres. Els encontres només diuen qui HA JUGAT, i un equip que
        # encara no ha jugat cap partit també és del grup: a la primera jornada
        # d'Honor Grup A de la 2026-27, quatre dels vuit.
        #
        # Abans les files es construïen recorrent `stats`, que surt dels
        # encontres, i la classificació oficial només s'usava quan no s'havia
        # jugat RES. El cas de mig grup —que és el normal tota la temporada—
        # queia entremig: la web ensenyava quatre equips de vuit, i els altres
        # quatre no hi eren ni a zero. Ara es recorre la classificació oficial i
        # els encontres només hi posen els comptadors.
        off_rows = official.get((div, gid))
        matched = _match_official_rows(off_rows, stats, equips, repo) if off_rows else {}
        eid_per_oficial: dict[int, int] = {}  # id(fila oficial) → equip nostre
        for eid, off in matched.items():
            eid_per_oficial[id(off)] = eid

        ZEROS = {
            "pj": 0, "g": 0, "e": 0, "p": 0, "pf": 0, "pc": 0, "ppf": 0, "ppc": 0,
            "car_f": 0, "car_c": 0, "entrades": 0,
        }  # fmt: skip

        # El grup entra per paràmetre i no des del bucle: una funció definida dins
        # d'un bucle que en llegeix les variables es queda amb l'última volta si
        # arriba a sobreviure-hi, i aquí no ha de poder passar.
        def _fila(pos, eid, s, punts, penal, equip_text=None, club_fcb=None, *, div=div, gid=gid):
            return {
                "lliga_id": lliga,
                "divisio_id": div,
                "grup_id": gid,
                "posicio": pos,
                "equip": equip_text if equip_text is not None else _nom_equip(eid, equips),
                "club_fcb_id": _club_fcb_publicat(
                    destins_club, club_fcb if eid is None else equips.get(eid, (None, None))[1]
                ),
                "pj": s["pj"],
                "g": s["g"],
                "e": s["e"],
                "p": s["p"],
                "punts": punts,
                "pf": s["pf"],
                "pc": s["pc"],
                "penalitzacio": penal,
                "ppf": s["ppf"],
                "ppc": s["ppc"],
                "car_f": s["car_f"],
                "car_c": s["car_c"],
                "entrades": s["entrades"],
            }

        if off_rows:
            # L'ordre i els punts són els de la federació: ja porten les
            # penalitzacions restades i el desempat oficial per parcials.
            vistos: set[int] = set()
            for off in off_rows:
                # Si `_match_official_rows` no l'ha col·locat, es prova pel club i
                # la lletra. El que no pot passar és publicar-lo amb el text de la
                # federació i tornar-lo a publicar amb el nostre als sobrants: la
                # clau de la taula és el text i hi caben totes dues.
                eid = eid_per_oficial.get(id(off)) or _equip_id_oficial(off.equip, equips, repo)
                s = stats.get(eid, ZEROS) if eid is not None else ZEROS
                # Els punts que donen els encontres, amb el que val una victòria
                # en aquesta lliga i no `3·G + E`: fins a la 2020-21 un encontre
                # guanyat valia 2 punts, i amb la regla d'ara tots els equips
                # d'aquelles temporades sortien «penalitzats».
                computed_pm = s["pf"]
                # Sanció federativa = punts que donen els encontres − punts
                # oficials: la federació la resta a la classificació, no a cap
                # jornada. Només > 0 és sanció; < 0 vol dir que ens falten
                # resultats, que no és cap sanció.
                penal = computed_pm - off.pm if computed_pm > off.pm else None
                if eid is not None:
                    vistos.add(eid)
                    standing_rows.append(_fila(off.posicio, eid, s, off.pm, penal))
                else:
                    # Un equip oficial que no sabem casar amb cap equip nostre.
                    # Hi ha de sortir igualment, amb el nom que li dona la
                    # federació: desaparèixer no és una opció.
                    cid = repo.resolve_club_id_by_nom(off.equip)
                    fila = (
                        conn.execute("SELECT fcb_id FROM clubs WHERE id = ?", (cid,)).fetchone()
                        if cid
                        else None
                    )
                    standing_rows.append(
                        _fila(
                            off.posicio,
                            None,
                            ZEROS,
                            off.pm,
                            None,
                            equip_text=off.equip,
                            club_fcb=fila["fcb_id"] if fila else None,
                        )
                    )
            # Un equip del qual tenim encontres i que l'oficial no llista —una
            # promoció, un canvi de nom a mitja temporada— va al final amb el
            # que n'hem comptat. Perdre'l seria pitjor que ensenyar-lo desordenat.
            sobrants = sorted(
                ((eid, s) for eid, s in stats.items() if eid not in vistos and eid is not None),
                key=lambda kv: (-(kv[1]["pf"]), -kv[1]["ppf"]),
            )
            for pos, (eid, s) in enumerate(sobrants, start=len(off_rows) + 1):
                standing_rows.append(_fila(pos, eid, s, s["pf"], None))
            continue

        # Sense classificació oficial (la petició ha fallat) l'ordre es calcula
        # dels encontres, amb el mateix desempat que aplica la federació.
        ranked = sorted(stats.items(), key=lambda kv: (-(kv[1]["pf"]), -kv[1]["ppf"]))
        for pos, (eid, s) in enumerate(ranked, start=1):
            standing_rows.append(_fila(pos, eid, s, s["pf"], None))

    if mal_entrats:
        prog(
            "warn",
            f"{taules.standings}: {mal_entrats} encontres amb punts impossibles a la "
            f"federació; es compten com a victòria ({victoria}), empat o derrota",
        )
    counts = {f"{taules.standings}_arxivades": arxivades}
    try:
        counts[taules.groups] = _upsert(
            sb, taules.groups, group_rows, "lliga_id,divisio_id,grup_id", prog
        )
    except Exception as exc:
        if not esquema_encara_no_hi_es(exc):
            raise
        prog(
            "warn",
            f"{taules.groups}: el Data API encara no veu la columna `temporada` (0032); "
            "es publica sense. Si dura més d'una hora, la migració no s'ha aplicat.",
        )
        counts[taules.groups] = _upsert(
            sb,
            taules.groups,
            [{k: v for k, v in r.items() if k != "temporada"} for r in group_rows],
            "lliga_id,divisio_id,grup_id",
            prog,
        )
    try:
        counts[taules.standings] = _upsert(
            sb, taules.standings, standing_rows, "lliga_id,divisio_id,grup_id,equip", prog
        )
    except Exception as exc:
        # Les columnes de la 0026 triguen mitja hora a ser visibles a totes les
        # instàncies del Data API. Mentrestant, la classificació es publica sense:
        # els punts i les posicions no poden quedar-se sense actualitzar per això.
        if not esquema_encara_no_hi_es(exc):
            raise
        prog(
            "warn",
            f"{taules.standings}: el Data API encara no veu les columnes de la 0026 "
            "(parcials, caramboles, entrades); es publica sense. Si dura més d'una "
            "hora, la migració no s'ha aplicat.",
        )
        sense = [
            {k: v for k, v in r.items() if k not in _CAMPS_CLASSIFICACIO_0026}
            for r in standing_rows
        ]
        counts[taules.standings] = _upsert(
            sb, taules.standings, sense, "lliga_id,divisio_id,grup_id,equip", prog
        )
    # L'upsert no s'endú res: només escriu i sobreescriu. Aquestes dues taules
    # són «la temporada en curs», o sigui que tot el que hi quedi de més ho és
    # de sobres, i sobra en silenci —no es veu que hi sigui fins que apareix
    # duplicat a la web. Ha passat dues vegades: quan un club va canviar de nom
    # (el Coral Colón sortia dos cops a la mateixa classificació, amb els
    # mateixos punts) i quan la temporada canvia de lliga_id.
    #
    # Però esborrar a partir del que s'acaba de publicar només val si la
    # publicació és SENCERA, i pot no ser-ho sense que peti res. Els grups que
    # encara no han jugat cap encontre no tenen cap altra font que la
    # classificació oficial, i `_fetch_official_lliga_standings` s'empassa els
    # errors de xarxa a posta: un grup que falla simplement no hi surt. A la
    # 2026-27 això són TOTS els grups. Amb la retirada engegada a cegues, una
    # petició fallida esborraria una classificació bona i el web es quedaria
    # sense res, sense que cap error ho digués.
    #
    # Regla: si algun grup previst no ha donat cap fila, no es retira res. Una
    # temporada de més al costat de la bona es veu de seguida i es resol
    # publicant un altre cop; una classificació esborrada, no.
    # Qui pot dir que la publicació és sencera és la classificació OFICIAL, i
    # no les files que n'han sortit. Els encontres ingerits no són un cens dels
    # equips d'un grup: només hi surt qui ja ha jugat. En un grup a mitja
    # temporada amb la petició oficial fallida, `standing_rows` porta els equips
    # que han jugat, sembla que el grup s'ha publicat bé, i la retirada s'enduria
    # els que encara no hi apareixen —que són els que més necessiten no
    # desaparèixer. Per això la condició és que hagi respost de TOTS els grups.
    previstos = {(g["divisio_id"], g["grup_id"]) for g in groups}
    sense_oficial = previstos - set(official)
    if not standing_rows:
        # Ni un grup. Això no és una temporada buida, és una publicació que no
        # ha arribat a lloc, i retirar-hi res se n'enduria la taula sencera.
        prog("warn", "cap classificació per publicar: no retiro res.")
        counts["retirades"] = counts["grups_retirats"] = 0
    elif sense_oficial:
        prog(
            "warn",
            f"{len(sense_oficial)} de {len(previstos)} grups sense classificació "
            f"oficial ({sorted(sense_oficial)[:4]}…): NO retiro res, que esborraria "
            f"equips bons. Torna-ho a provar quan la federació respongui.",
        )
        counts["retirades"] = counts["grups_retirats"] = 0
    else:
        # Tampoc no se'n retiren les temporades anteriors. Va semblar bona idea
        # -«aquesta taula és la temporada en curs»- i va resultar que no ho és:
        # `lliga_encontres` es guarda els encontres de totes les temporades i
        # l'aplicació del club en penja el seguiment de la seva, o sigui que
        # treure'n la 2025-26 va deixar el Banyoles sense classificacions ni
        # resultats de tota la temporada passada. Cada fila porta el seu
        # lliga_id: qui vulgui només la d'ara, que filtri, com fa /lliga.
        counts["retirades"] = _retira_sobrants(
            sb,
            taules.standings,
            lliga,
            {(r["divisio_id"], r["grup_id"], r["equip"]) for r in standing_rows},
            ("divisio_id", "grup_id", "equip"),
            prog,
            altres_lligues=False,
        )
        # El mateix per als noms dels grups, que a més són el diccionari amb què
        # es llegeixen els encontres de totes les temporades.
        counts["grups_retirats"] = _retira_sobrants(
            sb,
            taules.groups,
            lliga,
            {(r["divisio_id"], r["grup_id"]) for r in group_rows},
            ("divisio_id", "grup_id"),
            prog,
            altres_lligues=False,
        )
    conn.close()
    return counts


def _totes_amb(fes_consulta) -> list[dict]:
    """Totes les files d'una consulta, no les mil primeres.

    PostgREST en talla mil i no ho diu enlloc: la resposta arriba bé, només que
    curta. On decideixes què esborrar, això vol dir esborrar amb mitja taula.

    `fes_consulta` torna a construir la consulta a cada tram, perquè el client
    no deixa reutilitzar-la un cop executada.
    """
    files: list[dict] = []
    for inici in range(0, 200_000, 1000):
        pagina = fes_consulta().range(inici, inici + 999).execute().data or []
        files += pagina
        if len(pagina) < 1000:
            break
    return files


def _totes_les_files(sb, taula: str, columnes: str) -> list[dict]:
    """Totes les files d'una taula, no les mil primeres."""
    return _totes_amb(lambda: sb.table(taula).select(columnes))


def _avisa_de_pedacos(sb, vius: set[str], prog) -> int:
    """Diu quantes fitxes de pedaç han quedat duplicades al núvol.

    Quan una llista d'opens porta el nom i no la llicència, es crea una fitxa
    provisional (`name:COGNOMS, NOM`). En local, quan després arriba la
    llicència, `Repository.upsert_player` promociona el pedaç: li reanomena
    l'identificador i no en queden dos. Però la publicació de jugadors només fa
    upsert, o sigui que allà la fitxa antiga hi continua i la persona surt dos
    cops a la cerca.

    Aquí NO s'esborra res. Les fitxes de pedaç porten resultats d'opens
    enganxats -60 files de rànquing i 49 de classificacions, el dia que es va
    veure- i moure'ls vol una transacció i decidir què fer amb els que xoquen.
    Això ho fa `docs/sql/fusiona_pedacos.sql`, que és repetible. Aquí només es
    diu, perquè el que passava fins ara és que no ho deia ningú.
    """
    try:
        files = _totes_les_files(sb, "players", "fcb_id,nom")
    except Exception as exc:  # noqa: BLE001 — un avís no pot aturar la publicació
        prog("warn", f"no s'han pogut mirar els jugadors del núvol ({exc})")
        return 0

    amb_llicencia = {f["nom"] for f in files if not str(f["fcb_id"]).startswith("name:")}
    duplicats = [
        f["fcb_id"]
        for f in files
        if str(f["fcb_id"]).startswith("name:")
        and f["nom"] in amb_llicencia
        and f["fcb_id"] not in vius
    ]
    if duplicats:
        prog(
            "warn",
            f"{len(duplicats)} fitxes de pedaç dupliquen algú que ja té llicència "
            f"(surten dos cops a la cerca). Es netegen amb "
            f"docs/sql/fusiona_pedacos.sql.",
        )
    return len(duplicats)


def _destins_de_club(conn) -> dict[str, tuple[str, str] | None]:
    """On va a parar cada fitxa de `clubs` quan es publica.

    `fcb_id` local -> `(nom, fcb_id)` del club que la substitueix, o `None` si
    no és un club (la federació, «Independent», «Descans»). Les fitxes que no hi
    surten es publiquen tal com són. Un nom de `clubs.ALIES` només es
    substitueix si l'oficial és a la taula: val més un duplicat que un club
    penjat de res.
    """
    from fcbillar.clubs import canonic, es_club, normalitza

    files = [(r[0], r[1]) for r in conn.execute("SELECT fcb_id, nom FROM clubs")]
    per_nom = {normalitza(nom): (nom, fcb) for fcb, nom in files}
    out: dict[str, tuple[str, str] | None] = {}
    for fcb, nom in files:
        if not es_club(nom):
            out[fcb] = None
            continue
        oficial = per_nom.get(normalitza(canonic(nom)))
        if oficial is not None and oficial[1] != fcb:
            out[fcb] = oficial
    return out


def _club_fcb_publicat(destins: dict, fcb_id: str | None) -> str | None:
    """El `club_fcb_id` que es publica per a una fitxa local (`None` si no és club)."""
    if fcb_id is None:
        return None
    if fcb_id in destins:
        d = destins[fcb_id]
        return d[1] if d else None
    return fcb_id


def _reapunta_clubs_retirats(sb, destins: dict, publicats: set[str], prog) -> int:
    """Passa les referències dels clubs duplicats al club que els substitueix.

    Les classificacions antigues de lliga (2018-19...) no es tornen a publicar a
    cada passada, i es quedaven apuntant a «VILANOVA» per sempre: això en
    bloquejava la retirada. NOMÉS des d'una BD fresca (com la resta de
    retirades) i només per als clubs que encara són al núvol.
    """
    if not bd_fresca():
        return 0
    try:
        al_nuvol = {r["fcb_id"] for r in _totes_les_files(sb, "clubs", "fcb_id")}
    except Exception as exc:
        prog("warn", f"no s'han pogut llegir els clubs del núvol ({exc})")
        return 0
    n = 0
    for vell, d in sorted(destins.items()):
        nou = d[1] if d else None
        if vell in publicats or vell not in al_nuvol or (nou is not None and nou not in publicats):
            continue
        for taula, columna in _REFERENTS_DE_CLUB:
            sb.table(taula).update({columna: nou}, returning=_MINIM).eq(columna, vell).execute()
        n += 1
        prog("ok", f"clubs: les referències de «{vell}» passen a «{nou}»")
    return n


_REFERENTS_DE_CLUB = (
    ("players", "club_fcb_id"),
    ("lliga_standings", "club_fcb_id"),
    ("lliga_player_rankings", "club_fcb_id"),
    ("lliga4m_standings", "club_fcb_id"),
)


def _retira_clubs_fusionats(sb, vius: set[str], prog) -> int:
    """Treu del núvol els clubs que ja no són al cens.

    La publicació de clubs i jugadors només fa upsert, o sigui que el que
    s'esborra aquí es queda allà per sempre. Es va veure amb els nou duplicats
    que vam fusionar al setembre del 2026: la pàgina de clubs en seguia
    ensenyant cinquanta-set, amb «C.B. CANET» al costat de «C.B.CANET DE MAR».

    Només se'n va el que no referencia ningú. Un club amb jugadors, amb
    classificacions o amb rànquings a sobre no és un duplicat oblidat: és un
    club que encara es fa servir, i esborrar-lo deixaria aquelles files
    penjades. Si en queda algun, es diu i no es toca.
    """
    try:
        allà = {r["fcb_id"] for r in _totes_les_files(sb, "clubs", "fcb_id")}
    except Exception as exc:  # noqa: BLE001 — sense la llista no es retira res
        prog("warn", f"no s'han pogut llegir els clubs del núvol ({exc})")
        return 0

    sobren = sorted(allà - vius)
    if not sobren:
        return 0

    # Qui els referencia. Són poques taules i la llista va explícita: afegir-ne
    # una de nova ha de ser una decisió, no un descuit.
    referents = _REFERENTS_DE_CLUB
    # Es pregunta CLUB A CLUB i no tots de cop amb un `in_`. Amb la llista
    # sencera, la resposta la talla PostgREST a mil files: si un club en té mil
    # cinc-centes, les del següent queden fora del tall, aquell sembla lliure i
    # se n'aniria tenint jugadors a sobre. Aquí només cal saber SI n'hi ha cap,
    # o sigui que amb una fila n'hi ha prou i surt més barat.
    ocupats: set[str] = set()
    for taula, columna in referents:
        for club in sobren:
            try:
                files = (
                    sb.table(taula).select(columna).eq(columna, club).limit(1).execute().data or []
                )
            except Exception as exc:  # noqa: BLE001
                prog("warn", f"no s'ha pogut mirar {taula}.{columna} ({exc}); no retiro cap club")
                return 0
            if files:
                ocupats.add(club)

    lliures = [c for c in sobren if c not in ocupats]
    if ocupats:
        prog(
            "warn",
            f"{len(ocupats)} clubs sobrants encara referenciats, no els toco: {sorted(ocupats)}",
        )
    if not lliures:
        return 0

    sb.table("clubs").delete(returning=_MINIM).in_("fcb_id", lliures).execute()
    prog("ok", f"clubs: {len(lliures)} retirats (ja no són al cens)")
    return len(lliures)


def _retira_sobrants(
    sb,
    taula: str,
    lliga: int,
    vius: set,
    claus: tuple[str, ...],
    prog: Progress,
    *,
    altres_lligues: bool = True,
) -> int:
    """Esborra de `taula` el que no s'acaba de publicar.

    Sempre, les files d'aquesta lliga que ja no surten al que hem publicat: són
    les que han canviat de nom. I, si `altres_lligues`, també les temporades
    anteriors, que ja tenen el seu lloc a l'històric —això només val per a les
    taules que són «la temporada en curs», no per als diccionaris.
    """
    fora = 0
    r = _totes_les_files(sb, taula, ",".join(("lliga_id", *claus)))
    for fila in r:
        if fila["lliga_id"] != lliga:
            if not altres_lligues:
                continue
            q = sb.table(taula).delete(returning=_MINIM).eq("lliga_id", fila["lliga_id"])
            for c in claus:
                q = q.eq(c, fila[c])
            q.execute()
            fora += 1
            continue
        if tuple(fila[c] for c in claus) not in vius:
            q = sb.table(taula).delete(returning=_MINIM).eq("lliga_id", lliga)
            for c in claus:
                q = q.eq(c, fila[c])
            q.execute()
            fora += 1
    if fora:
        prog("ok", f"{taula}: {fora} files retirades (ja no hi són)")
    return fora


def bd_fresca() -> bool:
    """Si la publicació surt de la BD fresca del Release (`reingest-nologin`).

    Les retirades que esborren el que la BD no porta només són segures des
    d'aquesta BD: des d'una de local vella, el que el núvol té de més nou «sobra»
    i s'esborraria. El workflow posa `FCBILLAR_BD_FRESCA=1`; des del PC no hi és, i
    aquestes retirades no s'executen.
    """
    import os

    return os.environ.get("FCBILLAR_BD_FRESCA") == "1"


def _retira_fitxes_provisionals(sb, publicades: set[str], prog: Progress) -> int:
    """Esborra del núvol les fitxes `name:` que la BD ja ha fusionat.

    `fusiona-fitxes` passa una fitxa provisional a la federada i l'esborra de la
    BD, però l'upsert de `players` no esborra: la provisional es quedava al núvol
    i la cerca la continuava trobant. Només toca fitxes `name:`, i amb les
    guardes de `_retira_el_que_no_es_publica` (BD fresca, i no més d'un 10%).
    """
    if not bd_fresca():
        prog("info", "players: no és la BD del Release (FCBILLAR_BD_FRESCA), no retiro res")
        return 0
    vives = {f for f in publicades if f.startswith("name:")}
    if not vives:
        return 0
    try:
        al_nuvol = _totes_amb(
            lambda: sb.table("players").select("fcb_id").like("fcb_id", "name:*").order("fcb_id")
        )
    except Exception as e:
        prog("warn", f"players: no s'han pogut llegir les fitxes provisionals ({e})")
        return 0
    sobrants = [f["fcb_id"] for f in al_nuvol if f["fcb_id"] not in vives]
    if len(sobrants) > max(20, len(vives) // 10):
        prog(
            "warn",
            f"players: {len(sobrants)} fitxes provisionals del núvol no es publiquen; "
            "massa per retirar-les sense mirar: NO s'ha retirat res.",
        )
        return 0
    retirades = 0
    for fcb_id in sobrants:
        try:
            sb.table("players").delete(returning=_MINIM).eq("fcb_id", fcb_id).execute()
            retirades += 1
        except Exception as e:  # una fila d'una altra taula encara hi apunta
            prog("warn", f"players: no s'ha pogut retirar {fcb_id} ({e})")
    if retirades:
        prog("ok", f"players: {retirades} fitxes provisionals retirades (ja fusionades)")
    return retirades


def _retira_el_que_no_es_publica(
    sb,
    taula: str,
    claus: tuple[str, ...],
    vius: set[tuple],
    prog: Progress,
    *,
    abast: dict[str, object] | None = None,
) -> int:
    """Esborra de `taula` les files que l'última publicació ja no porta.

    L'upsert només escriu: quan una fila canvia de clau (un jugador que passa de
    `name:X` a la seva llicència, un nom de club corregit) la vella es queda i
    surt duplicada. `abast` limita la retirada a una lliga o edició: les altres
    no s'han publicat i no es toquen.

    Mateixa guarda que `_retira_entrades_sobrants`: sense cap fila publicada no
    se sap res, i si sobra més d'un 10% (mínim 20) és més probable una
    publicació a mitges que una correcció, i no s'esborra res. La lectura va amb
    ordre total per la clau perquè PostgREST talla a mil files.

    NOMÉS es pot cridar des d'una BD fresca (la del Release, `reingest-nologin`),
    MAI des d'una BD local vella. La retirada esborra tot el que la BD de la qual
    surt no té, i una BD vella no té el que la fresca ha corregit o afegit: com que
    el que és al núvol i no és a la local «sobra», s'esborra la dada bona. Casos de
    la revisió: `player_clubs` ('1105', '2026-2027') i la fitxa 381 de la copa
    (`copa_player_rankings`) existien al núvol però no a una BD local anterior a
    la reingesta, i la retirada se les hauria endut. La guarda del 10% no ho
    atura si la BD vella només difereix en unes poques files.
    """
    if not bd_fresca():
        prog("info", f"{taula}: no és la BD del Release (FCBILLAR_BD_FRESCA), no retiro res")
        return 0
    if not vius:
        prog("warn", f"{taula}: res publicat, no en retiro cap fila del núvol")
        return 0
    columnes = ",".join(claus)

    def consulta():
        q = sb.table(taula).select(columnes)
        for c, v in (abast or {}).items():
            q = q.eq(c, v)
        for c in claus:
            q = q.order(c)
        return q

    try:
        al_nuvol = _totes_amb(consulta)
    except Exception as e:
        prog("warn", f"{taula}: no s'ha pogut llegir per retirar ({e})")
        return 0
    sobrants = [f for f in al_nuvol if tuple(f[c] for c in claus) not in vius]
    if len(sobrants) > max(20, len(vius) // 10):
        prog(
            "warn",
            f"{taula}: {len(sobrants)} files del núvol no es publiquen; massa per "
            "retirar-les sense mirar: NO s'ha retirat res.",
        )
        return 0
    for f in sobrants:
        q = sb.table(taula).delete(returning=_MINIM)
        for c, v in (abast or {}).items():
            q = q.eq(c, v)
        for c in claus:
            q = q.eq(c, f[c])
        q.execute()
    if sobrants:
        prog("ok", f"{taula}: {len(sobrants)} files retirades (ja no es publiquen)")
    return len(sobrants)


def publish_lliga_standings_hist(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les classificacions HISTÒRIQUES de lliga (totes les temporades i fases).

    Origen: taula SQLite `lliga_standings_hist`, omplerta per
    `scripts/import_lliga_standings.py`. A diferència de `publish_lliga` (temporada
    actual, calculada des dels encontres), aquí pugem el que s'ha scrapejat tal
    qual, amb el NOM REAL del grup ("FINAL 1a DIVISIÓ"…), perquè l'app germana
    pugui filtrar per fase FINAL i mostrar el podi real per temporada/divisió.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    try:
        src = conn.execute(
            "SELECT temporada, lliga, divisio, grup, posicio, equip, pm, pp "
            "FROM lliga_standings_hist"
        ).fetchall()
    except sqlite3.OperationalError:
        conn.close()
        prog("warn", "lliga_standings_hist no existeix a la BD local; res a publicar")
        return {"lliga_standings_hist": 0}

    # Uniformitza les categories a forma curta ("4ª DIVISIÓ" → "4a", "GRUP A" → "A",
    # "FINAL 4a DIVISIÓ" → "Final"). Dedup defensiu per la nova clau (norm pot
    # col·lapsar variants ortogràfiques al mateix grup/divisió).
    from fcbillar.categories import norm_divisio, norm_grup

    by_pk: dict[tuple, dict] = {}
    for r in src:
        divisio, grup = norm_divisio(r["divisio"]), norm_grup(r["grup"])
        by_pk[(r["temporada"], r["lliga"], divisio, grup, r["equip"])] = {
            "temporada": r["temporada"],
            "lliga": r["lliga"],
            "divisio": divisio,
            "grup": grup,
            "posicio": r["posicio"],
            "equip": r["equip"],
            "pm": r["pm"],
            "pp": r["pp"],
        }
    rows = list(by_pk.values())
    n = _upsert(
        sb,
        "lliga_standings_hist",
        rows,
        "temporada,lliga,divisio,grup,equip",
        prog,
    )
    conn.close()
    return {"lliga_standings_hist": n}


#: Com es diu cada lliga a l'històric, que és com l'hi va posar l'importador.
NOM_A_L_HISTORIC = {
    _TAULES_3B.standings: "LLIGA CATALANA TRES BANDES",
    _TAULES_4M.standings: "LLIGA CATALANA 4 MODALITATS",
}


def taules_de_lliga(nom: str) -> _TaulesLliga:
    """Les taules en viu d'una lliga, pel nom que porta a l'històric."""
    return _TAULES_4M if nom == NOM_A_L_HISTORIC[_TAULES_4M.standings] else _TAULES_3B


class ArxiuImpossible(RuntimeError):
    """Una classificació en viu que no es pot passar a l'històric tal com és."""


def _crea_historic(conn: sqlite3.Connection) -> None:
    # El mateix esquema que `scripts/import_lliga_standings.py`; la BD del
    # release pot no tenir la taula si mai no s'hi ha passat l'importador.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lliga_standings_hist "
        "(temporada TEXT, lliga TEXT, divisio TEXT, grup TEXT, posicio INTEGER, "
        "equip TEXT, pm INTEGER, pp INTEGER, "
        "PRIMARY KEY (temporada, lliga, divisio, grup, equip))"
    )


def ja_arxivada(conn: sqlite3.Connection, sb, temporada: str, lliga: str) -> bool:
    """Si l'històric, el local o el del núvol, ja té aquella temporada.

    Es compara la MENA de la lliga (Tres Bandes o 4 Modalitats) i no el nom: les
    temporades que es van importar del web antic hi són amb el nom d'aleshores
    («LLIGA CATALANA 3 BANDES», 2018-19 i 2019-20), i comparant el text l'arxivat
    les tornava a escriure al costat amb el nom d'ara.
    """
    from fcbillar.en_curs import mena_de_lliga

    mena = mena_de_lliga(lliga)
    _crea_historic(conn)
    locals_ = conn.execute(
        "SELECT DISTINCT lliga FROM lliga_standings_hist WHERE temporada = ?", (temporada,)
    ).fetchall()
    if any(mena_de_lliga(nom) == mena for (nom,) in locals_):
        return True
    # Les del núvol que no són a la BD local (importades des d'un altre PC) no
    # s'han de trepitjar amb el que queda a les taules en viu.
    al_nuvol = _totes_amb(
        lambda: sb.table("lliga_standings_hist").select("lliga").eq("temporada", temporada)
    )
    return any(mena_de_lliga(f["lliga"]) == mena for f in al_nuvol)


def files_per_arxivar(
    conn: sqlite3.Connection, sb, lliga_id: int, temporada: str, *, taules: _TaulesLliga
) -> list[tuple]:
    """La classificació PUBLICADA d'una lliga, en files de `lliga_standings_hist`.

    S'arxiva el que hi ha al núvol i no una classificació recalculada: les
    posicions oficials i les penalitzacions, tal com les ensenyava el web.
    """
    lliga = NOM_A_L_HISTORIC[taules.standings]
    grups = {
        (g["divisio_id"], g["grup_id"]): (g["divisio_nom"], g["grup_nom"])
        for g in (sb.table(taules.groups).select("*").eq("lliga_id", lliga_id).execute().data or [])
    }
    # Les promocions es van publicar sense nom; els noms locals són més nous, i
    # el nom és clau primària a l'històric.
    locals_ = {
        (d, g): n
        for d, g, n in conn.execute(
            "SELECT divisio_id, grup_id, nom FROM lliga_noms WHERE lliga_id = ? AND grup_id <> 0",
            (lliga_id,),
        )
    }
    files = sb.table(taules.standings).select("*").eq("lliga_id", lliga_id).execute().data or []
    rows = []
    for r in files:
        clau = (r["divisio_id"], r["grup_id"])
        divisio, grup = grups.get(clau, (None, None))
        grup = grup or locals_.get(clau)
        if not divisio or not grup:
            raise ArxiuImpossible(
                f"lliga {lliga_id}: no sé com es diu el grup {clau[0]}/{clau[1]} "
                f"(divisió={divisio!r}, grup={grup!r}). Prova `fcbillar discover-lliga-noms`."
            )
        rows.append(
            (temporada, lliga, divisio, grup, r["posicio"], r["equip"], r["punts"], r["pf"])
        )
    return rows


def desa_a_l_historic(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    _crea_historic(conn)
    conn.executemany(
        "INSERT INTO lliga_standings_hist "
        "(temporada, lliga, divisio, grup, posicio, equip, pm, pp) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()


def arxiva_lligues_passades(
    sb, db_path: Path, lliga_en_curs: int, prog: Progress, *, taules: _TaulesLliga
) -> int:
    """Passa a l'històric les lligues de temporades passades que encara no hi són.

    Les taules en viu es guarden totes les temporades (cada fila amb el seu
    lliga_id), però l'històric, que és d'on beuen el palmarès i el selector de
    temporades, només s'omplia a mà. Ara, cada publicació hi passa les que
    falten. Una que no es pot arxivar no atura res: segueix al núvol i es torna
    a provar la nit següent.
    """
    from fcbillar import en_curs

    # Totes les files, no les mil primeres: amb les temporades passades
    # publicades n'hi ha milers, i una lliga tallada no s'arxivaria mai.
    vives = _totes_amb(lambda: sb.table(taules.standings).select("lliga_id"))
    passades = sorted({r["lliga_id"] for r in vives} - {lliga_en_curs})
    if not passades:
        return 0
    lliga = NOM_A_L_HISTORIC[taules.standings]
    conn = sqlite3.connect(str(db_path))
    arxivades = 0
    try:
        for lliga_id in passades:
            any_inici = en_curs.any_d_inici_de_lliga_id(conn, lliga_id)
            if any_inici is None:
                prog("warn", f"lliga {lliga_id}: no sé de quina temporada és; no l'arxivo.")
                continue
            temporada = en_curs.amb_guio(any_inici)
            if ja_arxivada(conn, sb, temporada, lliga):
                continue
            try:
                rows = files_per_arxivar(conn, sb, lliga_id, temporada, taules=taules)
            except ArxiuImpossible as exc:
                prog("warn", f"{exc} No l'arxivo.")
                continue
            desa_a_l_historic(conn, rows)
            arxivades += len(rows)
            prog("ok", f"{lliga} {temporada}: {len(rows)} files passades a l'històric")
    finally:
        conn.close()
    return arxivades


def publish_copa(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les classificacions de la Copa (edició actual) a Supabase. FASE 4."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    ed_row = conn.execute("SELECT MAX(edicio_id) AS m FROM copa_classificacio").fetchone()
    edicio = ed_row["m"] if ed_row else None

    jornades = {
        r["jornada"]: (r["nom"], r["ordre"])
        for r in conn.execute(
            "SELECT jornada, nom, ordre FROM copa_jornades WHERE edicio_id = ?", (edicio,)
        )
    }

    group_rows = [
        {
            "edicio_id": edicio,
            "jornada": r["jornada"],
            "grup_id": r["grup_id"],
            "grup_nom": r["grup_nom"],
            "jornada_nom": jornades.get(r["jornada"], (None, None))[0],
            "ordre": jornades.get(r["jornada"], (None, None))[1],
        }
        for r in conn.execute(
            """
            SELECT DISTINCT jornada, grup_id, grup_nom FROM copa_classificacio
            WHERE edicio_id = ?
            """,
            (edicio,),
        )
    ]
    standing_rows = [
        {
            "edicio_id": edicio,
            "jornada": r["jornada"],
            "grup_id": r["grup_id"],
            "posicio": r["posicio"],
            "equip": r["equip"],
            "punts": r["punts"],
            "parcials": r["parcials"],
            "mitjana": r["mitjana"],
        }
        for r in conn.execute(
            """
            SELECT jornada, grup_id, posicio, equip, punts, parcials, mitjana
            FROM copa_classificacio WHERE edicio_id = ?
            """,
            (edicio,),
        )
        if r["equip"] and str(r["equip"]).strip() not in ("0", "")
    ]

    counts = {}
    counts["copa_groups"] = _upsert(
        sb, "copa_groups", group_rows, "edicio_id,jornada,grup_id", prog
    )
    counts["copa_standings"] = _upsert(
        sb, "copa_standings", standing_rows, "edicio_id,jornada,grup_id,equip", prog
    )
    conn.close()
    return counts


def publish_opens(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja els opens (torneigs individuals) + classificacions a Supabase. FASE 5."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    # open_id = id intern (únic: torneig_id_extern es repeteix per divisions).
    # `tipus` (open/campionat) es deriva del nom amb el classificador compartit,
    # perquè el frontend filtri per camp i no per heurística de string. El nom es
    # neteja de manera defensiva (sufix redundant) per si la BD no s'ha netejat.
    from fcbillar.categories import short_divisio_inline, unify_modalitat
    from fcbillar.torneig_naming import clean_torneig_nom, torneig_tipus

    def _open_nom(raw: str, tipus: str) -> str:
        # Nom net + divisió curta ("TRES BANDES - 1ª DIVISIÓ" → "TRES BANDES - 1a").
        # Als campionats, a més, s'unifica la modalitat i es treu el prefix
        # "Campionat Catalunya" → "Tres Bandes - 1a".
        nom = short_divisio_inline(clean_torneig_nom(raw))
        return unify_modalitat(nom) if tipus == "campionat" else nom

    opens = []
    for r in conn.execute(
        "SELECT ti.id, ti.nom, ti.temporada_id, te.nom AS temp "
        "FROM torneigs_individuals ti LEFT JOIN temporades te ON te.id = ti.temporada_id"
    ):
        tipus = torneig_tipus(r["nom"])
        opens.append(
            {
                "open_id": r["id"],
                "nom": _open_nom(r["nom"], tipus),
                "tipus": tipus,
                "temporada_id": r["temporada_id"],
                "temporada": r["temp"],
            }
        )
    # Un campionat que s'ESTA JUGANT no té classificació final, i aquesta taula és
    # la classificació final: d'ella pengen el palmarès de la fitxa, el de c3b i la
    # pàgina del torneig, i totes tres llegeixen «1r, 2n, 3r» com un podi.
    #
    # `torneig_participants.posicio` sempre en porta una, perquè és el rànquing de
    # la ronda que s'ha jugat -i ha de ser-hi, que és el que ensenya la pàgina del
    # campionat-, o sigui que publicar-la sense mirar res convertia una PRE-PRÈVIA
    # en un campionat guanyat. El 20/09/2026 el palmarès deia que en Corominas havia
    # guanyat la 1a divisió i l'Ametller hi era segon amb una pre-prèvia jugada.
    en_joc = _torneigs_en_joc(conn)
    if en_joc:
        prog("ok", f"{len(en_joc)} torneigs s'estan jugant: no en publico la classificació")

    from fcbillar.db.repository import Repository

    repo_clubs = Repository(conn)
    cache_clubs: dict = {}
    seen: set[tuple[int, str]] = set()
    classifs = []
    for r in conn.execute(
        """
        SELECT tp.torneig_id AS open_id, tp.posicio,
               p.fcb_id AS player_fcb_id, p.nom AS jugador, tp.club_text AS club,
               tp.partides_jugades AS partides, tp.punts, tp.caramboles, tp.entrades,
               tp.mitjana_general, tp.mitjana_particular, tp.serie_max
        FROM torneig_participants tp
        JOIN players p ON p.id = tp.player_id
        ORDER BY tp.torneig_id, tp.posicio
        """
    ):
        if r["open_id"] in en_joc:
            continue
        key = (r["open_id"], r["player_fcb_id"])
        if key in seen:
            continue
        seen.add(key)
        classifs.append(
            {
                "open_id": r["open_id"],
                "posicio": r["posicio"],
                "player_fcb_id": r["player_fcb_id"],
                "jugador": _disp(r["jugador"]),
                "club": real_club(_club_publicat(repo_clubs, r["club"], cache_clubs)),
                "partides": r["partides"],
                "punts": r["punts"],
                "caramboles": r["caramboles"],
                "entrades": r["entrades"],
                "mitjana_general": r["mitjana_general"],
                "mitjana_particular": r["mitjana_particular"],
                "serie_max": r["serie_max"],
            }
        )

    counts = {}
    counts["opens"] = _upsert(sb, "opens", opens, "open_id", prog)
    counts["open_classifications"] = _upsert(
        sb, "open_classifications", classifs, "open_id,player_fcb_id", prog
    )
    # Poda dels que ja NO són a la BD local. `open_id` és l'id intern de
    # `torneigs_individuals`: si un torneig es reingereix i n'agafa un de nou,
    # el vell es quedava al núvol per sempre —l'Open de Mataró sortia DUES
    # vegades a la temporada 2025-2026 a la web (ids 2831 i 2991). L'upsert sol
    # no ho pot veure: només escriu, no sap què ha desaparegut.
    counts["removed"] = _prune_orphan_opens(sb, {o["open_id"] for o in opens}, prog)
    counts["classificacions_retirades"] = _retira_classificacions_que_sobren(sb, classifs, prog)

    # I fora la classificació que s'hagués publicat d'un torneig que encara es juga.
    if en_joc:
        tretes = 0
        for i in range(0, len(en_joc), 50):
            tram = sorted(en_joc)[i : i + 50]
            res = sb.table("open_classifications").delete().in_("open_id", tram).execute()
            tretes += len(res.data or [])
        if tretes:
            prog(
                "ok", f"open_classifications: {tretes} files retirades (el torneig encara es juga)"
            )
        counts["classificacions_en_joc_retirades"] = tretes

    conn.close()
    return counts


def _torneigs_en_joc(conn) -> set[int]:
    """Els torneigs que encara s'estan jugant, i per tant no tenen classificació final.

    Es mira l'ÚLTIMA fase de cada torneig -la de més `ordre`- i es pregunta si la
    seqüència de rondes en té cap després. Si en té i no hi és, el torneig es juga.

    També es juga si aquella fase no té cap partida jugada: la federació crea les
    semifinals i la final abans de jugar-les. L'1/11/2026 el palmarès deia que en
    Ricardo García havia guanyat la divisió d'honor sense haver-se jugat la final.

    Ha de ser l'última fase i no el conjunt, i el que ho decideix és la temporada
    2025-26: els campionats de tres bandes acabats hi tenen «PRÈVIA / QUALIFICACIÓ»,
    o sigui que la PRÈVIA hi és i la FINAL no, i mirant el conjunt sortirien «en
    joc» set campionats que fa mesos que estan tancats. L'última fase, en canvi, és
    «QUALIFICACIÓ», que no és cap ronda de la seqüència i vol dir «aquí s'acaba».

    I només la temporada EN CURS, que és l'altra meitat de la resposta. De la
    2025-26 hi ha quatre opens acabats —Sants, Manresa, Sant Adrià, Llinars— que
    només tenen ingerides les fases de grups fins a la prèvia: els seus quadres no
    es van capturar mai, i sense la temporada sortirien «en joc» per sempre i el
    palmarès els perdria.

    Els 287 campionats històrics no tenen cap fase: d'aquells no en sabem
    l'estructura i es publiquen com sempre.
    """
    from fcbillar.projeccio_ronda import ronda_seguent

    try:
        files = conn.execute(
            """
            SELECT f.torneig_id AS tid, f.nom,
                   EXISTS (SELECT 1 FROM torneig_partides tp
                            WHERE tp.torneig_id_extern = ti.torneig_id_extern
                              AND tp.divisio_id_extern = ti.divisio_id_extern
                              AND tp.fase_id = f.id
                              AND tp.entrades > 0) AS jugada
              FROM torneig_fases f
              JOIN (SELECT torneig_id, MAX(ordre) AS ultim
                      FROM torneig_fases GROUP BY torneig_id) u
                ON u.torneig_id = f.torneig_id AND u.ultim = f.ordre
              JOIN torneigs_individuals ti ON ti.id = f.torneig_id
             WHERE ti.temporada_id = (SELECT id FROM temporades ORDER BY nom DESC LIMIT 1)
            """
        ).fetchall()
    except sqlite3.OperationalError:
        return set()

    return {r["tid"] for r in files if ronda_seguent(r["nom"] or "") or not r["jugada"]}


def _retira_classificacions_que_sobren(sb, classifs: list[dict], prog: Progress) -> int:
    """Treu del núvol les files de classificació final que la base local ja no té.

    `_prune_orphan_opens` s'endú la classificació d'un `open_id` que ha deixat
    d'existir. Però quan dos torneigs s'intercanvien el número en reingerir-se,
    cap dels dos deixa d'existir: la classificació de l'un es queda penjada de
    l'altre. L'octubre del 2026 un jugador sortia sisè a l'Open de Banda sense
    haver-hi jugat cap partida: era la seva fila de l'Open de Lliure, que abans
    tenia aquell número.

    La taula surt sencera de la base local, o sigui que es pot comparar amb el que
    hi ha al núvol. Sense cap classificació local no es retira res: vol dir «no en
    sé res», no «no n'hi ha cap».
    """
    if not classifs:
        prog("warn", "cap classificació a la BD local: no en retiro cap del núvol")
        return 0
    vives = {(r["open_id"], r["player_fcb_id"]) for r in classifs}
    try:
        al_nuvol = _totes_les_files(sb, "open_classifications", "open_id,player_fcb_id")
    except Exception as e:
        prog("warn", f"open_classifications: no s'ha pogut llegir per retirar ({e})")
        return 0
    fora = [x for x in al_nuvol if (x["open_id"], x["player_fcb_id"]) not in vives]
    for x in fora:
        sb.table("open_classifications").delete(returning=_MINIM).eq("open_id", x["open_id"]).eq(
            "player_fcb_id", x["player_fcb_id"]
        ).execute()
    if fora:
        prog(
            "ok",
            f"open_classifications: {len(fora)} files retirades (ja no són a la BD local)",
        )
    return len(fora)


def _prune_orphan_opens(sb, local_ids: set[int], prog: Progress) -> int:
    """Esborra de Supabase els opens (i les seves classificacions i partides) que
    ja no existeixen a la BD local. Torna quants open_id n'ha tret.

    Sense cap open local no es retira res: vol dir «no en sé res», no «no n'hi ha
    cap». I si sobra més d'un 10% dels opens locals (mínim 20) és més probable una
    publicació a mitges que una correcció, i tampoc s'esborra.
    """
    if not local_ids:
        prog("warn", "cap open a la BD local: no en retiro cap del núvol")
        return 0
    marge = max(20, len(local_ids) // 10)
    try:
        remote = _totes_amb(lambda: sb.table("opens").select("open_id").order("open_id"))
        ghosts = [r["open_id"] for r in remote if r["open_id"] not in local_ids]

        # `open_partides` no té clau forana cap a `opens`: no cau en cascada com
        # open_fases, open_grups i open_ronda_projectada. Se'n quedaven 2.286 files
        # de 42 opens esborrats, que sortien a la web sense open. Aquests opens ja
        # no són a la taula `opens` del núvol, o sigui que els fantasmes d'allà no
        # els troben: es llegeixen també els open_id de les pròpies partides.
        # Ordre total (open_id, fase_id, ordre): PostgREST talla a mil files.
        partides = _totes_amb(
            lambda: (
                sb.table("open_partides")
                .select("open_id,fase_id,ordre")
                .order("open_id")
                .order("fase_id")
                .order("ordre")
            )
        )
        if len(ghosts) > marge:
            prog(
                "warn",
                f"opens: {len(ghosts)} opens del núvol no són a la BD local; "
                "massa per retirar-los sense mirar: NO s'ha retirat res.",
            )
            return 0
        # Les partides orfes tenen la seva pròpia guarda, sobre els open_id que hi
        # ha a `open_partides`: amb la dels opens locals (10% de 397 = 39), les 42
        # orfes que hi havia el desembre de 2026 no s'haurien esborrat mai. I només
        # des de la BD del Release: des d'una de local vella, els opens nous del
        # núvol semblarien orfes.
        amb_partides = {r["open_id"] for r in partides}
        orfes = {o for o in amb_partides if o not in local_ids} - set(ghosts)
        if orfes and not bd_fresca():
            prog("info", "open_partides: no és la BD del Release, no en retiro les orfes")
            orfes = set()
        if len(orfes) > max(60, len(amb_partides) // 4):
            prog(
                "warn",
                f"open_partides: {len(orfes)} open_id orfes; massa per retirar-los sense "
                "mirar: NO s'ha retirat cap partida orfa.",
            )
            orfes = set()
        orfes_partides = sorted(orfes | set(ghosts))
        if not orfes_partides:
            return 0
        # Primer les classificacions (referencien l'open), després l'open.
        sb.table("open_classifications").delete(returning=_MINIM).in_(
            "open_id", orfes_partides
        ).execute()
        sb.table("open_partides").delete(returning=_MINIM).in_("open_id", orfes_partides).execute()
        if ghosts:
            sb.table("opens").delete(returning=_MINIM).in_("open_id", ghosts).execute()
        prog("ok", f"opens: {len(orfes_partides)} retirats (ja no són a la BD local)")
        return len(orfes_partides)
    except Exception as exc:
        prog("warn", f"no s'han pogut podar els opens obsolets: {exc}")
        return 0


def _rank_players(acc: dict) -> list[tuple]:
    """Ordena per (punts desc, mitjana desc) i assigna posició. acc: key->stats."""
    from collections import defaultdict

    groups: dict = defaultdict(list)
    for key, a in acc.items():
        groups[key[:-1]].append((key[-1], a))
    out = []
    for gkey, lst in groups.items():
        ranked = sorted(
            lst,
            key=lambda kv: (kv[1]["punts"], (kv[1]["car"] / kv[1]["ent"]) if kv[1]["ent"] else 0),
            reverse=True,
        )
        for pos, (who, a) in enumerate(ranked, start=1):
            out.append((gkey, pos, who, a))
    return out


def _nm_simple(nom: str) -> str:
    """El nom sense accents ni majuscules, per casar l'acta amb les fitxes."""
    import unicodedata as _ud

    n = "".join(c for c in _ud.normalize("NFD", nom or "") if _ud.category(c) != "Mn")
    return " ".join(n.strip().lower().split())


def es_descans(nom: str | None) -> bool:
    """L'«equip» Descans: la jornada que un grup senar deixa un equip sense jugar.

    La federació el publica com un enfrontament més («C.B.VILANOVA - Descans») i
    la ingesta el desa com si fos un club. No és cap encontre: no es publica.
    """
    return (nom or "").strip().upper().startswith("DESCANS")


def es_jornada_de_descans(e, equips: dict) -> bool:
    """Un encontre que és una jornada de descans, en qualsevol de les dues formes.

    La federació l'escriu contra l'«equip» Descans (vegeu `es_descans`) o, a la
    2025-26, com l'equip contra ell mateix. `equips` és id → nom, o id → una
    tupla que comença pel nom.
    """
    loc, vis = e["equip_local_id"], e["equip_visitant_id"]
    if loc is not None and loc == vis:
        return True

    def _nom(eid):
        v = equips.get(eid)
        return v[0] if isinstance(v, tuple) else v

    return es_descans(_nom(loc)) or es_descans(_nom(vis))


def _sig_partida_lliga(na, ca, nb, cb, ent) -> str:
    """La signatura d'una partida: la parella, les caramboles i les entrades.

    Serveix per no comptar dues vegades la mateixa partida quan ve de les dues
    fonts -el ranquing i l'acta-, que es el que passa entre que es juga i el
    ranquing la publica. Es la mateixa que fa servir `publish_lliga_encontres`.
    """
    a, b = sorted(
        [
            f"{_nm_simple(na)}:{ca if ca is not None else ''}",
            f"{_nm_simple(nb)}:{cb if cb is not None else ''}",
        ]
    )
    return f"{a}|{b}|{ent if ent is not None else ''}"


def publish_lliga_player_rankings(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    lliga_id: int | None = None,
    *,
    tota_la_lliga: bool = False,
) -> dict[str, int]:
    """Rànquing individual de jugadors per grup de la lliga 3 bandes (punts + mitjana).

    Retira del núvol el que ja no publica: només des d'una BD fresca (la del
    Release, `reingest-nologin`), mai des d'una BD local vella. Vegeu
    `_retira_el_que_no_es_publica`.

    `lliga_id` serveix per tornar a publicar una temporada passada, que és el que
    cal quan una dada seva canvia -com quan es van unificar els clubs i aquesta
    taula es va quedar amb els noms vells.
    """
    import json

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    lliga = lliga_a_publicar("3B", lliga_id, db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    # La temporada surt de la LLIGA i no de la més nova de la taula: `lliga_id` és
    # per republicar-ne una de passada, i el seu id de lliga és un altre (36 l'any
    # passat, 38 aquest). Agafant sempre la temporada més nova, demanar la 36 no
    # tornava cap fila i el paràmetre no feia el que diu que fa.
    tr = conn.execute(
        "SELECT temporada_id FROM encontres_lliga WHERE lliga_id = ? LIMIT 1", (lliga,)
    ).fetchone()
    if tr is None:
        tr = conn.execute(
            "SELECT id AS temporada_id FROM temporades ORDER BY nom DESC LIMIT 1"
        ).fetchone()
    season_id = tr["temporada_id"] if tr else None
    players = {
        r["id"]: (r["fcb_id"], r["nom"])
        for r in conn.execute("SELECT id, fcb_id, nom FROM players")
    }
    per_nom = {_nm_simple(nom): pid for pid, (_fcb, nom) in players.items()}
    # El nom I l'identificador. La classificació publica `club_fcb_id` i això
    # publicava `nom`: són camps diferents -a un club no coincideixen- i, sobre
    # tot, aquesta taula no s'havia tornat a publicar des de la unificació de
    # clubs, o sigui que hi quedaven noms vells («SB FOMENT MOLINS» contra
    # «S.B.F.MOLINS»). Creuar-les per nom deixava cinc clubs sense casar.
    destins_club = _destins_de_club(conn)
    equip_club = {
        r["id"]: destins_club.get(r["fcb_id"], (r["nom"], r["fcb_id"]))
        for r in conn.execute(
            "SELECT e.id, c.nom, c.fcb_id FROM equips e JOIN clubs c ON c.id = e.club_id"
        )
    }

    acc: dict = {}
    vistes: dict[int, set[str]] = {}

    def _suma(eid, div, grup, pid, car, pu, ent, eq) -> None:
        a = acc.setdefault((div, grup, pid), {"pj": 0, "punts": 0, "car": 0, "ent": 0, "eq": eq})
        a["pj"] += 1
        a["punts"] += pu or 0
        a["car"] += car or 0
        a["ent"] += ent or 0
        a["eq"] = eq

    # 1. `games`, que és la partida oficial: ve del rànquing federatiu i porta els
    #    jugadors ja resolts i els punts a `extras_json`.
    for r in conn.execute(
        """
        SELECT en.id AS eid, en.divisio_id AS div, en.grup_id AS grup,
               g.player1_id AS p1, g.player2_id AS p2,
               g.caramboles1 AS c1, g.caramboles2 AS c2, g.entrades AS e,
               g.equip1_id AS eq1, g.equip2_id AS eq2, g.extras_json AS ex
        FROM games g JOIN encontres_lliga en ON en.id = g.encontre_lliga_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1) AND g.entrades > 0
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        try:
            ex = json.loads(r["ex"] or "{}")
        except (ValueError, TypeError):
            ex = {}
        vistes.setdefault(r["eid"], set()).add(
            _sig_partida_lliga(
                players.get(r["p1"], (None, ""))[1],
                r["c1"],
                players.get(r["p2"], (None, ""))[1],
                r["c2"],
                r["e"],
            )
        )
        for pid, car, pu, eq in (
            (r["p1"], r["c1"], ex.get("punts1"), r["eq1"]),
            (r["p2"], r["c2"], ex.get("punts2"), r["eq2"]),
        ):
            _suma(r["eid"], r["div"], r["grup"], pid, car, pu, r["e"], eq)

    # 2. `lliga_pending_partides`, que és el que diu l'acta d'una partida que el
    #    rànquing encara no ha publicat. Sense això la temporada en curs surt BUIDA
    #    i la pestanya de jugadors no ensenya res: el rànquing es publica un cop al
    #    mes i la ingesta de lliga no desa a `games` una partida que no hi trobi ja.
    #
    #    Dues coses no vénen de l'acta i es resolen aquí:
    #
    #    - els PUNTS. L'acta publica les caramboles i no els punts, i el conveni és
    #      2 al guanyador i 1 a cadascú si empaten (així són les 395 partides de
    #      l'any passat, i els punts de l'encontre hi quadren).
    #    - l'EQUIP, per al club de la fila: el jugador 1 de l'acta és el de casa.
    #
    #    La dedup va per signatura, la mateixa que `publish_lliga_encontres`: quan el
    #    rànquing publiqui la partida, la fila pendent deixa de comptar i no es suma
    #    dues vegades.
    for r in conn.execute(
        """
        SELECT en.id AS eid, en.divisio_id AS div, en.grup_id AS grup,
               en.equip_local_id AS eq1, en.equip_visitant_id AS eq2,
               lp.player1_nom AS n1, lp.caramboles1 AS c1,
               lp.player2_nom AS n2, lp.caramboles2 AS c2, lp.entrades AS e
        FROM lliga_pending_partides lp
        JOIN encontres_lliga en ON en.id = lp.encontre_lliga_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1) AND lp.entrades > 0
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        sig = _sig_partida_lliga(r["n1"], r["c1"], r["n2"], r["c2"], r["e"])
        if sig in vistes.get(r["eid"], set()):
            continue
        vistes.setdefault(r["eid"], set()).add(sig)
        c1, c2 = r["c1"] or 0, r["c2"] or 0
        punts1, punts2 = (2, 0) if c1 > c2 else ((0, 2) if c2 > c1 else (1, 1))
        for nom, car, pu, eq in (
            (r["n1"], r["c1"], punts1, r["eq1"]),
            (r["n2"], r["c2"], punts2, r["eq2"]),
        ):
            pid = per_nom.get(_nm_simple(nom))
            if pid is None:
                continue  # encara no té fitxa: no se li pot penjar res
            _suma(r["eid"], r["div"], r["grup"], pid, car, pu, r["e"], eq)

    rows = []
    for (div, grup), pos, pid, a in _rank_players(acc):
        fcb, nom = players.get(pid, (None, "?"))
        if not fcb:
            continue
        rows.append(
            {
                "lliga_id": lliga,
                "divisio_id": div,
                "grup_id": grup,
                "posicio": pos,
                "player_fcb_id": fcb,
                "jugador": _disp(nom),
                "club": (equip_club.get(a["eq"]) or (None, None))[0],
                "club_fcb_id": (equip_club.get(a["eq"]) or (None, None))[1],
                "partides": a["pj"],
                "punts": a["punts"],
                "caramboles": a["car"],
                "entrades": a["ent"],
                "mitjana": (a["car"] / a["ent"]) if a["ent"] else None,
            }
        )
    n = _upsert(
        sb, "lliga_player_rankings", rows, "lliga_id,divisio_id,grup_id,player_fcb_id", prog
    )
    # Només aquesta lliga: les altres no s'han publicat ara.
    retirades = _retira_el_que_no_es_publica(
        sb,
        "lliga_player_rankings",
        ("divisio_id", "grup_id", "player_fcb_id"),
        {(r["divisio_id"], r["grup_id"], r["player_fcb_id"]) for r in rows},
        prog,
        abast={"lliga_id": lliga},
    )
    conn.close()
    return {"lliga_player_rankings": n, "lliga_player_rankings_retirades": retirades}


def publish_copa_player_rankings(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Rànquing individual de jugadors per grup de la Copa (punts + mitjana).

    Retira del núvol el que ja no publica: només des d'una BD fresca (la del
    Release, `reingest-nologin`), mai des d'una BD local vella. Vegeu
    `_retira_el_que_no_es_publica`.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    ed_row = conn.execute("SELECT MAX(edicio_id) AS m FROM copa_classificacio").fetchone()
    edicio = ed_row["m"] if ed_row else None
    # Mateix casament que la lliga: sense accents ni majuscules, i la fitxa numerica
    # abans que la `name:` quan hi ha les dues (la ingesta crea la `name:` amb el nom
    # de l'acta, i amb l'exacte la triava sempre a ella).
    name_to_fcb: dict[str, str] = {}
    for r in conn.execute("SELECT nom, fcb_id FROM players ORDER BY id"):
        clau = _nm_simple(r["nom"])
        if clau not in name_to_fcb or str(name_to_fcb[clau]).startswith("name:"):
            name_to_fcb[clau] = r["fcb_id"]

    # Rànquing de TOTA la competició (no per grup): s'agrega per jugador i es
    # desa amb jornada=0, grup_id=0 com a sentinella de "competició sencera".
    acc: dict = {}
    for r in conn.execute(
        """
        SELECT cp.local_nom AS ln, cp.local_caramboles AS lc, cp.punts_local AS lp,
               cp.visitant_nom AS vn, cp.visitant_caramboles AS vc, cp.punts_visitant AS vp,
               cp.entrades AS e, ce.equip_local AS el, ce.equip_visitant AS ev
        FROM copa_partides cp JOIN copa_encontres ce ON ce.id = cp.encontre_copa_id
        WHERE ce.edicio_id = ?
        ORDER BY ce.jornada, ce.id, cp.id
        """,
        (edicio,),
    ):
        if not r["e"]:
            continue
        for nom, car, pu, equip in (
            (r["ln"], r["lc"], r["lp"], r["el"]),
            (r["vn"], r["vc"], r["vp"], r["ev"]),
        ):
            if not nom or str(nom).strip() in ("0", ""):
                continue
            fcb = name_to_fcb.get(_nm_simple(nom))
            if not fcb:
                continue
            a = acc.setdefault(fcb, {"pj": 0, "punts": 0, "car": 0, "ent": 0, "nom": nom})
            a["club"] = equip or a.get("club")
            a["pj"] += 1
            a["punts"] += pu or 0
            a["car"] += car or 0
            a["ent"] += r["e"] or 0

    ranked = sorted(
        acc.items(),
        key=lambda kv: (kv[1]["punts"], (kv[1]["car"] / kv[1]["ent"]) if kv[1]["ent"] else 0),
        reverse=True,
    )
    rows = []
    pos = 0
    for fcb, a in ranked:
        pos += 1
        rows.append(
            {
                "edicio_id": edicio,
                "jornada": 0,
                "grup_id": 0,
                "posicio": pos,
                "player_fcb_id": fcb,
                "jugador": _disp(a["nom"]),
                "club": a.get("club"),
                "partides": a["pj"],
                "punts": a["punts"],
                "caramboles": a["car"],
                "entrades": a["ent"],
                "mitjana": (a["car"] / a["ent"]) if a["ent"] else None,
            }
        )
    n = _upsert(sb, "copa_player_rankings", rows, "edicio_id,jornada,grup_id,player_fcb_id", prog)
    retirades = _retira_el_que_no_es_publica(
        sb,
        "copa_player_rankings",
        ("jornada", "grup_id", "player_fcb_id"),
        {(r["jornada"], r["grup_id"], r["player_fcb_id"]) for r in rows},
        prog,
        abast={"edicio_id": edicio},
    )
    conn.close()
    return {"copa_player_rankings": n, "copa_player_rankings_retirades": retirades}


def _agrupa_per_jornada(encs, eqname) -> dict[tuple, list]:
    """Els encontres de cada jornada d'un grup, per ordre del nom de l'equip de casa.

    Serveix per donar un lloc a cada encontre dins la seva jornada, que és el que
    completa la clau dels que encara no tenen id de la federació. L'ordre ha de ser
    el mateix a totes les màquines, i per això va pel NOM de l'equip -que ve de la
    federació- i no per cap id local.
    """
    from collections import defaultdict as _dd

    per: dict[tuple, list] = _dd(list)
    for e in encs:
        per[(e["divisio_id"], e["grup_id"], e["jornada_id"])].append(e)
    for files in per.values():
        files.sort(key=lambda e: (eqname(e["equip_local_id"]), eqname(e["equip_visitant_id"])))
    return per


def publish_lliga_encontres(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    *,
    lliga_id: int | None = None,
    taules: _TaulesLliga = _TAULES_3B,
    temporada_id: int | None = None,
    tota_la_lliga: bool = False,
) -> dict[str, int]:
    """Encontres de lliga 3 bandes (per jornada) + les seves partides individuals.

    `lliga_id`, `taules` i `temporada_id` hi són per a `publish_lliga_4m`; sense
    ells publica la de Tres Bandes de la temporada en curs, com sempre.
    """
    from collections import defaultdict

    prog: Progress = on_progress or (lambda level, msg: None)
    # Es llegeix aquí i no com a valor per defecte: la constant canvia cada any.
    db_path = db_path or get_settings().db_path
    lliga = lliga_a_publicar("3B", lliga_id, db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    tr = conn.execute("SELECT id FROM temporades ORDER BY nom DESC LIMIT 1").fetchone()
    season_id = tr["id"] if tr else None
    if temporada_id is not None:
        season_id = temporada_id
    equips = {
        r["id"]: (r["nom"], r["lletra"])
        for r in conn.execute(
            "SELECT e.id, c.nom, e.lletra FROM equips e JOIN clubs c ON c.id = e.club_id"
        )
    }

    def eqname(eid):
        nom, lletra = equips.get(eid, ("?", ""))
        return nom if (lletra or "").strip().upper() in ("", "UNICO") else f"{nom} {lletra}".strip()

    encs = conn.execute(
        """
        SELECT id, encontre_id_extern, divisio_id, grup_id, jornada_id, data,
               equip_local_id, equip_visitant_id, p_match_local, p_match_visitant
        FROM encontres_lliga WHERE lliga_id = ? AND (temporada_id = ? OR ? = 1)
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ).fetchall()
    # Les jornades de descans no són encontres (vegeu `es_descans`).
    encs = [e for e in encs if not es_jornada_de_descans(e, equips)]

    # Ordre de jornada per grup: rang del jornada_id per data mínima.
    jdates: dict = defaultdict(dict)
    for e in encs:
        key = (e["divisio_id"], e["grup_id"])
        cur = jdates[key].get(e["jornada_id"])
        if cur is None or (e["data"] and e["data"] < cur):
            jdates[key][e["jornada_id"]] = e["data"]
    jorder: dict = {}
    for (div, grup), jmap in jdates.items():
        for i, (jid, _) in enumerate(sorted(jmap.items(), key=lambda kv: kv[1] or ""), start=1):
            jorder[(div, grup, jid)] = i

    # L'ID AMB QUÈ ES PUBLICA UN ENCONTRE, que no pot ser l'id local.
    #
    # Ho era, i per això es veien encontres duplicats: un id local no és per
    # sempre -la migració v23 va refer la taula i els va tornar a repartir- ni és
    # el mateix a dues màquines, i la feina nocturna publica des de la seva còpia
    # de la base de dades. Cada vegada que els ids ballaven, el que hi havia
    # publicat quedava orfe al costat del nou.
    #
    # Ara la clau surt de la font, i per tant no balla:
    #
    #   jugat     l'id de la federació (`encontre_id_extern`)
    #   no jugat  10.000.000 + jornada_id * 100 + el lloc dins la jornada
    #
    # Els no jugats no en tenen: la federació els publica tots des del primer dia
    # -amb els dos equips i l'estat «Oberta»- però sense enllaç i sense id, i
    # només en tenen quan es juguen (7 dels 672 d'aquesta temporada). Per a
    # aquells la clau es fa amb el que SÍ que ve de la federació: el `jornada_id`,
    # que és seu, i el lloc de l'encontre dins la jornada pel nom de l'equip de
    # casa, que és igual a totes les màquines.
    #
    # El desplaçament de deu milions manté les dues famílies separades: els ids de
    # la federació van pels vint-i-cinc mil i creixen a poc a poc. I el dia que un
    # encontre es juga canvia de clau una vegada, que és correcte: passa a tenir
    # nom propi a la federació, i la retirada s'endú el provisional.
    DESPLACAMENT_SENSE_ID = 10_000_000

    llocs: dict[tuple, int] = {}
    for grup, files in _agrupa_per_jornada(encs, eqname).items():
        for lloc, e in enumerate(files, start=1):
            llocs[(e["divisio_id"], e["grup_id"], e["jornada_id"], e["id"])] = lloc

    def _clau(e) -> int:
        if e["encontre_id_extern"] is not None:
            return int(e["encontre_id_extern"])
        lloc = llocs[(e["divisio_id"], e["grup_id"], e["jornada_id"], e["id"])]
        return DESPLACAMENT_SENSE_ID + int(e["jornada_id"]) * 100 + lloc

    clau_de: dict[int, int] = {e["id"]: _clau(e) for e in encs}
    repetides = len(clau_de) - len(set(clau_de.values()))
    if repetides:
        prog("warn", f"{taules.encontres}: {repetides} claus repetides; reviseu `_clau`")

    # Els mateixos punts que compta la classificació (`consistencia`): un 3-2
    # entrat per error surt 3-0 a la jornada, i no al costat d'una taula que suma
    # una altra cosa.
    victoria = _punts_per_victoria(conn, lliga)

    def punts(e) -> tuple[int | None, int | None]:
        pml, pmv = e["p_match_local"], e["p_match_visitant"]
        if pml is None or pmv is None:
            return pml, pmv
        return punts_d_encontre(pml, pmv, victoria)

    enc_rows = [
        {
            "encontre_id": clau_de[e["id"]],
            "divisio_id": e["divisio_id"],
            "grup_id": e["grup_id"],
            "jornada": jorder.get((e["divisio_id"], e["grup_id"], e["jornada_id"])),
            "data": e["data"],
            "equip_local": eqname(e["equip_local_id"]),
            "equip_visitant": eqname(e["equip_visitant_id"]),
            "gols_local": punts(e)[0],
            "gols_visitant": punts(e)[1],
        }
        for e in encs
    ]

    # Les partides d'un encontre, de les DUES fonts, i en aquest ordre:
    #
    # 1. `games`, que és la partida oficial (ve del rànquing) i porta l'id de
    #    jugador ja resolt.
    # 2. `lliga_pending_partides`, que és el que diu l'acta de la lliga d'una
    #    partida que el rànquing encara no ha publicat.
    #
    # La segona font hi és perquè sense ella la temporada en curs surt BUIDA. El
    # rànquing es publica un cop al mes i la ingesta de lliga no desa a `games` una
    # partida que no hi trobi ja -deixa que l'autoritat sigui el rànquing-, o sigui
    # que entre la jornada i el rànquing següent no hi ha cap fila: les 28 partides
    # de la primera jornada de la 26/27 no arribaven al web de cap manera, i el que
    # es veia era el resultat de l'encontre i res més.
    #
    # La dedup va per signatura (parella de noms normalitzats + caramboles +
    # entrades), la mateixa que fa servir `publish_pending_games`: quan el rànquing
    # publiqui la partida, la fila pendent deixa d'afegir-s'hi i no en surten dues.
    part_rows = []
    counter: dict = defaultdict(int)
    vistes: dict[int, set[str]] = defaultdict(set)

    def _afegeix(eid, mod, j1, c1, j2, c2, ent, s1=None, s2=None, girada=False) -> None:
        # `eid` ve de la base local; al núvol hi va la clau estable.
        eid = clau_de.get(eid, eid)
        sig = _sig_partida_lliga(j1, c1, j2, c2, ent)
        if sig in vistes[eid]:
            return
        vistes[eid].add(sig)
        if girada:
            # A `games` el jugador 1 és gairebé sempre el de casa, però no
            # sempre: quan `equip1_id` és l'equip visitant, la partida va girada.
            # Publicada tal qual, el jugador de fora sortia com a local i
            # l'encontre semblava guanyat per l'altre equip.
            j1, c1, s1, j2, c2, s2 = j2, c2, s2, j1, c1, s1
        # Una sèrie més llarga que les caramboles de la partida és un error de
        # picat a l'acta (n'hi ha alguna a les temporades velles): millor buida.
        if s1 is not None and c1 is not None and s1 > c1:
            s1 = None
        if s2 is not None and c2 is not None and s2 > c2:
            s2 = None
        counter[eid] += 1
        part_rows.append(
            {
                "encontre_id": eid,
                "ordre": counter[eid],
                "modalitat_codi": mod,
                "jugador_local": _disp(j1),
                "caramboles_local": c1,
                "jugador_visitant": _disp(j2),
                "caramboles_visitant": c2,
                "entrades": ent,
                "serie_local": s1,
                "serie_visitant": s2,
            }
        )

    for r in conn.execute(
        """
        SELECT g.encontre_lliga_id AS eid, m.codi_fcb AS mod,
               p1.nom AS j1, g.caramboles1 AS c1, p2.nom AS j2, g.caramboles2 AS c2, g.entrades AS e,
               g.serie_max1 AS s1, g.serie_max2 AS s2,
               COALESCE(g.equip1_id = en.equip_visitant_id, 0) AS girada
        FROM games g JOIN encontres_lliga en ON en.id = g.encontre_lliga_id
        JOIN modalitats m ON m.id = g.modalitat_id
        JOIN players p1 ON p1.id = g.player1_id JOIN players p2 ON p2.id = g.player2_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1)
        ORDER BY g.encontre_lliga_id, m.codi_fcb
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        _afegeix(
            r["eid"], r["mod"], r["j1"], r["c1"], r["j2"], r["c2"], r["e"],
            r["s1"], r["s2"], bool(r["girada"]),
        )  # fmt: skip

    for r in conn.execute(
        """
        SELECT lp.encontre_lliga_id AS eid, lp.modalitat_codi AS mod,
               lp.player1_nom AS j1, lp.caramboles1 AS c1,
               lp.player2_nom AS j2, lp.caramboles2 AS c2, lp.entrades AS e,
               lp.serie1 AS s1, lp.serie2 AS s2
        FROM lliga_pending_partides lp
        JOIN encontres_lliga en ON en.id = lp.encontre_lliga_id
        WHERE en.lliga_id = ? AND (en.temporada_id = ? OR ? = 1)
        ORDER BY lp.encontre_lliga_id, lp.rowid
        """,
        (lliga, season_id, int(tota_la_lliga)),
    ):
        _afegeix(r["eid"], r["mod"], r["j1"], r["c1"], r["j2"], r["c2"], r["e"], r["s1"], r["s2"])

    # Les actes mal picades que algú ha apuntat a mà: vegeu `fcbillar.correccions`.
    from fcbillar import correccions as _correccions

    corregides = _correccions.aplica_a_partides(part_rows, _correccions.llegeix(), prog)

    counts = {}
    counts[taules.encontres] = _upsert(sb, taules.encontres, enc_rows, "encontre_id", prog)
    try:
        counts[taules.partides] = _upsert(sb, taules.partides, part_rows, "encontre_id,ordre", prog)
    except Exception as exc:
        # La sèrie major va arribar amb la migració 0032. Mentre el Data API no
        # en vegi les columnes, les partides es publiquen sense.
        if not esquema_encara_no_hi_es(exc):
            raise
        prog(
            "warn",
            f"{taules.partides}: el Data API encara no veu la sèrie major (0032); "
            "es publica sense. Si dura més d'una hora, la migració no s'ha aplicat.",
        )
        sense = [
            {k: v for k, v in r.items() if k not in ("serie_local", "serie_visitant")}
            for r in part_rows
        ]
        counts[taules.partides] = _upsert(sb, taules.partides, sense, "encontre_id,ordre", prog)
    if corregides:
        counts[f"{taules.partides}_corregides"] = corregides

    # I ara es retira el que sobra, que sense això es veien encontres DUPLICATS:
    # el mateix enfrontament dues vegades, amb el mateix resultat i la mateixa
    # data, un amb la clau d'abans i l'altre amb la d'ara.
    #
    # La regla és la de les altres publicacions -el núvol és una còpia del local i
    # no pot tenir una fila que el local no tingui-, però amb l'abast comptat: es
    # retira dins de les DIVISIONS que s'acaben de publicar i no a tota la taula.
    # El núvol guarda també les temporades anteriors, les divisions de cada
    # temporada tenen ids seus (159 i 162 enguany, 152 i 149 l'any passat) i
    # aquesta publicació només porta la lliga de tres bandes de la temporada en
    # curs: sense l'abast, s'enduria tot el que ja ningú no republica.
    conn.close()

    def _tots(taula: str, camps: str, **filtres) -> list[dict]:
        fora: list[dict] = []
        pas, desde = 1000, 0
        while True:
            q = sb.table(taula).select(camps)
            for camp, valors in filtres.items():
                q = q.in_(camp, valors)
            tram = q.range(desde, desde + pas - 1).execute().data or []
            fora.extend(tram)
            if len(tram) < pas:
                return fora
            desde += pas

    divisions = sorted({e["divisio_id"] for e in enc_rows})
    publicats = {e["encontre_id"] for e in enc_rows}
    al_nuvol = _tots(taules.encontres, "encontre_id", divisio_id=divisions) if divisions else []
    orfes = sorted({r["encontre_id"] for r in al_nuvol} - publicats)
    for i in range(0, len(orfes), 50):
        tram = orfes[i : i + 50]
        # Primer les partides: pengen de l'encontre.
        sb.table(taules.partides).delete(returning=_MINIM).in_("encontre_id", tram).execute()
        sb.table(taules.encontres).delete(returning=_MINIM).in_("encontre_id", tram).execute()
    if orfes:
        prog(
            "ok",
            f"{taules.encontres}: {len(orfes)} encontres orfes retirats (i les seves partides)",
        )
    counts[f"{taules.encontres}_retirats"] = len(orfes)

    # I les partides que sobren d'un encontre que SÍ que hi és: si una acta passa de
    # quatre partides a tres, la quarta es quedava.
    per_encontre: dict[int, int] = defaultdict(int)
    for r in part_rows:
        per_encontre[r["encontre_id"]] = max(per_encontre[r["encontre_id"]], r["ordre"])
    per_quantes: dict[int, list[int]] = defaultdict(list)
    for eid in publicats:
        per_quantes[per_encontre.get(eid, 0)].append(eid)
    sobrants = 0
    for quantes, eids in per_quantes.items():
        for i in range(0, len(eids), 50):
            tram = eids[i : i + 50]
            res = (
                sb.table(taules.partides)
                .delete(returning=_MINIM)
                .in_("encontre_id", tram)
                .gt("ordre", quantes)
                .execute()
            )
            sobrants += len(res.data or [])
    if sobrants:
        prog("ok", f"{taules.partides}: {sobrants} partides retirades (ja no son a l'acta)")
    counts[f"{taules.partides}_retirades"] = sobrants
    return counts


def publish_lliga_4m(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    use_official: bool = True,
    lliga_id: int | None = None,
) -> dict[str, int]:
    """Puja la Lliga Catalana de 4 Modalitats a les seves taules (`lliga4m_*`).

    Són les mateixes quatre taules que les de Tres Bandes, amb les mateixes
    columnes, i les omplen les mateixes dues funcions: `publish_lliga` (grups i
    classificació) i `publish_lliga_encontres` (encontres, jugats o no, i les
    seves partides). L'única diferència que es veu és a `modalitat_codi`: aquí
    cada partida d'un encontre és d'una modalitat diferent.

    Van a part perquè qui llegeix les de Tres Bandes no filtra per lliga. Res
    d'aquí escriu ni esborra a `lliga_*`.

    La temporada surt de la LLIGA i no de la més nova de la taula, com a
    `publish_lliga_player_rankings`: així `lliga_id` serveix per tornar a
    publicar una temporada passada.

    Si la base local no sap res d'aquesta lliga no es publica ni es retira res:
    vol dir «no en sé res», no «no n'hi ha cap». I si el Data API no coneix
    alguna de les quatre taules, l'error surt d'aquí ABANS d'haver escrit a cap,
    perquè `publica_si_hi_es` pugui dir-ho i seguir.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    lliga = lliga_a_publicar("4M", lliga_id, db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        fila = conn.execute(
            "SELECT temporada_id FROM encontres_lliga WHERE lliga_id = ? "
            "AND temporada_id IS NOT NULL LIMIT 1",
            (lliga,),
        ).fetchone()
        te_noms = conn.execute(
            "SELECT 1 FROM lliga_noms WHERE lliga_id = ? LIMIT 1", (lliga,)
        ).fetchone()
    finally:
        conn.close()
    if fila is None and te_noms is None:
        prog(
            "warn",
            f"lliga 4 modalitats: la BD local no sap res de la lliga {lliga} "
            f"(executa `fcbillar ingest-lliga`); no publico ni retiro res.",
        )
        return {}

    # Una lectura d'una fila a cada taula, i prou. Si en falta alguna peta aquí
    # amb el PGRST205 de torn, i no després d'haver omplert les altres tres.
    sb = get_client()
    for taula in _TAULES_4M:
        sb.table(taula).select("*").limit(1).execute()

    temporada = fila[0] if fila is not None else None
    counts = publish_lliga(
        db_path, on_progress, use_official, lliga, taules=_TAULES_4M, temporada_id=temporada
    )
    # `publish_lliga` les diu «retirades» i «grups_retirats» sense cognom, i a
    # `publish-cloud` es trepitjarien amb les de Tres Bandes.
    counts[f"{_TAULES_4M.standings}_retirades"] = counts.pop("retirades", 0)
    counts[f"{_TAULES_4M.groups}_retirats"] = counts.pop("grups_retirats", 0)
    counts.update(
        publish_lliga_encontres(
            db_path, on_progress, lliga_id=lliga, taules=_TAULES_4M, temporada_id=temporada
        )
    )
    return counts


def publish_copa_encontres(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Encontres de copa (edició actual) + les seves partides individuals."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    ed = conn.execute("SELECT MAX(edicio_id) AS m FROM copa_encontres").fetchone()["m"]
    enc_rows = [
        {
            "encontre_id": r["id"],
            "jornada": r["jornada"],
            "grup_id": r["grup_id"],
            "grup_nom": r["grup_nom"],
            "equip_local": r["equip_local"],
            "equip_visitant": r["equip_visitant"],
            "gols_local": r["p_match_local"],
            "gols_visitant": r["p_match_visitant"],
        }
        for r in conn.execute(
            """
        SELECT id, jornada, grup_id, grup_nom, equip_local, equip_visitant,
               p_match_local, p_match_visitant
        FROM copa_encontres WHERE edicio_id = ?
        """,
            (ed,),
        )
    ]
    part_rows = [
        {
            "encontre_id": r["encontre_copa_id"],
            "ordre": r["ordre"],
            "jugador_local": r["local_nom"],
            "caramboles_local": r["local_caramboles"],
            "jugador_visitant": r["visitant_nom"],
            "caramboles_visitant": r["visitant_caramboles"],
            "entrades": r["entrades"],
        }
        for r in conn.execute(
            """
        SELECT cp.encontre_copa_id, cp.ordre, cp.local_nom, cp.local_caramboles,
               cp.visitant_nom, cp.visitant_caramboles, cp.entrades
        FROM copa_partides cp JOIN copa_encontres ce ON ce.id = cp.encontre_copa_id
        WHERE ce.edicio_id = ?
        """,
            (ed,),
        )
    ]
    counts = {}
    counts["copa_encontres"] = _upsert(sb, "copa_encontres", enc_rows, "encontre_id", prog)
    counts["copa_partides"] = _upsert(sb, "copa_partides", part_rows, "encontre_id,ordre", prog)
    conn.close()
    return counts


def publish_open_partides(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les partides de grups i eliminatòries, mapejades a l'open_id intern."""
    from collections import defaultdict

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    idmap = {
        (r["torneig_id_extern"], r["divisio_id_extern"]): r["id"]
        for r in conn.execute(
            "SELECT id, torneig_id_extern, divisio_id_extern FROM torneigs_individuals"
        )
    }
    # De l'id INTERN de la fase al de la FEDERACIÓ.
    #
    # `torneig_partides.fase_id` porta l'id intern de `torneig_fases`, i
    # `publish_open_fases` publica l'extern. Publicant-los tal qual, les dues
    # taules del núvol parlaven de fases diferents —la 105 i la 808— i el filtre
    # per fase de la pàgina no trobava cap partida: la classificació de cada grup
    # es veia i els resultats no.
    #
    # Manda l'extern, que és l'identificador que la federació dona a la fase i el
    # que `open_fases` i `open_fase_ranquing` ja fan servir.
    #
    # Es tradueix NOMÉS dins del seu torneig. Les partides dels torneigs antics
    # porten a `fase_id` un número del web vell que no és a `torneig_fases`, i
    # buscant-lo sense mirar de qui és casava amb l'id intern d'una fase d'un
    # altre torneig: en ingerir les 8 fases de l'Open de Mataró, 58 partides de
    # quatre torneigs de 2016 i 2023 canviaven de fase al núvol sense que ningú
    # les hagués tocat.
    fase_extern = {
        (r["torneig_id"], r["id"]): r["fase_id_extern"]
        for r in conn.execute("SELECT id, torneig_id, fase_id_extern FROM torneig_fases")
    }
    counter: dict = defaultdict(int)
    rows = []
    for r in conn.execute("SELECT * FROM torneig_partides"):
        oid = idmap.get((r["torneig_id_extern"], r["divisio_id_extern"]))
        if oid is None:
            continue
        fid = fase_extern.get((oid, r["fase_id"]), r["fase_id"])
        key = (oid, fid)
        counter[key] += 1
        rows.append(
            {
                "open_id": oid,
                "fase_id": fid,
                "ordre": counter[key],
                "grup_nom": r["grup_nom"],
                "jugador_local": r["player1_nom"],
                "caramboles_local": r["caramboles1"],
                "jugador_visitant": r["player2_nom"],
                "caramboles_visitant": r["caramboles2"],
                "entrades": r["entrades"],
            }
        )
    n = _upsert(sb, "open_partides", rows, "open_id,fase_id,ordre", prog)

    # I es retira el que ha quedat de més.
    #
    # L'upsert només escriu i sobreescriu: no sap què ha desaparegut. Quan un
    # torneig es reingereix i les seves partides queden repartides d'una altra
    # manera —menys files a una fase, una fase que la federació retira— les velles
    # s'hi quedaven, i cada partida sortia dues vegades a la pantalla.
    #
    # Es retira per `open_id`, i només dels torneigs que s'acaben de publicar: un
    # que no hi surti no s'hi toca, perquè no saber-ne res no vol dir que no hi
    # sigui.
    retirades = 0
    vius: dict[int, set[tuple[int, int]]] = {}
    for r in rows:
        vius.setdefault(r["open_id"], set()).add((r["fase_id"], r["ordre"]))
    for oid, claus in vius.items():
        try:
            actuals = (
                sb.table("open_partides")
                .select("fase_id,ordre")
                .eq("open_id", oid)
                .range(0, 9999)
                .execute()
                .data
                or []
            )
        except Exception as e:  # noqa: BLE001
            prog("warn", f"open_partides {oid}: no s'ha pogut llegir per retirar ({e})")
            continue
        sobren = [
            (x["fase_id"], x["ordre"]) for x in actuals if (x["fase_id"], x["ordre"]) not in claus
        ]
        for fase_id, ordre in sobren:
            sb.table("open_partides").delete(returning=_MINIM).eq("open_id", oid).eq(
                "fase_id", fase_id
            ).eq("ordre", ordre).execute()
            retirades += 1
    if retirades:
        prog("ok", f"open_partides: {retirades} files retirades (ja no hi són)")

    conn.close()
    return {"open_partides": n, "open_partides_retirades": retirades}


def es_grup_real(grup_nom: str | None) -> bool:
    """Si el grup és un grup de debò i no la llista de RESERVATS.

    La federació publica «RESERVATS» al costat dels grups (a l'open de Mataró del
    2026, setze noms), però són jugadors de reserva: no juguen entre ells ni
    puntuen. Com a grup sortia a la pàgina de l'open, i les seves files al
    rànquing de la fase s'intercalaven entre les dels grups de debò.
    """
    return (grup_nom or "").strip().upper() not in ("RESERVAT", "RESERVATS")


def publish_open_fases(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Les fases de cada torneig individual i el rànquing de cada fase de grups.

    És el que fa falta per als CAMPIONATS DE CATALUNYA, que es juguen per rondes.
    La federació publica la classificació de cada grup i cap ordre entre grups, i
    sense aquell ordre no es pot dir qui s'ha classificat. L'ordre —posició al
    grup, punts de la ronda, mitjana— surt de `torneig_fase_grups`, que és el que
    hi desa la ingesta.

    La classificació final del torneig continua a `open_classifications`. Això és
    una altra cosa: la foto d'una ronda mentre el campionat es juga.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    by_norm = _players_by_norm(conn)

    def _nm(nom: str) -> str:
        import unicodedata as _ud

        n = "".join(c for c in _ud.normalize("NFD", nom or "") if _ud.category(c) != "Mn")
        return " ".join(n.strip().lower().split())

    def _fcb_id(nom: str) -> str | None:
        hit = by_norm.get(_nm(nom))
        return hit[0] if hit else None

    # El club amb què cadascú juga l'INDIVIDUAL, que no és necessàriament el de la
    # lliga: hi ha qui va fitxat a la lliga per un club i juga el campionat pel
    # seu. Ve del sorteig del campionat i, per a qui no l'ha jugat, del club propi
    # de la lliga: vegeu `afiliacions.club_individual_per_nom`.
    #
    # No entra a l'ORDRE del rànquing i no hi ha d'entrar: la federació ordena per
    # posició al grup, punts de la ronda i mitjana, i el club no hi juga cap paper.
    # Hi és per poder llegir la llista.
    from fcbillar.afiliacions import club_individual_per_nom

    club_individual = club_individual_per_nom(conn, _nm)

    fase_rows: list[dict] = []
    ranquing_rows: list[dict] = []
    for f in conn.execute(
        """
        SELECT tf.id AS fid, tf.torneig_id AS open_id, tf.fase_id_extern, tf.nom,
               tf.tipus, tf.ordre, tf.regla, tf.places
        FROM torneig_fases tf ORDER BY tf.torneig_id, tf.ordre
        """
    ):
        fase_rows.append(
            {
                "open_id": f["open_id"],
                "fase_id": f["fase_id_extern"],
                "nom": f["nom"] or "",
                "tipus": f["tipus"] or "",
                "ordre": f["ordre"],
                "data": None,
                # Qui passa de ronda, tal com ho escriu el PDF del sorteig, i
                # quantes places són amb els grups que té la fase. Amb la posició
                # de `open_fase_ranquing` n'hi ha prou per dir qui ha passat.
                "regla": f["regla"],
                "places": f["places"],
            }
        )
        # L'ordre entre grups: posició al grup, punts, mitjana. El fa SQLite
        # perquè és el mateix criteri que `individuals.ranquing_fase` i aquí les
        # dades ja hi són desades.
        files = conn.execute(
            """
            SELECT jugador_nom, grup_nom, posicio_grup, punts, mitjana, serie_major
            FROM torneig_fase_grups
            WHERE fase_id = ? AND posicio_grup IS NOT NULL
            ORDER BY posicio_grup, punts DESC, mitjana DESC, serie_major DESC, jugador_nom
            """,
            (f["fid"],),
        ).fetchall()
        files = [x for x in files if es_grup_real(x["grup_nom"])]
        for pos, r in enumerate(files, start=1):
            ranquing_rows.append(
                {
                    "open_id": f["open_id"],
                    "fase_id": f["fase_id_extern"],
                    "posicio": pos,
                    "jugador": _disp(r["jugador_nom"]),
                    "player_fcb_id": _fcb_id(r["jugador_nom"]),
                    "grup_nom": r["grup_nom"],
                    "posicio_grup": r["posicio_grup"],
                    "punts": r["punts"],
                    "mitjana": r["mitjana"],
                    "serie_major": r["serie_major"],
                    "club": club_individual.get(_nm(r["jugador_nom"])),
                }
            )

    conn.close()

    counts = {}
    try:
        counts["open_fases"] = _upsert(sb, "open_fases", fase_rows, "open_id,fase_id", prog)
    except Exception as e:
        # `regla` i `places` són columnes noves (migració 0027). Si el núvol encara
        # no les té, les fases s'han de seguir publicant igualment: quedar-se
        # sense fases per dues columnes que encara no llegeix ningú seria pitjor.
        if not esquema_encara_no_hi_es(e):
            raise
        prog("warn", "open_fases: el núvol encara no té `regla` ni `places`; publico sense")
        sense = [{k: v for k, v in r.items() if k not in ("regla", "places")} for r in fase_rows]
        counts["open_fases"] = _upsert(sb, "open_fases", sense, "open_id,fase_id", prog)
    counts["open_fase_ranquing"] = _upsert(
        sb, "open_fase_ranquing", ranquing_rows, "open_id,fase_id,jugador", prog
    )
    counts.update(_retira_fases_que_sobren(sb, fase_rows, ranquing_rows, prog))
    return counts


def publish_open_grups(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Els grups de cada fase: quin dia es juguen, a quin club i qui hi ha.

    És el que permet dir «quan jugues, on i contra qui» de la ronda que ve: la
    federació publica els grups amb el sorteig, abans que es jugui res, i
    `open_fase_ranquing` només porta qui ja té classificació.

    Els jugadors van dins de la fila del grup, com una llista: sempre es llegeixen
    junts i així no cal una segona taula. Hi surten tots, hagin jugat o no.

    Es retira el que sobra, pel mateix motiu que a `publish_open_fases`:
    l'`open_id` no és estable i un grup publicat amb el número vell es quedaria
    penjat d'un altre torneig.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    by_norm = _players_by_norm(conn)

    def _nm(nom: str) -> str:
        import unicodedata as _ud

        n = "".join(c for c in _ud.normalize("NFD", nom or "") if _ud.category(c) != "Mn")
        return " ".join(n.strip().lower().split())

    from fcbillar.afiliacions import club_individual_per_nom

    clubs = club_individual_per_nom(conn, _nm)

    rows: list[dict] = []
    try:
        grups = conn.execute(
            """
            SELECT tf.id AS fid, tf.torneig_id AS open_id, tf.fase_id_extern,
                   g.grup_nom, g.club_organitzador, g.data
              FROM torneig_grups g
              JOIN torneig_fases tf ON tf.id = g.fase_id
             ORDER BY tf.torneig_id, tf.ordre, g.grup_nom
            """
        ).fetchall()
    except sqlite3.OperationalError:
        prog("warn", "no hi ha `torneig_grups` a la BD local")
        conn.close()
        return {"open_grups": 0}

    for g in grups:
        if not es_grup_real(g["grup_nom"]):
            continue
        membres = conn.execute(
            "SELECT jugador_nom FROM torneig_fase_grups "
            "WHERE fase_id = ? AND grup_nom = ? ORDER BY ordre, jugador_nom",
            (g["fid"], g["grup_nom"]),
        ).fetchall()
        jugadors = []
        for m in membres:
            hit = by_norm.get(_nm(m["jugador_nom"]))
            jugadors.append(
                {
                    "jugador": _disp(m["jugador_nom"]),
                    "player_fcb_id": hit[0] if hit else None,
                    "club": clubs.get(_nm(m["jugador_nom"])),
                }
            )
        rows.append(
            {
                "open_id": g["open_id"],
                "fase_id": g["fase_id_extern"],
                "grup_nom": g["grup_nom"],
                "club_organitzador": g["club_organitzador"],
                "data": g["data"],
                "jugadors": jugadors,
            }
        )
    conn.close()

    # Cap grup a la base local vol dir «no en sé res», no «no n'hi ha cap».
    if not rows:
        prog("warn", "cap grup a la BD local: no publico ni retiro res")
        return {"open_grups": 0}

    n = _upsert(sb, "open_grups", rows, "open_id,fase_id,grup_nom", prog)

    vius = {(r["open_id"], r["fase_id"], r["grup_nom"]) for r in rows}
    retirats = 0
    try:
        al_nuvol = _totes_les_files(sb, "open_grups", "open_id,fase_id,grup_nom")
    except Exception as e:
        prog("warn", f"open_grups: no s'ha pogut llegir per retirar ({e})")
        al_nuvol = []
    for x in al_nuvol:
        if (x["open_id"], x["fase_id"], x["grup_nom"]) in vius:
            continue
        sb.table("open_grups").delete(returning=_MINIM).eq("open_id", x["open_id"]).eq(
            "fase_id", x["fase_id"]
        ).eq("grup_nom", x["grup_nom"]).execute()
        retirats += 1
    if retirats:
        prog("ok", f"open_grups: {retirats} grups retirats (ja no són a la BD local)")
    return {"open_grups": n, "open_grups_retirats": retirats}


def _retira_fases_que_sobren(
    sb, fase_rows: list[dict], ranquing_rows: list[dict], prog: Progress
) -> dict[str, int]:
    """Treu del núvol les fases i les files de rànquing que la base local ja no té.

    Amb l'upsert sol no n'hi ha prou, i el que queda no és brossa innocent.
    L'`open_id` és l'identificador intern del torneig i no és estable: quan un
    torneig es torna a ingerir pot rebre'n un altre, i el que tenia abans passa a
    ser d'un altre torneig. Les fases publicades amb el número vell s'hi queden, i
    el web les ensenya com si fossin d'aquell altre: l'octubre del 2026 la
    pre-prèvia de 1a sortia també dins de 2a, i la de 2a dins d'Honor.

    Les dues taules surten senceres de la base local, o sigui que es poden
    comparar amb el que hi ha al núvol i treure'n la diferència. Una fase
    s'emporta el seu rànquing per la clau forana; a part es retiren les files de
    rànquing d'una fase que segueix viva però on el jugador ja no hi és.

    Sense cap fase a la base local no es retira res: vol dir «no en sé res», no
    «no n'hi ha cap», igual que a `publish_ronda_projectada`.
    """
    if not fase_rows:
        prog("warn", "cap fase a la BD local: no retiro res del núvol")
        return {"open_fases_retirades": 0, "open_fase_ranquing_retirades": 0}

    fases_vives = {(r["open_id"], r["fase_id"]) for r in fase_rows}
    files_vives = {(r["open_id"], r["fase_id"], r["jugador"]) for r in ranquing_rows}

    try:
        fases_al_nuvol = _totes_les_files(sb, "open_fases", "open_id,fase_id")
        files_al_nuvol = _totes_les_files(sb, "open_fase_ranquing", "open_id,fase_id,jugador")
    except Exception as e:
        prog("warn", f"open_fases: no s'ha pogut llegir per retirar ({e})")
        return {"open_fases_retirades": 0, "open_fase_ranquing_retirades": 0}

    fases_fora = sorted({(x["open_id"], x["fase_id"]) for x in fases_al_nuvol} - fases_vives)
    for open_id, fase_id in fases_fora:
        sb.table("open_fases").delete(returning=_MINIM).eq("open_id", open_id).eq(
            "fase_id", fase_id
        ).execute()

    files_fora = [
        x
        for x in files_al_nuvol
        if (x["open_id"], x["fase_id"]) in fases_vives
        and (x["open_id"], x["fase_id"], x["jugador"]) not in files_vives
    ]
    for x in files_fora:
        sb.table("open_fase_ranquing").delete(returning=_MINIM).eq("open_id", x["open_id"]).eq(
            "fase_id", x["fase_id"]
        ).eq("jugador", x["jugador"]).execute()

    if fases_fora or files_fora:
        prog(
            "ok",
            f"open_fases: {len(fases_fora)} fases i {len(files_fora)} files de rànquing "
            "retirades (ja no són a la BD local)",
        )
    return {
        "open_fases_retirades": len(fases_fora),
        "open_fase_ranquing_retirades": len(files_fora),
    }


def publish_ronda_projectada(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """La ronda següent d'un campionat, projectada mentre la federació no la publiqui.

    Es RETIRA el que sobra a cada publicació, i això no és opcional: quan la
    federació penja els grups de debò, la projecció desapareix de la base local, i
    si aquí només s'hi fes un upsert es quedaria per sempre al núvol al costat dels
    grups bons. Com que la taula és petita i sencera —surt tota de la base local—,
    es pot comparar amb el que hi ha i treure'n la diferència.

    Del que hi va, el que val de debò és el BOMBO; el grup és una projecció. Vegeu
    `projeccio_ronda`.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    by_norm = _players_by_norm(conn)

    def _nm(nom: str) -> str:
        import unicodedata as _ud

        n = "".join(c for c in _ud.normalize("NFD", nom or "") if _ud.category(c) != "Mn")
        return " ".join(n.strip().lower().split())

    from fcbillar.afiliacions import club_individual_per_nom

    clubs = club_individual_per_nom(conn, _nm)

    from fcbillar import projeccio_ronda

    rows: list[dict] = []
    sortejades = 0
    try:
        for r in conn.execute(
            """
            SELECT p.torneig_id AS open_id, p.ronda, p.jugador_nom, p.posicio, p.bombo,
                   p.grup_projectat, p.mida_grup
              FROM torneig_ronda_projectada p
             ORDER BY p.torneig_id, p.ronda, p.posicio
            """
        ):
            # Una ronda que ja té sorteig oficial no es publica projectada, encara
            # que la base local en conservi la projecció: la ingesta la retira,
            # però el que surt al núvol no pot dependre que hagi corregut abans.
            if projeccio_ronda.ja_sortejada(conn, r["open_id"], r["ronda"]):
                sortejades += 1
                continue
            hit = by_norm.get(_nm(r["jugador_nom"]))
            rows.append(
                {
                    "open_id": r["open_id"],
                    "ronda": r["ronda"],
                    "jugador": _disp(r["jugador_nom"]),
                    "player_fcb_id": hit[0] if hit else None,
                    "posicio": r["posicio"],
                    "bombo": r["bombo"],
                    "grup_projectat": r["grup_projectat"],
                    "mida_grup": r["mida_grup"],
                    "club": clubs.get(_nm(r["jugador_nom"])),
                }
            )
    except sqlite3.OperationalError:
        prog("warn", "no hi ha `torneig_ronda_projectada` a la BD local")
        conn.close()
        return {"open_ronda_projectada": 0}

    if sortejades:
        prog("ok", f"{sortejades} files projectades no es publiquen: la ronda ja té sorteig")
    superades = _retira_projeccions_superades(sb, conn, prog)
    conn.close()

    # Cap projecció a la base local vol dir «no en sé res», no «no n'hi ha cap».
    #
    # La retirada d'aquí baixa serveix per a quan la federació publica els grups
    # d'una ronda: la projecció d'aquella ronda desapareix del local i se l'ha
    # d'endur del núvol. Però si la taula local queda BUIDA del tot, això no ha
    # passat: el més probable és que la projecció no s'hagi pogut calcular -sense
    # la regla del PDF del sorteig no es projecta res, i el PDF es va a buscar per
    # xarxa cada nit-, i llavors retirar-ho tot deixaria la pàgina del campionat
    # sense la ronda que ve sense que ningú n'hagi publicat cap grup.
    #
    # És la mateixa regla que `publish_afiliacions`, i pel mateix motiu: una font
    # que falla no és una font que diu que no hi ha res.
    if not rows:
        prog("warn", "cap ronda projectada a la BD local: no publico ni retiro res més")
        return {"open_ronda_projectada": 0, "ronda_projectada_retirades": superades}

    n = _upsert(sb, "open_ronda_projectada", rows, "open_id,ronda,jugador", prog)

    # I fora el que ja no hi és: una projecció que la federació ha substituït.
    vives = {(r["open_id"], r["ronda"], r["jugador"]) for r in rows}
    retirades = 0
    try:
        actuals = (
            sb.table("open_ronda_projectada")
            .select("open_id,ronda,jugador")
            .range(0, 9999)
            .execute()
            .data
            or []
        )
    except Exception as e:
        prog("warn", f"open_ronda_projectada: no s'ha pogut llegir per retirar ({e})")
        actuals = []
    for x in actuals:
        clau = (x["open_id"], x["ronda"], x["jugador"])
        if clau in vives:
            continue
        sb.table("open_ronda_projectada").delete(returning=_MINIM).eq("open_id", x["open_id"]).eq(
            "ronda", x["ronda"]
        ).eq("jugador", x["jugador"]).execute()
        retirades += 1
    if retirades:
        prog("ok", f"open_ronda_projectada: {retirades} files retirades (ja no es projecten)")
    return {"open_ronda_projectada": n, "ronda_projectada_retirades": retirades + superades}


def _retira_projeccions_superades(sb, conn, prog: Progress) -> int:
    """Treu del núvol les projeccions d'una ronda que la federació ja ha sortejat.

    «Sortejat» és tenir els grups al portal o el full de la final en PDF
    (`projeccio_ronda.ja_sortejada`): el full surt dies abans que la fase, i una
    projecció que contradiu un sorteig que ja existeix és pitjor que cap.

    La retirada general de `publish_ronda_projectada` no hi arriba en un cas, i és
    just el que deixa la projecció penjada per sempre: quan la base local es queda
    sense CAP projecció. Allà no es retira res, perquè una taula buida també pot
    voler dir que no s'ha pogut calcular. Però aquí no es pregunta «què projecto
    ara» sinó «aquesta ronda ja té grups de debò?», que la base local sap respondre
    encara que no projecti res: si els té, la projecció sobra segur.

    També s'endú les que han quedat sota l'`open_id` d'un altre torneig després
    d'una renumeració, sempre que aquell torneig ja hagi jugat la ronda.
    """
    from fcbillar import projeccio_ronda

    try:
        al_nuvol = _totes_les_files(sb, "open_ronda_projectada", "open_id,ronda")
    except Exception as e:
        prog("warn", f"open_ronda_projectada: no s'ha pogut llegir per retirar ({e})")
        return 0

    retirades = 0
    for open_id, ronda in sorted({(x["open_id"], x["ronda"]) for x in al_nuvol}):
        if not projeccio_ronda.ja_sortejada(conn, open_id, ronda):
            continue
        res = (
            sb.table("open_ronda_projectada")
            .delete(returning=_MINIM)
            .eq("open_id", open_id)
            .eq("ronda", ronda)
            .execute()
        )
        retirades += len(res.data or [])
    if retirades:
        prog("ok", f"open_ronda_projectada: {retirades} files retirades (ronda ja sortejada)")
    return retirades


def _players_by_norm(conn) -> dict[str, tuple[str, str]]:
    """`{nom normalitzat → (fcb_id, nom)}` de tots els jugadors federats."""
    import unicodedata as _ud

    def _n(s):
        s = "".join(c for c in _ud.normalize("NFD", s or "") if _ud.category(c) != "Mn")
        return " ".join(s.strip().lower().split())

    # Si dues fitxes es normalitzen igual, guanya la numèrica: CUARTAS CÁRDENAS és
    # el 2516 i també `name:CUARTAS CARDENAS`, i quedant-se l'última que sortia el
    # club anava a la `name:`.
    out: dict[str, tuple[str, str]] = {}
    for r in conn.execute("SELECT fcb_id, nom FROM players WHERE fcb_id IS NOT NULL"):
        clau = _n(r["nom"])
        actual = out.get(clau)
        if actual is None or (
            actual[0].startswith("name:") and not r["fcb_id"].startswith("name:")
        ):
            out[clau] = (r["fcb_id"], r["nom"])
    return out


def _fcb_id_per_nom(by_norm: dict[str, tuple[str, str]], nom: str | None) -> str | None:
    """El fcb_id d'un nom, amb la regla de `_players_by_norm` (sense accents ni majúscules)."""
    import unicodedata as _ud

    n = "".join(c for c in _ud.normalize("NFD", nom or "") if _ud.category(c) != "Mn")
    hit = by_norm.get(" ".join(n.strip().lower().split()))
    return hit[0] if hit else None


def _open_entrants(conn, torneig_id_extern: int, divisio_id_extern: int) -> list[tuple[str, str]]:
    """`[(fcb_id, nom)]` dels qui han jugat un open, des de les partides reals.

    La FCB publica les partides d'un open (fases + grups → `torneig_partides`) abans
    de la classificació final. Quan la classificació encara no hi és, aquesta és
    l'única llista de participants que tenim.
    """
    import unicodedata as _ud

    def _n(s):
        s = "".join(c for c in _ud.normalize("NFD", s or "") if _ud.category(c) != "Mn")
        return " ".join(s.strip().lower().split())

    by_norm = _players_by_norm(conn)
    out: dict[str, str] = {}
    for r in conn.execute(
        "SELECT player1_nom, player2_nom FROM torneig_partides "
        "WHERE torneig_id_extern = ? AND divisio_id_extern = ?",
        (torneig_id_extern, divisio_id_extern),
    ):
        for nom in (r["player1_nom"], r["player2_nom"]):
            hit = by_norm.get(_n(nom))
            if hit:
                out[hit[0]] = hit[1]
    return sorted(out.items())


def _match_unique(nom: str, pool: list[str], threshold: float = 0.8) -> str | None:
    """Casa `nom` amb el pool només si el millor candidat és INEQUÍVOC.

    Els noms del PDF oficial venen bruts: abreviatures ("HERNÁNDEZ HDEZ" per
    "HERNÁNDEZ HERNÁNDEZ") i, quan el club no porta prefix conegut, el club
    encastat al nom ("PORQUERAS SABATÉ, VÍCTOR UNIO CORAL"). `match_player` ho
    resol per cognom + inicial del nom de fonts, però aquesta regla és laxa i
    dos germans hi encaixarien tots dos. Per això, si un segon candidat arriba
    al mateix llindar, preferim no casar: val més deixar-lo fora que atribuir
    els punts a qui no toca.
    """
    from fcb_opens.player_matching import match_player

    first = match_player(nom, pool, threshold=threshold)
    if first is None:
        return None
    rest = [c for c in pool if c != first[0]]
    if match_player(nom, rest, threshold=threshold) is not None:
        return None  # ambigu
    return first[0]


_OPEN_NO_3B = ("QUADRE", "LLIURE", "BANDA", "QUILLES", "ARTISTIC", "BIATHL", "600", "71/2", "47/2")
# Proves de zona, provincials i júniors: porten «OPEN» al nom però no són Opens
# Catalans. El reglament (art. XVIII) només compta «els últims cinc Opens
# Catalans disputats»; un OPEN ZONA 2 o un OPEN JUNIOR entrava a la finestra i
# desplaçava un open de debò.
_OPEN_NO_CATALA = ("ZONA", "PROVINCIAL", "JUNIOR")


def es_open_del_ranquing(nom: str | None) -> bool:
    """Si el torneig és un Open Català de tres bandes (hi puntua al rànquing d'opens).

    Diu OPEN i no porta cap altra modalitat (alguns són «OPEN MATARO» o «OPEN
    COSTA DAURADA», sense «tres bandes»). Els femenins tenen rànquing propi.
    """
    u = "".join(
        c for c in unicodedata.normalize("NFD", nom or "") if unicodedata.category(c) != "Mn"
    ).upper()
    if "OPEN" not in u or "FEMENI" in u:
        return False
    return not any(m in u for m in (*_OPEN_NO_3B, *_OPEN_NO_CATALA))


def ordre_cronologic(ids: list[int], dates: dict, divisio: dict) -> list[int]:
    """Opens del més antic al més nou, per la data en què es van jugar.

    L'`id` de divisió de la federació no és cronològic (un open de zona o un de
    la temporada següent pot tenir un número més baix que un d'anterior). Qui no
    té data (la ingesta no n'ha pogut lligar cap partida) hereta la de l'open
    anterior per número de divisió, i així no salta al principi de tot.
    """
    per_divisio = sorted(ids, key=lambda t: divisio.get(t) or 0)
    efectiva: dict = {}
    darrera = ""
    for t in per_divisio:
        darrera = dates.get(t) or darrera
        efectiva[t] = darrera
    return sorted(per_divisio, key=lambda t: (efectiva[t], divisio.get(t) or 0))


def publish_open_ranking(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Rànquing Català d'Opens 3 bandes (Art. XVIII: suma dels 5 millors opens)."""
    from collections import defaultdict

    from fcb_opens.reglament.puntuacio import points_for_position

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    import unicodedata as _ud

    def _nm(s):
        s = "".join(c for c in _ud.normalize("NFD", s or "") if _ud.category(c) != "Mn")
        return " ".join(s.strip().lower().split())

    def _sig(p1, c1, p2, c2, e):
        return (frozenset({(_nm(p1), c1), (_nm(p2), c2)}), e)

    # Un open és del circuit de 3 bandes si diu OPEN i no porta cap altra modalitat
    # (alguns es diuen "OPEN MATARO"/"OPEN COSTA DAURADA", sense "TRES BANDES").
    open_rows = [
        o
        for o in conn.execute(
            "SELECT id, nom, torneig_id_extern, divisio_id_extern FROM torneigs_individuals"
        ).fetchall()
        if es_open_del_ranquing(o["nom"])
    ]
    if not open_rows:
        conn.close()
        return {"open_ranking": 0}
    open_ids = {o["id"] for o in open_rows}

    # Data de cada partida individual (per signatura) → data de cada open.
    gdate: dict = {}
    for r in conn.execute(
        """
        SELECT g.data_partida d, p1.nom n1, g.caramboles1 c1, p2.nom n2, g.caramboles2 c2, g.entrades e
        FROM games g JOIN competicions comp ON comp.id = g.competicio_id
        JOIN players p1 ON p1.id = g.player1_id JOIN players p2 ON p2.id = g.player2_id
        WHERE comp.nom = 'INDIVIDUAL'
        """
    ):
        gdate[_sig(r["n1"], r["c1"], r["n2"], r["c2"], r["e"])] = r["d"]
    idmap = {
        (r["torneig_id_extern"], r["divisio_id_extern"]): r["id"]
        for r in conn.execute(
            "SELECT id, torneig_id_extern, divisio_id_extern FROM torneigs_individuals"
        )
    }
    open_date: dict = defaultdict(str)
    for r in conn.execute("SELECT * FROM torneig_partides"):
        tid = idmap.get((r["torneig_id_extern"], r["divisio_id_extern"]))
        if tid not in open_ids:
            continue
        d = gdate.get(
            _sig(
                r["player1_nom"],
                r["caramboles1"],
                r["player2_nom"],
                r["caramboles2"],
                r["entrades"],
            )
        )
        if d and d > open_date[tid]:
            open_date[tid] = d

    import re as _re

    onom = {
        o["id"]: _re.sub(r"\s*-\s*[ÚU]NICA\s*$", "", o["nom"], flags=_re.I).strip()
        for o in open_rows
    }
    tnom = {
        r["id"]: r["temp"]
        for r in conn.execute(
            "SELECT ti.id, te.nom AS temp FROM torneigs_individuals ti LEFT JOIN temporades te ON te.id = ti.temporada_id"
        )
    }

    # Participants per open
    parts: dict = defaultdict(list)
    ph = ",".join("?" * len(open_ids))
    for r in conn.execute(
        f"""
        SELECT tp.torneig_id AS oid, p.fcb_id, p.nom, tp.posicio, tp.club_text
        FROM torneig_participants tp JOIN players p ON p.id = tp.player_id
        WHERE tp.torneig_id IN ({ph}) AND tp.posicio IS NOT NULL
        """,
        list(open_ids),
    ):
        parts[r["oid"]].append((r["fcb_id"], r["nom"], r["club_text"], r["posicio"]))

    # Club de reserva quan cap open de la finestra no en porta (vegeu opens_club).
    club_fallback = club_master(conn)

    # GENERAL = opens NO femenins (els femenins tenen taula de punts pròpia, pendent).
    # Cronologia: per data de l'open (vegeu `ordre_cronologic`).
    divid = {o["id"]: o["divisio_id_extern"] for o in open_rows}
    extern = {o["id"]: (o["torneig_id_extern"], o["divisio_id_extern"]) for o in open_rows}
    gen_ids = [o["id"] for o in open_rows if "FEMENI" not in (o["nom"] or "").upper()]
    # Un open que encara es juga no entra a cap ronda. La ingesta en desa una
    # classificació a mig fer (posicions deduïdes de les fases jugades), i amb
    # aquí sortia una ronda «provisional» que deia «classificació final» d'un open
    # a la prèvia, al costat de la ronda calculada del web: dues versions
    # provisionals del mateix rànquing. Els punts de l'open en curs els posa la
    # ronda calculada, sobre el rànquing vigent, amb la classificació en directe.
    en_curs = _opens_en_curs(sb, prog)
    if en_curs:
        fora = [t for t in gen_ids if extern[t][0] in en_curs]
        if fora:
            prog("ok", f"rànquing d'opens: {len(fora)} open(s) en curs fora de les rondes")
        gen_ids = [t for t in gen_ids if t not in fora]
    ordered = ordre_cronologic(gen_ids, open_date, divid)

    # Desempat #3 (Art. XVIII): mitjana 3 bandes més recent per jugador.
    mitj: dict = {}
    for r in conn.execute(
        """SELECT p.fcb_id, re.mitjana_general FROM ranking_entries re
        JOIN rankings rk ON rk.id = re.ranking_id JOIN players p ON p.id = re.player_id
        JOIN modalitats m ON m.id = rk.modalitat_id WHERE m.codi_fcb = 1 ORDER BY rk.num_seq DESC"""
    ):
        if r["fcb_id"] not in mitj and r["mitjana_general"] is not None:
            mitj[r["fcb_id"]] = r["mitjana_general"]

    def _ddet(oid, pos, pp):
        return {
            "open": onom.get(oid),
            "temp": tnom.get(oid),
            "data": open_date.get(oid) or None,
            "pos": pos,
            "punts": pp,
        }

    # Un snapshot per ronda: finestra mòbil dels últims 5 opens fins a la ronda i.
    all_rows = []
    for i in range(1, len(ordered) + 1):
        window = ordered[max(0, i - 5) : i]
        pp_player: dict = defaultdict(dict)  # fcb -> {oid: (pos, pts)}
        info: dict = {}  # fcb -> (nom, club)
        for oid in window:
            for fcb, nom, club, pos in parts.get(oid, []):
                pp_player[fcb][oid] = (pos, points_for_position(pos))
                # El club del darrer open on n'hi consti un de debò: un "Cap"
                # de la FCB no ha d'esborrar el que ja sabíem.
                prev_club = info.get(fcb, (None, None))[1]
                info[fcb] = (nom, real_club(club) or prev_club)
        last_open = ordered[i - 1]
        rows_r = []
        for fcb, (nom, club) in info.items():
            det, total, njug, maxs = [], 0, 0, 0
            for oid in window:  # tots els opens de la finestra (0 si no hi participa)
                if oid in pp_player[fcb]:
                    pos, pp = pp_player[fcb][oid]
                    det.append(_ddet(oid, pos, pp))
                    total += pp
                    njug += 1
                    maxs = max(maxs, pp)
                else:
                    det.append(_ddet(oid, None, 0))
            rows_r.append((fcb, nom, club, total, njug, det, maxs))
        # Desempat: punts ↓, millor open ↓, mitjana ↓, nom ↑
        rows_r.sort(key=lambda x: (-x[3], -x[6], -mitj.get(x[0], 0.0), x[1] or ""))
        for posicio, (fcb, nom, club, total, njug, det, maxs) in enumerate(rows_r, start=1):
            all_rows.append(
                {
                    "genere": "general",
                    "ronda": i,
                    "ronda_nom": onom.get(last_open),
                    "ronda_data": open_date.get(last_open) or None,
                    "ronda_temp": tnom.get(last_open),
                    "posicio": posicio,
                    "player_fcb_id": fcb,
                    "jugador": _disp(nom),
                    "club": club or club_fallback.get(fcb),
                    "opens_jugats": njug,
                    "punts": total,
                    "detall": det,
                    "provisional": False,
                }
            )
    # Penalitzacions del PDF oficial (Art. IV): -20 no presentat injustificat,
    # 0 justificat, None no inscrit. Només a la ronda actual (el PDF és la finestra vigent).
    #
    # La FCB publica la CLASSIFICACIÓ final d'un open abans de refrescar el PDF del
    # RÀNQUING. Hi ha doncs una finestra de temps en què la nostra ronda vigent ja
    # inclou l'open més recent (amb els punts de la seva classificació final) però el
    # PDF encara llista la finestra anterior. Com que el PDF té sempre 5 columnes,
    # aplicar-lo POSICIONALMENT desplaçaria totes les columnes (l'open nou robaria els
    # punts del darrer del PDF). Per detectar-ho casem les columnes del PDF amb la
    # nostra finestra per paraula-clau de seu (map_pdf_columns_to_window): el PDF està
    # AL DIA només si totes les columnes casen amb la mateixa posició de la finestra
    # (mapping identitat). Si no, NO apliquem el PDF i marquem la ronda PROVISIONAL.
    #
    # 2026-07: l'ordre invers també passa. El XIV Open Les Santes de Mataró va sortir
    # al PDF del rànquing (28-jul) DIES ABANS de la seva classificació final. La
    # finestra ja incloïa l'open (l'ordre és per divisio_id_extern, no per
    # classificació) i les columnes casaven perfectament, però el guard exigia
    # classificació de tots els opens de la finestra: la ronda es publicava
    # provisional i Les Santes valia 0 punts per a tothom. Ara el que manda és
    # l'alineació de columnes: si el mapping és identitat, el PDF és la font
    # autoritativa dels punts i s'aplica. Els participants que només surten en
    # aquest open es recuperen de les partides reals (_open_entrants).
    max_ronda = len(ordered)
    window = ordered[max(0, max_ronda - 5) : max_ronda]
    prov_latest = True
    # Què ha passat amb el PDF oficial: 1 aplicat, 0 no toca encara (la federació
    # no l'ha refrescat), -1 no s'ha pogut trobar o llegir. El -1 és el que la
    # publicació compta com a fallada; els altres dos són l'estat normal.
    pdf_oficial = 0
    try:
        import httpx

        from fcb_opens.reglament.open_match import map_pdf_columns_to_window
        from fcb_opens.scraper.official_pdf import (
            descobreix_ranquing_oficial,
            parse_official_ranking,
        )

        # La URL es busca al web a cada publicació. Quan era una constant, el
        # canvi de web la va deixar morta i la baixada petava en silenci: el
        # `except` de sota marcava la ronda com a provisional i el web ensenyava
        # el rànquing calculat en comptes de l'oficial sense dir-ho.
        url_oficial = descobreix_ranquing_oficial()
        off = parse_official_ranking(
            httpx.get(url_oficial, timeout=30, follow_redirects=True).content,
            source_url=url_oficial,
        )
        window_names = [onom.get(oid, "") for oid in window]
        colmap = map_pdf_columns_to_window([o.full_name for o in off.opens], window_names)
        identity = {i: i for i in range(len(window))}
        pdf_is_current = len(off.opens) == len(window) and colmap == identity
        window_complete = all(parts.get(oid) for oid in window)
        if max_ronda and pdf_is_current:  # alineació posicional segura
            latest = [r for r in all_rows if r["ronda"] == max_ronda]
            # Participants de l'últim open sense classificació publicada: sense
            # això, qui NOMÉS ha jugat aquest open no sortiria a la ronda tot i
            # tenir-hi punts al PDF (i desplaçaria les posicions de tots els altres).
            if not parts.get(window[-1]):
                known = {r["player_fcb_id"] for r in latest}
                newest = window[-1]
                t_ext, d_ext = extern[newest]
                for fcb, nom in _open_entrants(conn, t_ext, d_ext):
                    if fcb in known:
                        continue
                    row = {
                        "genere": "general",
                        "ronda": max_ronda,
                        "ronda_nom": onom.get(newest),
                        "ronda_data": open_date.get(newest) or None,
                        "ronda_temp": tnom.get(newest),
                        "posicio": 0,
                        "player_fcb_id": fcb,
                        "jugador": _disp(nom),
                        "club": club_fallback.get(fcb),
                        "opens_jugats": 0,
                        "punts": 0,
                        "detall": [_ddet(oid, None, 0) for oid in window],
                        "provisional": False,
                    }
                    all_rows.append(row)
                    latest.append(row)
                    known.add(fcb)

            # Casament PDF -> files. Exacte primer; els noms que el PDF porta bruts
            # (abreviatures, club encastat) s'intenten per casament inequívoc.
            by_norm = {_nm(r["jugador"]): r for r in latest}
            free = {_nm(r["jugador"]): r["jugador"] for r in latest}
            n_fuzzy = 0
            pending = []
            for e in off.entries:
                row = by_norm.get(_nm(e.display_name))
                if row is not None:
                    free.pop(_nm(e.display_name), None)
                    pending.append((row, e))
                else:
                    pending.append((None, e))
            for idx, (row, e) in enumerate(pending):
                if row is not None:
                    continue
                hit = _match_unique(e.display_name, list(free.values()))
                if hit is None:
                    continue
                pending[idx] = (by_norm[_nm(hit)], e)
                free.pop(_nm(hit), None)
                n_fuzzy += 1

            # Encara sense casar: jugadors federats que el PDF llista però que no
            # són a la ronda perquè no han jugat cap open de la finestra. Passa amb
            # els qui només hi surten per una penalització (Art. IV: -20 per no
            # presentar-se), que no genera cap fila de participació. Nom EXACTE
            # només: aquí el pool és tot el cens i el casament laxe no és segur.
            n_pdf_only = 0
            if any(row is None for row, _ in pending):
                cens = _players_by_norm(conn)
                seen_fcb = {r["player_fcb_id"] for r in latest}
                for idx, (row, e) in enumerate(pending):
                    if row is not None:
                        continue
                    hit = cens.get(_nm(e.display_name))
                    if hit is None or hit[0] in seen_fcb:
                        continue
                    fcb, nom = hit
                    row = {
                        "genere": "general",
                        "ronda": max_ronda,
                        "ronda_nom": onom.get(window[-1]),
                        "ronda_data": open_date.get(window[-1]) or None,
                        "ronda_temp": tnom.get(window[-1]),
                        "posicio": 0,
                        "player_fcb_id": fcb,
                        "jugador": _disp(nom),
                        "club": club_fallback.get(fcb),
                        "opens_jugats": 0,
                        "punts": 0,
                        "detall": [_ddet(oid, None, 0) for oid in window],
                        "provisional": False,
                    }
                    all_rows.append(row)
                    latest.append(row)
                    seen_fcb.add(fcb)
                    pending[idx] = (row, e)
                    n_pdf_only += 1

            n_hit = 0
            # El lloc que el PDF dona a cadascú. Entre dos jugadors amb els
            # mateixos punts, l'ordre bo és el de la federació (Art. XVIII.5: el
            # rànquing de mitjana vigent el dia de la convocatòria), que des
            # d'aquí no es pot refer: la mitjana que tenim és la d'avui.
            lloc_pdf: dict = {}
            for row, e in pending:
                if row is None:
                    continue
                n_hit += 1
                lloc_pdf[row["player_fcb_id"]] = e.position
                ppo = tuple(e.points_per_open)
                for i, d in enumerate(row["detall"]):
                    pts = ppo[i] if i < len(ppo) else None
                    if pts is None:  # no inscrit
                        d["punts"], d["pos"] = 0, None
                    else:
                        d["punts"] = pts
                        if pts < 0:  # penalització injustificada
                            d["pos"], d["penal"] = None, True
                        elif pts == 0:  # absència justificada
                            d["pos"], d["absent"] = None, True
                row["punts"] = e.total_points
                row["opens_jugats"] = sum(1 for v in ppo if v is not None and v > 0)
            latest.sort(
                key=lambda r: (
                    -r["punts"],
                    lloc_pdf.get(r["player_fcb_id"], float("inf")),
                    -mitj.get(r["player_fcb_id"], 0.0),
                    r["jugador"] or "",
                )
            )
            for posicio, r in enumerate(latest, start=1):
                r["posicio"] = posicio
            prov_latest = False
            pdf_oficial = 1
            prog(
                "ok",
                f"rànquing oficial aplicat: {n_hit}/{len(off.entries)} entrades PDF "
                f"({n_fuzzy} per casament de nom, {n_pdf_only} només al PDF)"
                + ("" if window_complete else "; l'últim open encara no té classificació final"),
            )
        elif not window_complete:
            prog("ok", "ronda provisional: l'open més recent encara no té classificació final")
        else:
            prog("ok", "ronda provisional: el rànquing oficial encara no inclou l'open més recent")
    except Exception as exc:
        # No és el mateix que les dues branques de sobre. Allà el PDF hi és i
        # encara no toca; aquí no s'ha trobat o no s'ha sabut llegir, que és el
        # que passa quan la federació el canvia de lloc o de nom. Ha passat dues
        # vegades, i totes dues la ronda es va quedar provisional setmanes amb
        # la publicació sortint bé. Es publica igualment —provisional— i es
        # torna -1 perquè `publish-cloud` acabi amb error.
        pdf_oficial = -1
        prog("warn", f"penalitzacions: PDF no aplicat ({exc}); ronda marcada provisional")

    # Marca la ronda vigent com a PROVISIONAL (punts des de la classificació final,
    # pendents que la federació actualitzi el rànquing oficial) i n'assenyala l'open
    # més recent al desglossament perquè el frontend hi pugui pintar "(prov.)".
    if prov_latest and max_ronda:
        for row in all_rows:
            if row["ronda"] != max_ronda:
                continue
            row["provisional"] = True
            det = row.get("detall") or []
            if det and det[-1].get("pos") is not None:
                det[-1]["prov"] = True

    n = _upsert(sb, "open_ranking", all_rows, "genere,ronda,player_fcb_id", prog)
    fora = _retira_rondes_sobrants(sb, "general", max_ronda, prog)
    files_fora = _retira_files_sobrants(sb, "general", all_rows, prog)
    conn.close()
    return {
        "open_ranking": n,
        "rondes_retirades": fora,
        "files_retirades": files_fora,
        "open_ranking_pdf_oficial": pdf_oficial,
    }


def _opens_en_curs(sb, prog: Progress) -> set[int]:
    """Torneigs dels opens REALS que `open_live` dona per en curs.

    `fcb_division_id` és l'id de l'enllaç `individuals/divisions/{id}` del
    llistat de la federació, que és el del torneig (`torneig_id_extern`), no el
    de la divisió.

    `publish_live_opens` hi deixa només els que no tenen classificació final
    publicada. Les projeccions (id negatiu) no compten: l'open real encara no ha
    començat i la ingesta no en té cap classificació. Si no es pot llegir, no es
    treu cap open: és el que es feia abans.
    """
    try:
        files = (
            sb.table("open_live").select("fcb_division_id").gt("fcb_division_id", 0).execute().data
            or []
        )
    except Exception as exc:
        prog("warn", f"rànquing d'opens: no s'ha pogut llegir open_live ({exc})")
        return set()
    return {int(f["fcb_division_id"]) for f in files}


def _retira_rondes_sobrants(sb, genere: str, max_ronda: int, prog: Progress) -> int:
    """Esborra les rondes publicades que ja no existeixen.

    L'upsert només escriu i sobreescriu; el que sobra hi queda. I aquí sobrar és
    greu, perquè la web ensenya la ronda de número més alt: si en queda una de
    passada, és la que es veu, i la bona queda amagada a sota.

    Va passar amb la 2025-26. Un canvi al criteri de quins torneigs són opens del
    circuit —els femenins van sortir del rànquing general, que en té un de propi—
    va fer baixar el nombre de rondes de 64 a 58. Les rondes 59 a 64 es van
    quedar publicades, i la 64 era la que es veia a /opens: provisional, amb la
    finestra repetida i uns punts que no eren els de ningú. La 58, que és
    exactament el rànquing oficial de la federació, no la veia ningú.

    No es retira res si la publicació no ha donat cap ronda: això no seria una
    temporada buida sinó una publicació que no ha arribat a lloc.
    """
    if not max_ronda:
        prog("warn", f"open_ranking[{genere}]: cap ronda publicada, no retiro res")
        return 0
    sobrants = {
        r["ronda"]
        for r in (
            sb.table("open_ranking")
            .select("ronda")
            .eq("genere", genere)
            .gt("ronda", max_ronda)
            .execute()
            .data
            or []
        )
    }
    for ronda in sorted(sobrants):
        sb.table("open_ranking").delete(returning=_MINIM).eq("genere", genere).eq(
            "ronda", ronda
        ).execute()
    if sobrants:
        prog(
            "ok",
            f"open_ranking[{genere}]: retirades les rondes {sorted(sobrants)}, "
            f"que ja no existeixen (l'última és la {max_ronda})",
        )
    return len(sobrants)


def _retira_files_sobrants(sb, genere: str, rows: list[dict], prog: Progress) -> int:
    """Esborra, de les rondes que s'acaben de publicar, els jugadors que ja no hi són.

    `_retira_rondes_sobrants` treu les rondes senceres que sobren; això treu les
    files que sobren DINS d'una ronda que segueix existint. L'upsert va per
    `(genere, ronda, jugador)`: si la ronda 58 d'avui no és la mateixa prova que
    la ronda 58 d'una publicació anterior —perquè ha canviat quins torneigs
    compten, o perquè una fitxa de pedaç ha passat a tenir llicència—, els
    jugadors de l'antiga que no són a la nova s'hi queden, amb els punts, el lloc
    i fins i tot el nom de prova d'aquella altra.

    El dia que es va mirar (2026-10-08) n'hi havia 1.779 de 10.567, i 33 eren a
    la ronda vigent: gent que no és al rànquing de la federació sortia al web
    barrejada amb la que sí, en llocs que ja eren d'un altre.

    Només es toquen les rondes que aquesta publicació ha escrit, i si no es pot
    llegir què hi ha al núvol no s'esborra res.
    """
    vives = {(r["ronda"], r["player_fcb_id"]) for r in rows}
    rondes = {r["ronda"] for r in rows}
    if not vives:
        return 0
    try:
        al_nuvol = _totes_amb(
            lambda: sb.table("open_ranking").select("ronda,player_fcb_id").eq("genere", genere)
        )
    except Exception as e:  # sense saber què hi ha, no s'esborra
        prog("warn", f"open_ranking[{genere}]: no s'ha pogut llegir per retirar files ({e})")
        return 0
    sobrants = sorted(
        {
            (x["ronda"], x["player_fcb_id"])
            for x in al_nuvol
            if x["ronda"] in rondes and (x["ronda"], x["player_fcb_id"]) not in vives
        }
    )
    for ronda, fcb in sobrants:
        sb.table("open_ranking").delete(returning=_MINIM).eq("genere", genere).eq(
            "ronda", ronda
        ).eq("player_fcb_id", fcb).execute()
    if sobrants:
        prog(
            "ok",
            f"open_ranking[{genere}]: {len(sobrants)} files retirades de "
            f"{len({r for r, _ in sobrants})} rondes (jugadors que ja no hi són)",
        )
    return len(sobrants)


def publish_open_ranking_femeni(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Rànquing del Circuit Català Tres Bandes Femení (genere='femeni').

    Independent del general: proves femenines (Campionat + Opens) amb taula de
    punts pròpia (Art. XVI) i finestra de 5 proves (Art. XVII). Vegeu
    `fcbillar.opens_femeni`."""
    from fcbillar.opens_femeni import femeni_ranking_rows

    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    rows = femeni_ranking_rows(conn)
    conn.close()
    for r in rows:
        r["jugador"] = _disp(r["jugador"])
        r.setdefault("provisional", False)
    if not rows:
        prog("ok", "open_ranking (femeni): 0 files")
        return {"open_ranking_femeni": 0}
    sb = get_client()
    n = _upsert(sb, "open_ranking", rows, "genere,ronda,player_fcb_id", prog)
    # El mateix que al general: la web ensenya la ronda de número més alt, o sigui
    # que una ronda passada que hi quedi tapa la bona.
    fora = _retira_rondes_sobrants(sb, "femeni", max(r["ronda"] for r in rows), prog)
    files_fora = _retira_files_sobrants(sb, "femeni", rows, prog)
    return {
        "open_ranking_femeni": n,
        "rondes_femeni_retirades": fora,
        "files_femeni_retirades": files_fora,
    }


def _date_dist(a: str | None, b: str | None) -> int:
    """Distància en dies entre dues dates ISO; gran si alguna és buida/dolenta."""
    from datetime import date

    def _p(s: str | None):
        try:
            y, m, d = str(s).split("-")[:3]
            return date(int(y), int(m), int(d))
        except Exception:
            return None

    da, db = _p(a), _p(b)
    return abs((da - db).days) if (da and db) else 10**6


def publish_estadistiques_computa(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Marca `public.partides.computa` i `computa_prox` (app Estadístiques).

    Per a cada jugador seguit (`EST_USERS`) i modalitat (`EST_MOD_BY_FCB`) escriu DOS
    flags, casant cada partida oficial amb la d'Estadístiques per signatura (caramboles
    propis, del rival, entrades) + data més propera (les dates d'Estadístiques estan
    entrades a mà i poden anar desplaçades):

    - `computa`: la finestra OFICIAL vigent (`ranking_game_links` del darrer rànquing).
    - `computa_prox`: la finestra PROJECTADA del PROPER rànquing (les 15 que computaran
      després de l'actualització) = els games existents que hi resten
      (`ranking_provisional.window_game_ids`) + les partides pendents encara no
      publicades (`pending_games`). Sense partides pendents, coincideix amb `computa`.

    Reescriu els dos flags sencers a cada execució (idempotent). Amb `dry_run=True`
    només informa, no escriu.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    pub = get_public_client()  # cal per llegir partides fins i tot en dry-run
    sb = get_client()  # schema fcbillar: ranking_provisional + pending_games

    def _sigs_for_gids(the_fcb: str, gids: list[str]) -> list[tuple]:
        """Signatures (co, copp, e, data) dels games locals de `gids`, vistos des de
        `the_fcb` (per casar la finestra projectada amb les partides d'Estadístiques)."""
        if not gids:
            return []
        ph = ",".join("?" * len(gids))
        out: list[tuple] = []
        for g in conn.execute(
            f"""SELECT CASE WHEN p1.fcb_id = ? THEN g.caramboles1 ELSE g.caramboles2 END co,
                       CASE WHEN p1.fcb_id = ? THEN g.caramboles2 ELSE g.caramboles1 END copp,
                       g.entrades e, g.data_partida d
                FROM games g JOIN players p1 ON p1.id = g.player1_id
                WHERE g.id IN ({ph})""",
            (the_fcb, the_fcb, *gids),
        ):
            if g["co"] is not None and g["copp"] is not None and g["e"]:
                out.append((g["co"], g["copp"], g["e"], g["d"]))
        return out

    def _match_window(by_sig: dict[tuple, list[dict]], items: list[tuple]) -> list:
        """Casa una finestra (llista de (co, copp, e, data|None)) amb les partides
        d'Estadístiques, bijectiu, desempatant per data més propera. Torna els ids
        casats. `used` és propi de la crida (les finestres actual/propera es casen de
        forma independent: una partida pot ser d'ambdues)."""
        used: set = set()
        matched: list = []
        for co, copp, e, d in items:
            cand = [p for p in by_sig.get((co, copp, e), []) if p["id"] not in used]
            if not cand:
                continue
            if len(cand) > 1:
                cand.sort(key=lambda p: _date_dist(p.get("data"), d))
            used.add(cand[0]["id"])
            matched.append(cand[0]["id"])
        return matched

    total_true = 0
    total_prox = 0
    total_unmatched = 0
    for est_uid, fcb_id in EST_USERS.items():
        for codi_fcb, est_mod in EST_MOD_BY_FCB.items():
            rk = conn.execute(
                """SELECT r.id, r.num_seq FROM rankings r JOIN modalitats m ON m.id = r.modalitat_id
                   WHERE m.codi_fcb = ? ORDER BY r.num_seq DESC LIMIT 1""",
                (codi_fcb,),
            ).fetchone()
            # Finestra OFICIAL vigent (games que computen al darrer rànquing).
            window: list[tuple[int, int, int, str]] = []
            if rk is not None:
                for g in conn.execute(
                    """SELECT CASE WHEN p1.fcb_id = ? THEN g.caramboles1 ELSE g.caramboles2 END co,
                              CASE WHEN p1.fcb_id = ? THEN g.caramboles2 ELSE g.caramboles1 END copp,
                              g.entrades e, g.data_partida d
                       FROM ranking_game_links l JOIN games g ON g.id = l.game_id
                       JOIN players p1 ON p1.id = g.player1_id
                       JOIN players p2 ON p2.id = g.player2_id
                       JOIN players po ON po.id = l.player_id_origen
                       WHERE l.ranking_id = ? AND po.fcb_id = ?""",
                    (fcb_id, fcb_id, rk["id"], fcb_id),
                ):
                    if g["co"] is not None and g["copp"] is not None and g["e"]:
                        window.append((g["co"], g["copp"], g["e"], g["d"]))

            # Finestra PROJECTADA del proper rànquing: games que hi resten
            # (ranking_provisional.window_game_ids) + partides pendents (pending_games).
            # Sense fila a ranking_provisional (cap partida nova) → igual que l'actual.
            try:
                rp = (
                    sb.table("ranking_provisional")
                    .select("window_game_ids")
                    .eq("player_fcb_id", fcb_id)
                    .eq("modalitat_codi", codi_fcb)
                    .execute()
                    .data
                )
            except Exception:
                rp = None
            if rp:
                prox = _sigs_for_gids(fcb_id, rp[0].get("window_game_ids") or [])
                try:
                    pend = (
                        sb.table("pending_games")
                        .select("caramboles,caramboles_opp,entrades")
                        .eq("player_fcb_id", fcb_id)
                        .eq("modalitat_codi", codi_fcb)
                        .execute()
                        .data
                        or []
                    )
                except Exception:
                    pend = []
                for pr in pend:
                    if (
                        pr.get("caramboles") is not None
                        and pr.get("caramboles_opp") is not None
                        and pr.get("entrades")
                    ):
                        prox.append((pr["caramboles"], pr["caramboles_opp"], pr["entrades"], None))
            else:
                prox = list(window)

            rows = (
                pub.table("partides")
                .select("id,caramboles,caramboles_oponent,entrades,data")
                .eq("usuari_id", est_uid)
                .eq("modalitat_id", est_mod)
                .execute()
                .data
                or []
            )
            if not rows:
                continue

            # casa cada partida de la finestra amb una d'Estadístiques (bijectiu)
            by_sig: dict[tuple, list[dict]] = {}
            for p in rows:
                by_sig.setdefault(
                    (p["caramboles"], p["caramboles_oponent"], p["entrades"]), []
                ).append(p)
            matched = _match_window(by_sig, window)
            matched_prox = _match_window(by_sig, prox)
            unmatched = len(window) - len(matched)

            total_true += len(matched)
            total_prox += len(matched_prox)
            total_unmatched += unmatched
            prog(
                "ok",
                f"computa[u{est_uid}/mod{codi_fcb}]: oficial={len(window)}→{len(matched)} "
                f"proper={len(prox)}→{len(matched_prox)} sense_match={unmatched} "
                f"(de {len(rows)} partides)" + ("  [DRY]" if dry_run else ""),
            )
            if dry_run:
                continue

            font = f"fcbillar:rk{rk['id']}" if rk is not None else None
            # reset a false tot el conjunt usuari+modalitat, després marca les casades
            pub.table("partides").update(
                {
                    "computa": False,
                    "computa_font": None,
                    "computa_prox": False,
                    "computa_prox_font": None,
                }
            ).eq("usuari_id", est_uid).eq("modalitat_id", est_mod).execute()
            for chunk in _chunks([{"id": i} for i in matched]):
                ids = [r["id"] for r in chunk]
                pub.table("partides").update({"computa": True, "computa_font": font}).in_(
                    "id", ids
                ).execute()
            for chunk in _chunks([{"id": i} for i in matched_prox]):
                ids = [r["id"] for r in chunk]
                pub.table("partides").update({"computa_prox": True, "computa_prox_font": font}).in_(
                    "id", ids
                ).execute()

    conn.close()
    return {
        "estadistiques_computa": total_true,
        "estadistiques_computa_prox": total_prox,
        "estadistiques_sense_match": total_unmatched,
    }


def publish_estadistiques_fitxa(
    on_progress: Progress | None = None, *, dry_run: bool = False
) -> dict[str, int]:
    """Publica a `public.estadistiques_fitxa` el resum de la fitxa federativa de 3
    Bandes de cada jugador seguit (`EST_USERS`), perquè l'app Estadístiques mostri
    els MATEIXOS indicadors que la fitxa de FCBillar (consistents, del càlcul oficial;
    no recalculats a c3b):

      - `ranking`   : posició i mitjana OFICIAL i PROVISIONAL (`ranking_provisional`).
      - `opens`     : posició i punts al Rànquing d'Opens 3B + millor posició
                      històrica (`open_ranking`) i millor resultat en un open
                      (`open_classifications`).
      - `radar`     : rendiment per nivell d'oponent (`player_rating_buckets` +
                      `player_rating_index`).
      - `palmares`  : podis (1r-3r) a opens/campionats (`open_classifications`+`opens`).

    Escriu un únic JSON per `usuari_id` (upsert idempotent). Amb `dry_run=True` només
    informa. Modalitat: 3 Bandes (codi_fcb 1)."""
    from datetime import datetime

    prog: Progress = on_progress or (lambda level, msg: None)
    sb = get_client()  # schema fcbillar
    pub = get_public_client()  # schema public (app Estadístiques)
    conn = sqlite3.connect(str(get_settings().db_path))  # local: rival de més/menys nivell
    conn.row_factory = sqlite3.Row
    fetched_at = datetime.now(UTC).isoformat()
    MOD = 1  # 3 Bandes

    # Mapa num_seq → (any, mes) del rànquing 3B i fites de temporada (agost-juliol),
    # per calcular la posició d'INICI de temporada i la del club (compartit).
    rk_dates = sb.table("rankings").select("num_seq,mes_pub,any_pub").execute().data or []
    seqdate: dict[int, tuple[int, int]] = {}
    for r in rk_dates:
        if r.get("any_pub") is not None and r.get("mes_pub") is not None:
            seqdate[r["num_seq"]] = (r["any_pub"], r["mes_pub"])
    latest_seq = max(seqdate) if seqdate else None

    def _in_season(d: tuple[int, int], start_year: int) -> bool:
        return (d[0] == start_year and d[1] >= 8) or (d[0] == start_year + 1 and d[1] <= 7)

    def _first_seq(start_year: int) -> int | None:
        c = [(s, d) for s, d in seqdate.items() if _in_season(d, start_year)]
        return min(c, key=lambda x: (x[1][0], x[1][1], x[0]))[0] if c else None

    def _last_seq(start_year: int) -> int | None:
        c = [(s, d) for s, d in seqdate.items() if _in_season(d, start_year)]
        return max(c, key=lambda x: (x[1][0], x[1][1], x[0]))[0] if c else None

    # Any d'inici de la temporada en curs, derivat del darrer rànquing publicat.
    cur_year = None
    if latest_seq is not None:
        a, m = seqdate[latest_seq]
        cur_year = a if m >= 8 else a - 1
    seq_ini_cur = _first_seq(cur_year) if cur_year is not None else None
    seq_last_cur = latest_seq
    seq_last_prev = _last_seq(cur_year - 1) if cur_year is not None else None

    def _club_position(the_fcb: str, temporada: str, num_seq: int | None) -> dict | None:
        """Posició del jugador dins del rànquing 3B dels membres del seu CLUB ACTUAL
        (taula `players.club_fcb_id`, tot el planter federat: inclou els qui aquest
        any no han jugat però segueixen al club, i tots els equips A/B/C), rankejats
        per mitjana al rànquing `num_seq`. NO usem `player_clubs` (només recull els qui
        han jugat la lliga → infravalora). Torna {nom, temporada, posicio, total}."""
        if not temporada or num_seq is None:
            return None
        p = sb.table("players").select("club_fcb_id").eq("fcb_id", the_fcb).execute().data
        club = p[0].get("club_fcb_id") if p else None
        if not club:
            return None
        members = sb.table("players").select("fcb_id").eq("club_fcb_id", club).execute().data or []
        ids = [m["fcb_id"] for m in members]
        if not ids:
            return None
        ent = (
            sb.table("ranking_entries")
            .select("player_fcb_id,mitjana_general")
            .eq("modalitat_codi", MOD)
            .eq("num_seq", num_seq)
            .in_("player_fcb_id", ids)
            .execute()
            .data
            or []
        )
        ranked = sorted(
            (e for e in ent if e.get("mitjana_general") is not None),
            key=lambda e: -e["mitjana_general"],
        )
        pos = next((i for i, e in enumerate(ranked, 1) if e["player_fcb_id"] == the_fcb), None)
        if pos is None:
            return None
        return {"nom": club, "temporada": temporada, "posicio": pos, "total": len(ranked)}

    temp_cur = f"{cur_year}-{cur_year + 1}" if cur_year is not None else None
    temp_prev = f"{cur_year - 1}-{cur_year}" if cur_year is not None else None

    rows: list[dict] = []
    for est_uid, fcb_id in EST_USERS.items():
        # Rànquing oficial + provisional (proper).
        rp = (
            sb.table("ranking_provisional")
            .select(
                "posicio_oficial,mitjana_oficial,posicio_provisional,"
                "mitjana_provisional,partides_post"
            )
            .eq("player_fcb_id", fcb_id)
            .eq("modalitat_codi", MOD)
            .execute()
            .data
        )
        ranking = dict(rp[0]) if rp else None
        # Millor posició i millor mitjana històriques al rànquing 3B, APARELLADES:
        # de la millor posició en guardem la mitjana d'aquell moment, i de la millor
        # mitjana la posició que donava (de tot l'historial d'`ranking_entries`).
        if ranking is not None:
            hist = (
                sb.table("ranking_entries")
                .select("num_seq,posicio,mitjana_general")
                .eq("player_fcb_id", fcb_id)
                .eq("modalitat_codi", MOD)
                .execute()
                .data
                or []
            )
            valid = [
                h
                for h in hist
                if h.get("posicio") is not None and h.get("mitjana_general") is not None
            ]
            if valid:
                best_pos = min(valid, key=lambda h: h["posicio"])
                best_mj = max(valid, key=lambda h: h["mitjana_general"])
                ranking["millor_posicio"] = best_pos["posicio"]
                ranking["millor_posicio_mitjana"] = best_pos["mitjana_general"]
                ranking["millor_mitjana"] = best_mj["mitjana_general"]
                ranking["millor_mitjana_posicio"] = best_mj["posicio"]
            # Posició a l'INICI de la temporada en curs (primer rànquing de la temporada).
            if seq_ini_cur is not None:
                pos_by_seq = {
                    h["num_seq"]: h["posicio"]
                    for h in hist
                    if h.get("num_seq") is not None and h.get("posicio") is not None
                }
                ranking["posicio_inici_temporada"] = pos_by_seq.get(seq_ini_cur)

        # Rànquing d'Opens 3B (general): darrera ronda + millor posició històrica.
        orr = (
            sb.table("open_ranking")
            .select("ronda,posicio,punts")
            .eq("player_fcb_id", fcb_id)
            .eq("genere", "general")
            .execute()
            .data
            or []
        )
        opens = None
        if orr:
            latest = max(orr, key=lambda r: r["ronda"])
            best_pos = min((r["posicio"] for r in orr if r["posicio"] is not None), default=None)
            oc_all = (
                sb.table("open_classifications")
                .select("open_id,posicio")
                .eq("player_fcb_id", fcb_id)
                .execute()
                .data
                or []
            )
            oc_valid = [c for c in oc_all if c.get("posicio") is not None]
            best_open = best_open_nom = None
            if oc_valid:
                # Només OPENS de veritat: el títol de l'esdeveniment ha de contenir
                # "OPEN" (no confondre amb un Campionat de Catalunya).
                oids = list({c["open_id"] for c in oc_valid})
                metas = (
                    sb.table("opens").select("open_id,nom").in_("open_id", oids).execute().data
                    or []
                )
                nom_by_id = {m["open_id"]: (m.get("nom") or "") for m in metas}
                oc_opens = [
                    c for c in oc_valid if "OPEN" in nom_by_id.get(c["open_id"], "").upper()
                ]
                if oc_opens:
                    best_row = min(oc_opens, key=lambda c: c["posicio"])
                    best_open = best_row["posicio"]
                    import re as _re

                    # Nom net: treu el sufix de modalitat (" - TRES BANDES", etc.).
                    best_open_nom = _re.sub(
                        r"\s*-\s*(TRES BANDES|3 BANDES|LLIURE|BANDA|QUADRE[^-]*)\s*$",
                        "",
                        nom_by_id.get(best_row["open_id"], "").strip(),
                        flags=_re.IGNORECASE,
                    ).strip()
            opens = {
                "posicio": latest["posicio"],
                "punts": latest["punts"],
                "millor_posicio": best_pos,
                "millor_en_open": best_open,
                "millor_en_open_nom": best_open_nom,
            }

        # Radar: rendiment per nivell d'oponent (trams de mitjana del rival).
        rb = (
            sb.table("player_rating_buckets")
            .select("bucket_order,label,wins,losses,draws")
            .eq("player_fcb_id", fcb_id)
            .eq("modalitat_codi", MOD)
            .order("bucket_order")
            .execute()
            .data
            or []
        )
        ri = (
            sb.table("player_rating_index")
            .select("weighted_index,crossover,total_games")
            .eq("player_fcb_id", fcb_id)
            .eq("modalitat_codi", MOD)
            .execute()
            .data
        )
        if rb:
            hardest, easiest = _est_nivell_extremes(conn, fcb_id, MOD)
            radar = {
                "buckets": rb,
                "index": ri[0] if ri else None,
                "hardest": hardest,
                "easiest": easiest,
            }
        else:
            radar = None

        # Palmarès: podis (1r-3r) a opens/campionats.
        podiums = (
            sb.table("open_classifications")
            .select("open_id,posicio,club")
            .eq("player_fcb_id", fcb_id)
            .gte("posicio", 1)
            .lte("posicio", 3)
            .execute()
            .data
            or []
        )
        palmares: list[dict] = []
        if podiums:
            open_ids = list({p["open_id"] for p in podiums})
            meta = (
                sb.table("opens")
                .select("open_id,nom,temporada")
                .in_("open_id", open_ids)
                .execute()
                .data
                or []
            )
            by_id = {o["open_id"]: o for o in meta}
            for p in sorted(podiums, key=lambda x: x["posicio"]):
                o = by_id.get(p["open_id"])
                if not o:
                    continue
                nom = (o.get("nom") or "").strip()
                up = nom.upper()
                tipus = (
                    "open"
                    if "OPEN" in up
                    else ("campionat" if "CAMPIONAT" in up or "CATALUNYA" in up else "torneig")
                )
                palmares.append(
                    {
                        "nom": nom,
                        "temporada": o.get("temporada") or "",
                        "posicio": p["posicio"],
                        "tipus": tipus,
                    }
                )

        # Posició dins del rànquing del club de cada temporada (per mitjana). La
        # temporada actual pren el rànquing vigent; l'anterior, el darrer de la seva.
        club_actual = _club_position(fcb_id, temp_cur, seq_last_cur) if temp_cur else None
        club_anterior = _club_position(fcb_id, temp_prev, seq_last_prev) if temp_prev else None

        payload = {
            "fcb_id": fcb_id,
            "modalitat": "3 Bandes",
            "ranking": ranking,
            "opens": opens,
            "radar": radar,
            "palmares": palmares,
            "club_actual": club_actual,
            "club_anterior": club_anterior,
        }
        rows.append({"usuari_id": est_uid, "payload_json": payload, "updated_at": fetched_at})
        prog(
            "ok",
            f"fitxa u{est_uid} (fcb {fcb_id}): rànquing={'sí' if ranking else 'no'} "
            f"opens={'sí' if opens else 'no'} radar={len(rb)} trams "
            f"palmarès={len(palmares)}" + ("  [DRY]" if dry_run else ""),
        )

    conn.close()
    if not dry_run and rows:
        pub.table("estadistiques_fitxa").upsert(rows, on_conflict="usuari_id").execute()
    return {"estadistiques_fitxa": len(rows)}


# Classificació de competició d'un game oficial (a partir de competicio_id + torneig).
def _est_comp_type(cid: int | None, tnom: str | None) -> str:
    if cid == 1:
        return "Lliga"
    if cid == 3:
        return "Copa"
    if cid == 2:
        if tnom and "OPEN" in tnom.upper():
            return "Open"
        return "Campionat de Catalunya" if tnom else "Individual"
    return "Individual"


def _est_comp_from_text(s: str | None) -> str:
    up = (s or "").upper()
    if "LLIGA" in up or "LIGA" in up:
        return "Lliga"
    if "OPEN" in up:
        return "Open"
    if "COPA" in up:
        return "Copa"
    if "CATALUNYA" in up or "CAMPIONAT" in up:
        return "Campionat de Catalunya"
    return "Individual"


def _est_location(cid: int | None, home_club: str | None, tnom: str | None) -> str | None:
    import re as _re

    if cid == 1 and home_club:  # lliga: seu = club local
        return home_club
    if cid == 2 and tnom and "OPEN" in tnom.upper():  # open: ciutat del nom
        c = _re.sub(r"\b(OPEN|TRES BANDES|3 BANDES|600|\d{4})\b", "", tnom, flags=_re.I).strip(" -")
        return c.title() or None
    return None


_EST_PARTICLES = {
    "de",
    "del",
    "dels",
    "d",
    "da",
    "do",
    "dos",
    "das",
    "la",
    "las",
    "les",
    "el",
    "els",
    "los",
    "lo",
    "l",
    "i",
    "y",
    "van",
    "von",
    "der",
    "den",
    "e",
}


def _est_title_name(fcb_nom: str | None) -> str:
    """ "RALITA ROS, JOAN" -> "Joan Ralita Ros" (nom + cognoms, Title Case, amb
    preposicions/articles en minúscula: "Miquel de la Hoz Alonso")."""
    parts = (fcb_nom or "").split(",")
    surnames = parts[0].strip()
    given = parts[1].strip() if len(parts) > 1 else ""
    full = f"{given} {surnames}".strip() if given else surnames
    out = []
    for i, w in enumerate(full.split()):
        out.append(w.lower() if i > 0 and w.lower() in _EST_PARTICLES else w.capitalize())
    return " ".join(out)


def _est_nivell_extremes(conn, fcb_id: str, codi_fcb: int) -> tuple[dict | None, dict | None]:
    """Partit contra el rival de MÉS i de MENYS nivell (mitjana del rànquing del rival
    en el moment de la partida, link de num_seq mínim; fallback a la mitjana del propi
    partit). Torna (hardest, easiest) amb {nom, rating, res, myc, oppc} o (None, None)."""
    sql = """
        WITH tb AS (SELECT id mid FROM modalitats WHERE codi_fcb=?),
        subj AS (
          SELECT g.id gid, g.player2_id opp,
             CASE WHEN g.guanyador_id=g.player1_id THEN 1
                  WHEN g.guanyador_id IS NULL THEN 0 ELSE -1 END res,
             g.caramboles1 myc, g.caramboles2 oppc, g.entrades ent
          FROM games g JOIN players p1 ON p1.id=g.player1_id
          WHERE g.modalitat_id=(SELECT mid FROM tb) AND p1.fcb_id=?
          UNION ALL
          SELECT g.id, g.player1_id,
             CASE WHEN g.guanyador_id=g.player2_id THEN 1
                  WHEN g.guanyador_id IS NULL THEN 0 ELSE -1 END,
             g.caramboles2, g.caramboles1, g.entrades
          FROM games g JOIN players p2 ON p2.id=g.player2_id
          WHERE g.modalitat_id=(SELECT mid FROM tb) AND p2.fcb_id=?),
        rated AS (SELECT s.*, COALESCE(
            (SELECT e.mitjana_general FROM ranking_game_links l
             JOIN rankings r ON r.id=l.ranking_id AND r.modalitat_id=(SELECT mid FROM tb)
             JOIN ranking_entries e ON e.ranking_id=r.id AND e.player_id=l.player_id_origen
             WHERE l.game_id=s.gid AND l.player_id_origen=s.opp ORDER BY r.num_seq ASC LIMIT 1),
            (CAST(s.oppc AS REAL)/NULLIF(s.ent,0))) rating FROM subj s)
        SELECT r.rating, r.res, r.myc, r.oppc, po.nom
        FROM rated r JOIN players po ON po.id=r.opp
        WHERE r.rating IS NOT NULL ORDER BY r.rating DESC
    """
    rows = conn.execute(sql, (codi_fcb, fcb_id, fcb_id)).fetchall()
    if not rows:
        return None, None

    def _mk(row):
        return {
            "nom": _est_title_name(row["nom"]),
            "rating": round(row["rating"], 3),
            "res": row["res"],
            "myc": row["myc"],
            "oppc": row["oppc"],
        }

    return _mk(rows[0]), _mk(rows[-1])


def publish_estadistiques_partides(
    db_path: Path | None = None, on_progress: Progress | None = None, *, dry_run: bool = False
) -> dict[str, int]:
    """Alimenta `public.partides` (app Estadístiques) amb les partides OFICIALS de
    FCBillar (`games`) i les PENDENTS (`pending_games`) dels jugadors seguits.

    Per a cada jugador (`EST_USERS`) i modalitat (`EST_MOD_BY_FCB`):
      - casa cada partida federativa amb la del jugador per **signatura (caramboles
        propis + del rival) + 1r cognom del rival + data més propera** (finestra 60
        dies, per absorbir dates entrades a mà desplaçades);
      - a les casades, **adapta** els valors del jugador als de la federació (data,
        entrades, competició) i **completa** el que hi manqui (sèrie major i lloc:
        només si la federació en té; si no, es respecta el que hi ha);
      - **insereix** les federatives que no hi són (evita duplicats: el matching
        bijectiu ja reconeix les existents) amb `origen='ranquing'`, i **renumera**
        cronològicament (`renumber_estadistiques`).
    Idempotent. Amb `dry_run=True` només informa, no escriu."""
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    pub = get_public_client()
    sb = get_client()

    import re
    import unicodedata

    def _ntoks(s: str | None) -> set:
        # Tokens significatius del nom (sense accents, minúscules, ≥2 lletres), per
        # casar rivals amb formats diferents: "COGNOM, NOM" (federació/León) vs
        # "Nom Cognom" (Gómez) — es compara per intersecció de tokens.
        x = "".join(
            c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn"
        )
        return {t for t in re.findall(r"[a-z0-9]+", x.lower()) if len(t) > 1}

    def _name_match(a: str | None, b: str | None) -> bool:
        ta, tb = _ntoks(a), _ntoks(b)
        return bool(ta) and bool(tb) and len(ta & tb) >= 2

    # Preposicions/articles que van sempre en minúscula (excepte si obren el nom).
    _PARTICLES = {
        "de",
        "del",
        "dels",
        "d",
        "da",
        "do",
        "dos",
        "das",
        "la",
        "las",
        "les",
        "el",
        "els",
        "los",
        "lo",
        "l",
        "i",
        "y",
        "van",
        "von",
        "der",
        "den",
        "e",
    }

    def _title_name(fcb_nom: str | None) -> str:
        # "RALITA ROS, JOAN" -> "Joan Ralita Ros"; "DE LA HOZ ALONSO, MIQUEL" ->
        # "Miquel de la Hoz Alonso" (nom + cognoms, 1a lletra de cada paraula en
        # majúscula i la resta en minúscula, però preposicions/articles en minúscula).
        parts = (fcb_nom or "").split(",")
        surnames = parts[0].strip()
        given = parts[1].strip() if len(parts) > 1 else ""
        full = f"{given} {surnames}".strip() if given else surnames
        out = []
        for i, w in enumerate(full.split()):
            out.append(w.lower() if i > 0 and w.lower() in _PARTICLES else w.capitalize())
        return " ".join(out)

    tot_upd = tot_ins = 0
    for est_uid, fcb_id in EST_USERS.items():
        for codi_fcb, est_mod in EST_MOD_BY_FCB.items():
            feds: list[dict] = []
            # 1) partides OFICIALS (games) amb classificació de competició + lloc.
            for g in conn.execute(
                """SELECT g.data_partida d,
                     CASE WHEN p1.fcb_id=? THEN g.caramboles1 ELSE g.caramboles2 END co,
                     CASE WHEN p1.fcb_id=? THEN g.caramboles2 ELSE g.caramboles1 END copp,
                     g.entrades e,
                     CASE WHEN p1.fcb_id=? THEN g.serie_max1 ELSE g.serie_max2 END sm,
                     CASE WHEN p1.fcb_id=? THEN p2.nom ELSE p1.nom END opp,
                     g.competicio_id cid, ti.nom tnom, cloc.nom home
                   FROM games g JOIN players p1 ON p1.id=g.player1_id
                   JOIN players p2 ON p2.id=g.player2_id
                   JOIN modalitats m ON m.id=g.modalitat_id
                   LEFT JOIN torneigs_individuals ti ON ti.id=g.torneig_id
                   LEFT JOIN encontres_lliga el ON el.id=g.encontre_lliga_id
                   LEFT JOIN equips eq ON eq.id=el.equip_local_id
                   LEFT JOIN clubs cloc ON cloc.id=eq.club_id
                   WHERE (p1.fcb_id=? OR p2.fcb_id=?) AND m.codi_fcb=?""",
                (fcb_id, fcb_id, fcb_id, fcb_id, fcb_id, fcb_id, codi_fcb),
            ):
                if g["co"] is None or g["copp"] is None or not g["e"]:
                    continue
                feds.append(
                    {
                        "data": g["d"],
                        "co": g["co"],
                        "copp": g["copp"],
                        "e": g["e"],
                        "sm": g["sm"],
                        "opp": g["opp"],
                        "comp": _est_comp_type(g["cid"], g["tnom"]),
                        "lloc": _est_location(g["cid"], g["home"], g["tnom"]),
                    }
                )
            # 2) partides PENDENTS (recents, encara no oficials).
            try:
                pend = (
                    sb.table("pending_games")
                    # `data` hi ha de ser: el creuament amb c3b va per data i sense
                    # ella la fila no casa amb res ni s'hi pot inserir. La columna
                    # existia i aquest select no la demanava, que és pitjor que si
                    # no existís: sembla que hi sigui i arriba buida.
                    .select("data,opponent_nom,caramboles,caramboles_opp,entrades,serie,competicio")
                    .eq("player_fcb_id", fcb_id)
                    .eq("modalitat_codi", codi_fcb)
                    .execute()
                    .data
                    or []
                )
            except Exception:
                pend = []
            for pr in pend:
                if (
                    pr.get("caramboles") is None
                    or pr.get("caramboles_opp") is None
                    or not pr.get("entrades")
                ):
                    continue
                feds.append(
                    {
                        # La data de la partida pendent. Abans hi anava `None` i
                        # aixo la treia de joc: el creuament amb c3b va per data i
                        # una fila sense data no casa amb res ni s'hi pot inserir.
                        "data": pr.get("data"),
                        "co": pr["caramboles"],
                        "copp": pr["caramboles_opp"],
                        "e": pr["entrades"],
                        "sm": pr.get("serie"),
                        "opp": pr.get("opponent_nom") or "",
                        "comp": _est_comp_from_text(pr.get("competicio")),
                        "lloc": None,
                    }
                )
            if not feds:
                continue
            # 3) partides actuals a c3b.
            c3 = (
                pub.table("partides")
                .select(
                    "id,data,oponent,caramboles,caramboles_oponent,entrades,serie_major,competicio,lloc"
                )
                .eq("usuari_id", est_uid)
                .eq("modalitat_id", est_mod)
                .execute()
                .data
                or []
            )
            used: set = set()
            updates: list[tuple] = []
            inserts: list[dict] = []
            for f in sorted(feds, key=lambda x: x["data"] or ""):
                cand = [
                    c
                    for c in c3
                    if c["id"] not in used
                    and c["caramboles"] == f["co"]
                    and c["caramboles_oponent"] == f["copp"]
                ]
                same = [c for c in cand if _name_match(c["oponent"], f["opp"])]
                pool = same or cand
                if pool and f["data"]:
                    pool = sorted(pool, key=lambda c: _date_dist(c["data"], f["data"]))
                    if _date_dist(pool[0]["data"], f["data"]) > 60:
                        pool = []  # mateixa signatura però anys enllà: és una altra partida
                if not pool and f["data"]:
                    # 2n nivell: mateix rival + data (±2 dies) encara que el MARCADOR
                    # difereixi — el jugador pot haver entrat el resultat amb error.
                    # Només si és inequívoc (1 candidat), per no sobreescriure malament;
                    # evita duplicar la mateixa partida amb un marcador diferent.
                    fb = [
                        c
                        for c in c3
                        if c["id"] not in used
                        and _name_match(c["oponent"], f["opp"])
                        and _date_dist(c["data"], f["data"]) <= 2
                    ]
                    if len(fb) == 1:
                        pool = fb
                if not pool:
                    inserts.append(f)
                    continue
                c = pool[0]
                used.add(c["id"])
                upd: dict = {}
                if c["caramboles"] != f["co"]:
                    upd["caramboles"] = f["co"]
                if c["caramboles_oponent"] != f["copp"]:
                    upd["caramboles_oponent"] = f["copp"]
                if f["data"] and c["data"] != f["data"]:
                    upd["data"] = f["data"]
                if (c["entrades"] or 0) != (f["e"] or 0):
                    upd["entrades"] = f["e"]
                if f["sm"] is not None and c["serie_major"] != f["sm"]:
                    upd["serie_major"] = f["sm"]
                if c["competicio"] != f["comp"]:
                    upd["competicio"] = f["comp"]
                if f["lloc"] and c["lloc"] != f["lloc"]:
                    upd["lloc"] = f["lloc"]
                new_name = _title_name(f["opp"])
                if new_name and c["oponent"] != new_name:
                    upd["oponent"] = new_name
                if upd:
                    upd["mitjana"] = round(f["co"] / f["e"], 4) if f["e"] else None
                    updates.append((c["id"], upd))

            if not dry_run:
                for pid, upd in updates:
                    pub.table("partides").update(upd).eq("id", pid).execute()
                for f in inserts:
                    pub.table("partides").insert(
                        {
                            "usuari_id": est_uid,
                            "modalitat_id": est_mod,
                            "num": None,
                            "data": f["data"],
                            "oponent": _title_name(f["opp"]),
                            "caramboles": f["co"],
                            "caramboles_oponent": f["copp"],
                            "entrades": f["e"],
                            "serie_major": f["sm"],
                            "competicio": f["comp"],
                            "lloc": f["lloc"],
                            "mitjana": round(f["co"] / f["e"], 4) if f["e"] else None,
                            "mitjana_oponent": round(f["copp"] / f["e"], 4) if f["e"] else None,
                            "origen": "ranquing",
                        }
                    ).execute()
                if inserts:
                    pub.rpc(
                        "renumber_estadistiques", {"p_usuari": est_uid, "p_mod": est_mod}
                    ).execute()

            tot_upd += len(updates)
            tot_ins += len(inserts)
            if updates or inserts:
                prog(
                    "ok",
                    f"partides[u{est_uid}/mod{codi_fcb}]: {len(updates)} adaptades, "
                    f"{len(inserts)} noves" + ("  [DRY]" if dry_run else ""),
                )

    conn.close()
    return {"estadistiques_partides_upd": tot_upd, "estadistiques_partides_ins": tot_ins}


def publish_afiliacions(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Amb quin club juga cadascú CADA competició de la temporada en curs.

    `player_clubs` en publica un per jugador i temporada, que per a l'històric fa
    el fet. Això és l'altra cosa: un jugador pot anar fitxat a la lliga de 4
    Modalitats per un club i a la de tres bandes per un altre, i pot jugar el
    campionat individual pel seu de sempre. Amb una fila sola, una de les
    respostes ha de ser falsa.

    Es publiquen TOTES les temporades que hi hagi a la taula local: de moment
    només n'hi ha una, la 2026-27, perquè és la primera que la federació publica
    prou detallada per poder-ho saber.

    Qui la llegeixi ha de paginar: la 2026-27 sola ja passa de mil files (1.086) i
    el Data API en torna mil sense dir-ho.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    by_norm = _players_by_norm(conn)

    def _fcb_id(nom: str) -> str | None:
        return _fcb_id_per_nom(by_norm, nom)

    rows = [
        {
            "temporada": r["temporada"],
            "competicio": r["competicio"],
            "modalitat": r["modalitat"],
            "jugador": _disp(r["jugador"]),
            "player_fcb_id": _fcb_id(r["jugador"]),
            "club": r["club"],
            "fitxatge": bool(r["fitxatge"]),
            "font": r["font"],
        }
        for r in conn.execute(
            "SELECT temporada, competicio, modalitat, jugador, club, fitxatge, font "
            "FROM afiliacions ORDER BY temporada, competicio, modalitat, jugador"
        )
    ]
    conn.close()
    if not rows:
        # Buit no vol dir «ningú no juga»: vol dir que la taula local no s'ha
        # omplert (`fcbillar afiliacions`). Retirar-hi res se n'enduria el que hi
        # hagués de bo al núvol.
        prog("warn", "cap afiliació a la BD local: no publico ni retiro res")
        return {"afiliacions": 0}
    n = _upsert(sb, "afiliacions", rows, "temporada,competicio,modalitat,jugador", prog)
    return {"afiliacions": n}


def _casa_amb_mes_d_un_club(repo, text: str) -> bool:
    """Si el text és el nom (o un àlies) de dos clubs diferents de la taula.

    «C.B.OLESA» és `clubs.nom` d'un id i, a la vegada, àlies d'un altre («BC
    OLESA»): el resolutor en tria un o l'altre segons la grafia, i el mateix
    jugador canviaria de club entre temporades. Millor tornar-lo tal com ve.
    """
    from fcbillar.clubs import normalitza

    n = normalitza(text)
    ids = {
        cid
        for cid, nom in repo.conn.execute("SELECT id, nom FROM clubs").fetchall()
        if normalitza(nom) == n
    }
    ids |= {
        cid
        for cid, alias in repo.conn.execute(
            "SELECT club_id, alias_nom FROM club_aliases"
        ).fetchall()
        if normalitza(alias) == n
    }
    return len(ids) > 1


def _club_publicat(repo, text: str | None, cache: dict | None = None) -> str | None:
    """El nom amb què es publica un club: el de la taula `clubs`, sempre el mateix.

    `torneig_participants.club_text` és el que va escriure el PDF o el web de
    cada campionat («S.B.FOMENT MOLINS», «C.B. BORGES», «C.B.PUNT D’ATAC») i la
    fitxa agrupava els trams de club per cadena exacta: un mateix club en deu
    grafies eren deu trams. Aquí es passa pel mateix resolutor que la resta
    (`clubs` + `club_aliases`, i `clubs.ALIES` si l'àlies encara no és a la base).

    Només canvia com s'escriu: el que no es resol es torna tal com ve, perquè
    val més una grafia sense unificar que atribuir-lo a un club que no toca.
    """
    if not text or not text.strip():
        return text
    if cache is not None and text in cache:
        return cache[text]
    from fcbillar.clubs import canonic, normalitza

    original = text
    explicit = canonic(text)
    if explicit != text:
        # Equivalència decidida a `clubs.ALIES`: val encara que la base tingui
        # el nom vell com a fitxa pròpia o com a àlies d'un altre club.
        text = explicit
    elif _casa_amb_mes_d_un_club(repo, text):
        if cache is not None:
            cache[text] = text
        return text
    cid = repo.resolve_club_id_by_nom(text)
    if cid is None:
        cid = repo.resolve_club_id_by_nom(canonic(text))
    if cid is None:
        # El resolutor no treu el guionet: «DANY'ELLS C.B.» i «DANY-ELLS C.B.».
        # Només si en casa un i només un, que és el mateix nom escrit amb altres signes.
        iguals = [
            f[0]
            for f in repo.conn.execute("SELECT id, nom FROM clubs").fetchall()
            if normalitza(f[1]) == normalitza(text)
        ]
        cid = iguals[0] if len(iguals) == 1 else None
    nom = text
    if cid is not None:
        fila = repo.conn.execute("SELECT nom FROM clubs WHERE id = ?", (cid,)).fetchone()
        if fila and fila[0]:
            nom = fila[0]
    if cache is not None:
        cache[original] = nom
    return nom


def publish_player_clubs(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Històric de clubs per jugador i temporada (de les classificacions d'opens).

    Retira del núvol el que ja no publica: només des d'una BD fresca (la del
    Release, `reingest-nologin`), mai des d'una BD local vella. Vegeu
    `_retira_el_que_no_es_publica`.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    # «Cap» i «Independent» no compten per triar el club de la temporada: la
    # classificació d'un individual els escriu a qui s'hi inscriu sense, i com que
    # els opens manen sobre la lliga, s'endurien la fila sencera encara que el
    # jugador hagi jugat tota la lliga amb un equip: 14 partides en tenia
    # GUTIÉRREZ CONTRERAS, ARNOLD la 2025-2026 i no sortia de cap club, i NOGUÉS
    # BLANCO hauria perdut el C.B.LLINARS tres temporades. «Cap» és `NO_CLUB`, el
    # mateix conjunt que fan servir les classificacions d'opens.
    _noclub = NO_CLUB | {"INDEPENDENT", "INDEPENDIENT"}

    best: dict = {}  # (fcb, temp) -> (club, n)
    for r in conn.execute(
        """
        SELECT p.fcb_id AS fcb, te.nom AS temp, tp.club_text AS club, COUNT(*) AS n
        FROM torneig_participants tp
        JOIN torneigs_individuals ti ON ti.id = tp.torneig_id
        JOIN temporades te ON te.id = ti.temporada_id
        JOIN players p ON p.id = tp.player_id
        WHERE p.fcb_id NOT LIKE 'name:%' AND tp.club_text IS NOT NULL AND TRIM(tp.club_text) <> ''
        GROUP BY p.fcb_id, te.nom, tp.club_text
        """
    ):
        if r["club"].strip().upper() in _noclub:
            continue
        key = (r["fcb"], r["temp"])
        if key not in best or r["n"] > best[key][1]:
            best[key] = (r["club"], r["n"])

    # Clubs de lliga (Catalana): omplen les temporades sense dades d'opens.
    import re as _re

    lliga: dict = {}  # (fcb, temp) -> (club, n)
    try:
        for r in conn.execute(
            """
            SELECT p.fcb_id AS fcb, lpc.temporada AS temp, lpc.club AS club, COUNT(*) AS n
            FROM lliga_player_clubs lpc JOIN players p ON p.id = lpc.player_id
            WHERE p.fcb_id NOT LIKE 'name:%' AND lpc.club IS NOT NULL AND TRIM(lpc.club) <> ''
            GROUP BY p.fcb_id, lpc.temporada, lpc.club
            """
        ):
            key = (r["fcb"], r["temp"])
            club = _re.sub(r"\.\s+", ".", r["club"])  # "C.B. LLINARS" → "C.B.LLINARS"
            if key not in lliga or r["n"] > lliga[key][1]:
                lliga[key] = (club, r["n"])
    except sqlite3.OperationalError:
        pass

    # `lliga_player_clubs` l'omple un script que es va passar un sol cop sobre
    # l'historial (`scripts/import_lliga_clubs.py`) i s'acaba a la 2024-2025: cap
    # reingesta hi afegeix res. Qui una temporada només jugava la lliga s'hi
    # quedava sense club: AMETLLER CONGOST, LLUIS no tenia fila de la 2025-2026
    # havent-hi jugat catorze partides amb el C.B.BANYOLES, i com ell 173 més.
    #
    # Les partides de lliga sí que les porta cada reingesta, i amb l'equip de
    # cadascú. Només omplen el que les altres dues fonts no saben: no en
    # corregeixen cap. I la copa, més avall, només el que no sap ningú més.
    partides: dict = {}  # (fcb, temp) -> (club, n)
    for r in conn.execute(
        """
        SELECT p.fcb_id AS fcb, te.nom AS temp, c.nom AS club, COUNT(*) AS n
        FROM (
            SELECT player1_id AS player_id, equip1_id AS equip_id, temporada_id
            FROM games WHERE encontre_lliga_id IS NOT NULL
            UNION ALL
            SELECT player2_id, equip2_id, temporada_id
            FROM games WHERE encontre_lliga_id IS NOT NULL
        ) g
        JOIN players p ON p.id = g.player_id
        JOIN temporades te ON te.id = g.temporada_id
        JOIN equips e ON e.id = g.equip_id
        JOIN clubs c ON c.id = e.club_id
        WHERE p.fcb_id NOT LIKE 'name:%' AND TRIM(c.nom) <> ''
        GROUP BY p.fcb_id, te.nom, c.nom
        """
    ):
        key = (r["fcb"], r["temp"])
        if key not in partides or r["n"] > partides[key][1]:
            partides[key] = (r["club"], r["n"])

    # I la copa, per a qui una temporada no juga res més. Les seves partides de
    # `games` no porten ni equip ni temporada; l'equip és a `copa_encontres`, i la
    # temporada de cada edició surt de la data de les mateixes partides a `games`.
    copa: dict = {}  # (fcb, temp) -> (club, n)
    try:
        temp_edicio: dict = {}  # edicio -> Counter(temporada)
        for r in conn.execute(
            """
            SELECT ce.edicio_id AS edicio, g.data_partida AS data
            FROM copa_partides cp
            JOIN copa_encontres ce ON ce.id = cp.encontre_copa_id
            JOIN players pl ON UPPER(pl.nom) = UPPER(cp.local_nom)
            JOIN players pv ON UPPER(pv.nom) = UPPER(cp.visitant_nom)
            JOIN competicions co ON co.nom = 'COPA'
            JOIN games g ON g.competicio_id = co.id AND g.entrades = cp.entrades
                AND ((g.player1_id = pl.id AND g.player2_id = pv.id
                      AND g.caramboles1 = cp.local_caramboles)
                  OR (g.player1_id = pv.id AND g.player2_id = pl.id
                      AND g.caramboles2 = cp.local_caramboles))
            """
        ):
            any_, mes = int(r["data"][:4]), int(r["data"][5:7])
            # Com `pipeline._derive_temporada`: l'agost ja és temporada nova.
            temp = f"{any_}-{any_ + 1}" if mes >= 8 else f"{any_ - 1}-{any_}"
            temp_edicio.setdefault(r["edicio"], {}).setdefault(temp, 0)
            temp_edicio[r["edicio"]][temp] += 1
        vots: dict = {}  # (fcb, temp) -> {club: n}
        for r in conn.execute(
            """
            SELECT ce.edicio_id AS edicio, p.fcb_id AS fcb, x.equip AS equip
            FROM (
                SELECT encontre_copa_id, local_nom AS nom, 1 AS local FROM copa_partides
                UNION ALL
                SELECT encontre_copa_id, visitant_nom, 0 FROM copa_partides
            ) cp
            JOIN copa_encontres ce ON ce.id = cp.encontre_copa_id
            JOIN players p ON UPPER(p.nom) = UPPER(cp.nom)
            JOIN (
                SELECT id, 1 AS local, equip_local AS equip FROM copa_encontres
                UNION ALL
                SELECT id, 0, equip_visitant FROM copa_encontres
            ) x ON x.id = ce.id AND x.local = cp.local
            WHERE p.fcb_id NOT LIKE 'name:%' AND x.equip IS NOT NULL AND TRIM(x.equip) <> ''
            """
        ):
            temps = temp_edicio.get(r["edicio"])
            if not temps:
                continue  # una edició sense cap partida datada: no se'n sap la temporada
            clau = (r["fcb"], max(temps, key=temps.get))
            vots.setdefault(clau, {}).setdefault(r["equip"], 0)
            vots[clau][r["equip"]] += 1
        copa = {clau: max(v.items(), key=lambda kv: kv[1]) for clau, v in vots.items()}
    except sqlite3.OperationalError:
        copa = {}
    conn.close()

    rows = [
        {
            "player_fcb_id": fcb,
            "temporada": temp,
            "club": (
                best.get((fcb, temp))
                or lliga.get((fcb, temp))
                or partides.get((fcb, temp))
                or copa[(fcb, temp)]
            )[0],
        }
        for (fcb, temp) in set(best) | set(lliga) | set(partides) | set(copa)
    ]

    # La temporada en curs mana des de `afiliacions`, que és l'única font que la
    # sap de debò: diu qui inscriu cada club ABANS que es jugui res, mentre les
    # altres dues l'han de deduir de partides que encara no existeixen. MAS
    # CANADELL, JOSEP Mª hi sortia al C.B.LLINARS -d'on venia l'última cosa
    # ingerida- jugant aquest any amb el B.C.GRANOLLERS.
    #
    # `player_clubs` només admet un club per temporada, i per tant aquí se'n perd
    # la diferència entre competicions. No és cap descuit: qui la necessiti ha de
    # llegir `afiliacions`, que les porta totes.
    #
    # El club de la temporada és el propi, no el d'un fitxatge: qui juga la lliga
    # cedit a un altre club continua sent del seu. FELIU PI, PERE juga la lliga de
    # 3 bandes amb el C.B.MOLLET de fitxatge, i la de 4 modalitats i l'individual
    # amb el C.B.2000 CERDANYOLA, que és el seu: sortia al Mollet perquè la lliga
    # de 3 bandes manava sobre tot. Primer el club propi, després la competició.
    per_afiliacio: dict[tuple[str, str], tuple[str, tuple[int, int]]] = {}
    # Una connexió nova: la d'aquesta funció ja s'ha tancat unes línies més amunt.
    conn2 = sqlite3.connect(str(db_path))
    conn2.row_factory = sqlite3.Row
    try:
        # El mateix resolutor que `publish_afiliacions`: sense accents.
        by_norm = _players_by_norm(conn2)
        for r in conn2.execute(
            "SELECT temporada, competicio, modalitat, jugador, club, fitxatge FROM afiliacions"
        ):
            fcb_id = _fcb_id_per_nom(by_norm, r["jugador"])
            if not fcb_id:
                continue
            # '2026/2027' (federatiu) -> '2026-2027' (el de `temporades`).
            temp = (r["temporada"] or "").replace("/", "-")
            clau = (fcb_id, temp)
            pes = (
                1 if r["fitxatge"] else 0,
                {("LLIGA", "Tres bandes"): 0, ("LLIGA", "4 Modalitats"): 1}.get(
                    (r["competicio"], r["modalitat"]), 2
                ),
            )
            ja = per_afiliacio.get(clau)
            if ja is None or pes < ja[1]:
                per_afiliacio[clau] = (r["club"], pes)
    except sqlite3.OperationalError:
        per_afiliacio = {}
    finally:
        conn2.close()
    if per_afiliacio:
        per_clau = {(r["player_fcb_id"], r["temporada"]): r for r in rows}
        for clau, (club, _pes) in per_afiliacio.items():
            fila = per_clau.get(clau)
            if fila is not None:
                fila["club"] = club
            else:
                rows.append({"player_fcb_id": clau[0], "temporada": clau[1], "club": club})

    # Canonicalitza els noms de club: neteja (Descansa/sufixos/codis/AMISTAT),
    # agrupa pel nucli i aplica el mapping manual de clubs_list.txt.
    from collections import Counter
    from pathlib import Path as _Path

    def _clean_club(name):
        n = name or ""
        n = _re.sub(r"[“”‘’]", '"', n)
        n = _re.sub(r"\s+Descansa\s+.*$", "", n, flags=_re.I)
        n = _re.sub(r"\(\s*AMISTAT\s*\)", "", n, flags=_re.I)
        n = _re.sub(r"^\d+\s*", "", n)  # codi inicial "01 "
        n = _re.sub(r'\s*"[A-Z]"', "", n)  # sufix d'equip "A"
        n = _re.sub(r"\s+[A-D]$", "", n)  # sufix d'equip lletra final
        n = _re.sub(r"\.\s+", ".", n)  # "C.B. X" → "C.B.X"
        return n.strip()

    def _club_key(name):
        n = _clean_club(name).upper()
        n = _re.sub(r"^([A-Z]\.)+", "", n)  # treu prefix d'inicials (C.B., S.B.F., ...)
        return _re.sub(r"[^A-Z0-9]", "", n)  # nucli

    keycount: dict = {}
    for r in rows:
        cl = _clean_club(r["club"])
        if cl:
            keycount.setdefault(_club_key(r["club"]), Counter())[cl] += 1
    canon = {}
    for k, cnt in keycount.items():
        prefixed = {nm: c for nm, c in cnt.items() if _re.match(r"^[A-Z]\.", nm)}
        pool = prefixed or dict(cnt)
        canon[k] = max(pool.items(), key=lambda x: x[1])[0]

    # Mapping manual (variant = nom bo), resolt transitivament.
    usermap: dict = {}
    mapf = _Path(__file__).resolve().parents[2] / "clubs_list.txt"
    if mapf.exists():
        for line in mapf.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                left, right = line.split("=", 1)
                if left.strip() and right.strip():
                    usermap[left.strip()] = right.strip()

    def _resolve(name):
        seen = set()
        while name in usermap and name not in seen and usermap[name] != name:
            seen.add(name)
            name = usermap[name]
        return name

    # Dedueix la resta: agrupa per nucli SENSE accents ni sufix "zona N" i tria
    # la millor forma (target manual > amb prefix > més accentuada).
    import unicodedata as _ud2

    def _noacc(s):
        return "".join(c for c in _ud2.normalize("NFD", s) if not _ud2.combining(c))

    def _naccents(s):
        return sum(1 for c in _ud2.normalize("NFD", s) if _ud2.combining(c))

    def _smart(name):
        n = _noacc(_clean_club(name)).upper()
        n = _re.sub(r"\b(ZONA\s*\d+|Z\d+)\b", "", n)
        n = _re.sub(r"^([A-Z]\.)+", "", n)
        return _re.sub(r"[^A-Z0-9]", "", n)

    targets = set(usermap.values())
    allc = set(canon.values())
    inter = {c: _resolve(c) for c in allc}
    grp: dict = {}
    for c in allc:
        grp.setdefault(_smart(inter[c]), []).append(inter[c])
    bestof = {}
    for k, names in grp.items():
        bestof[k] = max(
            set(names),
            key=lambda nm: (nm in targets, bool(_re.match(r"^[A-Z]\.", nm)), _naccents(nm), nm),
        )
    final = {c: bestof[_smart(inter[c])] for c in allc}

    from fcbillar.db.repository import Repository

    conn_clubs = sqlite3.connect(str(db_path))
    repo = Repository(conn_clubs)
    cache_clubs: dict = {}
    for r in rows:
        mc = canon.get(_club_key(r["club"]), _clean_club(r["club"]))
        r["club"] = _club_publicat(repo, final.get(mc, _resolve(mc)), cache_clubs)
    conn_clubs.close()

    # Filtra els "no club" (Cap / Independent / buit) que vinguin de les altres fonts.
    rows = [r for r in rows if (r["club"] or "").strip().upper() not in _noclub]

    n = _upsert(sb, "player_clubs", rows, "player_fcb_id,temporada", prog)
    retirades = _retira_el_que_no_es_publica(
        sb,
        "player_clubs",
        ("player_fcb_id", "temporada"),
        {(r["player_fcb_id"], r["temporada"]) for r in rows},
        prog,
    )
    return {"player_clubs": n, "player_clubs_retirades": retirades}


# --------------------------------------------------------------------------- #
# Opens EN DIRECTE (seguiment en temps real)
# --------------------------------------------------------------------------- #
#
# A diferència de la resta de publishers (que llegeixen la SQLite local), aquest
# raspa la federació EN VIU i en bolca l'estat a `fcbillar.open_live` (una fila
# per divisió en curs). Pensat per executar-se sovint (cada pocs minuts) des
# d'un job programat — només pàgines públiques, sense login. Quan un Open
# s'acaba (la FCB publica classificació final) se'n treu la fila d'aquí: ja
# apareixerà a `opens`/`open_classifications` un cop ingerit com a acabat.


def _open_modality(name: str) -> str:
    """Modalitat (disciplina) derivada del nom de l'Open. Mirall de la detecció
    del frontend perquè el web etiqueti i tracti cada modalitat correctament."""
    n = name.upper()
    if "TRES BANDES" in n or "3 BANDES" in n:
        return "Tres Bandes"
    if "QUADRE 47/2" in n:
        return "Quadre 47/2"
    if "QUADRE 71/2" in n:
        return "Quadre 71/2"
    if "BANDA" in n:
        return "Banda"
    if "LLIURE" in n:
        return "Lliure"
    # «OPEN 600 LLINARS»: el nom no ho diu, però és de tres bandes i compta per al
    # rànquing (el de 2024 hi és). Sense modalitat, les seves partides no arribaven a
    # la fitxa dels jugadors ni a la previsió. Del circuit d'opens no n'és: el web l'hi
    # deixa fora (`esForaDelCircuit`).
    if "OPEN 600" in n:
        return "Tres Bandes"
    return ""


def _open_match_key(name: str) -> str:
    """Clau estable d'un open per casar la *projecció* amb l'open real.

    Els dos noms difereixen (la projecció ve del PDF 'RÀNQUING INICIAL', amb el
    subtítol del memorial entre cometes i sovint sense la modalitat; el nom viu
    ve del llistat de la federació, normalment amb 'TRES BANDES'). Reduïm tots
    dos a la part comuna i estable: edició + seu, sense accents, modalitat,
    'OPEN'/'MEMORIAL' ni el subtítol entre cometes.
    """
    import re
    import unicodedata

    s = name.split('"')[0]  # descarta el subtítol del memorial entre cometes
    s = unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().upper()
    for w in (
        "TRES BANDES",
        "3 BANDES",
        "QUADRE 47/2",
        "QUADRE 71/2",
        "BANDA",
        "LLIURE",
        "OPEN",
        "MEMORIAL",
        "UNICA",
    ):
        s = s.replace(w, " ")
    s = re.sub(r"[^A-Z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _projection_superseded_by(proj_row: dict, active: list[tuple[set[str], str]]) -> bool:
    """Diu si una projecció (id negatiu) ja té l'open REAL en curs publicat.

    El nom del PDF ('XIV OPEN LES SANTES DE MATARO') i el del llistat de la
    federació ('OPEN TRES BANDES MATARO') NO coincideixen: el primer porta
    edició + festa + seu; el segon, sovint només la seu + modalitat. Per això no
    casem per IGUALTAT de claus (mai coincidirien) sinó per CONTINÈNCIA: la clau
    de l'open real (típicament només la seu) ha de ser un subconjunt no buit dels
    tokens de la projecció, i amb la mateixa modalitat. Els Opens femenins mai es
    publiquen en directe → cap open real pot substituir una projecció femenina.
    """
    if "FEMENI" in (proj_row.get("name") or "").upper():
        return False
    proj_tokens = set(_open_match_key(proj_row.get("name") or "").split())
    if not proj_tokens:
        return False
    proj_mod = proj_row.get("modality") or ""
    for real_tokens, real_mod in active:
        if not real_tokens:
            continue
        if proj_mod and real_mod and proj_mod != real_mod:
            continue
        if real_tokens <= proj_tokens:
            return True
    return False


def _phase_code(label: str, kind: str = "") -> str:
    """Codi estable d'una fase per casar la REAL (web FCB) amb la PROJECTADA.

    Els noms difereixen en accents i plural: la real ve "PRE-PRE-PREVIA" i la
    projectada "Pre-pre-prèvies". Es compten els prefixos "PRE" abans de l'arrel
    "PREVI" → P / PP / PPP. Qualsevol fase KO (setzens…final) es col·lapsa a
    "FINAL" perquè, quan la federació publiqui el quadre final real, substitueixi
    la projectada encara que en digui "SETZENS" i no "Fase Final".
    """
    import re
    import unicodedata

    s = unicodedata.normalize("NFD", label or "").encode("ascii", "ignore").decode().upper()
    s = re.sub(r"[^A-Z]", "", s)
    if kind == "ko" or any(
        k in s for k in ("FINAL", "SETZENS", "VUITENS", "QUARTS", "SEMIFINAL", "SEMIS")
    ):
        return "FINAL"
    i = s.find("PREVI")
    if i >= 0:
        return "P" * (i // 3 + 1)
    return s or "?"


def _matching_projection_payload(
    real_name: str, real_mod: str, proj_rows_full: list[dict]
) -> dict | None:
    """Payload d'open_live de la projecció que casa amb un open real (o None).

    Mateixa regla de continència que `_projection_superseded_by`: la clau de
    l'open real (típicament la seu) ha de ser subconjunt dels tokens de la
    projecció, amb la mateixa modalitat i excloent les projeccions femenines.
    """
    real_tokens = set(_open_match_key(real_name).split())
    if not real_tokens:
        return None
    for p in proj_rows_full:
        if "FEMENI" in (p.get("name") or "").upper():
            continue
        pmod = p.get("modality") or ""
        if real_mod and pmod and real_mod != pmod:
            continue
        if real_tokens <= set(_open_match_key(p.get("name") or "").split()):
            return p.get("payload_json")
    return None


def _merge_projected_phases(
    real_phases: list[dict], template_phases: list[dict] | None
) -> list[dict]:
    """Fon fases reals i projectades en un sol open (id positiu).

    `template_phases` marca l'ordre i el conjunt complet de fases: pot ser el
    payload d'una projecció (fases del PDF) o el payload REAL previ del mateix
    open (que ja arrossega les fases projectades d'abans, quan la projecció ja
    s'ha plegat i esborrat). Per a cada fase del template: si la federació ja té
    la/les fase/s real/s (mateix `_phase_code`), guanyen les REALS; si no, es manté
    la del template marcada `projected=True`. Les fases reals que el template no
    conté s'afegeixen al final. Sense template, es tornen les fases reals tal qual.

    **Un codi pot casar amb MOLTES fases reals i s'han de conservar TOTES.**
    `_phase_code` col·lapsa a posta totes les rondes KO a "FINAL" (perquè la
    "Fase Final (K.O.)" projectada, que és una sola fase, casi amb el quadre real
    digui's SETZENS o FINAL). Si d'aquest codi només en sortís una fase, publicar
    un open amb el quadre ja penjat (SETZENS, VUITENS, QUARTS, SEMIFINALS, FINAL)
    en llençaria quatre — i amb elles els `provisional_players` de cada ronda, que
    són justament els classificats per a la ronda següent.
    """
    if not template_phases:
        return real_phases

    def _real(ph: dict) -> dict:
        out = dict(ph)
        out.pop("projected", None)
        return out

    real_by_code: dict[str, list[dict]] = {}
    for ph in real_phases:
        code = _phase_code(ph.get("label", ""), ph.get("kind", ""))
        real_by_code.setdefault(code, []).append(ph)
    merged: list[dict] = []
    used: set[str] = set()
    for tph in template_phases:
        code = _phase_code(tph.get("label", ""), tph.get("kind", ""))
        if code in used:
            continue
        used.add(code)
        if code in real_by_code:
            merged.extend(_real(rp) for rp in real_by_code[code])
        else:
            pp = dict(tph)
            pp["projected"] = True
            merged.append(pp)
    for code, group in real_by_code.items():
        if code in used:
            continue
        used.add(code)
        merged.extend(_real(rp) for rp in group)
    return merged


def _omple_ko_projectat(phases: list[dict]) -> int:
    """Posa els classificats provisionals de la prèvia a la Fase Final projectada.

    La Fase Final projectada surt del rànquing inicial: cada setzè enfronta un
    cap de sèrie amb «Guanyador kè de Prèvies» (`k-P`, el k-è millor classificat
    de la prèvia, no el guanyador del grup k). Mentre la prèvia es juga, aquests
    llocs es quedaven amb el text fins que la federació en publicava el quadre.
    Ara s'hi posen els classificats provisionals de la prèvia real, en l'ordre
    dels classificats: primer els 1rs, després els millors 2ns, i dins de cada
    grup per punts, mitjana, sèrie major i les sèries següents. És el mateix
    ordre que el web dona a la llista de classificats de la prèvia.

    Les partides que tenen classificat passen a `provisional_matches` (el web
    les marca «calculat»); les que encara no en tenen es queden a `ko_matches`
    amb el text. Muta `phases`; retorna quantes n'ha omplert.
    """
    from fcb_opens.scraper.open_live import series_key

    prev = next(
        (
            ph
            for ph in phases
            if not ph.get("projected")
            and ph.get("kind") == "group"
            and _phase_code(ph.get("label", ""), "group") == "P"
        ),
        None,
    )
    ko = next((ph for ph in phases if ph.get("projected") and ph.get("kind") == "ko"), None)
    if prev is None or ko is None:
        return 0
    quals = sorted(
        prev.get("provisional_qualifiers") or [],
        key=lambda q: (
            q.get("position_in_group") or 99,
            -(q.get("punts") or 0),
            -(q.get("mitjana") or 0.0),
            -(q.get("serie_major") or 0),
            series_key(tuple(q.get("series") or ())),
            q.get("player_name") or "",
        ),
    )
    if not quals:
        return 0
    # Els setzens projectats van en ordre de k: la partida i és «(17-i) vs i-P».
    # Es guarden tal com surten de la projecció, perquè la passada següent pot
    # partir d'aquest mateix payload (vegeu `_merge_projected_phases`) i ha de
    # tornar a repartir els llocs des de zero.
    setzens = ko.setdefault("projected_setzens", list(ko.get("ko_matches") or []))
    omplertes, pendents = [], []
    for i, m in enumerate(setzens):
        if i < len(quals) and not m.get("is_played"):
            omplertes.append({**m, "player_b": quals[i]["player_name"]})
        else:
            pendents.append(m)
    ko["ko_matches"] = pendents
    ko["provisional_matches"] = omplertes
    return len(omplertes)


_RONDA_KO = {
    "SETZENS": 32,
    "VUITENS": 16,
    "QUARTS": 8,
    "SEMIFINAL": 4,
    "FINAL": 2,
}
_DOC_RONDA_KO = {32: "SETZENS", 16: "VUITENS", 8: "QUARTS", 4: "SEMIFINALS", 2: "FINAL"}


def _strip_accents(text: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFD", text or "").encode("ascii", "ignore").decode()


def _mida_ronda_ko(ph: dict) -> int | None:
    """Jugadors de la ronda KO: pel rètol, o pel nombre de partides de la projectada."""
    label = _strip_accents(ph.get("label") or "").upper()
    for clau, n in _RONDA_KO.items():
        if label.startswith(clau):
            return n
    partides = len(ph.get("ko_matches") or []) + len(ph.get("provisional_matches") or [])
    return 2 * partides if partides else None


def _clau_parella(a: str, b: str) -> frozenset[str]:
    import re

    from fcb_opens.player_matching import normalize_for_matching

    def n(x: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", normalize_for_matching(x or "").upper())

    return frozenset({n(a), n(b)})


def _creus(dia: str, hora: str, primer_billar: int, *seeds: tuple[int, int]) -> list[dict]:
    return [
        {"date": dia, "time": hora, "billar": primer_billar + i, "seeds": list(s)}
        for i, s in enumerate(seeds)
    ]


#: Horaris de la Fase Final que l'organització ha canviat i la federació no ha tornat
#: a penjar: {divisió: (data del document nou, creuaments)}. Mana mentre el HORARIS del
#: web sigui d'abans d'aquella data.
#: 225, Open 600 Llinars: PDF «II Open 600.1» de l'organització, del 17/12/2026; el del
#: web és del 02/12 i hi posa els vuitens més tard i els quarts l'endemà.
_HORARIS_KO_CORREGITS: dict[int, tuple[str, dict[int, list[dict]]]] = {
    225: (
        "2026-12-17",
        {
            32: _creus("2026-12-29", "09:30", 2, (13, 20), (14, 19), (15, 18), (16, 17))
            + _creus(
                "2026-12-29", "11:00", 1, (7, 26), (8, 25), (9, 24), (10, 23), (11, 22), (12, 21)
            )
            + _creus(
                "2026-12-29", "12:30", 1, (1, 32), (2, 31), (3, 30), (4, 29), (5, 28), (6, 27)
            ),
            16: _creus("2026-12-29", "16:00", 2, (5, 12), (6, 11), (7, 10), (8, 9))
            + _creus("2026-12-29", "17:30", 2, (1, 16), (2, 15), (3, 14), (4, 13)),
            8: _creus("2026-12-29", "19:00", 2, (1, 8), (2, 7), (3, 6), (4, 5)),
            4: _creus("2026-12-30", "10:00", 3, (2, 3), (1, 4)),
            2: _creus("2026-12-30", "12:00", 4, (1, 2)),
        },
    )
}


#: Quadres oficials que l'organització reparteix i la federació encara no ha penjat:
#: {divisió: {mida: noms per cap de sèrie, del 1 al N}}. Un PDF de la ronda al web mana.
#: 225, setzens de l'Open 600 Llinars: PDF «Setzens de final corregido» del 28/12/2026.
#: L'ordre és el mateix que calculem (punts, mitjana i sèrie, com a Sant Adrià); el que
#: no es dedueix de la prèvia és la baixa de Yáñez, primer del grup 12: hi entra Giménez,
#: el tercer millor 2n.
_QUADRES_OFICIALS: dict[int, dict[int, tuple[str, ...]]] = {
    225: {
        32: (
            "LÓPEZ PEÑARETE, JULIAN ALBERTO",
            "DEIBIS FERNÁNDEZ, YHOJAN",
            "ALBERICH SÁNCHEZ, VICENTE",
            "GÓMEZ PÉREZ, ARTURO",
            "GASSÓ CHUMILLAS, JORDI",
            "PORQUERAS SABATÉ, VÍCTOR",
            "GARCÍA SORIANO, ANTONI",
            "LIMONES VILLALBA, ANTONIO",
            "MARTÍNEZ RODRÍGUEZ, JAN POOL",
            "GÁLVEZ PAREJO, JOSÉ MARÍA",
            "MIRÓ GINÉ, JOAQUIM",
            "MARÍN VICIOSO, BARTOLOMÉ",
            "RODRIGUEZ JIMÉNEZ, EDUARD",
            "AGUILERA TORRES, JUAN ANTONIO",
            "VÍLCHEZ PARDO, FRANCISCO",
            "TORRENTS CASAS, SERGI",
            "ARBIOL MORERA, RAMON",
            "LOZANO DE LA TORRE, MANEL",
            "CARBONELL ROGER, GUILLEM",
            "GRIS PERALBA, TONI",
            "BAS PASTOR, ENRIC",
            "PÉREZ DONAIRE, JAVIER",
            "NORIA SILVESTRE, JOAQUIM",
            "BONET PASCUAL, CÉSAR",
            "GONZÁLEZ SÁNCHEZ, JOSEP LL.",
            "ORELLANA CUBEROS, JUAN DIEGO",
            "VILASECA PERRAMON, JORDI",
            "CHUECOS ENRIQUEZ, LUIS",
            "ROCHA VERA, JEFERSON",
            "CALVACHE BANÚS, JORDI",
            "ADELL CASARRAMONA, PERE",
            "GIMÉNEZ FIGUERA, LAUREÀ",
        )
    }
}


def _franges_oficials(division_id: int, horari: dict[int, list[dict]]) -> dict[int, list[dict]]:
    """Els quadres de `_QUADRES_OFICIALS` com els donaria `parse_ko_pdf_slots`."""
    out: dict[int, list[dict]] = {}
    for mida, noms in _QUADRES_OFICIALS.get(division_id, {}).items():
        creus = horari.get(mida) or []
        if 2 * len(creus) != mida:
            continue
        out[mida] = [
            {
                "player_a": noms[a - 1],
                "player_b": noms[b - 1],
                "billar": c["billar"],
                "time": c["time"],
                "seed_a": str(a),
                "seed_b": str(b),
            }
            for c in creus
            for a, b in [c["seeds"]]
        ]
    return out


def _aplica_quadre_oficial(state, rondes: dict[int, list[dict]]) -> bool:
    """El primer K.O. té quadre oficial: els classificats i el seu ordre són els seus.

    La pàgina els calcula de la prèvia, però l'organització hi pot fer canvis que no
    se'n dedueixen (una baixa, un altre criteri d'ordre). Muta `state`: qui no és al
    quadre deixa de constar com a classificat i qui hi és hi entra, i així la
    classificació provisional també ho sap. Retorna si ha canviat res.
    """
    from dataclasses import replace

    from fcb_opens.player_matching import normalize_for_matching
    from fcb_opens.scraper.open_live import (
        AdvancingPlayer,
        ProvisionalQualifier,
        _group_series_by_player,
        _group_sm_by_player,
        _is_regular_group,
        _pair_pyramid,
    )

    def n(nom: str) -> str:
        return normalize_for_matching(nom or "")

    grups = [i for i, ph in enumerate(state.phases) if ph.ref.kind == "group"]
    if not grups or grups[-1] + 1 >= len(state.phases):
        return False
    previa, ko = state.phases[grups[-1]], state.phases[grups[-1] + 1]
    mida = _mida_ronda_ko({"label": ko.ref.label})
    franges = rondes.get(mida) or []
    if not franges or 2 * len(franges) != mida:
        return False

    caps = [str(f.get(k) or "") for f in franges for k in ("seed_a", "seed_b")]
    n_caps = sum(c.isdigit() for c in caps)  # «1-P» és el primer després dels caps de sèrie
    lloc_de: dict[int, str] = {}
    for f in franges:
        for k in ("a", "b"):
            cap = str(f.get(f"seed_{k}") or "")
            num = cap.split("-")[0]
            if not num.isdigit():
                return False
            lloc_de[int(num) + (0 if cap.isdigit() else n_caps)] = f[f"player_{k}"]
    if sorted(lloc_de) != list(range(1, mida + 1)):
        return False
    oficials = [lloc_de[i] for i in range(1, mida + 1)]
    al_quadre = {n(x) for x in oficials}

    de_grup = {}
    for g in previa.groups:
        if not _is_regular_group(g.label):
            continue
        sm, series = _group_sm_by_player(g), _group_series_by_player(g)
        for pos, s in enumerate(g.standings, 1):
            de_grup[n(s.player_name)] = ProvisionalQualifier(
                group_label=g.label,
                position_in_group=pos,
                player_name=s.player_name,
                club=s.club,
                punts=s.punts,
                mitjana=s.mitjana,
                serie_major=sm.get(s.player_name, 0),
                series=series.get(s.player_name, ()),
            )
    reservats = {n(r.player_name): r for r in state.reservats}
    # Un nom que no és ni a la prèvia ni als reservats vol dir que el document és
    # d'un altre open o que els noms no casen: no es toca res.
    if any(x not in de_grup and x not in reservats for x in al_quadre):
        return False

    ja = {n(q.player_name) for q in previa.provisional_qualifiers}
    classificats = tuple(
        q for q in previa.provisional_qualifiers if n(q.player_name) in al_quadre
    ) + tuple(
        de_grup[n(x)]
        for x in oficials
        if n(x) in de_grup and n(x) not in reservats and n(x) not in ja
    )
    jugadors = []
    for x in oficials:
        r, q = reservats.get(n(x)), de_grup.get(n(x))
        jugadors.append(
            AdvancingPlayer(name=r.player_name, club=r.club, mitjana=r.mitjana, source="reservat")
            if r is not None
            else AdvancingPlayer(
                name=q.player_name,
                club=q.club,
                mitjana=q.mitjana,
                serie_major=q.serie_major,
                source="winner",
            )
        )
    llistats = {_clau_parella(m.player_a, m.player_b) for m in ko.ko_matches}
    prov = tuple(
        m
        for m in _pair_pyramid([p.name for p in jugadors])
        if _clau_parella(m.player_a, m.player_b) not in llistats
    )
    phases = list(state.phases)
    phases[grups[-1]] = replace(previa, provisional_qualifiers=classificats)
    phases[grups[-1] + 1] = replace(
        ko, provisional_players=tuple(jugadors), provisional_matches=prov
    )
    state.phases = phases
    state.quadre_oficial = frozenset(p.name for p in jugadors)
    return True


def _horari_ko_vigent(division_id: int, data_doc: str | None, llegit: dict) -> dict:
    """L'horari llegit del web, o el corregit si el document del web és més vell.
    `data_doc` és la del llistat de documents, «02/12/2026»."""
    corregit = _HORARIS_KO_CORREGITS.get(division_id)
    if corregit is None:
        return llegit
    dia = "-".join(reversed((data_doc or "").split("/")))
    return llegit if llegit and dia >= corregit[0] else corregit[1]


def _documents_fase_final(division_id: int, division_name: str, *, force: bool = True):
    """(creuaments del HORARIS per mida de ronda, {mida: franges del PDF de la ronda})."""
    import os
    import tempfile

    from fcb_opens.scraper.horaris_pdf import parse_horaris_ko
    from fcb_opens.scraper.open_live import (
        _find_ko_doc_for_round,
        fetch_doc_pdf,
        fetch_opens_docs,
        filter_docs_for_division,
        parse_ko_pdf_slots,
    )

    try:
        docs = [
            d
            for d in filter_docs_for_division(
                fetch_opens_docs(force=force), division_id, division_name
            )
            if "FEMENI" not in _strip_accents(d.title).upper()
        ]
    except Exception:
        horari = _horari_ko_vigent(division_id, None, {})
        return horari, _franges_oficials(division_id, horari)
    horari: dict[int, list[dict]] = {}
    hor = [d for d in docs if "HORARIS" in _strip_accents(d.title).upper()]
    if hor:
        try:
            data, _fn = fetch_doc_pdf(hor[0])
            fd, path = tempfile.mkstemp(suffix=".pdf")
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            try:
                horari = parse_horaris_ko(path)
            finally:
                os.unlink(path)
        except Exception:
            horari = {}
    horari = _horari_ko_vigent(division_id, hor[0].date if hor else None, horari)
    rondes: dict[int, list[dict]] = {}
    for mida, nom in _DOC_RONDA_KO.items():
        doc_id = _find_ko_doc_for_round(docs, None, nom)
        if doc_id is None:
            continue
        try:
            data, _fn = fetch_doc_pdf(doc_id)
            rondes[mida] = parse_ko_pdf_slots(data)
        except Exception:
            continue
    return horari, _franges_oficials(division_id, horari) | {m: f for m, f in rondes.items() if f}


_ORDRE_RONDES_KO = ("TRENTADOSENS", "SETZENS", "VUITENS", "QUARTS", "SEMIFINALS", "FINAL")


def _projecta_rondes_ko(state, payload: dict) -> int:
    """Afegeix al payload, projectades, les rondes K.O. que la FCB encara no ha llistat.

    La federació llista cada ronda quan comença (als setzens de Sant Adrià,
    2026-12-08, només hi havia els setzens). Sense la ronda següent no es veia
    qui s'hi havia classificat ni contra qui jugaria. Per a cada ronda que falta:

    - els classificats són els guanyadors ja decidits de la ronda anterior,
      ordenats per la mitjana que hi han fet (`compute_advancing_players`, la
      mateixa regla que quan la ronda és llistada);
    - els emparellaments 1r–últim, 2n–penúltim… Mentre la ronda anterior es
      juga, els llocs que encara no se saben surten buits (nom ""): amb 12 dels
      16 classificats de setzens, els vuitens són 1–buit, 2–buit, 3–buit,
      4–buit, 5–12, 6–11… Canvien a mesura que s'acaben partides, perquè l'ordre
      és per la mitjana de la ronda.

    No toca `state`: el càlcul de la classificació (i dels punts) no les veu.
    Retorna quantes rondes ha afegit.
    """
    from fcb_opens.scraper.open_live import (
        _KO_LABEL_TO_MATCHES,
        PhaseDetail,
        PhaseRef,
        _pair_pyramid,
        compute_advancing_players,
    )
    from fcb_opens.snapshot_live import _advancing_payload, _match_payload

    fases = list(state.phases)
    if not fases or fases[-1].ref.kind != "ko":
        return 0
    darrera = _strip_accents(fases[-1].ref.label).upper().split()[0]
    if darrera not in _ORDRE_RONDES_KO or darrera == "FINAL":
        return 0
    last_group_idx = max((i for i, f in enumerate(fases) if f.ref.kind == "group"), default=None)
    if last_group_idx is None:
        return 0
    afegides = 0
    for label in _ORDRE_RONDES_KO[_ORDRE_RONDES_KO.index(darrera) + 1 :]:
        fases.append(PhaseDetail(ref=PhaseRef(label=label, kind="ko", url="")))
        i = len(fases) - 1
        classificats = compute_advancing_players(fases, i, last_group_idx)
        esperats = 2 * _KO_LABEL_TO_MATCHES[label]
        noms = [p.name for p in classificats]
        # Sense cap classificat encara, la ronda queda sense emparellaments.
        prov = _pair_pyramid(noms + [""] * (esperats - len(noms))) if noms else ()
        fases[i] = PhaseDetail(
            ref=fases[i].ref, provisional_matches=prov, provisional_players=classificats
        )
        payload["phases"].append(
            {
                "label": label,
                "kind": "ko",
                "url": "",
                "groups": [],
                "ko_matches": [],
                "is_active": False,
                "provisional_qualifiers": [],
                "provisional_matches": [_match_payload(m) for m in prov],
                "provisional_players": [_advancing_payload(p) for p in classificats],
                "projected": True,
            }
        )
        afegides += 1
    return afegides


def _horari_fase_final(
    phases: list[dict],
    horari: dict[int, list[dict]],
    rondes: dict[int, list[dict]],
) -> int:
    """Dia, billar i hora a cada partida de la Fase Final (`schedule`), in-place.

    La federació penja el PDF de cada ronda (SETZENS, VUITENS…) abans de llistar
    la ronda al web. Mentre no la llista, la Fase Final és la projectada i les
    seves partides no tenien ni dia ni hora: l'app del club no les podia posar a
    les properes partides. Ara:

    - si hi ha el PDF de la ronda i la ronda és la projectada, els seus
      emparellaments passen a ser els de la ronda (són els oficials);
    - el billar i l'hora surten del PDF de la ronda, per noms;
    - sense PDF, dels creuaments del HORARIS («13 - 20»): la partida i dels
      setzens projectats és la del cap de sèrie N/2-i contra el N/2+1+i;
    - el dia, del HORARIS, que en dona un per ronda.

    Retorna quantes partides han quedat amb horari.
    """
    posades = 0
    for ph in phases:
        if ph.get("kind") != "ko":
            continue
        mida = _mida_ronda_ko(ph)
        if not mida:
            continue
        creus = horari.get(mida) or []
        dia = next((c["date"] for c in creus if c.get("date")), None)
        franges = rondes.get(mida) or []
        if ph.get("projected") and franges:
            ph["ko_matches"] = [
                {
                    "player_a": f["player_a"],
                    "player_b": f["player_b"],
                    "punts_a": 0,
                    "punts_b": 0,
                    "caramboles_a": 0,
                    "caramboles_b": 0,
                    "serie_major_a": 0,
                    "serie_major_b": 0,
                    "entrades": None,
                    "arbitre": None,
                    "observations": None,
                    "is_played": False,
                }
                for f in franges
            ]
            ph["provisional_matches"] = []
            ph["quadre_pdf"] = True
        if not ph.get("projected") and franges:
            # Ronda llistada al web però a mitges: la FCB hi posa les partides a
            # mesura que les entra (als setzens de Sant Adrià, 3 de 16) i la resta
            # es calculava, amb el desempat de mitjanes iguals al revés que el
            # PDF. Les que falten surten del PDF, que és l'oficial.
            ja = {
                _clau_parella(m.get("player_a", ""), m.get("player_b", ""))
                for m in ph.get("ko_matches") or []
            }
            falten = [f for f in franges if _clau_parella(f["player_a"], f["player_b"]) not in ja]
            if falten and len(ja) + len(falten) == len(franges):
                ph["ko_matches"] = list(ph.get("ko_matches") or []) + [
                    {
                        "player_a": f["player_a"],
                        "player_b": f["player_b"],
                        "punts_a": 0,
                        "punts_b": 0,
                        "caramboles_a": 0,
                        "caramboles_b": 0,
                        "serie_major_a": 0,
                        "serie_major_b": 0,
                        "entrades": None,
                        "arbitre": None,
                        "observations": None,
                        "is_played": False,
                    }
                    for f in falten
                ]
                ph["provisional_matches"] = []
                ph["is_active"] = True
        per_noms = {_clau_parella(f["player_a"], f["player_b"]): f for f in franges}
        per_seeds = {tuple(c["seeds"]): c for c in creus}
        if dia:
            ph["date"] = ph.get("date") or dia
        if creus:
            # Perquè la pàgina pugui dir quan es juga una ronda que encara no té
            # emparellaments: dia, hora, billar i caps de sèrie de cada partida.
            ph["horari"] = sorted(
                creus,
                key=lambda c: (c.get("date") or "", c.get("time") or "", c.get("billar") or 0),
            )
        sembrats = ph.get("provisional_players") or []
        seed_de = (
            {_clau_parella(p.get("name", ""), ""): i for i, p in enumerate(sembrats, 1)}
            if len(sembrats) == mida
            else {}
        )
        ordre = (ph.get("projected_setzens") if ph.get("projected") and not franges else None) or []
        index_proj = {
            _clau_parella(m.get("player_a", ""), m.get("player_b", "")): i
            for i, m in enumerate(ordre)
        }
        for llista in ("ko_matches", "provisional_matches"):
            for k, m in enumerate(ph.get(llista) or []):
                clau = _clau_parella(m.get("player_a", ""), m.get("player_b", ""))
                f = per_noms.get(clau)
                if f:
                    m["schedule"] = {"date": dia, "time": f["time"], "billar": f["billar"]}
                    posades += 1
                    continue
                i = index_proj.get(clau)
                if i is None and ph.get("projected") and not franges:
                    # Omplerta amb el classificat provisional: el cap de sèrie
                    # (player_a) diu quina partida és.
                    i = next(
                        (
                            k
                            for k, pm in enumerate(ordre)
                            if pm.get("player_a") == m.get("player_a")
                        ),
                        None,
                    )
                if i is None and llista == "provisional_matches" and not ordre:
                    # Ronda calculada en piràmide (1r–últim, 2n–penúltim…): la
                    # partida k és la dels caps de sèrie k+1 i mida-k. Per la
                    # posició i no per comparació: dues partides buit–buit són
                    # iguals.
                    c = per_seeds.get((k + 1, mida - k))
                    if c:
                        m["schedule"] = {
                            "date": c.get("date") or dia,
                            "time": c.get("time"),
                            "billar": c.get("billar"),
                        }
                        posades += 1
                        continue
                if i is None and seed_de:
                    # Ronda llistada sense PDF: la partida és la dels dos caps de sèrie.
                    a, b = (
                        seed_de.get(_clau_parella(m.get(p, ""), ""), 0)
                        for p in ("player_a", "player_b")
                    )
                    c = per_seeds.get((min(a, b), max(a, b)))
                    if c:
                        m["schedule"] = {
                            "date": c.get("date") or dia,
                            "time": c.get("time"),
                            "billar": c.get("billar"),
                        }
                        posades += 1
                        continue
                if i is not None:
                    c = per_seeds.get((mida // 2 - i, mida // 2 + 1 + i))
                    if c:
                        m["schedule"] = {
                            "date": c.get("date") or dia,
                            "time": c.get("time"),
                            "billar": c.get("billar"),
                        }
                        posades += 1
                        continue
                if dia:
                    m["schedule"] = {"date": dia, "time": None, "billar": None}
    return posades


def _autobuild_projection_payload(
    division_id: int,
    division_name: str,
    fetched_at: str,
    *,
    live_phases: list | None = None,
    force: bool = True,
) -> dict | None:
    """Construeix la projecció d'un open des dels PDFs PÚBLICS de la federació.

    Sense que l'usuari pugi res: localitza entre els documents d'opens del web
    de la federació (pel sitemap del gestor de fitxers) el PDF
    'RÀNQUING INICIAL' de l'open (i 'HORARIS' si hi és), en genera el quadre
    projectat (sembra Art. XVIII + fases del reglament) i el torna en forma de
    payload d'open_live per fondre'l com a fases projectades. Retorna None si no
    hi ha el PDF o el generador no cobreix el nombre d'inscrits (N parell dins
    [64,128]). Tot embolcallat: qualsevol error de xarxa/format degrada a None
    (l'open segueix mostrant les seves fases reals, sense projecció).
    """
    import os
    import tempfile
    import unicodedata

    from fcb_opens.projection import (
        build_projection_from_seeded,
        projection_to_live_payload,
    )
    from fcb_opens.scraper.open_live import (
        doc_parla_de,
        fetch_doc_pdf,
        fetch_opens_docs,
        filter_docs_for_division,
    )
    from fcb_opens.scraper.ranking_inicial_pdf import parse_ranking_inicial_pdf

    def _n(t: str) -> str:
        return unicodedata.normalize("NFD", t or "").encode("ascii", "ignore").decode().upper()

    def _pdf_tempfile(doc) -> str | None:
        # Sense `force`: això es crida cada dos minuts durant un open i un PDF
        # de la federació no canvia a aquell ritme. Val la memòria cau d'una hora.
        try:
            data, _fn = fetch_doc_pdf(doc)
        except Exception:
            return None
        fd, path = tempfile.mkstemp(suffix=".pdf")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return path

    try:
        docs = fetch_opens_docs(force=force)
    except Exception:
        return None
    open_docs = [
        d
        for d in filter_docs_for_division(docs, division_id, division_name)
        if "FEMENI" not in _n(d.title)
    ]
    rank_docs = [d for d in open_docs if doc_parla_de(d, "RANQUING INICIAL", "RANKING INICIAL")]
    if not rank_docs:
        return None
    rpath = _pdf_tempfile(rank_docs[0])
    if rpath is None:
        return None
    try:
        ranking = parse_ranking_inicial_pdf(rpath)
    except Exception:
        return None
    finally:
        try:
            os.unlink(rpath)
        except OSError:
            pass
    if ranking.num_players == 0:
        return None

    # Horaris (opcional): enganxa dia/billar/hores a cada grup projectat.
    sched = None
    hor_docs = [d for d in open_docs if doc_parla_de(d, "HORARIS")]
    if hor_docs:
        hpath = _pdf_tempfile(hor_docs[0])
        if hpath is not None:
            try:
                from fcb_opens.scraper.horaris_pdf import parse_horaris_pdf

                sched = parse_horaris_pdf(hpath)
            except Exception:
                sched = None
            finally:
                try:
                    os.unlink(hpath)
                except OSError:
                    pass

    try:
        proj = build_projection_from_seeded(ranking, season=None)
    except Exception:
        return None

    # Resol la RONDA SEGÜENT: omple els placeholders '<k>-<fase>' de cada fase de
    # grups projectada amb els guanyadors SEGURS reals de la ronda viva
    # corresponent, ordenats per punts→mitjana→sèrie major (fcb_opens.next_round).
    # Així, en comptes de "Guanyador Grup X", es veu qui s'ha classificat de veritat
    # abans que la FCB dibuixi el sorteig. Placeholders sense guanyador segur queden.
    if live_phases:
        from fcb_opens.next_round import resolve_next_round, secured_qualifiers

        structure = proj.get("structure") or {}
        qualifiers = proj.get("qualifiers") or {}
        winners_by_code: dict[str, list] = {}
        for lp in live_phases:
            code = _phase_code(lp.ref.label, lp.ref.kind)
            best_seconds = qualifiers.get(code, 0) - structure.get(code, 0)
            w = secured_qualifiers(lp, best_seconds)
            if w:
                winners_by_code[code] = w
        # La font dels placeholders d'una fase de grups és la fase inferior:
        # P (Prèvies) ← PP, PP (Pre-prèvies) ← PPP.
        _from_phase = {"P": "PP", "PP": "PPP"}
        for phdict in proj.get("phases", []):
            src = _from_phase.get(phdict.get("name"))
            if src and src in winners_by_code:
                phdict["groups"], _, _ = resolve_next_round(
                    phdict["groups"], winners_by_code[src], src
                )

    payload = projection_to_live_payload(
        proj,
        division_id=-abs(division_id),
        fetched_at=fetched_at,
        schedule_by_group=sched,
    )
    # Quants millors 2ns passen de cada fase de grups (Art. IX.3), per posar-los
    # al llistat de classificats abans que la federació publiqui el sorteig.
    structure = proj.get("structure") or {}
    qualifiers = proj.get("qualifiers") or {}
    payload["best_seconds"] = {
        code: n
        for code in qualifiers
        if (n := qualifiers.get(code, 0) - structure.get(code, 0)) > 0
    }
    return payload


def _open_schedule_by_group(
    division_id: int, division_name: str, *, force: bool = True
) -> dict | None:
    """Dia/billar/hores per grup (bare label, p.ex. 'AG', 'Q', 'B') des del PDF
    HORARIS de l'open, o None si no hi ha PDF o falla. Cau amb gràcia."""
    import os
    import tempfile
    import unicodedata

    from fcb_opens.scraper.horaris_pdf import parse_horaris_pdf
    from fcb_opens.scraper.open_live import (
        fetch_doc_pdf,
        fetch_opens_docs,
        filter_docs_for_division,
    )

    def _n(t: str) -> str:
        return unicodedata.normalize("NFD", t or "").encode("ascii", "ignore").decode().upper()

    try:
        docs = fetch_opens_docs(force=force)
    except Exception:
        return None
    hor = [
        d
        for d in filter_docs_for_division(docs, division_id, division_name)
        if "FEMENI" not in _n(d.title) and "HORARIS" in _n(d.title)
    ]
    if not hor:
        return None
    try:
        data, _fn = fetch_doc_pdf(hor[0])  # sense `force`: vegeu `_pdf_tempfile`
    except Exception:
        return None
    fd, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    try:
        return parse_horaris_pdf(path)
    except Exception:
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


_P_KEYS = set("ABCDEFGHIJKLMNOP")  # P (Prèvies): grups A..P
_PP_KEYS = {"Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "AA", "AB", "AC", "AD", "AE", "AF"}


def _attach_schedules(phases: list[dict], schedule_by_group: dict | None) -> None:
    """Enganxa `schedule` (dia/billar/hores) i `venue` a cada grup, in-place, perquè
    els grups de l'open EN CURS mostrin quan i on juga cadascú. Els grups que ja en
    porten (projecció) no es toquen.

    Els labels de P (A..P) i PP (Q..AF) del seguiment en viu casen directament amb
    les claus del HORARIS. El PPP és l'excepció: la FCB l'etiqueta 'A' en viu però al
    HORARIS/generador és 'AG'.., i 'A' allà és PRÈVIA — casar per label cru donaria la
    data equivocada. Per això el PPP s'assigna per ORDRE a les claus del HORARIS que
    no són ni de P ni de PP (les 'AG'..)."""
    if not schedule_by_group:
        return
    ppp_keys = sorted(k for k in schedule_by_group if k not in _P_KEYS and k not in _PP_KEYS)
    for ph in phases:
        code = _phase_code(ph.get("label", ""), ph.get("kind", ""))
        ppp_i = 0
        for g in ph.get("groups", []):
            if g.get("schedule"):
                continue
            if code == "PPP":
                s = schedule_by_group.get(ppp_keys[ppp_i]) if ppp_i < len(ppp_keys) else None
                ppp_i += 1
            else:
                bare = (g.get("label") or "").replace("Grup ", "").strip()
                s = schedule_by_group.get(bare)
            if not s:
                continue
            g["schedule"] = s
            billar = s.get("billar")
            if billar and not g.get("venue"):
                g["venue"] = f"Billar {billar}"


def _enrich_real_groups_with_projection(real_phases: list[dict], proj_phases: list[dict]) -> int:
    """Completa els grups de les fases REALS de grups afegint-hi els jugadors que la
    projecció ja té RESOLTS (guanyadors segurs de la ronda inferior) però que la FCB
    encara no ha col·locat al grup — p.ex. el 3r de cada grup de PRÈVIA = guanyador de
    PRE-PRÈVIA, quan la PP ja s'ha jugat però la FCB no ha penjat la composició final.

    Casa fase per `_phase_code` i grup per label; afegeix (marcat `incoming`) només
    noms que no hi siguin i que NO siguin placeholders sense resoldre. Retorna quants
    n'ha afegit. Idempotent: quan la FCB col·loca el jugador, el nom ja hi és → no es
    duplica."""
    import re
    import unicodedata

    def _nm(s: str) -> str:
        # Treu accents I tota la puntuació/espais: la FCB en viu escriu "COGNOM,
        # NOM" i el PDF de vegades "COGNOM,NOM" (sense espai) → cal casar-los.
        s = "".join(
            c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn"
        )
        return re.sub(r"[^A-Za-z0-9]", "", s).upper()

    proj_by_code = {_phase_code(p.get("label", ""), p.get("kind", "")): p for p in proj_phases}
    added = 0
    for ph in real_phases:
        if ph.get("kind") != "group":
            continue
        pph = proj_by_code.get(_phase_code(ph.get("label", ""), ph.get("kind", "")))
        if not pph:
            continue
        pg_by_label = {g.get("label"): g for g in pph.get("groups", [])}
        for g in ph.get("groups", []):
            pg = pg_by_label.get(g.get("label"))
            if not pg:
                continue
            proj_players = [s for s in pg.get("standings", []) if not s.get("placeholder")]
            standings = g.setdefault("standings", [])
            # Grup ja complet (tants o més jugadors que la projecció): no hi toquem.
            if len(standings) >= len(proj_players):
                continue
            have = {_nm(s.get("player_name")) for s in standings}
            for ps in proj_players:
                nm = _nm(ps.get("player_name"))
                if nm and nm not in have:
                    standings.append({**ps, "incoming": True})
                    have.add(nm)
                    added += 1
    return added


def _reservat_match_key(name: str, club: str) -> tuple[str, str, str]:
    """Clau robusta per casar un cap de sèrie RESERVAT entre la projecció (PDF
    RÀNQUING INICIAL) i el viu (HTML FCB): (club, 1r cognom, inicial del nom).

    El PDF de vegades ABREUJA el 2n cognom ("HERNÁNDEZ HDEZ" vs "HERNÁNDEZ
    HERNÁNDEZ") o s'oblida l'espai després de la coma ("GARCIA ALARCÓN,RICARDO"),
    així que casar per nom sencer normalitzat falla i afegiria duplicats. El 1r
    cognom + inicial + club és estable entre les dues fonts.

    Des del web nou (agost de 2026) el viu ja no porta el club de ningú. Qui
    compara ha de passar `club=""` als dos costats quan el viu no en té: si no,
    cap clau no casaria i els setze caps de sèrie s'afegirien per duplicat."""
    import re
    import unicodedata

    def _strip(s: str) -> str:
        return "".join(
            c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn"
        ).upper()

    parts = (name or "").split(",")
    surnames = _strip(parts[0]).split()
    given = _strip(parts[1]).strip() if len(parts) > 1 else ""
    surname1 = re.sub(r"[^A-Z]", "", surnames[0]) if surnames else ""
    given_initial = given[0] if given else ""
    club_key = re.sub(r"[^A-Z0-9]", "", _strip(club))
    return (club_key, surname1, given_initial)


def _complete_first_ko_reservats(state, proj_phases: list[dict]) -> int:
    """Completa els RESERVATS del primer KO de l'estat en viu amb els que la
    projecció (RÀNQUING INICIAL) coneix però la FCB encara no ha llistat al grup
    "RESERVATS" en directe. Muta `state` in-place; retorna quants n'ha afegit.

    Cas real: a l'inici d'un open la llista "RESERVATS" del web sovint va per
    darrere del quadre (p.ex. 15 dels 16 caps de sèrie), de manera que als setzens
    en falta un. La projecció els té tots (`source='reservat'` a la fase KO), així
    que hi afegim els que hi manquen (casant per `_reservat_match_key`)."""
    import re

    from fcb_opens.scraper.open_live import GroupStanding, augment_state_reservats

    proj_reservats = [
        p
        for ph in proj_phases
        if ph.get("kind") == "ko"
        for p in ph.get("provisional_players", [])
        if p.get("source") == "reservat"
    ]
    if not proj_reservats:
        return 0
    # Si el viu ve sense clubs (el portal nou no els publica), es compara sense
    # club a tots dos costats.
    sense_club = any(not s.club for s in state.reservats)
    have = {
        _reservat_match_key(s.player_name, "" if sense_club else s.club) for s in state.reservats
    }
    extra: list[GroupStanding] = []
    for p in proj_reservats:
        key = _reservat_match_key(p.get("name") or "", "" if sense_club else p.get("club") or "")
        if key in have:
            continue
        have.add(key)
        # Normalitza l'espai després de la coma perquè casi amb el `seeding`
        # (rànquing d'Opens) i el reservat quedi ben ordenat entre els caps de sèrie.
        nom = re.sub(r",\s*", ", ", p.get("name") or "")
        extra.append(
            GroupStanding(
                player_name=nom,
                club=p.get("club") or "",
                punts=0,
                mitjana=0.0,
            )
        )
    augment_state_reservats(state, extra)
    return len(extra)


def _seed_first_ko_by_projection(state, proj_phases: list[dict]) -> bool:
    """Sembra els 16 caps de sèrie del primer KO per l'ordre del RÀNQUING INICIAL
    (Posició 1..16 del PDF), no pel rànquing d'Opens VIGENT. Muta `state` in-place;
    retorna si ha reordenat.

    Per què: el sorteig del primer KO empara els caps de sèrie 1..16 amb els pitjors
    classificats (piràmide 1-N). L'ordre dels caps de sèrie és el que la FEDERACIÓ va
    fixar en publicar el RÀNQUING INICIAL d'AQUEST open (columna Posició), no el
    rànquing d'Opens d'ara: entre la publicació i les eliminatòries s'hi juguen més
    opens i el rànquing viu deriva (p.ex. a Mataró, Jiménez Vasco és Posició 5 però ja
    ha caigut al 8 del rànquing viu). La projecció ja porta els reservats en ordre de
    Posició; en derivem una sembra pròpia i recalculem el pool del primer KO.
    """
    from fcb_opens.scraper.open_live import (
        _attach_ko_provisional_players,
        _norm_name,
    )

    proj_reservats = [
        p
        for ph in proj_phases
        if ph.get("kind") == "ko"
        for p in ph.get("provisional_players", [])
        if p.get("source") == "reservat"
    ]
    if not proj_reservats:
        return False
    # Posició (1..16) per cap de sèrie, casada de forma robusta amb el viu.
    # Sense clubs al viu (portal nou), es compara sense club a tots dos costats.
    sense_club = any(not s.club for s in state.reservats)
    pos_by_key: dict[tuple[str, str, str], int] = {}
    for idx, p in enumerate(proj_reservats, 1):
        pos_by_key.setdefault(
            _reservat_match_key(p.get("name") or "", "" if sense_club else p.get("club") or ""),
            idx,
        )
    seeding = dict(state.seeding or {})  # rànquing viu com a fallback
    reseeded = False
    for s in state.reservats:
        pos = pos_by_key.get(_reservat_match_key(s.player_name, "" if sense_club else s.club))
        if pos is not None:
            seeding[_norm_name(s.player_name)] = pos
            reseeded = True
    if not reseeded:
        return False
    state.seeding = seeding
    state.phases = _attach_ko_provisional_players(state.phases, state.reservats, seeding)
    return True


def _add_best_seconds_to_qualifiers(state, best_seconds_by_code: dict[str, int]) -> bool:
    """Afegeix els millors 2ns als classificats provisionals de cada fase de grups.
    Muta `state` in-place; retorna si ha canviat res.

    `fetch_live_state` només hi posa els 2ns quan ja surten al sorteig de la ronda
    següent. Fins llavors el llistat es quedava amb els 1rs, encara que el
    reglament ja digués que en passa un 2n: a Sant Adrià, la pre-pre-prèvia.
    Com els 1rs, es comparen els 2ns dels grups que ja han començat; mentre la
    fase no s'acaba, el millor 2n és provisional i pot canviar.
    """
    from dataclasses import replace

    from fcb_opens.next_round import RoundWinner, rank_winners
    from fcb_opens.scraper.open_live import (
        ProvisionalQualifier,
        _group_series_by_player,
        _group_sm_by_player,
        _is_regular_group,
        _norm_name,
    )

    changed = False
    new_phases = []
    for ph in state.phases:
        n = best_seconds_by_code.get(_phase_code(ph.ref.label, ph.ref.kind), 0)
        if ph.ref.kind != "group" or n <= 0:
            new_phases.append(ph)
            continue
        already = {_norm_name(q.player_name) for q in ph.provisional_qualifiers}
        if sum(q.position_in_group > 1 for q in ph.provisional_qualifiers) >= n:
            new_phases.append(ph)
            continue
        candidates = []
        for g in ph.groups:
            if not _is_regular_group(g.label) or len(g.standings) < 2:
                continue
            if not any(m.is_played for m in g.matches):
                continue
            sec = g.standings[1]
            candidates.append(
                RoundWinner(
                    player_name=sec.player_name,
                    club=sec.club,
                    group_label=g.label,
                    punts=sec.punts,
                    mitjana=sec.mitjana,
                    serie_major=_group_sm_by_player(g).get(sec.player_name, 0),
                    series=_group_series_by_player(g).get(sec.player_name, ()),
                )
            )
        seconds = rank_winners(candidates)[:n]
        extra = tuple(
            ProvisionalQualifier(
                group_label=w.group_label,
                position_in_group=2,
                player_name=w.player_name,
                club=w.club,
                punts=w.punts,
                mitjana=w.mitjana,
                serie_major=w.serie_major,
                series=w.series,
            )
            for w in seconds
            if _norm_name(w.player_name) not in already
        )
        if extra:
            changed = True
            ph = replace(ph, provisional_qualifiers=ph.provisional_qualifiers + extra)
        new_phases.append(ph)
    if changed:
        state.phases = new_phases
    return changed


def _afegeix_segons_de_la_previa(state) -> bool:
    """Els millors 2ns de la prèvia, als opens on en passen (`segons_previa`).

    Entren als classificats i també al quadre provisional del primer KO, que surt
    dels classificats de la prèvia. Muta `state`; retorna si ha canviat res."""
    from fcb_opens.scraper.open_live import _attach_ko_provisional_players

    if not state.segons_previa:
        return False
    if not _add_best_seconds_to_qualifiers(state, {"P": state.segons_previa}):
        return False
    state.phases = _attach_ko_provisional_players(state.phases, state.reservats, state.seeding)
    return True


def _seed_unplayed_groups_by_ranking_inicial(state, ranking_inicial: list[dict]) -> bool:
    """Reordena els grups encara no jugats per la Posició del RÀNQUING INICIAL.
    Muta `state` in-place; retorna si ha canviat res.

    `fetch_live_state` ja els ordena pel rànquing d'Opens, però els jugadors sense
    punts d'Opens (tota la pre-pre-prèvia, sovint) hi queden amb l'ordre de la taula
    de la federació, que a 0 punts és arbitrari: a Sant Adrià posava Lozano (96) per
    davant d'Ametller (95). El rànquing inicial ordena tots els inscrits.
    """
    import unicodedata

    from fcb_opens.scraper.open_live import (
        PhaseDetail,
        _norm_name,
        _phase_player_names,
        _seed_unplayed_groups,
    )

    def _key(name: str) -> str:
        sense = "".join(
            c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c)
        )
        return _norm_name(sense)

    pos_by_key = {
        _key(r["player_name"]): r["posicio"]
        for r in ranking_inicial
        if r.get("player_name") and r.get("posicio")
    }
    if not pos_by_key:
        return False
    rank: dict[str, int] = {}
    for ph in state.phases:
        for g in ph.groups:
            for s in g.standings:
                pos = pos_by_key.get(_key(s.player_name))
                if pos is not None:
                    rank[_norm_name(s.player_name)] = pos

    changed = False
    earlier: frozenset[str] = frozenset()
    new_phases = []
    for ph in state.phases:
        if ph.ref.kind == "group":
            groups = _seed_unplayed_groups(ph.groups, earlier, rank)
            if groups != ph.groups:
                changed = True
                ph = PhaseDetail(
                    ref=ph.ref,
                    groups=groups,
                    ko_matches=ph.ko_matches,
                    provisional_qualifiers=ph.provisional_qualifiers,
                    provisional_matches=ph.provisional_matches,
                    provisional_players=ph.provisional_players,
                )
        earlier = earlier | _phase_player_names(ph)
        new_phases.append(ph)
    if changed:
        state.phases = new_phases
    return changed


def _enrich_live_payload(
    payload: dict, sb, open_name: str = "", division_id: int | None = None
) -> None:
    """Enriqueix el payload en viu (in-place):
    - PJ/caramboles/entrades per jugador a cada classificació i classificat,
      calculats des de les partides JUGADES del grup (l'HTML de la FCB només
      dóna jugador/club/punts/mitjana).
    - `player_ids`: mapa nom→fcb_id (taula `players` de Supabase) perquè el web
      pugui enllaçar cada jugador a la seva fitxa.
    """
    import re

    # 1) Agregats PJ/C/E per (grup, jugador) des de les partides jugades.
    for ph in payload.get("phases", []):
        agg_by_group: dict[str, dict[str, list[int]]] = {}
        for g in ph.get("groups", []):
            agg: dict[str, list[int]] = {}
            for m in g.get("matches", []):
                if not m.get("is_played"):
                    continue
                ent = int(m.get("entrades") or 0)
                for name, car in (
                    (m.get("player_a"), m.get("caramboles_a")),
                    (m.get("player_b"), m.get("caramboles_b")),
                ):
                    if not name:
                        continue
                    x = agg.setdefault(name, [0, 0, 0])
                    x[0] += 1
                    x[1] += int(car or 0)
                    x[2] += ent
            agg_by_group[g.get("label", "")] = agg
            for s in g.get("standings", []):
                pj, c, en = agg.get(s["player_name"], [0, 0, 0])
                s["pj"], s["caramboles"], s["entrades"] = pj, c, en
        for q in ph.get("provisional_qualifiers", []):
            pj, c, en = agg_by_group.get(q.get("group_label", ""), {}).get(
                q.get("player_name", ""), [0, 0, 0]
            )
            q["pj"], q["caramboles"], q["entrades"] = pj, c, en

    # 2) Resolució nom→fcb_id (exacte o variant amb coma normalitzada; només quan
    #    el match és únic, per no enllaçar homònims). Mirall de
    #    DataSource.resolve_player_fcb_ids, però contra Supabase.
    names: set[str] = set()
    for ph in payload.get("phases", []):
        for g in ph.get("groups", []):
            for s in g.get("standings", []):
                names.add(s["player_name"])
            for m in g.get("matches", []):
                names.add(m.get("player_a") or "")
                names.add(m.get("player_b") or "")
        for m in ph.get("ko_matches", []):
            names.add(m.get("player_a") or "")
            names.add(m.get("player_b") or "")
        for q in ph.get("provisional_qualifiers", []):
            names.add(q.get("player_name") or "")
        # Caps de sèrie reservats i emparellaments calculats del KO: també han de
        # resoldre l'fcb_id (si no, un reservat que encara no juga cap grup —p.ex.
        # el cap de sèrie nº1— es queda sense enllaç ni rànquing 3B → banda 181+).
        for p in ph.get("provisional_players", []):
            names.add(p.get("name") or "")
        for m in ph.get("provisional_matches", []):
            names.add(m.get("player_a") or "")
            names.add(m.get("player_b") or "")
    # Files de la classificació (inclou els que encara juguen, com els reservats).
    for row in payload.get("classification", []):
        names.add(row.get("player_name") or "")
    names.discard("")
    if not names:
        payload["player_ids"] = {}
        return

    norm = {n: re.sub(r",\s*", ", ", n) for n in names}
    variants = sorted(set(names) | set(norm.values()))
    by_nom: dict[str, list[str]] = {}
    for i in range(0, len(variants), 80):
        chunk = variants[i : i + 80]
        try:
            res = sb.table("players").select("nom,fcb_id").in_("nom", chunk).execute()
        except Exception:
            continue
        for r in res.data or []:
            by_nom.setdefault(r["nom"], []).append(r["fcb_id"])
    player_ids: dict[str, str] = {}
    for n in names:
        ids = by_nom.get(n) or by_nom.get(norm[n])
        if ids and len(ids) == 1:
            player_ids[n] = ids[0]

    # Fallback SENSE accents per als noms que no han casat exacte: els noms que
    # venen del PDF (RÀNQUING INICIAL → caps de sèrie reservats, fases projectades)
    # de vegades escriuen l'accent diferent de la taska `players` (cas real:
    # "GARCIA ALARCÓN" al PDF vs "GARCÍA ALARCÓN" a players → el nº4 del rànquing 3B
    # queia a la banda "181+"). Es casa per nom normalitzat (sense accents, majúscules,
    # espai després de la coma) i NOMÉS quan el match és únic (no enllaça homònims).
    unresolved = [n for n in names if n not in player_ids]
    if unresolved:
        # Desplega també les abreviatures del PDF: «HERNÁNDEZ HDEZ, FRANCESC» és
        # «HERNÁNDEZ HERNÁNDEZ, FRANCESC». Sense això el cap de sèrie es quedava
        # sense fitxa i el rànquing calculat no li comptava l'open en curs.
        from fcb_opens.player_matching import normalize_for_matching

        def _key(s: str) -> str:
            return normalize_for_matching(s or "")

        by_key: dict[str, set[str]] = {}
        try:
            allp = sb.table("players").select("nom,fcb_id").execute().data or []
        except Exception:
            allp = []
        for r in allp:
            by_key.setdefault(_key(r["nom"]), set()).add(r["fcb_id"])
        for n in unresolved:
            ids = by_key.get(_key(n))
            if ids and len(ids) == 1:
                player_ids[n] = next(iter(ids))

    payload["player_ids"] = player_ids

    # 3) Rànquing de TRES BANDES (modalitat_codi=1, seqüència vigent) per jugador,
    #    i premis especials de la classificació de l'open:
    #      · "millor classificat d'entre els del rànquing 3B 61-180"
    #      · "millor classificat d'entre els del 181 fins al final (i no rankejats)"
    #    Cada fila de la classificació rep `rank3b` (per mostrar-lo) i la fila
    #    guanyadora de cada banda rep `prize`. NOMÉS per a opens de TRES BANDES:
    #    els premis per banda de rànquing i el rànquing 3B no apliquen a la resta de
    #    modalitats (quadre, banda, lliure).
    _nm = (open_name or payload.get("name") or "").upper()
    is_3b = "TRES BANDES" in _nm or "3 BANDES" in _nm or "3B" in _nm
    classification = payload.get("classification") or []
    if classification and is_3b:
        # Rànquing 3B per als premis: el FIXAT per a aquest open (vigent en el
        # moment de la convocatòria) o, si no n'hi ha cap, el darrer publicat.
        pinned = _load_prize_pins().get(division_id) if division_id is not None else None
        used_seq = pinned if pinned is not None else _latest_3b_num_seq(sb)
        if used_seq is not None:
            # El web hi ancora el selector de premis (mostra el mes correcte).
            payload["prize_num_seq"] = used_seq
        rank3b = _ranking_3b_by_fcb_id(sb, used_seq)
        definitiva = _definitiva_3b_by_fcb_id(sb, used_seq)
        _assigna_premis_per_banda(classification, player_ids, rank3b, definitiva)


def _assigna_premis_per_banda(
    classification: list[dict],
    player_ids: dict[str, str],
    rank3b: dict[str, int],
    definitiva: dict[str, bool],
) -> None:
    """Posa `rank3b` a cada fila i `prize` als guanyadors de «Millor 61-180» i
    «Millor 181+».

    Reglament d'Opens, Art. XIX.10: qui té caràcter de rànquing provisional no té
    dret a cap dels dos premis. Si `definitiva` no diu res d'un jugador (columna
    encara no publicada o sense entrada), no s'exclou: comportament d'abans.
    Els sense posició (`pos3b` None) que són definitius es queden a «181+».
    """
    best_a: tuple[int, dict] | None = None  # banda 61-180
    best_b: tuple[int, dict] | None = None  # banda 181+ / no rankejat
    for row in classification:
        fid = player_ids.get(row.get("player_name", ""))
        pos3b = rank3b.get(fid) if fid else None
        if pos3b is not None:
            row["rank3b"] = pos3b
        op = row.get("position")
        if not isinstance(op, int):
            continue
        if fid and definitiva.get(fid) is False:
            continue
        if pos3b is not None and 61 <= pos3b <= 180:
            if best_a is None or op < best_a[0]:
                best_a = (op, row)
        elif (pos3b is None or pos3b >= 181) and (best_b is None or op < best_b[0]):
            best_b = (op, row)
    if best_a is not None:
        best_a[1]["prize"] = "Millor 61-180"
    if best_b is not None:
        best_b[1]["prize"] = "Millor 181+"


def _definitiva_3b_by_fcb_id(sb, num_seq: int | None) -> dict[str, bool]:
    """{player_fcb_id: definitiva} del rànquing 3B. Buit si la columna encara no
    és al núvol (migració 0047) o no hi ha seqüència."""
    if num_seq is None:
        return {}
    try:
        res = (
            sb.table("ranking_entries")
            .select("player_fcb_id,definitiva")
            .eq("modalitat_codi", 1)
            .eq("num_seq", num_seq)
            .execute()
        )
    except Exception:
        return {}
    return {
        r["player_fcb_id"]: r["definitiva"]
        for r in res.data or []
        if r.get("player_fcb_id") and isinstance(r.get("definitiva"), bool)
    }


def _latest_3b_num_seq(sb) -> int | None:
    """num_seq més alt del rànquing de TRES BANDES (modalitat_codi=1)."""
    try:
        r = (
            sb.table("rankings")
            .select("num_seq")
            .eq("modalitat_codi", 1)
            .order("num_seq", desc=True)
            .limit(1)
            .execute()
        )
        return int(r.data[0]["num_seq"]) if r.data else None
    except Exception:
        return None


def _ranking_3b_by_fcb_id(sb, num_seq: int | None = None) -> dict[str, int]:
    """{player_fcb_id: posicio} del rànquing de TRES BANDES (modalitat_codi=1) per a
    la seqüència `num_seq` indicada; si és None, la vigent (num_seq més alt). Font
    dels premis especials per banda de rànquing dels opens."""
    try:
        if num_seq is None:
            num_seq = _latest_3b_num_seq(sb)
        if num_seq is None:
            return {}
        out: dict[str, int] = {}
        res = (
            sb.table("ranking_entries")
            .select("player_fcb_id,posicio")
            .eq("modalitat_codi", 1)
            .eq("num_seq", num_seq)
            .execute()
        )
        for r in res.data or []:
            if r.get("player_fcb_id") and r.get("posicio") is not None:
                out[r["player_fcb_id"]] = int(r["posicio"])
        return out
    except Exception:
        return {}


# --- Pin del rànquing 3B per als premis, per open (divisió) ------------------
# El premi per banda s'ha de calcular amb el rànquing 3B vigent EN EL MOMENT DE
# LA CONVOCATÒRIA, que sovint NO és el darrer publicat. Es desa per
# `fcb_division_id` en un JSON local (només cal a la màquina que publica). Sense
# pin → darrer rànquing (comportament anterior).


def _prize_pin_path() -> Path:
    return PROJECT_ROOT / "data" / "open_prize_ranking.json"


def _load_prize_pins() -> dict[int, int]:
    import json

    p = _prize_pin_path()
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {int(k): int(v) for k, v in raw.items()}
    except Exception:
        return {}


def set_open_prize_num_seq(division_id: int, num_seq: int | None) -> None:
    """Fixa (o esborra, amb num_seq=None) el rànquing 3B (num_seq) per als premis
    d'un open. La propera publicació (`publish-live-opens`) hi aplicarà aquest
    rànquing en comptes del darrer."""
    import json

    pins = _load_prize_pins()
    if num_seq is None:
        pins.pop(division_id, None)
    else:
        pins[division_id] = int(num_seq)
    p = _prize_pin_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({str(k): v for k, v in sorted(pins.items())}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


#: Dies que un open segueix «en directe» després de la seva última fase si la
#: federació no en crea la classificació final. Al web nou un open es tanca quan
#: ella la crea, i n'hi ha que no la crea mai (Mataró, juliol de 2026).
DIES_DE_GRACIA_OPEN = 3


def _open_caducat(state, avui) -> bool:
    """Si l'última fase de l'open és de fa més de `DIES_DE_GRACIA_OPEN` dies."""
    from datetime import date

    if not state.last_date:
        return False
    try:
        ultima = date.fromisoformat(state.last_date)
    except ValueError:
        return False
    return (avui - ultima).days > DIES_DE_GRACIA_OPEN


def hi_ha_partida_prevista(payloads: list[dict], ara=None) -> bool:
    """Si alguna partida dels opens en directe es pot estar jugant ara o és a punt de
    començar. El bucle del cap de setmana ho fa servir per espaiar les passades quan
    no n'hi ha cap (de nit, entre torns): fins al novembre de 2026 llegia la
    federació cada dos minuts tot el dia.

    És conservadora, perquè el PDF d'horaris no sempre es compleix: diu que sí si un
    grup per acabar té una partida avui entre mitja hora abans i quatre hores després
    de l'hora del PDF, si un grup per acabar no té horari, si hi ha alguna
    eliminatòria pendent, o si toca una ronda que encara no té emparellaments.

    Eren dues hores fins al 28/12/2026: a Llinars les partides de les 19:00 encara es
    jugaven passades les 21:00, i el seguiment ja només mirava cada deu minuts."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    ara = (ara or datetime.now(UTC)).astimezone(ZoneInfo("Europe/Madrid"))
    avui = ara.date().isoformat()

    def a_la_vora(hora) -> bool:
        try:
            h, mi = (int(x) for x in str(hora or "").split(":"))
        except ValueError:
            return True
        inici = ara.replace(hour=h, minute=mi, second=0, microsecond=0)
        return inici - timedelta(minutes=30) <= ara <= inici + timedelta(hours=4)

    for payload in payloads:
        for fase in payload.get("phases") or []:
            if any(not _decidida_payload(m) for m in fase.get("ko_matches") or []):
                return True
            if not fase.get("ko_matches") and any(
                c.get("date") == avui and a_la_vora(c.get("time")) for c in fase.get("horari") or []
            ):
                return True
            for g in fase.get("groups") or []:
                total = g.get("n_matches_total") or 0
                if total and (g.get("n_matches_played") or 0) >= total:
                    continue
                horari = g.get("schedule")
                if not horari:
                    return True
                if horari.get("date") != avui:
                    continue
                if any(a_la_vora(m.get("time")) for m in horari.get("matches") or []):
                    return True
    return False


def hi_ha_competicio_avui(payloads: list[dict], avui: str) -> bool:
    """Si algun open en directe té partides avui (data ISO de Madrid).

    Decideix si el bucle en directe s'ha de llançar entre setmana: fins al
    desembre de 2026 només corria dissabte i diumenge, i els setzens de Sant
    Adrià (dimarts 8/12) no es van seguir. Mira el dia de cada grup per acabar i
    el de cada partida o ronda K.O. pendent (`schedule`, des dels PDFs d'horaris).
    Una ronda K.O. activa amb partides pendents i sense dia també compta."""
    for payload in payloads:
        for fase in payload.get("phases") or []:
            pendents = [m for m in fase.get("ko_matches") or [] if not _decidida_payload(m)]
            pendents += list(fase.get("provisional_matches") or [])
            for m in pendents:
                dia = (m.get("schedule") or {}).get("date") or fase.get("date")
                if dia == avui or (not dia and fase.get("is_active")):
                    return True
            # Una ronda que encara no té emparellaments: el dia surt de l'horari.
            acabada = fase.get("ko_matches") and not pendents
            if not acabada and any(c.get("date") == avui for c in fase.get("horari") or []):
                return True
            for g in fase.get("groups") or []:
                total = g.get("n_matches_total") or 0
                if total and (g.get("n_matches_played") or 0) >= total:
                    continue
                if (g.get("schedule") or {}).get("date") == avui:
                    return True
    return False


def competicio_avui() -> bool:
    """`hi_ha_competicio_avui` sobre el que hi ha ara a `open_live`."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    avui = datetime.now(ZoneInfo("Europe/Madrid")).date().isoformat()
    files = get_client().table("open_live").select("payload_json").execute().data or []
    payloads = [f.get("payload_json") or {} for f in files]
    return hi_ha_competicio_avui([p for p in payloads if isinstance(p, dict)], avui)


def _decidida_payload(m: dict) -> bool:
    return bool(m.get("is_played")) or (m.get("punts_a") or 0) + (m.get("punts_b") or 0) > 0


def publish_live_opens(
    on_progress: Progress | None = None,
    *,
    force: bool = True,
    dry_run: bool = False,
    include_closed: bool = False,
    max_opens: int | None = None,
    marca_net: Path | None = None,
) -> dict[str, int]:
    """Bolca l'estat en viu de TOTS els Opens en curs a `fcbillar.open_live`.

    Inclou totes les modalitats (Tres Bandes, Quadre, Banda, Lliure); només
    s'exclouen els Opens femenins (format diferent) i els ja tancats. Idempotent:
    upsert per `fcb_division_id` i esborrat de les files d'Opens que ja no
    estiguin en curs.

    Retorna comptadors {live_opens, removed, superseded, sense_fases, errors,
    errors_estructura}. `errors_estructura` (inclòs dins d'`errors`) compta les
    pàgines que no tenen la forma esperada: és el senyal que la federació ha
    canviat el web, i qui crida ha de fallar fort. De l'agost a l'octubre de
    2026 aquesta funció va dir «live_opens=0, errors=0» cada cap de setmana amb
    el lector trencat, perquè un open del qual no es treia cap fase se saltava
    sense dir res.

    `dry_run` ho llegeix i ho calcula tot sense escriure ni esborrar res al
    núvol. `include_closed` hi posa també els opens ja tancats: és per provar el
    lector contra un open acabat quan no n'hi ha cap en joc, i només té sentit
    amb `dry_run`. `max_opens` atura la passada quan ja se n'han llegit tants amb
    fases (el llistat va del més nou al més vell): la prova de cada nit en té
    prou amb un.

    `marca_net` és un fitxer que diu «a la passada anterior no hi havia res en
    directe i el núvol ja en va quedar net». Si hi és i ara tampoc no hi ha res
    a publicar ni a conservar, la passada no toca Neon: el bucle del cap de
    setmana corre cada dos minuts durant quinze hores, i fins a l'octubre de
    2026 cada volta despertava el còmput encara que no hi hagués cap open en
    joc, que és la majoria de caps de setmana. Sense la marca (la primera volta
    de cada execució) es fa la neteja sencera, i la marca es posa o es treu
    segons el resultat. Pel mateix motiu el rànquing d'Opens i les files ja
    publicades es llegeixen només quan hi ha un open per llegir.
    """
    from datetime import datetime

    from fcb_opens.scraper.open_live import (
        EstructuraInesperada,
        fetch_has_final_classification,
        fetch_individuals_llistat,
        fetch_live_state,
    )
    from fcb_opens.snapshot_live import _state_payload, opens_ranking_by_name

    prog: Progress = on_progress or (lambda level, msg: None)
    sb = get_client()
    fetched_at = datetime.now(UTC).isoformat()
    cache: dict[str, object] = {}

    def rank_by_name() -> dict[str, int]:
        # Ordre de sorteig dels grups encara no jugats = ordre del rànquing d'Opens
        # (`get_client()` ja està lligat a l'esquema `fcbillar`, on viu `open_ranking`).
        if "rank" not in cache:
            cache["rank"] = opens_ranking_by_name(sb)
        return cache["rank"]  # type: ignore[return-value]

    def live_rows() -> list[dict]:
        # Fonts per fondre les fases PROJECTADES (encara no penjades al web per la
        # FCB) amb les reals: la projecció desada (id negatiu) i, si ja s'ha plegat i
        # esborrat, el payload REAL previ (que les arrossega). Vegeu
        # `_merge_projected_phases`.
        if "live" not in cache:
            try:
                cache["live"] = (
                    sb.table("open_live")
                    .select("fcb_division_id,name,modality,payload_json")
                    .execute()
                    .data
                    or []
                )
            except Exception:
                cache["live"] = []
        return cache["live"]  # type: ignore[return-value]

    try:
        entries = fetch_individuals_llistat(force=force)
    except Exception as exc:
        prog("warn", f"no s'ha pogut llegir el llistat d'individuals: {exc}")
        return {
            "live_opens": 0,
            "removed": 0,
            "superseded": 0,
            "sense_fases": 0,
            "partida_prevista": 1,
            "errors": 1,
            "errors_estructura": int(isinstance(exc, EstructuraInesperada)),
        }

    rows: list[dict] = []
    active_ids: list[int] = []
    # Opens que no s'han pogut llegir. No s'han de retirar: «no l'he pogut
    # llegir» no vol dir «s'ha acabat», i una pàgina que falla un cop no ha de
    # fer desaparèixer l'open de l'aplicació fins a la tanda següent.
    keep_ids: list[int] = []
    errors = 0
    errors_estructura = 0
    sense_fases = 0
    avui = datetime.now(UTC).date()

    def _error(e, exc: Exception, que: str) -> None:
        nonlocal errors, errors_estructura
        errors += 1
        if isinstance(exc, EstructuraInesperada):
            errors_estructura += 1
            prog(
                "warn",
                f"#{e.division_id} {e.name}: {que}: LA PÀGINA NO TÉ LA FORMA ESPERADA "
                f"({exc}). La federació pot haver canviat el web.",
            )
        else:
            prog("warn", f"#{e.division_id} {e.name}: {que}: {exc}")

    for e in entries:
        if max_opens is not None and len(rows) >= max_opens:
            break
        name_upper = e.name.upper()
        if "OPEN" not in name_upper:
            continue
        if "FEMENI" in name_upper:
            # Els Opens femenins tenen un format propi que no seguim en directe.
            continue
        # Saltar els ja tancats (classificació final publicada): aquests
        # pertanyen a l'històric, no al directe. Si no es pot saber, es compta
        # l'error i es continua com si fos viu: abans s'empassava en silenci.
        try:
            tancat = fetch_has_final_classification(e.division_id, force=force)
        except Exception as exc:
            _error(e, exc, "no s'ha pogut saber si ja té classificació final")
            tancat = False
        if tancat and not include_closed:
            continue
        try:
            state = fetch_live_state(e.division_id, force=force, rank_by_name=rank_by_name())
        except Exception as exc:
            _error(e, exc, "no s'ha pogut llegir l'estat en viu")
            keep_ids.append(e.division_id)
            continue
        # Sense fases publicades encara (sorteig no penjat): res a mostrar. La
        # pàgina de fases s'ha llegit bé i és buida de debò —si no tingués la
        # forma esperada hauria saltat `EstructuraInesperada` més amunt—, però
        # si el llistat ja el dona per actiu es diu, que no passi per alt.
        if not state.phases:
            if e.estat.strip().upper() == "ACTIVA":
                sense_fases += 1
                prog(
                    "warn",
                    f"#{e.division_id} {e.name}: el llistat el dona per «Activa» i "
                    f"encara no té cap fase publicada",
                )
            continue
        # La federació no sempre crea la classificació final. Sense això, un
        # open acabat es quedaria «en directe» mentre fos al llistat —i amb ell
        # la reingesta de cada hora del cap de setmana, que mira aquesta taula.
        if not include_closed and _open_caducat(state, avui):
            prog(
                "ok",
                f"#{e.division_id} {state.structure.name}: última fase el {state.last_date} "
                f"i sense classificació final; ja no es dona per en directe",
            )
            continue

        # AUTO-construeix la projecció (RÀNQUING INICIAL + HORARIS), amb la RONDA
        # SEGÜENT resolta pels guanyadors SEGURS vius (punts→mitjana→SM). Serveix per:
        #  (a) COMPLETAR els RESERVATS del primer KO que la FCB encara no ha llistat;
        #  (b) COMPLETAR els grups reals incomplets — el 3r que la FCB encara no ha
        #      col·locat (guanyador de la ronda inferior); i
        #  (c) FONDRE les fases que la FCB encara no ha publicat.
        # Es re-fa a cada publicació (barat: PDFs en cau) perquè es re-resolgui a
        # mesura que es tanquen grups. Fallbacks (desada / prèvia) només per fondre.
        auto = _autobuild_projection_payload(
            e.division_id,
            state.structure.name,
            fetched_at,
            live_phases=state.phases,
            force=force,
        )
        auto_phases = (auto or {}).get("phases")
        # (a) Completa els caps de sèrie RESERVATS del primer KO ABANS de serialitzar,
        # perquè tant els "classificats per a la ronda" com la classificació provisional
        # comptin els 16 (i no els 15 que la FCB de vegades té llistats al principi).
        if auto_phases:
            _complete_first_ko_reservats(state, auto_phases)
            # (a-bis) Sembra els caps de sèrie del primer KO per la Posició del
            # RÀNQUING INICIAL (l'ordre oficial d'aquest open), no pel rànquing
            # d'Opens vigent (que ja ha derivat des del sorteig).
            _seed_first_ko_by_projection(state, auto_phases)
        if auto and auto.get("ranking_inicial"):
            _seed_unplayed_groups_by_ranking_inicial(state, auto["ranking_inicial"])
        if auto and auto.get("best_seconds"):
            _add_best_seconds_to_qualifiers(state, auto["best_seconds"])
        _afegeix_segons_de_la_previa(state)
        docs_ko = None
        if any(ph.ref.kind == "ko" for ph in state.phases):
            docs_ko = _documents_fase_final(e.division_id, state.structure.name, force=force)
            _aplica_quadre_oficial(state, docs_ko[1])

        payload = _state_payload(state, fetched_at)
        _enrich_live_payload(payload, sb, open_name=state.structure.name, division_id=e.division_id)
        modality = _open_modality(state.structure.name)

        # Dia/billar/hores a cada grup de l'open EN CURS (grups reals), des del PDF
        # HORARIS de la federació (l'HTML en directe no els porta).
        _attach_schedules(
            payload["phases"],
            _open_schedule_by_group(e.division_id, state.structure.name, force=force),
        )
        # El dia que el portal dona a cada grup («Data partits») viatja al
        # payload com a `date`, però NO se'n fa un `schedule`: és el dia que
        # comença la fase, no el del grup. A l'Open Lliure del Punt d'Atac deia
        # 29 d'agost per a tres grups que el PDF d'horaris posava el 30.

        if auto_phases:
            _enrich_real_groups_with_projection(payload["phases"], auto_phases)
            payload["phases"] = _merge_projected_phases(payload["phases"], auto_phases)
            _omple_ko_projectat(payload["phases"])
            if auto.get("ranking_inicial"):
                payload["ranking_inicial"] = auto["ranking_inicial"]
        else:
            proj_full = [r for r in live_rows() if (r.get("fcb_division_id") or 0) < 0]
            template = _matching_projection_payload(state.structure.name, modality, proj_full)
            template_phases = (template or {}).get("phases")
            if not template_phases:
                prev_real = next(
                    (
                        r.get("payload_json")
                        for r in live_rows()
                        if r.get("fcb_division_id") == e.division_id
                    ),
                    None,
                )
                prev_phases = (prev_real or {}).get("phases") or []
                if any(p.get("projected") for p in prev_phases):
                    template_phases = prev_phases
            if template_phases:
                payload["phases"] = _merge_projected_phases(payload["phases"], template_phases)
                _omple_ko_projectat(payload["phases"])
        # Les rondes K.O. que la FCB encara no ha llistat, projectades.
        _projecta_rondes_ko(state, payload)
        # Dia, billar i hora de les partides de la Fase Final (vegeu
        # `_horari_fase_final`). Falla amb gràcia: sense PDFs, res.
        if any(ph.get("kind") == "ko" for ph in payload["phases"]):
            _horari_fase_final(
                payload["phases"],
                *(
                    docs_ko
                    or _documents_fase_final(e.division_id, state.structure.name, force=force)
                ),
            )
        rows.append(
            {
                "fcb_division_id": e.division_id,
                "name": state.structure.name,
                "modality": modality,
                "payload_json": payload,
                "captured_at": fetched_at,
                "updated_at": fetched_at,
            }
        )
        active_ids.append(e.division_id)
        n_grups = sum(len(ph.groups) for ph in state.phases)
        n_partides = sum(len(g.matches) for ph in state.phases for g in ph.groups) + sum(
            len(ph.ko_matches) for ph in state.phases
        )
        prog(
            "ok",
            f"#{e.division_id} {state.structure.name} ({len(state.phases)} fases, "
            f"{n_grups} grups, {n_partides} partides)",
        )

    comptadors = {
        "live_opens": len(rows),
        "removed": 0,
        "superseded": 0,
        "sense_fases": sense_fases,
        "errors": errors,
        "errors_estructura": errors_estructura,
        # 1/0: el bucle del workflow espaia la passada següent si és 0.
        "partida_prevista": int(hi_ha_partida_prevista([r["payload_json"] for r in rows])),
    }
    if dry_run:
        prog("ok", f"[dry-run] es publicarien {len(rows)} opens; no s'escriu ni s'esborra res")
        return comptadors

    if not rows and not keep_ids and marca_net is not None and marca_net.exists():
        prog("ok", "cap open en directe, i el núvol ja era net: no es toca Neon")
        return comptadors
    if marca_net is not None:
        marca_net.unlink(missing_ok=True)

    if rows:
        _upsert(sb, "open_live", rows, "fcb_division_id", prog)
        # Avisos push de les partides acabades de nou. Les files ja són aquí: no
        # cal tornar a llegir els payloads de Neon a cada passada de dos minuts.
        try:
            from fcbillar.avisos import avisa_opens

            avisa_opens(sb, rows, prog)
        except Exception as exc:
            prog("warn", f"avisos dels opens NO enviats: {exc}")

    # Treu els Opens REALS que ja no són en curs (acabats o desapareguts del
    # llistat). Només toca ids POSITIUS: les projeccions (id sintètic negatiu,
    # publicades per `project-open-ranking`) es protegeixen amb `.gt(...,0)` i es
    # retiren a part més avall. `not in (active_ids)`; si no n'hi ha cap actiu,
    # usem [-1] (id impossible) perquè el filtre 'not in' no quedi buit.
    removed = 0
    try:
        res = (
            sb.table("open_live")
            .delete(returning=_MINIM)
            .gt("fcb_division_id", 0)
            .not_.in_("fcb_division_id", (active_ids + keep_ids) or [-1])
            .execute()
        )
        removed = len(res.data or [])
        if removed:
            prog("ok", f"open_live: {removed} files retirades (ja no en curs)")
        if not rows and not keep_ids and marca_net is not None:
            marca_net.touch()
    except Exception as exc:
        prog("warn", f"no s'han pogut retirar files antigues: {exc}")

    # Retira les PROJECCIONS (id negatiu) que ja tenen l'open real en curs: quan
    # la federació publica el sorteig, el seguiment real (id positiu) substitueix
    # la projecció (casant pel nom d'open, no per l'id, que la federació assigna
    # de nou cada edició). Sense cap open real no n'hi ha cap a retirar.
    superseded = 0
    if rows:
        try:
            proj_rows = (
                sb.table("open_live")
                .select("fcb_division_id,name,modality")
                .lt("fcb_division_id", 0)
                .execute()
                .data
                or []
            )
            # Cada open REAL actiu, reduït a (tokens de la clau estable, modalitat).
            active = [
                (set(_open_match_key(r["name"]).split()), r.get("modality") or "") for r in rows
            ]
            stale = [
                p["fcb_division_id"] for p in proj_rows if _projection_superseded_by(p, active)
            ]
            if stale:
                sb.table("open_live").delete(returning=_MINIM).in_(
                    "fcb_division_id", stale
                ).execute()
                superseded = len(stale)
                prog(
                    "ok",
                    f"open_live: {superseded} projeccions retirades (sorteig real ja publicat)",
                )
        except Exception as exc:
            prog("warn", f"no s'han pogut retirar projeccions superades: {exc}")

    comptadors["removed"] = removed
    comptadors["superseded"] = superseded
    return comptadors


def _publica_reemplaçant(
    sb,
    taula: str,
    files: list[dict],
    clau: tuple[str, ...],
    ambit: tuple[str, ...],
    prog: Progress,
    ambits: set[tuple] | None = None,
) -> int:
    """Puja `files` i després treu el que ja no hi és, dins del que s'ha publicat.

    Primer escriure i després retirar, i no al revés. Esborrar abans deixa una
    finestra en què la taula és buida, i si la pujada falla -xarxa, una fila
    dolenta, la taula que encara no existeix- s'hi queda: el calendari
    desapareix del web i el que ho diu és un avís que ningú no mira.

    Fent-ho en aquest ordre, una fallada deixa les dades velles al seu lloc.
    Poden quedar-hi files de més fins a la propera publicació, i això es veu i
    es resol tornant a publicar; una taula buida, no.

    `clau` identifica una fila i `ambit` el que es reemplaça: d'una font i una
    temporada, per exemple, se'n treuen les files que ja no surten al PDF, però
    no es toca res de les altres.

    Els àmbits es passen des de fora i no es dedueixen de `files`, perquè un
    àmbit pot quedar-se legítimament sense cap fila —una revisió del PDF que no
    canvia res deixa `calendari_canvis` buit per a aquella font i temporada— i
    deduint-los d'allà aquell àmbit no hi sortiria i les files velles no
    marxarien mai. Amb la llista explícita, un àmbit buit es buida de debò.
    """
    n = _upsert(sb, taula, files, ",".join(clau), prog)
    vius = {tuple(str(f[c]) for c in clau) for f in files}
    fora = 0
    columnes = ",".join(dict.fromkeys(clau + ambit))

    def consulta(valors):
        def fes():
            q = sb.table(taula).select(columnes)
            for camp, valor in zip(ambit, valors, strict=True):
                q = q.eq(camp, valor)
            return q

        return fes

    for valors in ambits if ambits is not None else {tuple(f[c] for c in ambit) for f in files}:
        for fila in _totes_amb(consulta(valors)):
            if tuple(str(fila[c]) for c in clau) in vius:
                continue
            d = sb.table(taula).delete(returning=_MINIM)
            for camp in clau:
                d = d.eq(camp, fila[camp])
            d.execute()
            fora += 1
    if fora:
        prog("ok", f"{taula}: {fora} files retirades (ja no hi són)")
    return n


#: Les taules de la Lliga Nacional, amb la clau de cada fila. L'ordre importa: els
#: encontres van abans que les partides, que hi apunten.
_NACIONAL: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("nacional_classificacio", ("temporada", "divisio", "grup", "jornada", "equip")),
    ("nacional_encontres", ("temporada", "divisio", "grup", "jornada", "ordre")),
    (
        "nacional_partides",
        ("temporada", "divisio", "grup", "jornada", "ordre_encontre", "ordre"),
    ),
    ("nacional_jugadors", ("temporada", "divisio", "jugador", "equip")),
    ("nacional_millors_series", ("temporada", "divisio", "jornada", "ordre")),
    ("nacional_alineacions", ("temporada", "divisio", "equip", "ordre")),
)


def publish_nacional(
    db_path: Path | None = None,
    on_progress: Progress | None = None,
    abans_de: str | None = None,
) -> dict[str, int]:
    """Puja la Lliga Nacional de la RFEB, tal com s'ha llegit dels seus PDF.

    Es reemplaça per temporada i divisió: una jornada que es torna a ingerir amb
    una correcció no ha de deixar files de la versió anterior. Les temporades que
    la base local no té no es toquen, i amb `abans_de` tampoc les que hi són a
    partir d'aquella: la base d'un PC pot tenir la temporada en curs endarrerida.

    Són taules a part i s'hi han de quedar: res d'aquí entra a `games`,
    `pending_games` ni a cap rànquing, i cap fila apunta a `players` o `clubs`.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    sb = get_client()

    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts: dict[str, int] = {}
    for taula, clau in _NACIONAL:
        if taula not in taules:
            prog("warn", f"{taula}: no és a la BD local")
            continue
        files = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM {taula} WHERE ? IS NULL OR temporada < ?", (abans_de, abans_de)
            )
        ]
        if not files:
            # Sense res a la base local no es publica ni es retira: vol dir «no en
            # sé res», no «no n'hi ha cap».
            continue
        ambits = {(f["temporada"], f["divisio"]) for f in files}
        counts[taula] = _publica_reemplaçant(
            sb, taula, files, clau, ("temporada", "divisio"), prog, ambits
        )
    conn.close()
    if not counts:
        prog("warn", "lliga nacional: sense dades locals (executa `fcbillar ingest-nacional`)")
        return counts

    # Els lligams amb la fitxa del cens surten del CSV validat a mà, no de la BBDD.
    from fcbillar.config import PROJECT_ROOT
    from fcbillar.nacional_fitxes import lligams_validats

    lligams = lligams_validats(PROJECT_ROOT / "fonts" / "nacional" / "fitxes.csv")
    if lligams:
        counts["nacional_fitxes"] = _publica_reemplaçant(
            sb,
            "nacional_fitxes",
            [{"jugador": j, "fcb_id": f} for j, f in lligams.items()],
            ("jugador",),
            (),
            prog,
            {()},
        )
    return counts


def publish_umb(db_path: Path | None = None, on_progress: Progress | None = None) -> dict[str, int]:
    """Puja els resultats de la UMB i els lligams validats amb el cens.

    Es reemplaça per prova: una prova que es torna a llegir no deixa files de la
    lectura anterior. Les proves que la base local no té no es toquen.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "umb_esdeveniments" not in taules:
        conn.close()
        prog("warn", "umb: sense dades locals (executa `fcbillar umb-carrega`)")
        return {}
    esdeveniments = [dict(r) for r in conn.execute("SELECT * FROM umb_esdeveniments")]
    dades = {
        t: [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]
        for t in ("umb_jugadors", "umb_classificacions", "umb_partides")
    }
    conn.close()
    if not esdeveniments:
        return {}
    sb = get_client()
    counts = {"umb_esdeveniments": _upsert(sb, "umb_esdeveniments", esdeveniments, "id", prog)}
    ambits = {(e["id"],) for e in esdeveniments}
    claus = {
        "umb_jugadors": ("esdeveniment_id", "nom"),
        "umb_classificacions": ("esdeveniment_id", "posicio", "jugador"),
        "umb_partides": ("esdeveniment_id", "fase", "grup", "ordre"),
    }
    for taula, files in dades.items():
        counts[taula] = _publica_reemplaçant(
            sb, taula, files, claus[taula], ("esdeveniment_id",), prog, ambits
        )

    # Els lligams amb la fitxa del cens surten del CSV validat a mà, no de la BBDD.
    from fcbillar.config import PROJECT_ROOT
    from fcbillar.umb_fitxes import lligams_validats

    lligams = lligams_validats(PROJECT_ROOT / "fonts" / "internacional" / "fitxes.csv")
    if lligams:
        counts["umb_fitxes"] = _publica_reemplaçant(
            sb,
            "umb_fitxes",
            [{"umb_id": u, "fcb_id": f} for u, f in lligams.items()],
            ("umb_id",),
            (),
            prog,
            {()},
        )
    return counts


def publish_calendari(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja el calendari esportiu federatiu (PDF de la RFEB i de la FCB) per a la web.

    Reemplaça per (font, temporada): les federacions van publicant revisions on
    treuen i mouen competicions, i un upsert sol deixaria les baixes penjades. La
    columna `raw` (línies crues del PDF) es queda al PC: només serveix per auditar
    el parser.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "calendari_events" not in taules:
        prog("warn", "calendari: sense dades locals (executa `fcbillar ingest-calendari`)")
        conn.close()
        return {"calendari_events": 0}

    camps = (
        "font,temporada,setmana,disciplina,ambit,grup,tipus,data_inici,data_fi,"
        "titol,seu,dissabte,diumenge,col_span"
    )
    events = [dict(r) for r in conn.execute(f"SELECT {camps} FROM calendari_events")]
    revisions = [
        dict(r)
        for r in conn.execute(
            "SELECT font, temporada, sha256, versio, data_versio, url, n_events, n_canvis, "
            "ingested_at, last_checked_at FROM calendari_versions"
        )
    ]
    canvis = [
        {
            "font": r["font"],
            "temporada": r["temporada"],
            "sha256": r["sha256"],
            "ord": r["ord"],
            "tipus_canvi": r["tipus_canvi"],
            "setmana": r["setmana"],
            "disciplina": r["disciplina"],
            "ambit": r["ambit"],
            "grup": r["grup"],
            "tipus": r["tipus"],
            "abans": r["abans"],
            "despres": r["despres"],
        }
        for r in conn.execute(
            "SELECT v.font, v.temporada, v.sha256, c.tipus_canvi, c.setmana, c.disciplina, "
            "       c.ambit, c.grup, c.tipus, c.abans, c.despres, "
            "       ROW_NUMBER() OVER (PARTITION BY c.versio_id ORDER BY c.setmana, c.disciplina, "
            "                          c.ambit, c.grup, c.tipus) - 1 AS ord "
            "FROM calendari_canvis c JOIN calendari_versions v ON v.id = c.versio_id"
        )
    ]
    # El calendari sencer de cada grup: qui hi ha a cada grup i totes les
    # jornades. És el que permet ensenyar la temporada que comença amb la mateixa
    # forma que una de jugada, mentre la federació no publiqui la competició.
    grups_cal = (
        [
            dict(r)
            for r in conn.execute(
                "SELECT temporada, divisio, grup, jornada, data, local, visitant "
                "FROM lliga_calendari ORDER BY temporada, divisio, grup, jornada"
            )
        ]
        if "lliga_calendari" in taules
        else []
    )
    # De qui està fet cada club, estimat. Vegeu `fcbillar.plantilles`.
    plantilles_cal = (
        [
            dict(r)
            for r in conn.execute(
                "SELECT temporada, club, player_fcb_id, jugador, mitjana, motiu "
                "FROM club_plantilles ORDER BY temporada, club"
            )
        ]
        if "club_plantilles" in taules
        else []
    )
    # De qui està fet cada club de debò, que això ho diu la federació. La mitjana
    # d'aquí és la que ordena els jugadors d'un club a la lliga, i n'hi ha per a
    # qui no surt al rànquing general. Vegeu `fcbillar.inscrits_lliga`.
    inscrits_lliga = (
        [
            dict(r)
            for r in conn.execute(
                # `club_fcb_id` a més del nom: creuar taules pel NOM del club ja
                # ens ha fallat una vegada -al rànquing de jugadors, on cinc
                # equips obrien el modal buit- i aquí es fa exactament el mateix
                # creuament contra la classificació.
                "SELECT i.temporada, i.lliga_id, i.lliga, i.modalitat, i.club, "
                "       c.fcb_id AS club_fcb_id, i.club_id_extern, "
                "       i.jugador, i.mitjana, i.fitxatge, i.posicio "
                "FROM lliga_inscrits i LEFT JOIN clubs c ON c.nom = i.club "
                "ORDER BY i.lliga_id, i.club, i.posicio"
            )
        ]
        if "lliga_inscrits" in taules
        else []
    )
    destins_club = _destins_de_club(conn)
    for r in inscrits_lliga:
        r["fitxatge"] = bool(r["fitxatge"])  # SQLite el desa com a 0/1
        r["club_fcb_id"] = _club_fcb_publicat(destins_club, r["club_fcb_id"])
    conn.close()

    # Les dates ISO de SQLite ('2026-09-07') ja són vàlides per a `date` a Postgres;
    # els segells de temps són 'YYYY-MM-DD HH:MM:SS' en UTC (datetime('now')).
    for r in revisions:
        for camp in ("ingested_at", "last_checked_at"):
            if r.get(camp):
                r[camp] = r[camp].replace(" ", "T") + "Z"

    # Les fonts i temporades que es publiquen. Van explícites perquè una d'elles
    # pot quedar-se sense canvis -o sense actes- i s'ha de buidar igualment.
    combinacions = {(r["font"], r["temporada"]) for r in events} | {
        (r["font"], r["temporada"]) for r in revisions
    }
    sb = get_client()
    n_ev = n_rev = n_can = 0
    if combinacions:
        n_ev = _publica_reemplaçant(
            sb,
            "calendari_events",
            events,
            ("font", "temporada", "setmana", "disciplina", "ambit", "grup", "tipus"),
            ("font", "temporada"),
            prog,
            combinacions,
        )
        n_rev = _publica_reemplaçant(
            sb,
            "calendari_revisions",
            revisions,
            ("font", "temporada", "sha256"),
            ("font", "temporada"),
            prog,
            combinacions,
        )
        n_can = _publica_reemplaçant(
            sb,
            "calendari_canvis",
            canvis,
            ("font", "temporada", "sha256", "ord"),
            ("font", "temporada"),
            prog,
            combinacions,
        )
    else:
        # Cap font ni temporada: això no és un calendari buit, és una lectura que
        # no ha donat res, i buidar-ho a partir d'aquí se n'enduria el calendari
        # sencer del web. Només es deixen estar aquestes tres taules: el
        # calendari de grups ve dels PDF de la lliga, té font pròpia, i que la
        # federativa falli no és cap motiu per no publicar-lo.
        prog("warn", "calendari federatiu: cap acte ni revisió a la BD local; no el toco")

    # El calendari sencer de cada grup, que és el que permet ensenyar la
    # temporada que comença amb la mateixa forma que una de jugada: qui hi ha a
    # cada grup i totes les jornades. Mentre la federació no publiqui la
    # competició, és l'única cosa que se'n sap.
    n_cal = 0
    if grups_cal:
        try:
            # Es reemplaça grup a grup: els PDF arriben d'un en un i la federació
            # en va publicant revisions que canvien enfrontaments -a la 4a B ja
            # n'ha canviat tres-, o sigui que un upsert sol deixaria els vells.
            n_cal = _publica_reemplaçant(
                sb,
                "lliga_calendari",
                grups_cal,
                ("temporada", "divisio", "grup", "jornada", "local", "visitant"),
                ("temporada", "divisio", "grup"),
                prog,
            )
        except Exception as exc:  # noqa: BLE001
            # La taula la crea l'administrador: amb PostgREST no es pot fer cap
            # DDL. Que falti no ha d'aturar la resta del calendari, que és el que
            # la web ensenya cada dia.
            prog(
                "warn",
                f"lliga_calendari no s'ha pogut publicar ({exc}). Si encara no "
                f"existeix, el SQL per crear-la és a docs/sql/lliga_calendari.sql.",
            )
    n_pla = 0
    if plantilles_cal:
        try:
            n_pla = _publica_reemplaçant(
                sb,
                "club_plantilles",
                plantilles_cal,
                ("temporada", "club", "jugador"),
                ("temporada",),
                prog,
                {(p["temporada"],) for p in plantilles_cal},
            )
        except Exception as exc:
            prog(
                "warn",
                f"club_plantilles no s'ha pogut publicar ({exc}). Si encara no existeix, "
                f"el SQL per crear-la és a docs/sql/club_plantilles.sql.",
            )
    n_insc = 0
    # Amb la taula local buida no es toca res. No vol dir que la federació no
    # tingui ningú inscrit: vol dir que aquí no s'ha ingerit, perquè `desa()` es
    # nega a desar el buit precisament per no confondre les dues coses. Aquest és
    # el cas d'una base acabada de baixar o d'una ingesta que no ha corregut.
    if inscrits_lliga:
        try:
            # Es reemplaça lliga a lliga: la taula local ja porta el que se sap de
            # cadascuna sencera, i qui la federació en tregui ha de marxar d'aquí.
            #
            # Els àmbits són les lligues que tenim I les que hi ha publicades.
            # Amb només les nostres, una lliga que desapareix d'aquí no entraria
            # mai a l'àmbit i les seves files es quedarien al núvol per sempre;
            # posant-la-hi, es buida de debò. Que aquí hi hagi files d'alguna
            # lliga ja diu que la ingesta funciona, que és el que fa que buidar-ne
            # una altra sigui una decisió i no un accident.
            ambits = {(r["lliga_id"],) for r in inscrits_lliga}
            try:
                publicades = sb.table("lliga_inscrits").select("lliga_id").execute().data or []
                ambits |= {(f["lliga_id"],) for f in publicades}
            except Exception as exc:  # noqa: BLE001 — sense la llista, només les nostres
                prog("warn", f"no s'han pogut llegir les lligues publicades ({exc})")
            n_insc = _publica_reemplaçant(
                sb,
                "lliga_inscrits",
                inscrits_lliga,
                ("lliga_id", "club", "jugador"),
                ("lliga_id",),
                prog,
                ambits,
            )
        except Exception as exc:
            prog(
                "warn",
                f"lliga_inscrits no s'ha pogut publicar ({exc}). Si encara no existeix, "
                f"el SQL per crear-la és a docs/sql/lliga_inscrits.sql.",
            )
    return {
        "calendari_events": n_ev,
        "calendari_revisions": n_rev,
        "calendari_canvis": n_can,
        "lliga_calendari": n_cal,
        "club_plantilles": n_pla,
        "lliga_inscrits": n_insc,
    }


def publish_rfeb_partides(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les partides una a una de les proves de la RFEB (`rfeb_partides`).

    També la prova de cada una, perquè les dels fulls de Google no tenen
    classificació i no les puja `publish_rfeb_individuals`. Es reemplaça per
    prova, i les proves sense cap partida a la base local no es toquen.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "rfeb_partides" not in taules:
        conn.close()
        prog("warn", "rfeb partides: sense dades locals (executa `fcbillar rfeb-fulls`)")
        return {}
    proves = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM rfeb_proves WHERE id IN (SELECT DISTINCT prova_id FROM rfeb_partides)"
        )
    ]
    files = [dict(r) for r in conn.execute("SELECT * FROM rfeb_partides")]
    conn.close()
    if not proves:
        return {}
    sb = get_client()
    counts = {"rfeb_proves": _upsert(sb, "rfeb_proves", proves, "id", prog)}
    counts["rfeb_partides"] = _publica_reemplaçant(
        sb,
        "rfeb_partides",
        files,
        ("prova_id", "fase", "grup", "ordre"),
        ("prova_id",),
        prog,
        {(p["id"],) for p in proves},
    )
    return counts


def publish_palmares(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja el palmarès (`palmares_medalles`): medalles de la FCB, la RFEB i el CEB.

    També puja `palmares_fitxes`, els lligams del Quadre d'Honor amb la fitxa.

    Es reemplaça per font, competició i categoria: una competició que es torna a
    llegir no deixa medalles de la lectura anterior. Aquí el reemplaçament és
    per categoria i no només per competició perquè «Tres bandes» de la RFEB són
    cinc PDF (absolut, femení, sub-17, sub-21 i sub-25) i llegir-ne un no ha de
    buidar els altres. Les competicions que la base local no té no es toquen.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "palmares_medalles" not in taules:
        conn.close()
        prog("warn", "palmarès: sense dades locals (executa `fcbillar palmares`)")
        return {}
    files = [dict(r) for r in conn.execute("SELECT * FROM palmares_medalles")]
    conn.close()
    if not files:
        return {}
    sb = get_client()
    counts = {
        "palmares_medalles": _publica_reemplaçant(
            sb,
            "palmares_medalles",
            files,
            ("font", "competicio", "categoria", "edicio", "posicio", "jugador"),
            ("font", "competicio", "categoria"),
            prog,
            {(f["font"], f["competicio"], f["categoria"]) for f in files},
        )
    }
    # Les medalles de la FCB només es lliguen amb els lligams validats per al
    # Quadre d'Honor: un homònim validat en una altra font no hi compta.
    from fcbillar.config import PROJECT_ROOT
    from fcbillar.nacional_fitxes import lligams_validats

    lligams = lligams_validats(PROJECT_ROOT / "fonts" / "nacional" / "fitxes.csv", "palmares-fcb")
    if lligams:
        counts["palmares_fitxes"] = publica_si_hi_es(
            "palmares_fitxes",
            lambda: {
                "palmares_fitxes": _publica_reemplaçant(
                    sb,
                    "palmares_fitxes",
                    [{"font": "fcb", "jugador": j, "fcb_id": f} for j, f in lligams.items()],
                    ("font", "jugador"),
                    ("font",),
                    prog,
                    {("fcb",)},
                )
            },
            prog,
        )["palmares_fitxes"]
    return counts


def publish_rfeb_individuals(
    db_path: Path | None = None, on_progress: Progress | None = None
) -> dict[str, int]:
    """Puja les classificacions dels campionats individuals de la RFEB.

    Es reemplaça per prova: una prova que es torna a llegir no deixa files de la
    lectura anterior. Les proves que la base local no té no es toquen.
    """
    prog: Progress = on_progress or (lambda level, msg: None)
    db_path = db_path or get_settings().db_path
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    taules = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "rfeb_proves" not in taules:
        conn.close()
        prog("warn", "rfeb individuals: sense dades locals (executa `fcbillar rfeb-individuals`)")
        return {}
    proves = [dict(r) for r in conn.execute("SELECT * FROM rfeb_proves")]
    files = [dict(r) for r in conn.execute("SELECT * FROM rfeb_classificacions")]
    conn.close()
    if not proves:
        return {}
    sb = get_client()
    counts = {"rfeb_proves": _upsert(sb, "rfeb_proves", proves, "id", prog)}
    counts["rfeb_classificacions"] = _publica_reemplaçant(
        sb,
        "rfeb_classificacions",
        files,
        ("prova_id", "posicio", "jugador"),
        ("prova_id",),
        prog,
        {(p["id"],) for p in proves},
    )
    return counts
