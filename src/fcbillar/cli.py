"""CLI de FCBillar (Typer)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import typer

for _stream in (sys.stdout, sys.stderr):
    reconf = getattr(_stream, "reconfigure", None)
    if reconf is not None:
        reconf(encoding="utf-8", errors="replace")
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from fcbillar.clubs import canonic
from fcbillar.config import get_settings
from fcbillar.db.migrations import ensure_schema
from fcbillar.db.repository import Repository

# Sub-app per a comandes de manteniment de clubs.
clubs_app = typer.Typer(help="Gestió de clubs i aliases.", no_args_is_help=True)
from fcbillar.pipeline import (
    backfill_historical,
    backfill_modalitat,
    discover_lliga,
    fetch_ranking_html,
    find_club_grups,
    find_club_players,
    import_clubs_oficials,
    import_temporada,
    ingest_copa_edicio,
    ingest_individuals_all_temporades,
    ingest_individuals_temporada,
    ingest_lliga_grup,
    ingest_lliga_jornada,
    ingest_partides,
    ingest_ranking,
    ingest_ranquings_vigents,
    reconcile_ranking_dates,
    run_status,
    set_follow,
    sync_current_rankings,
)
from fcbillar.scraper.client import ScraperClient
from fcbillar.scraper.parsers import parse_ranking_historial

app = typer.Typer(
    name="fcbillar",
    help="Scraper de rànquings i partides de la Federació Catalana de Billar.",
    no_args_is_help=True,
)
console = Console()

_AJUDA_TEMPORADA = (
    "Ex. 2026/2027. Per defecte, la de les lligues que la federació té obertes "
    "(`ingest-lliga` en desa el llistat)."
)


def _temporada(conn, demanada: str | None) -> str:
    """La temporada demanada o, si no n'hi ha, la que hi ha en curs («2026/2027»).

    Sis comandes duien «2026/2027» per defecte i la reingesta nocturna les crida
    sense arguments: el setembre de 2027 haurien seguit etiquetant-ho tot com a
    2026/2027, o no haurien trobat res, i totes haurien sortit bé. Ara surt del
    calendari de les lligues obertes (`fcbillar.en_curs`), i si no es pot saber
    la comanda s'atura i ho diu.
    """
    from fcbillar.en_curs import NoDeterminat, temporada_o_en_curs

    try:
        return temporada_o_en_curs(conn, demanada)
    except NoDeterminat as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1) from e


def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_time=False, show_path=False)],
    )


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Logs detallats")) -> None:
    _setup_logging(verbose)


@app.command()
def status() -> None:
    """Mostra el contingut actual de la BD."""
    counts = run_status()
    table = Table(title="FCBillar — estat de la BD")
    table.add_column("Taula", style="cyan")
    table.add_column("Files", justify="right", style="green")
    for name, n in counts.items():
        table.add_row(name, str(n))
    console.print(table)


@app.command()
def init_db() -> None:
    """Crea/actualitza l'esquema de la BD SQLite."""
    settings = get_settings()
    ensure_schema(settings.db_path)
    console.print(f"[green]✓ Esquema verificat a {settings.db_path}[/]")


@app.command("fix-winners")
def fix_winners_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Només mostra, no escriu"),
) -> None:
    """Recalcula el guanyador de cada partida des de les caramboles.

    A la caràmbola guanya qui fa més caramboles (empat = sense guanyador). Algunes
    partides poden tenir el guanyador inconsistent (p.ex. residu de col·lisions de
    deduplicació anteriors); aquesta comanda ho corregeix de forma determinista.
    """
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    bad = conn.execute(
        """
        SELECT id, player1_id, player2_id, caramboles1, caramboles2
        FROM games
        WHERE caramboles1 IS NOT NULL AND caramboles2 IS NOT NULL
          AND caramboles1 <> caramboles2
          AND (
            guanyador_id IS NULL
            OR (caramboles1 > caramboles2 AND guanyador_id <> player1_id)
            OR (caramboles2 > caramboles1 AND guanyador_id <> player2_id)
          )
        """
    ).fetchall()
    for r in bad:
        correct = r["player1_id"] if r["caramboles1"] > r["caramboles2"] else r["player2_id"]
        if not dry_run:
            conn.execute("UPDATE games SET guanyador_id = ? WHERE id = ?", (correct, r["id"]))
    if not dry_run:
        conn.commit()
    verb = "es corregirien" if dry_run else "corregides"
    console.print(f"[green]OK {len(bad)} partides {verb}.[/]")


@app.command()
def fetch_ranking(
    num_seq: int = typer.Argument(..., help="Número seqüencial del rànquing"),
    modalitat: int = typer.Argument(..., help="Codi de modalitat (1=tres bandes…)"),
    save: bool = typer.Option(True, help="Desa l'HTML a tests/fixtures per a desenvolupament"),
) -> None:
    """Descarrega l'HTML d'un rànquing concret (POC). Encara no fa parsing."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = fetch_ranking_html(client, num_seq, modalitat)
    if result is None:
        console.print("[red]No s'ha pogut obtenir HTML vàlid amb cap format d'URL[/]")
        raise typer.Exit(1)
    console.print(f"[green]✓ HTML obtingut amb format '{result.fmt}'[/] de {result.url}")
    console.print(f"[dim]Mida: {len(result.html):,} bytes[/]")
    if save:
        from pathlib import Path

        fixtures = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
        fixtures.mkdir(parents=True, exist_ok=True)
        out = fixtures / f"ranking_{modalitat}_{num_seq}_{result.fmt}.html"
        out.write_text(result.html, encoding="utf-8")
        console.print(f"[dim]Desat a {out}[/]")


@app.command("ingest-ranking")
def ingest_ranking_cmd(
    num_seq: int = typer.Argument(..., help="Número seqüencial del rànquing"),
    modalitat: int = typer.Argument(
        ...,
        help="Codi de modalitat (1=tres bandes, 2=lliure, 3=quadre 47/2, 4=banda, 6=quadre 71/2)",
    ),
) -> None:
    """Descarrega un rànquing, el parseja i el desa a la BD."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = ingest_ranking(client, num_seq, modalitat, settings=settings)
    if result is None:
        console.print("[red]No s'ha pogut obtenir HTML vàlid per al rànquing[/]")
        raise typer.Exit(1)
    console.print(
        f"[green]OK rànquing {num_seq}/{modalitat} ingerit "
        f"({result.players_upserted} jugadors, {result.entries_upserted} entries) "
        f"des de {result.fetch.url}[/]"
    )


@app.command("ingest-partides")
def ingest_partides_cmd(
    num_seq: int = typer.Argument(..., help="Número seqüencial del rànquing"),
    modalitat: int = typer.Argument(..., help="Codi de modalitat"),
    player_fcb_id: str = typer.Argument(
        ..., help="fcb_id intern del jugador (vist a la URL Partides)"
    ),
    create_missing_players: bool = typer.Option(
        False,
        "--create-missing-players",
        help="Crea placeholders pels contraris no registrats (fusió automàtica posterior)",
    ),
) -> None:
    """Descarrega les partides d'un jugador dins d'un rànquing i les desa a la BD."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = ingest_partides(
            client,
            num_seq,
            modalitat,
            player_fcb_id,
            settings=settings,
            create_missing_players=create_missing_players,
        )
    console.print(
        f"[green]OK partides {num_seq}/{modalitat}/{player_fcb_id}: "
        f"{result.games_upserted} desades, "
        f"{result.games_skipped_missing_opponent} saltades (contrari fora BD), "
        f"{result.links_created} links creats[/]"
    )


@app.command()
def follow(
    fcb_id: str = typer.Argument(..., help="fcb_id intern del jugador (numèric)"),
    off: bool = typer.Option(False, "--off", help="Desmarcar (unfollow) enlloc de seguir"),
) -> None:
    """Marca un jugador com a seguit (o el desmarca amb --off)."""
    ok = set_follow(fcb_id, follow=not off)
    if not ok:
        console.print(f"[red]Jugador {fcb_id} no està a la BD.[/]")
        raise typer.Exit(1)
    accio = "desmarcat" if off else "marcat com a seguit"
    console.print(f"[green]OK Jugador {fcb_id} {accio}.[/]")


@app.command()
def sync() -> None:
    """Sincronitza: detecta rànquings nous a la home i els ingereix."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = sync_current_rankings(client, settings=settings)
    if result.ingested:
        console.print(
            f"[green]OK Ingerits {len(result.ingested)} rànquings nous: {result.ingested}[/]"
        )
    else:
        console.print(
            f"[yellow]Tot al dia. Rànquings actuals: {[(r.num_seq, r.modalitat_codi_fcb) for r in result.discovered.rankings]}[/]"
        )


@app.command("ingest-ranquings")
def ingest_ranquings_cmd(
    sense_partides: bool = typer.Option(
        False, "--sense-partides", help="Només els rànquings, sense les partides de cada jugador"
    ),
    minuts: float = typer.Option(
        40.0,
        "--minuts",
        help="Temps màxim de la passada. El que no hi càpiga queda per a la següent. 0 = sense límit",
    ),
) -> None:
    """El rànquing vigent de cada modalitat i les partides que hi compten.

    És el pas de la reingesta nocturna: descobreix a l'índex públic si la
    federació ha publicat un rànquing nou, l'ingereix amb la seva data, refresca
    el que ja és el vigent i baixa les partides dels jugadors que encara no en
    tenen. Es pot repetir tantes vegades com calgui.

    Surt amb 1 si algun rànquing publicat no s'ha pogut desar, perquè el resum
    del job el compti com a pas fallat en comptes de passar per bo.
    """
    settings = get_settings()
    with ScraperClient(settings) as client:
        res = ingest_ranquings_vigents(
            client,
            settings=settings,
            partides=not sense_partides,
            pressupost_seg=minuts * 60 if minuts > 0 else None,
        )
    console.print(
        f"[green]OK rànquings: {len(res.nous)} nous {res.nous}, "
        f"{len(res.refrescats)} refrescats, {len(res.endarrerits)} sense canvis.[/]"
    )
    if not sense_partides:
        console.print(
            f"[green]OK partides: {res.jugadors_amb_partides} jugadors, "
            f"{res.partides_noves} partides noves, {res.jugadors_fallats} jugadors fallats.[/]"
        )
    if res.jugadors_pendents:
        console.print(
            f"[yellow]S'ha acabat el temps: {res.jugadors_pendents} jugadors queden "
            "per a la propera passada.[/]"
        )
    if res.fallats:
        console.print(f"[red]Rànquings publicats que no s'han pogut desar: {res.fallats}[/]")
        raise typer.Exit(1)


@app.command("reconcile-ranking-dates")
def reconcile_ranking_dates_cmd(
    historial_html: str | None = typer.Argument(
        None,
        help="Camí a un HTML guardat de /ca/jugador/ranking/historial. "
        "Si s'omet, es prova la sessió viva.",
    ),
) -> None:
    """Lliga num_seq → data real de publicació (de l'historial) i en corregeix
    el mes/any. Desa rankings.data_pub i re-deriva any_pub/mes_pub."""
    from pathlib import Path

    settings = get_settings()
    if historial_html:
        html = Path(historial_html).read_text(encoding="utf-8", errors="replace")
        console.print(f"[cyan]Historial des de fitxer: {historial_html}[/]")
    else:
        url = f"{settings.base_url.rstrip('/')}/ca/jugador/ranking/historial"
        with ScraperClient(settings) as client:
            html = client.fetch_html(url, use_cache=False)
        console.print(f"[cyan]Historial des de la sessió viva: {url}[/]")

    entries = parse_ranking_historial(html)
    result = reconcile_ranking_dates(entries, settings=settings)

    console.print(
        f"[green]Datats {result.dated} num_seq de l'historial.[/]  "
        f"Canvis de mes: {len(result.changed)}.  "
        f"No a la BD: {result.not_in_db or '—'}"
    )
    if result.changed:
        table = Table(title="Correccions de mes (num_seq → mes real)")
        table.add_column("num_seq", justify="right")
        table.add_column("data_pub")
        table.add_column("abans")
        table.add_column("després")
        for c in result.changed:
            old = f"{c.old[0]}-{c.old[1]:02d}" if c.old[0] else "—"
            new = f"{c.new[0]}-{c.new[1]:02d}"
            table.add_row(str(c.num_seq), c.data_pub, old, f"[bold yellow]{new}[/]")
        console.print(table)


@app.command()
def backfill(
    modalitat: int = typer.Argument(
        ...,
        help="Codi de modalitat (1=tres bandes, 2=lliure, ...). Amb --historical: 0=totes les modalitats.",
    ),
    top: int | None = typer.Option(
        None, "--top", help="Limitar a top-N jugadors del rànquing (per defecte tots)"
    ),
    only_followed: bool = typer.Option(
        False, "--only-followed", help="Només jugadors marcats com a seguits"
    ),
    historical: bool = typer.Option(
        False, "--historical", help="Ingerir tots els rànquings de l'historial (no només l'actual)"
    ),
) -> None:
    """Backfill del rànquing actual (o tot l'historial amb --historical) + partides."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        if historical:
            mod_filter = None if modalitat == 0 else modalitat
            res = backfill_historical(
                client,
                modalitat_codi_fcb=mod_filter,
                top_n=top,
                only_followed=only_followed,
                settings=settings,
            )
            console.print(
                f"[green]OK backfill històric: {len(res.rankings_processed)} rànquings processats, "
                f"{len(res.rankings_failed)} fallats, "
                f"{res.total_players_processed} (player,ranking) processats, "
                f"{res.total_games_upserted} partides desades, "
                f"{res.total_games_skipped} saltades.[/]"
            )
            if res.rankings_failed:
                console.print(f"[yellow]Rànquings fallats: {res.rankings_failed}[/]")
        else:
            result = backfill_modalitat(
                client,
                modalitat,
                top_n=top,
                only_followed=only_followed,
                settings=settings,
            )
            console.print(
                f"[green]OK backfill modalitat {modalitat}: "
                f"{result.players_processed} jugadors processats, "
                f"{result.total_games_upserted} partides desades, "
                f"{result.total_games_skipped} saltades.[/]"
            )


@app.command("ingest-lliga-jornada")
def ingest_lliga_jornada_cmd(
    lliga_id: int = typer.Argument(..., help="Id de la lliga (36=TRES BANDES, 37=4 MODALITATS)"),
    divisio_id: int = typer.Argument(..., help="Id de la divisió"),
    grup_id: int = typer.Argument(..., help="Id del grup"),
    jornada_id: int = typer.Argument(..., help="Id de la jornada"),
    modalitat: int = typer.Option(1, "--modalitat", help="Codi de modalitat (1=tres bandes)"),
    data: str | None = typer.Option(
        None,
        "--data",
        help="Data de la jornada (YYYY-MM-DD); s'usa per derivar la temporada",
    ),
    create_missing_players: bool = typer.Option(
        False,
        "--create-missing-players",
        help="Crea placeholders pels jugadors no registrats (fusió automàtica posterior)",
    ),
) -> None:
    """Ingest tots els encontres+partides d'una jornada de lliga."""
    from datetime import date as _date

    settings = get_settings()
    data_val = _date.fromisoformat(data) if data else None
    with ScraperClient(settings) as client:
        result = ingest_lliga_jornada(
            client,
            lliga_id=lliga_id,
            divisio_id=divisio_id,
            grup_id=grup_id,
            jornada_id=jornada_id,
            modalitat_codi_fcb=modalitat,
            data=data_val,
            settings=settings,
            create_missing_players=create_missing_players,
        )
    console.print(
        f"[green]OK jornada {lliga_id}/{divisio_id}/{grup_id}/{jornada_id}: "
        f"{result.encontres_processed} encontres ({result.encontres_failed} fallats), "
        f"{result.total_games_upserted} partides desades, "
        f"{result.total_games_skipped} saltades.[/]"
    )


@app.command("ingest-lliga-grup")
def ingest_lliga_grup_cmd(
    lliga_id: int = typer.Argument(..., help="Id de la lliga (36=TRES BANDES, 37=4 MODALITATS)"),
    divisio_id: int = typer.Argument(..., help="Id de la divisió"),
    grup_id: int = typer.Argument(..., help="Id del grup"),
    modalitat: int = typer.Option(1, "--modalitat", help="Codi de modalitat"),
    create_missing_players: bool = typer.Option(
        False,
        "--create-missing-players",
        help="Crea placeholders pels jugadors no registrats",
    ),
) -> None:
    """Ingest totes les jornades d'un grup de lliga (descobreix automàticament)."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = ingest_lliga_grup(
            client,
            lliga_id=lliga_id,
            divisio_id=divisio_id,
            grup_id=grup_id,
            modalitat_codi_fcb=modalitat,
            settings=settings,
            create_missing_players=create_missing_players,
        )
    console.print(
        f"[green]OK grup {lliga_id}/{divisio_id}/{grup_id}: "
        f"{result.jornades_processed} jornades ({result.jornades_failed} fallades), "
        f"{result.total_encontres} encontres, "
        f"{result.total_games_upserted} partides desades, "
        f"{result.total_games_skipped} saltades.[/]"
    )


@app.command("ingest-lliga")
def ingest_lliga_cmd(
    lliga_id: int = typer.Argument(
        None, help="Id de la lliga. Sense id, les que la federació té obertes."
    ),
    modalitat: int = typer.Option(1, "--modalitat", help="Codi de modalitat"),
    create_missing_players: bool = typer.Option(
        False, "--create-missing-players", help="Crea placeholders pels jugadors no registrats"
    ),
) -> None:
    """Ingest de TOTA una lliga: descobreix divisions+grups (incloses PROMOCIONS i
    FINALS) i ingest totes les jornades de cada grup. Pàgines públiques (no login).

    Sense id s'ingereixen les lligues que la federació té obertes, que és el que
    ha de fer la ingesta diària. Un id fix envelleix sense avisar: la nocturna
    duia `36` -la Tres Bandes de la 25/26- i quan va començar la temporada nova
    va continuar reingerint la vella cada nit, sense fallar mai i sense agafar
    ni una de les dades de la 26/27.

    El llistat es desa (`lligues_obertes`): és d'on la publicació sap quina
    lliga és la de Tres Bandes i quina la de 4 Modalitats d'enguany.

    Surt amb 1 —després d'haver ingerit tot el que ha pogut— si el llistat porta
    una fila que no s'ha sabut llegir, si algun grup ha petat o si una lliga de
    la qual ja teníem encontres no en dona cap. Fins ara tot això eren línies
    grogues enmig de dos mil, i el pas sortia bé.
    """
    settings = get_settings()

    if lliga_id is None:
        from fcbillar.en_curs import desa_lligues_obertes, mena_de_lliga
        from fcbillar.inscrits_lliga import llegeix_lligues

        with ScraperClient(settings) as client:
            obertes, descartades = llegeix_lligues(client)
        # Cap lliga oberta no és una resposta: o s'ha acabat la temporada o el
        # llistat ha canviat de forma. Ingerir «res» sense dir-ho seria el mateix
        # error d'abans amb una altra cara.
        if not obertes:
            console.print("[red]El llistat de lligues no en dona cap d'oberta.[/]")
            raise typer.Exit(1)
        for linia in descartades:
            console.print(f"  [red]fila del llistat sense interpretar:[/] {linia}")
        console.print(
            "[cyan]Lligues obertes: "
            + ", ".join(f"{ll.lliga_id} {ll.nom}" for ll in obertes)
            + "[/]"
        )
        conn = ensure_schema(settings.db_path)
        desa_lligues_obertes(conn, obertes)
        conn.close()
        for ll in obertes:
            if mena_de_lliga(ll.nom, ll.modalitat) is None:
                console.print(
                    f"  [yellow]{ll.lliga_id} «{ll.nom}» ({ll.modalitat}): no és ni la de Tres "
                    "Bandes ni la de 4 Modalitats. S'ingereix, però no es publica enlloc.[/]"
                )
        fallades = 0
        for ll in obertes:
            try:
                ingest_lliga_cmd(
                    lliga_id=ll.lliga_id,
                    modalitat=modalitat,
                    create_missing_players=create_missing_players,
                )
            except typer.Exit as surt:
                # Una lliga que falla no ha d'aturar les altres: es compta i es
                # diu al final.
                fallades += 1 if surt.exit_code else 0
        if descartades:
            # Una fila sense llegir pot ser la lliga de la temporada nova. No
            # s'ha ingerit ni s'ha desat, i la publicació seguiria amb la vella.
            console.print(
                f"[red]{len(descartades)} files del llistat de lligues sense interpretar: "
                "pot ser una lliga nova que no s'està ingerint.[/]"
            )
        if fallades or descartades:
            raise typer.Exit(1)
        return

    tot_enc = tot_up = tot_skip = 0
    grups_fallats = jornades_fallades = 0
    ja_en_tenia = (
        ensure_schema(settings.db_path)
        .execute("SELECT COUNT(*) FROM encontres_lliga WHERE lliga_id = ?", (lliga_id,))
        .fetchone()[0]
    )
    with ScraperClient(settings) as client:
        tree = discover_lliga(client, lliga_id, depth=2)
        n_grups = sum(len(g) for g in tree.grups_by_div.values())
        console.print(
            f"[cyan]Lliga {lliga_id}: {len(tree.divisions)} divisions, {n_grups} grups[/]"
        )
        # Els noms es desen aquí i no en una comanda a part que s'executa «un cop
        # per temporada»: la publicació els necessita per saber quins grups hi ha,
        # i el 7 de setembre de 2026 la federació ja en publicava cinc de la 26/27
        # mentre al núvol n'hi havia un, perquè ningú no havia tornat a executar
        # `discover-lliga-noms` des de la temporada anterior.
        _desa_noms_de_lliga(ensure_schema(settings.db_path), lliga_id, tree)
        for div in tree.divisions:
            for grup in tree.grups_by_div.get(div.divisio_id, []):
                try:
                    r = ingest_lliga_grup(
                        client,
                        lliga_id=lliga_id,
                        divisio_id=div.divisio_id,
                        grup_id=grup.grup_id,
                        modalitat_codi_fcb=modalitat,
                        settings=settings,
                        create_missing_players=create_missing_players,
                    )
                    tot_enc += r.total_encontres
                    tot_up += r.total_games_upserted
                    tot_skip += r.total_games_skipped
                    jornades_fallades += r.jornades_failed
                    console.print(
                        f"  {div.divisio_id}/{grup.grup_id} {grup.nom}: "
                        f"{r.jornades_processed} jorn, {r.total_encontres} enc, "
                        f"{r.total_games_upserted} desades, {r.total_games_skipped} pendents"
                        + (
                            f" [red]({r.jornades_failed} jornades fallades)[/]"
                            if r.jornades_failed
                            else ""
                        )
                    )
                except Exception as e:  # noqa: BLE001
                    grups_fallats += 1
                    console.print(
                        f"  [red]{div.divisio_id}/{grup.grup_id} {grup.nom}: ERROR {e}[/]"
                    )
    if not tot_enc and ja_en_tenia:
        # Una lliga de la qual ja teníem encontres i ara no en surt cap: o el
        # portal no respon o ha canviat de forma. Abans sortia com un «OK lliga:
        # 0 encontres». Si no n'havia tingut mai és una altra cosa —la federació
        # obre la lliga setmanes abans de publicar-ne els grups— i no és cap error.
        console.print(
            f"[red]Lliga {lliga_id}: {n_grups} grups i cap encontre, i a la base de dades "
            f"n'hi ha {ja_en_tenia}. La font ha desaparegut o ha canviat de forma.[/]"
        )
        raise typer.Exit(1)
    if grups_fallats or jornades_fallades:
        console.print(
            f"[red]Lliga {lliga_id}: {grups_fallats} de {n_grups} grups i "
            f"{jornades_fallades} jornades han fallat ({tot_enc} encontres de la resta).[/]"
        )
        raise typer.Exit(1)
    console.print(
        f"[green]OK lliga {lliga_id}: {tot_enc} encontres, {tot_up} desades, "
        f"{tot_skip} pendents/saltades.[/]"
    )


@app.command("discover-lliga")
def discover_lliga_cmd(
    lliga_id: int = typer.Argument(..., help="Id de la lliga (36=TRES BANDES, 37=4 MODALITATS)"),
    depth: int = typer.Option(
        2,
        "--depth",
        min=1,
        max=3,
        help="1=divisions, 2=+grups, 3=+jornades (cada nivell descarrega més)",
    ),
) -> None:
    """Mostra l'estructura divisions → grups [→ jornades] d'una lliga."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        tree = discover_lliga(client, lliga_id, depth=depth)
    console.print(f"[bold cyan]Lliga {tree.lliga_id} — {len(tree.divisions)} divisions[/]")
    for div in tree.divisions:
        console.print(f"  [yellow]{div.nom}[/] (divisio_id={div.divisio_id})")
        if depth >= 2:
            grups = tree.grups_by_div.get(div.divisio_id, [])
            for grup in grups:
                resp = f" [{grup.club_responsable}]" if grup.club_responsable else ""
                console.print(f"    [green]{grup.nom}[/] (grup_id={grup.grup_id}){resp}")
                if depth >= 3:
                    jornades = tree.jornades_by_grup.get((div.divisio_id, grup.grup_id), [])
                    for j in jornades:
                        data_str = j.data.isoformat() if j.data else "?"
                        console.print(
                            f"      [dim]{j.nom}[/] jornada_id={j.jornada_id} data={data_str}"
                        )


def _desa_noms_de_lliga(conn, lliga_id: int, tree) -> int:
    """Desa a `lliga_noms` com es diuen les divisions i els grups d'una lliga.

    Els encontres només porten ids numèrics, i `publish-cloud` treu d'aquí la
    llista de grups a publicar. O sigui que un grup que no hi és no arriba al
    núvol encara que la federació el publiqui, i no ho diu ningú: la publicació
    surt bé, només que amb un grup de menys.
    """
    total = 0
    for div in tree.divisions:
        conn.execute(
            "INSERT OR REPLACE INTO lliga_noms (lliga_id, divisio_id, grup_id, nom) "
            "VALUES (?, ?, 0, ?)",
            (lliga_id, div.divisio_id, div.nom),
        )
        total += 1
        for grup in tree.grups_by_div.get(div.divisio_id, []):
            conn.execute(
                "INSERT OR REPLACE INTO lliga_noms (lliga_id, divisio_id, grup_id, nom) "
                "VALUES (?, ?, ?, ?)",
                (lliga_id, div.divisio_id, grup.grup_id, grup.nom),
            )
            total += 1
    conn.commit()
    return total


@app.command("discover-lliga-noms")
def discover_lliga_noms_cmd(
    lligues: list[int] = typer.Argument(
        None, help="Ids de lligues. Sense cap, les que la federació té obertes."
    ),
) -> None:
    """Descobreix i desa els noms de divisions i grups de lliga (taula lliga_noms).

    Els encontres només desen ids numèrics; aquesta comanda omple els noms
    llegibles perquè la web app mostri les classificacions per categoria amb
    noms reals. Ja no cal executar-la a mà cada temporada: `ingest-lliga` desa
    els noms del que recorre, que és el mateix arbre.
    """
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    total = 0
    with ScraperClient(settings) as client:
        if not lligues:
            from fcbillar.inscrits_lliga import llegeix_lligues

            obertes, _ = llegeix_lligues(client)
            lligues = [ll.lliga_id for ll in obertes]
        for lliga_id in lligues:
            try:
                tree = discover_lliga(client, lliga_id, depth=2)
            except Exception as e:  # noqa: BLE001
                console.print(f"[red]FAIL lliga {lliga_id}: {e}[/]")
                continue
            total += _desa_noms_de_lliga(conn, lliga_id, tree)
            console.print(f"[green]Lliga {lliga_id}: {len(tree.divisions)} divisions desades[/]")
    console.print(f"[green]OK {total} noms de lliga desats a lliga_noms.[/]")


@app.command("import-clubs")
def import_clubs_cmd() -> None:
    """Descarrega el listing oficial de clubs (/ca/clubs/5/Federacio) i els desa."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = import_clubs_oficials(client, settings=settings)
    console.print(f"[green]OK {result.imported} clubs importats.[/]")


app.add_typer(clubs_app, name="clubs")


# --------------------------------------------------------------------------- #
# Estat canònic al núvol (Cloudflare R2) — vegeu fcbillar.state_sync
# --------------------------------------------------------------------------- #

state_app = typer.Typer(
    help="Sincronitza les bases de dades canòniques amb Cloudflare R2.",
    no_args_is_help=True,
)


def _state_names(db: bool, opens_db: bool, default) -> tuple[str, ...]:
    """Tradueix els flags --db/--opens-db a noms lògics (o el per defecte)."""
    picked = []
    if db:
        picked.append("db")
    if opens_db:
        picked.append("opens-db")
    return tuple(picked) if picked else default


@state_app.command("pull")
def state_pull_cmd(
    db: bool = typer.Option(False, "--db", help="Només la BD principal"),
    opens_db: bool = typer.Option(False, "--opens-db", help="Només la BD d'opens"),
) -> None:
    """Baixa de R2 a local (escriptura atòmica). Sense flags: baixa-ho tot."""
    from fcbillar import state_sync

    names = _state_names(db, opens_db, state_sync.ALL)
    try:
        res = state_sync.pull(names)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(code=1) from exc
    for k, v in res.items():
        console.print(f"[dim]  {k}: {v}[/]")
    console.print("[green]OK pull de R2 completat.[/]")


@state_app.command("push")
def state_push_cmd(
    db: bool = typer.Option(False, "--db", help="Només la BD principal"),
    opens_db: bool = typer.Option(False, "--opens-db", help="Només la BD d'opens"),
    check_generation: bool = typer.Option(
        False, "--check-generation", help="Nega si el núvol ha avançat (guardó de divergència)"
    ),
    force: bool = typer.Option(False, "--force", help="Ignora el guardó de generació"),
) -> None:
    """Puja de local a R2. Sense flags: puja les dues BD."""
    from fcbillar import state_sync

    names = _state_names(db, opens_db, ("db", "opens-db"))
    try:
        res = state_sync.push(names, check_generation=check_generation, force=force)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(code=1) from exc
    for k, v in res.items():
        console.print(f"[dim]  {k}: {v}[/]")
    console.print("[green]OK push a R2 completat.[/]")


@state_app.command("status")
def state_status_cmd() -> None:
    """Mostra generació local/remota i mida dels objectes a R2."""
    from fcbillar import state_sync

    try:
        info = state_sync.status()
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(code=1) from exc
    for k, v in info.items():
        console.print(f"[cyan]{k}[/]: {v}")


@state_app.command("report")
def state_report_cmd(
    n_ok: int = typer.Option(0, "--n-ok", help="Passos correctes"),
    n_fail: int = typer.Option(0, "--n-fail", help="Passos fallats"),
    last_error: str = typer.Option("", "--last-error", help="Resum de l'últim error"),
    close_requests: bool = typer.Option(
        False, "--close-requests", help="Tanca les files reingest_requests en 'running'"
    ),
) -> None:
    """Escriu l'estat de l'última reingesta a `fcbillar.cloud_status` (per al banner del PWA).

    Amb `--close-requests` també marca a 'done'/'error' les peticions del botó que
    havien quedat en estat 'running'. Cal NEON_DATA_API_URL i NEON_SERVICE_ROLE_TOKEN.
    """
    from datetime import datetime, timezone

    from fcbillar.cloud_sync import get_client

    now = datetime.now(timezone.utc).isoformat()
    sb = get_client()
    # `session_ok` es queda a la taula perque el PWA la llegeix, pero ja no pot
    # ser fals: des del web nou no hi ha cap sessio que pugui caducar.
    sb.table("cloud_status").upsert(
        {
            "id": 1,
            "session_ok": True,
            "last_run": now,
            "last_error": last_error or None,
            "n_ok": n_ok,
            "n_fail": n_fail,
            "updated_at": now,
        },
        on_conflict="id",
    ).execute()
    console.print(f"[green]OK cloud_status: n_ok={n_ok} n_fail={n_fail}[/]")

    if close_requests:
        status = "error" if n_fail > 0 else "done"
        sb.table("reingest_requests").update(
            {"status": status, "finished_at": now, "n_ok": n_ok, "n_fail": n_fail}
        ).eq("status", "running").execute()
        console.print(f"[green]OK reingest_requests 'running' → '{status}'.[/]")


app.add_typer(state_app, name="state")


@clubs_app.command("list")
def clubs_list_cmd() -> None:
    """Llista clubs registrats amb els seus aliases."""
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)
    rows = repo.list_clubs_with_aliases()
    if not rows:
        console.print("[yellow]Cap club a la BD. Prova `fcbillar import-clubs`.[/]")
        return
    table = Table(title=f"Clubs ({len(rows)})")
    table.add_column("Club", style="cyan")
    table.add_column("Aliases", style="dim")
    for club_fcb_id, aliases in rows:
        table.add_row(club_fcb_id, ", ".join(aliases) if aliases else "—")
    console.print(table)


@clubs_app.command("alias")
def clubs_alias_cmd(
    alias_nom: str = typer.Argument(..., help="Nom alternatiu (ex: 'SB FOMENT MOLINS')"),
    club_fcb_id: str = typer.Argument(..., help="fcb_id del club canònic (ex: 'S.B.F.MOLINS')"),
) -> None:
    """Registra un alias per a un club. Útil per a noms variants entre pàgines."""
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)
    try:
        repo.add_club_alias(alias_nom, club_fcb_id)
    except ValueError as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1) from e
    console.print(f"[green]OK alias '{alias_nom}' afegit al club '{club_fcb_id}'.[/]")


@clubs_app.command("merge")
def clubs_merge_cmd(
    source: str = typer.Argument(..., help="fcb_id del club que es vol fusionar (s'eliminarà)"),
    target: str = typer.Argument(..., help="fcb_id del club canònic que rebrà tot"),
) -> None:
    """Fusiona dos clubs duplicats en un de sol.

    Mou tots els equips, jugadors i aliases del 'source' al 'target', crea
    automàticament un alias amb el nom del 'source' i esborra el 'source'.
    """
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)
    try:
        moved = repo.merge_clubs(source, target)
    except ValueError as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(1) from e
    console.print(
        f"[green]OK fusionat '{source}' → '{target}': "
        f"{moved['equips_moved']} equips, "
        f"{moved['players_moved']} jugadors, "
        f"{moved['aliases_moved']} aliases moguts. "
        f"L'alias '{source}' apunta ara a '{target}'.[/]"
    )


@app.command("fusiona-fitxes")
def fusiona_fitxes_cmd() -> None:
    """Fusiona les fitxes provisionals (`name:…`) amb la federada del mateix jugador.

    Una fitxa provisional neix quan una partida porta un nom que no casa amb cap
    fitxa: sovint és la mateixa persona escrita d'una altra manera (accents,
    ordre dels cognoms). Si hi ha una sola fitxa federada amb les mateixes
    paraules, s'hi passa tot i la provisional s'esborra.
    """
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    fetes = Repository(conn).fusiona_fitxes_provisionals()
    for vell, nou in fetes:
        console.print(f"  {vell} → {nou}")
    console.print(f"[green]{len(fetes)} fitxes provisionals fusionades.[/]")


@clubs_app.command("unifica")
def clubs_unifica_cmd(
    aplica: bool = typer.Option(
        False, "--aplica", help="Fes-ho de debò. Sense això només ho ensenya."
    ),
) -> None:
    """Aplica totes les equivalències de `clubs.ALIES` d'una tirada.

    `merge` fusiona una parella; això passa la llista sencera dels noms que la
    federació escriu de dues maneres. Per a cada parella fa una cosa o l'altra:
    si el nom vell té fitxa pròpia, la fusiona amb l'oficial; si no en té -perquè
    de moment només surt a les classificacions-, en registra l'àlies perquè la
    pròxima ingesta no la creï.

    Per defecte només ensenya què faria. Cal `--aplica` per tocar res.
    """
    from fcbillar.clubs import ALIES, normalitza

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)

    noms = {normalitza(nom): nom for (nom,) in conn.execute("SELECT nom FROM clubs")}
    table = Table(title="Unificació de clubs" + ("" if aplica else " (assaig en sec)"))
    table.add_column("Nom vell", style="cyan")
    table.add_column("Oficial", style="green")
    table.add_column("Què hi fa")
    fusions = alies = 0

    for vell, oficial in sorted(ALIES.items()):
        real_oficial = noms.get(normalitza(oficial))
        if real_oficial is None:
            console.print(
                f"[red]«{oficial}» no és a la taula clubs: no hi puc fusionar "
                f"«{vell}». Repassa clubs.ALIES o fes `fcbillar import-clubs`.[/]"
            )
            raise typer.Exit(1)
        real_vell = noms.get(normalitza(vell))

        if real_vell is None:
            if aplica:
                repo.add_club_alias(vell, real_oficial)
                conn.commit()
            alies += 1
            table.add_row(vell, real_oficial, "només àlies (no té fitxa)")
            continue

        cid = repo.get_club_id_by_fcb_id(real_vell)
        n_jug = conn.execute("SELECT COUNT(*) FROM players WHERE club_id = ?", (cid,)).fetchone()[0]
        n_eq = conn.execute("SELECT COUNT(*) FROM equips WHERE club_id = ?", (cid,)).fetchone()[0]
        if aplica:
            try:
                repo.merge_clubs(real_vell, real_oficial)
            except ValueError as e:
                console.print(f"[red]{e}[/]")
                raise typer.Exit(1) from e
        fusions += 1
        table.add_row(vell, real_oficial, f"fusiona {n_jug} jugadors, {n_eq} equips")

    console.print(table)
    console.print(
        f"[green]OK {fusions} fusions i {alies} àlies.[/]"
        if aplica
        else f"[yellow]{fusions} fusions i {alies} àlies pendents. "
        f"Torna-hi amb --aplica per fer-ho.[/]"
    )

    # Duplicats que aquesta llista no veu: dues fitxes amb el MATEIX nom i
    # `fcb_id` diferent. No hi ha cap àlies a escriure -els noms ja són iguals-
    # i per això no surten a `clubs.ALIES`, però són dos clubs igualment. Va
    # passar amb el Sant Adrià: una fitxa amb els 25 jugadors i una del cens
    # buida, i el rànquing publicava l'una i la classificació l'altra, o sigui
    # que els seus quatre equips no lligaven amb els seus jugadors.
    repetits = list(
        conn.execute(
            "SELECT nom, COUNT(*) n, GROUP_CONCAT(fcb_id, ' | ') FROM clubs "
            "GROUP BY nom HAVING n > 1"
        )
    )
    if repetits:
        console.print("\n[yellow]Clubs amb el mateix nom i identificador diferent:[/]")
        for nom, quants, ids in repetits:
            console.print(f"  {nom} ({quants}): {ids}")
        console.print(
            "[dim]  Aquests no surten a clubs.ALIES perquè no hi ha cap nom a traduir. "
            "Mira quin té les dades i fusiona'ls amb `fcbillar clubs merge`.[/]"
        )


@app.command("import-temporada")
def import_temporada_cmd(
    no_clubs: bool = typer.Option(False, "--no-clubs", help="No fer import-clubs"),
    no_sync: bool = typer.Option(False, "--no-sync", help="No fer sync"),
    historical: bool = typer.Option(
        False, "--historical", help="Incloure backfill històric (~2 min sense partides)"
    ),
    historical_top: int | None = typer.Option(
        0,
        "--historical-top",
        help="Top N per modalitat al backfill històric (0=cap, None=tots, lent)",
    ),
    only_followed: bool = typer.Option(
        False, "--only-followed", help="Al historical, només seguits"
    ),
) -> None:
    """Macro: orquestra import-clubs + sync + backfill --historical en una crida."""
    settings = get_settings()
    with ScraperClient(settings) as client:
        result = import_temporada(
            client,
            include_clubs=not no_clubs,
            include_sync=not no_sync,
            include_historical=historical,
            historical_top_n=historical_top,
            only_followed=only_followed,
            settings=settings,
        )
    console.print(
        f"[green]OK import-temporada: {result.clubs_imported} clubs, "
        f"{len(result.sync_ingested)} rànquings sync, "
        f"{result.historical_processed} rànquings històrics "
        f"({result.historical_failed} fallats), "
        f"{result.historical_games_upserted} partides desades.[/]"
    )


@clubs_app.command("grups")
def clubs_grups_cmd(
    club_fcb_id: str = typer.Argument(..., help="fcb_id del club (ex: 'C.B.BANYOLES')"),
) -> None:
    """Llista grups de lliga on hi ha equip d'aquest club (requereix ingest previ)."""
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)
    grups = find_club_grups(repo, club_fcb_id)
    if not grups:
        console.print(
            f"[yellow]Cap grup trobat per '{club_fcb_id}'. "
            f"Has fet `ingest-lliga-grup` o `ingest-lliga-jornada` abans?[/]"
        )
        return
    table = Table(title=f"Grups de lliga amb equip de '{club_fcb_id}' ({len(grups)})")
    table.add_column("lliga_id", justify="right")
    table.add_column("divisio_id", justify="right")
    table.add_column("grup_id", justify="right")
    for lliga, div, grup in grups:
        table.add_row(str(lliga), str(div), str(grup))
    console.print(table)


@clubs_app.command("players")
def clubs_players_cmd(
    club_fcb_id: str = typer.Argument(..., help="fcb_id del club"),
    follow: bool = typer.Option(False, "--follow", help="Marca tots com a seguits"),
) -> None:
    """Llista jugadors que han jugat amb equip d'aquest club (derivat de games)."""
    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    repo = Repository(conn)
    players = find_club_players(repo, club_fcb_id)
    if not players:
        console.print(
            f"[yellow]Cap jugador trobat per '{club_fcb_id}'. Cal ingest previ de lliga.[/]"
        )
        return
    table = Table(title=f"Jugadors amb equip de '{club_fcb_id}' ({len(players)})")
    table.add_column("fcb_id", style="dim", justify="right")
    table.add_column("Nom", style="cyan")
    n_followed = 0
    for fcb_id, nom in players:
        table.add_row(fcb_id, nom)
        if follow:
            if repo.set_seguiment(fcb_id, True):
                n_followed += 1
    console.print(table)
    if follow:
        console.print(f"[green]OK {n_followed} jugadors marcats com a seguits.[/]")


@app.command("ingest-individuals")
def ingest_individuals_cmd(
    temporada: str = typer.Option(
        "current",
        "--temporada",
        help="Temporada (ex: '2024-2025') o 'current' per a l'actual",
    ),
    cache: bool = typer.Option(
        False,
        "--cache",
        help="Permet servir HTML de la cache (per defecte, fresc per detectar novetats)",
    ),
    historical: bool = typer.Option(
        False,
        "--historical",
        help="Ingerir TOTES les temporades (actual + històric de /ca/historial), no només una",
    ),
    torneig: int = typer.Option(
        0,
        "--torneig",
        help="Ingereix NOMÉS aquest torneig, pel seu id del portal (ex: 211), encara que "
        "ja no surti al llistat. La temporada és la que ja té a la BD, o --temporada.",
    ),
) -> None:
    """Ingest dels torneigs individuals (opens, catalans, etc.) per temporada.

    Sense arguments recorre el llistat de la temporada en curs i, a més, els
    torneigs de `pipeline.TORNEIGS_FORA_DEL_LLISTAT` que encara no tinguin
    participants. `--torneig` en força un de sol, hi sigui o no.

    Surt amb 1 si el llistat no es pot llegir o si algun torneig ha fallat,
    després d'haver desat tots els altres. Abans tot això sortia en groc i el
    pas comptava com a bo.
    """
    from fcbillar.pipeline import ErrorLlistat

    settings = get_settings()
    if torneig:
        from fcbillar.pipeline import ingest_torneig_per_id

        conn = ensure_schema(settings.db_path)
        with ScraperClient(settings) as client:
            n = ingest_torneig_per_id(
                client,
                conn,
                torneig,
                temporada=None if temporada == "current" else temporada,
                use_cache=cache,
            )
        conn.close()
        color = "green" if n["partides"] else "yellow"
        console.print(
            f"[{color}]OK torneig {torneig}: {n['divisions']} divisions, {n['partides']} partides, "
            f"{n['participants']} participants ({n['oficials']} amb classificació oficial, "
            f"{n['deduides']} deduïdes del quadre)[/]"
        )
        return
    with ScraperClient(settings) as client:
        if historical:
            result = ingest_individuals_all_temporades(
                client,
                create_missing_players=True,
                settings=settings,
                use_cache=cache,
            )
            scope = "totes les temporades"
        else:
            try:
                result = ingest_individuals_temporada(
                    client,
                    temporada=None if temporada == "current" else temporada,
                    create_missing_players=True,
                    settings=settings,
                    use_cache=cache,
                )
            except ErrorLlistat as e:
                console.print(f"[red]{e}[/]")
                raise typer.Exit(1) from e
            scope = "del llistat" if temporada == "current" else f"temporada {temporada}"
    # Zero partides no és cap èxit: vol dir que s'ha recorregut el web i no
    # se n'ha tret res. Abans això sortia com un OK i no es veia.
    color = "green" if result.total_partides else "yellow"
    console.print(
        f"[{color}]OK individuals {scope}: "
        f"{result.torneigs_processed} torneigs ({result.torneigs_failed} fallats), "
        f"{result.total_partides} partides, {result.total_participants} participants[/]"
    )
    console.print(
        f"[dim]  Classificació final: {result.classificacions_oficials} divisions amb "
        f"l'oficial de la federació, {result.classificacions_deduides} amb la posició "
        "DEDUÏDA del quadre (encara no n'hi ha d'oficial).[/]"
    )
    if result.fora_del_llistat:
        console.print(
            f"[dim]  {result.fora_del_llistat} torneigs de fora del llistat ingerits pel seu id.[/]"
        )
    if result.torneigs_failed:
        console.print(
            f"[red]{result.torneigs_failed} torneigs del llistat han fallat: mira'n el motiu "
            "al registre (línies «FAIL torneig»).[/]"
        )
        raise typer.Exit(1)


@app.command("link-individuals")
def link_individuals_cmd() -> None:
    """Vincula les partides INDIVIDUAL del rànquing amb el campionat concret.

    Creua `games` amb `torneig_partides` (resultats reals dels campionats) per
    (modalitat + parella + caramboles + entrades) i omple games.torneig_id.
    Idempotent: recalcula els vincles 'exacte' des de zero.
    """
    from fcbillar.linking import coverage_by_season, link_individual_games

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    res = link_individual_games(conn)
    conn.commit()

    console.print(
        f"[green]OK vinculació:[/] {res.linked_games} partides del rànquing vinculades "
        f"des de {res.matched_partides}/{res.torneig_partides} partides de campionat."
    )
    console.print(
        f"  no casa cap game: {res.no_game}  ·  ambigües: {res.ambiguous}  ·  "
        f"noms no resolts: {res.unresolved_players}  ·  torneig desconegut: {res.unknown_torneig}"
        f"  ·  conflictes: {res.conflicts}"
    )
    if res.conflict_samples:
        console.print(
            f"  [yellow]mostres de conflicte (game→torneig):[/] {res.conflict_samples[:5]}"
        )

    table = Table(title="Cobertura partides INDIVIDUAL per temporada")
    table.add_column("Temporada")
    table.add_column("Vinculades", justify="right")
    table.add_column("Total", justify="right")
    table.add_column("%", justify="right")
    tot = lnk = 0
    for row in coverage_by_season(conn):
        tot += row.total
        lnk += row.linked
        table.add_row(row.season or "—", str(row.linked), str(row.total), f"{row.pct}%")
    pct = round(100 * lnk / tot) if tot else 0
    table.add_row("[b]TOTAL[/]", f"[b]{lnk}[/]", f"[b]{tot}[/]", f"[b]{pct}%[/]")
    console.print(table)
    conn.close()


@app.command("clean-torneig-noms")
def clean_torneig_noms_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Mostra els canvis sense desar-los"),
) -> None:
    """Neteja els noms dels torneigs individuals (treu sufix redundant i '- ÚNICA').

    Una sola passada sobre torneigs_individuals; idempotent. El tipus (open/
    campionat) NO es desa localment: es deriva del nom net a la publicació.
    """
    from fcbillar.torneig_naming import clean_torneig_nom, torneig_tipus

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    rows = conn.execute("SELECT id, nom FROM torneigs_individuals").fetchall()
    changes = [(r["id"], r["nom"], clean_torneig_nom(r["nom"])) for r in rows]
    changes = [(i, old, new) for (i, old, new) in changes if new != old]

    for _id, old, new in changes:
        console.print(f"  [yellow]{old}[/] → [green]{new}[/]")
    if not dry_run:
        conn.executemany(
            "UPDATE torneigs_individuals SET nom=? WHERE id=?",
            [(new, i) for (i, _o, new) in changes],
        )
        conn.commit()
    n_open = sum(1 for r in rows if torneig_tipus(r["nom"]) == "open")
    console.print(
        f"[green]{'(dry-run) ' if dry_run else ''}noms netejats: {len(changes)}[/] "
        f"· tipus: {n_open} opens / {len(rows) - n_open} campionats"
    )
    conn.close()


def _fitxer_de_publicacio() -> Path:
    """On `publish-cloud` deixa els comptadors de l'última publicació.

    Al costat de la base de dades. No és cap estat que s'hagi de conservar: es
    reescriu a cada publicació i només el llegeix `comprova-frescor`.
    """
    return get_settings().db_path.with_name("darrera_publicacio.json")


@app.command("dedup-games")
def dedup_games_cmd() -> None:
    """Fusiona les partides que hi són dues vegades amb ids diferents.

    Passa quan un jugador amb fitxa provisional rep la llicència: les seves
    partides velles tornen a sortir amb un id nou. Es queda la que porta més
    context, i els enllaços amb els rànquings hi passen. Idempotent.
    """
    conn = ensure_schema(get_settings().db_path)
    fusions = Repository(conn).dedup_games()
    conn.commit()
    conn.close()
    for queda, marxa in fusions:
        console.print(f"  {marxa} → {queda}")
    console.print(f"{len(fusions)} partides duplicades fusionades")


@app.command("publish-cloud")
def publish_cloud_cmd(
    lleuger: bool = typer.Option(
        False,
        "--lleuger",
        help="Només el que es mou durant un cap de setmana de joc (lliga, copa, opens, "
        "partides pendents). Sense rànquings, partides, afiliacions ni Estadístiques.",
    ),
) -> None:
    """Publica la BD local a **Neon** (esquema `fcbillar`) per al frontend de Vercel.

    A Neon i no a Supabase: la migració es va tancar el 16/08/2026 i la còpia de
    Supabase va quedar congelada. El Data API de Neon és PostgREST igual que el
    seu, i per això les crides no van canviar —només la URL base i la
    credencial—, però el nom antic encara surt en comentaris i en el nom de la
    carpeta `supabase/migrations/`. Vegeu `MIGRACIO-NEON.md`.

    Cal `NEON_DATA_API_URL` i `NEON_SERVICE_ROLE_TOKEN` (al `.env` o a l'entorn).
    Idempotent: es pot reexecutar després de cada actualització.

    La lliga de Tres Bandes i la de 4 Modalitats que es publiquen són les que la
    federació té al seu llistat (`ingest-lliga` el desa). Per forçar-ne una:
    `FCB_LLIGA_3B_ID=<id>` i `FCB_LLIGA_4M_ID=<id>`.

    Surt amb 1 —després d'haver publicat tot el que ha pogut— si alguna part no
    s'ha publicat: una lliga que no s'ha pogut determinar, una taula que el Data
    API no coneix, o el PDF del rànquing d'opens que no s'ha trobat. Abans eren
    avisos en groc i la publicació comptava com a bona.

    `--lleuger` és per a les passades horàries de cap de setmana. Les taules
    grosses (`ranking_entries`, `games`, els rànquings d'opens, les afiliacions)
    només canvien amb la reingesta de la nit, i tornar-les a pujar cada hora era
    el que esgotava els 5 GB de transferència del pla gratuït de Neon
    (octubre de 2026). La passada diària les continua publicant senceres.
    """
    from fcbillar.cloud_sync import (
        publica_si_hi_es,
        publish_afiliacions,
        publish_calendari,
        publish_copa,
        publish_copa_encontres,
        publish_copa_player_rankings,
        publish_games,
        publish_lliga,
        publish_lliga_4m,
        publish_lliga_encontres,
        publish_lliga_player_rankings,
        publish_lliga_standings_hist,
        publish_nacional,
        publish_rfeb_partides,
        publish_open_fases,
        publish_open_grups,
        publish_open_partides,
        publish_open_ranking,
        publish_open_ranking_femeni,
        publish_opens,
        publish_pending_games,
        publish_player_clubs,
        publish_provisional_ranking,
        publish_rankings,
        publish_ronda_projectada,
        publish_rating_buckets,
    )

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    from fcbillar.en_curs import NoDeterminat

    # El que no s'ha pogut publicar. No atura res: es diu al final i fa que la
    # comanda surti amb error.
    no_publicat: list[str] = []

    def _de_lliga(nom: str, fn) -> dict[str, int]:
        """Una part de la lliga. Si no se sap quina lliga és la d'enguany, no es
        publica —es queda com estava al núvol—, s'apunta i se segueix amb la resta."""
        try:
            return fn()
        except NoDeterminat as e:
            console.print(f"[red]{nom} NO publicat: {e}[/]")
            no_publicat.append(f"{nom}: no s'ha pogut determinar quina lliga és la d'enguany")
            return {}

    try:
        counts: dict[str, int] = {}
        if not lleuger:
            counts.update(publish_rankings(on_progress=_prog))
            counts.update(publish_games(on_progress=_prog))
        # `pending_games` ha guanyat la columna `data`: mentre el Data API no la
        # vegi, avisa i segueix en comptes d'aturar la publicació sencera.
        counts.update(
            publica_si_hi_es(
                "pending_games", lambda: publish_pending_games(on_progress=_prog), _prog
            )
        )
        counts.update(publish_provisional_ranking(on_progress=_prog))
        counts.update(_de_lliga("lliga", lambda: publish_lliga(on_progress=_prog)))
        counts.update(publish_copa(on_progress=_prog))
        counts.update(publish_opens(on_progress=_prog))
        counts.update(
            _de_lliga(
                "lliga_player_rankings", lambda: publish_lliga_player_rankings(on_progress=_prog)
            )
        )
        counts.update(publish_copa_player_rankings(on_progress=_prog))
        counts.update(
            _de_lliga("lliga_encontres", lambda: publish_lliga_encontres(on_progress=_prog))
        )
        # La Lliga de 4 Modalitats, a les seves taules (`lliga4m_*`, migració
        # 0030). Mentre el Data API no les conegui, avisa i no publica res. I
        # qualsevol altra fallada es queda aquí: és una lliga a part, i que no
        # surti no ha d'aturar la resta de la publicació.
        try:
            counts.update(
                publica_si_hi_es("lliga4m", lambda: publish_lliga_4m(on_progress=_prog), _prog)
            )
        except Exception as exc:
            console.print(f"[yellow]Lliga 4 Modalitats NO publicada: {exc}[/]")
            counts["lliga4m"] = -1
        # Després de les dues lligues, que hi arxiven les temporades passades.
        counts.update(publish_lliga_standings_hist(on_progress=_prog))
        counts.update(publish_copa_encontres(on_progress=_prog))
        # Igual que les dues de sota: `open_partides` ha guanyat la columna
        # `grup_nom` i, fins que el Data API no la vegi, val més avisar que
        # aturar la publicació sencera a mig camí.
        counts.update(
            publica_si_hi_es(
                "open_partides", lambda: publish_open_partides(on_progress=_prog), _prog
            )
        )
        # Les dues taules noves d'aquesta tanda. Si el Data API encara no les
        # coneix -mitja hora de cache d'esquemes després del DDL- avisa i segueix
        # en comptes d'aturar la publicació sencera.
        counts.update(
            publica_si_hi_es("open_fases", lambda: publish_open_fases(on_progress=_prog), _prog)
        )
        counts.update(
            publica_si_hi_es("open_grups", lambda: publish_open_grups(on_progress=_prog), _prog)
        )
        # La ronda següent projectada. S'importava i no es cridava: la projecció
        # es calculava cada nit i no arribava mai al núvol, que n'ensenyava una
        # de vella. Va aïllada perquè és una lectura nostra, no una dada de la
        # federació, i que falli no ha d'aturar el que ve darrere.
        try:
            counts.update(
                publica_si_hi_es(
                    "open_ronda_projectada",
                    lambda: publish_ronda_projectada(on_progress=_prog),
                    _prog,
                )
            )
        except Exception as exc:  # noqa: BLE001
            console.print(f"[yellow]Ronda projectada NO publicada: {exc}[/]")
            counts["open_ronda_projectada"] = -1
        counts.update(
            publica_si_hi_es("nacional", lambda: publish_nacional(on_progress=_prog), _prog)
        )
        # Les partides dels fulls de la RFEB: un GPE en curs canvia cada dia.
        # Taula petita (un miler de files) i a part: que falli no atura res.
        try:
            counts.update(
                publica_si_hi_es(
                    "rfeb_partides", lambda: publish_rfeb_partides(on_progress=_prog), _prog
                )
            )
        except Exception as exc:  # noqa: BLE001
            console.print(f"[yellow]Partides de la RFEB NO publicades: {exc}[/]")
            counts["rfeb_partides"] = -1
        if not lleuger:
            counts.update(publish_open_ranking(on_progress=_prog))
            counts.update(publish_open_ranking_femeni(on_progress=_prog))
            counts.update(publish_player_clubs(on_progress=_prog))
            counts.update(
                publica_si_hi_es(
                    "afiliacions", lambda: publish_afiliacions(on_progress=_prog), _prog
                )
            )
            counts.update(publish_rating_buckets(on_progress=_prog))
            counts.update(publish_calendari(on_progress=_prog))
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error publicant al núvol: {exc}[/]")
        raise typer.Exit(code=1) from exc
    total = ", ".join(f"{k}={v}" for k, v in counts.items())
    console.print(f"[green]OK publicat a Neon (esquema fcbillar): {total}[/]")

    # Les Estadístiques (c3b) es refan amb la passada de la nit.
    if not lleuger:
        # App germana "Estadístiques": alimenta public.partides amb els games oficials i
        # pendents de FCBillar (adapta les del jugador i completa el que hi manqui; evita
        # duplicats). No fatal. Abans de computa perquè aquest usi les dades reconciliades.
        try:
            from fcbillar.cloud_sync import publish_estadistiques_partides

            c1 = publish_estadistiques_partides(on_progress=_prog)
            console.print(
                "[green]OK Estadístiques partides: "
                + ", ".join(f"{k}={v}" for k, v in c1.items())
                + "[/]"
            )
        except Exception as exc:  # noqa: BLE001
            console.print(
                f"[yellow]Avís: no s'ha pogut alimentar partides a Estadístiques: {exc}[/]"
            )

        # App germana "Estadístiques" (schema public): marca computa. No fatal.
        try:
            from fcbillar.cloud_sync import publish_estadistiques_computa

            c2 = publish_estadistiques_computa(on_progress=_prog)
            console.print(
                "[green]OK Estadístiques computa: "
                + ", ".join(f"{k}={v}" for k, v in c2.items())
                + "[/]"
            )
        except Exception as exc:  # noqa: BLE001
            console.print(f"[yellow]Avís: no s'ha pogut marcar computa a Estadístiques: {exc}[/]")

        # App germana "Estadístiques": resum de la fitxa federativa (rànquing, opens,
        # radar, palmarès). No fatal.
        try:
            from fcbillar.cloud_sync import publish_estadistiques_fitxa

            c3 = publish_estadistiques_fitxa(on_progress=_prog)
            console.print(
                "[green]OK Estadístiques fitxa: "
                + ", ".join(f"{k}={v}" for k, v in c3.items())
                + "[/]"
            )
        except Exception as exc:  # noqa: BLE001
            console.print(
                f"[yellow]Avís: no s'ha pogut publicar la fitxa a Estadístiques: {exc}[/]"
            )

    # El -1 és el que deixa cada part que no s'ha publicat (`publica_si_hi_es`, la
    # Lliga de 4 Modalitats) i el PDF del rànquing d'opens que no s'ha trobat.
    # S'ha publicat tot el que es podia; ara es diu el que no.
    #
    # La ronda projectada no hi compta, encara que també deixi un -1: és una
    # lectura nostra i no una dada de la federació, i que falli ja es va decidir
    # que no havia d'aturar res ni fer fallar la publicació.
    no_publicat += [nom for nom, n in counts.items() if n == -1 and nom != "open_ronda_projectada"]
    # Per a `comprova-frescor`, que corre al final de la reingesta i no té cap
    # altra manera de saber què ha passat aquí (el PDF del rànquing d'opens s'ha
    # aplicat? quantes pendents hi ha?). No és cap estat: es reescriu cada cop.
    import json

    if get_settings().db_path.exists():
        _fitxer_de_publicacio().write_text(
            json.dumps({"counts": counts, "no_publicat": no_publicat}, ensure_ascii=False),
            encoding="utf-8",
        )
    if no_publicat:
        console.print("[red]Publicació incompleta. No s'ha publicat:[/]")
        for nom in no_publicat:
            console.print(f"  [red]{nom}[/]")
        raise typer.Exit(1)


@app.command("comprova-frescor")
def comprova_frescor_cmd(
    passos: str = typer.Option(
        None,
        "--passos",
        help="Fitxer amb el codi de sortida de cada pas de la reingesta (nom<TAB>codi). "
        "L'escriu el workflow; sense ell només es miren les dades.",
    ),
    resum: str = typer.Option(
        None,
        "--resum",
        help="On afegir l'informe en Markdown. Per defecte, $GITHUB_STEP_SUMMARY si existeix.",
    ),
) -> None:
    """Diu, per a cada família de dades, si el que tenim és al dia.

    Compara el més nou que hi ha a la base de dades amb el que publica la
    federació —l'índex de rànquings, els llistats de lligues, d'individuals i de
    copes, i el sitemap de documents: cinc peticions— i amb el calendari de cada
    competició. En surt una taula, i la llista dels documents de la federació
    que cap pas d'ingesta no reconeix.

    Surt amb 1 si alguna comprovació falla. És el que fa que la reingesta
    nocturna acabi en vermell quan s'ha perdut alguna cosa, en comptes de sortir
    verda passi el que passi. Vegeu `fcbillar.frescor`.
    """
    import os

    from fcbillar import frescor

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    linies = None
    if passos is not None:
        # Un fitxer que no hi és vol dir que la reingesta no ha arribat a
        # escriure'l: és una llista buida, que l'informe compta com a fallada.
        fitxer_passos = Path(passos)
        linies = (
            fitxer_passos.read_text(encoding="utf-8").splitlines() if fitxer_passos.exists() else []
        )
    # El que ha deixat l'última publicació, si és d'aquesta passada. Una de fa
    # dies no diu res d'avui.
    import json
    import time

    publicacio = None
    fitxer = _fitxer_de_publicacio()
    if fitxer.exists() and time.time() - fitxer.stat().st_mtime < 36 * 3600:
        publicacio = json.loads(fitxer.read_text(encoding="utf-8")).get("counts")
    with ScraperClient(settings) as client:
        informe = frescor.comprova(
            conn, frescor.llegeix_fonts(client), linies_passos=linies, publicacio=publicacio
        )
    conn.close()

    colors = {frescor.OK: "green", frescor.AVIS: "yellow", frescor.FALLA: "red", frescor.NA: "dim"}
    taula = Table(title="Frescor de les dades")
    for columna in ("", "Família", "Tenim", "Hi hauria d'haver", "Detall"):
        taula.add_column(columna, overflow="fold")
    for f in informe.files:
        taula.add_row(f"[{colors[f.estat]}]{f.estat}[/]", f.familia, f.nostre, f.esperat, f.detall)
    console.print(taula)
    nous = informe.nous()
    console.print(
        f"\n[bold]{len(nous)} de {len(informe.documents)} documents de la federació no els "
        "llegeix cap pas[/] (informatiu):"
    )
    for d in nous:
        console.print(f"  {d.modificat or '          '}  {d.slug}")

    desti = resum or os.environ.get("GITHUB_STEP_SUMMARY")
    if desti:
        with Path(desti).open("a", encoding="utf-8") as f:
            f.write(frescor.markdown(informe) + "\n")

    if informe.falla:
        fallen = [f.familia for f in informe.files if f.estat == frescor.FALLA]
        console.print(f"\n[red]{len(fallen)} comprovacions fallen: {', '.join(fallen)}[/]")
        raise typer.Exit(1)
    console.print("\n[green]Tot al dia.[/]")


@app.command("publish-estadistiques-computa")
def publish_estadistiques_computa_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Només informa, no escriu."),
) -> None:
    """Marca `public.partides.computa` (app Estadístiques) amb la finestra oficial.

    Casa cada partida d'Estadístiques amb les que computen al rànquing federatiu
    (ranking_game_links) per signatura+data. Idempotent. Es crida també des de
    `publish-cloud`."""
    from fcbillar.cloud_sync import publish_estadistiques_computa

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    try:
        counts = publish_estadistiques_computa(on_progress=_prog, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error: {exc}[/]")
        raise typer.Exit(code=1) from exc
    total = ", ".join(f"{k}={v}" for k, v in counts.items())
    pref = "[DRY-RUN] " if dry_run else ""
    console.print(f"[green]{pref}OK: {total}[/]")


@app.command("publish-estadistiques-fitxa")
def publish_estadistiques_fitxa_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Només informa, no escriu."),
) -> None:
    """Publica el resum de la fitxa federativa (rànquing, opens, radar, palmarès) a
    `public.estadistiques_fitxa` per a l'app Estadístiques. Consistent amb la fitxa
    de FCBillar. Es crida també des de `publish-cloud`."""
    from fcbillar.cloud_sync import publish_estadistiques_fitxa

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    try:
        counts = publish_estadistiques_fitxa(on_progress=_prog, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error: {exc}[/]")
        raise typer.Exit(code=1) from exc
    total = ", ".join(f"{k}={v}" for k, v in counts.items())
    pref = "[DRY-RUN] " if dry_run else ""
    console.print(f"[green]{pref}OK: {total}[/]")


@app.command("publish-estadistiques-partides")
def publish_estadistiques_partides_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="Només informa, no escriu."),
) -> None:
    """Alimenta `public.partides` (app Estadístiques) amb les partides oficials i
    pendents de FCBillar: adapta les del jugador als valors de la federació, completa
    el que hi manqui (sèrie, competició, lloc, data), normalitza el nom del rival i
    insereix les que falten (sense duplicar). Es crida també des de `publish-cloud`."""
    from fcbillar.cloud_sync import publish_estadistiques_partides

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    try:
        counts = publish_estadistiques_partides(on_progress=_prog, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error: {exc}[/]")
        raise typer.Exit(code=1) from exc
    total = ", ".join(f"{k}={v}" for k, v in counts.items())
    pref = "[DRY-RUN] " if dry_run else ""
    console.print(f"[green]{pref}OK: {total}[/]")


@app.command("publish-live-opens")
def publish_live_opens_cmd(
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Ho llegeix tot i no escriu ni esborra res al núvol."
    ),
    inclou_tancats: bool = typer.Option(
        False,
        "--inclou-tancats",
        help="També els opens ja acabats. Només amb --dry-run: és per provar el lector.",
    ),
    max_opens: int | None = typer.Option(
        None, "--max-opens", help="Atura't quan n'hagis llegit tants amb fases."
    ),
    marca_net: Path | None = typer.Option(
        None,
        "--marca-net",
        help="Fitxer que recorda que el núvol ja és net: si hi és i no hi ha res en "
        "directe, no es toca Neon. És per al bucle del cap de setmana.",
    ),
) -> None:
    """Bolca l'estat EN VIU dels Opens en curs a Neon (taula `open_live`).

    Raspa la federació en directe (pàgines públiques, sense login) i puja l'estat
    de cada Open en curs perquè l'app web en mostri el seguiment en temps real.
    Totes les modalitats; s'exclouen els femenins i els ja tancats. Idempotent —
    pensat per executar-se sovint des d'un job programat (p.ex. GitHub Action).
    Cal NEON_DATA_API_URL i NEON_SERVICE_ROLE_TOKEN (al .env o a l'entorn).

    Surt amb 3 si alguna pàgina de la federació no té la forma esperada (el web
    ha canviat i el lector s'ha de refer) i amb 1 per qualsevol altre error. Que
    no hi hagi cap open en joc no és cap error: surt amb 0 i `live_opens=0`.

    `--dry-run --inclou-tancats --max-opens 1` és la prova de fum: llegeix
    l'últim open del llistat, encara que estigui acabat, i falla si no en sap
    treure les fases. És el que corre cada nit, perquè el dia que el web canviï
    se sàpiga abans del cap de setmana de l'open i no després.
    """
    from fcbillar.cloud_sync import publish_live_opens

    if inclou_tancats and not dry_run:
        console.print("[red]--inclou-tancats només es pot fer servir amb --dry-run.[/]")
        raise typer.Exit(code=2)

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    try:
        counts = publish_live_opens(
            on_progress=_prog,
            dry_run=dry_run,
            include_closed=inclou_tancats,
            max_opens=max_opens,
            marca_net=marca_net,
        )
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error publicant els opens en directe: {exc}[/]")
        raise typer.Exit(code=1) from exc
    total = ", ".join(f"{k}={v}" for k, v in counts.items())
    if counts.get("errors_estructura"):
        console.print(
            f"[red]ERROR opens en directe: {total}. Alguna pàgina de la federació no té "
            f"la forma esperada: el lector (fcb_opens/scraper/open_live.py) s'ha de revisar.[/]"
        )
        raise typer.Exit(code=3)
    if counts.get("errors"):
        console.print(f"[red]ERROR opens en directe: {total}[/]")
        raise typer.Exit(code=1)
    if inclou_tancats and not counts.get("live_opens"):
        # La prova de fum no ha trobat cap open amb fases per llegir. Passa a
        # principi de temporada i no és cap error, però no ha provat res.
        console.print(
            f"[yellow]Cap open amb fases al llistat: no s'ha pogut provar res ({total})[/]"
        )
        return
    pref = "[DRY-RUN] " if dry_run else ""
    console.print(f"[green]{pref}OK opens en directe publicats: {total}[/]")
    if marca_net is not None and not counts.get("partida_prevista", 1):
        # Codi 4: tot bé, però no hi ha cap partida prevista ara; el bucle del
        # workflow (l'únic que passa --marca-net) espaia la passada següent.
        # L'escriptori i la prova de la reingesta no el reben.
        raise typer.Exit(code=4)


@app.command("hi-ha-competicio-avui")
def hi_ha_competicio_avui_cmd() -> None:
    """Diu si avui hi ha partides d'algun open en directe (segons `open_live`).

    Escriu `competicio=true|false` (també a `$GITHUB_OUTPUT` si hi és). El fa
    servir el workflow en directe per llançar-se entre setmana només els dies
    que hi ha competició. Si no es pot llegir Neon, diu que sí: és millor un
    bucle de més que perdre un dia d'open.
    """
    import os

    from fcbillar.cloud_sync import competicio_avui

    try:
        hi_ha = competicio_avui()
    except Exception as exc:  # noqa: BLE001
        console.print(f"[yellow]No s'ha pogut llegir open_live ({exc}): ho dono per sí.[/]")
        hi_ha = True
    linia = f"competicio={'true' if hi_ha else 'false'}"
    print(linia)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(linia + "\n")


@app.command("avisa-reingesta")
def avisa_reingesta_cmd() -> None:
    """Avisos push dels resultats nous del Banyoles: lliga, Copa i campionats.

    Va després de `publish-cloud`, a la reingesta. Llegeix de Neon el que s'hi
    acaba de publicar i envia a cada dispositiu subscrit (la campana de la PWA)
    els tipus que hi té marcats. Cal VAPID_PRIVATE_KEY a l'entorn. Els opens en
    directe s'avisen des de `publish-live-opens`.
    """
    from fcbillar.avisos import avisa_reingesta
    from fcbillar.cloud_sync import get_client

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    counts = avisa_reingesta(get_client(), _prog)
    console.print(f"[green]avisos: {', '.join(f'{k}={v}' for k, v in counts.items())}[/]")


@app.command("marcadors-directe")
def marcadors_directe_cmd(
    club: str = typer.Option("SANT ADRIA", "--club", help="Club organitzador (canals a CANALS)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Llegeix i no escriu res al núvol."),
    estat: Path | None = typer.Option(
        None, "--estat", help="Fitxer JSON amb les lectures anteriors (entrades a la pausa)."
    ),
    registre: Path | None = typer.Option(
        None, "--registre", help="Fitxer JSONL on s'afegeix cada lectura, per comparar-les."
    ),
) -> None:
    """Prova: llegeix el marcador de l'emissió en directe de cada billar de l'open.

    Una passada: miniatura en directe de YouTube de cada billar, OCR del marcador,
    i una fila per partida a `fcbillar.open_live_scores` (el bloc «En joc ara» de
    l'open en directe). Cal tesseract-ocr i yt-dlp (o YTDLP amb l'ordre sencera).
    """
    import json
    import os
    from dataclasses import asdict

    from fcb_opens import marcadors_directe as md

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    anteriors: dict = {}
    if estat and estat.exists():
        for d in json.loads(estat.read_text()):
            anteriors[d["video_id"]] = md.Lectura(**d)
    lectures = md.passada(
        club.upper(),
        anteriors=anteriors,
        ytdlp=os.environ.get("YTDLP", "yt-dlp"),
        proxy=os.environ.get("YTDLP_PROXY") or None,
        prog=_prog,
    )
    if estat:
        estat.write_text(json.dumps([asdict(x) for x in lectures], ensure_ascii=False))
    if registre:
        with registre.open("a") as f:
            for x in lectures:
                f.write(json.dumps(asdict(x), ensure_ascii=False) + "\n")

    # Sense cap partida d'open en joc, el codi 4 diu al workflow que pot espaiar
    # la passada següent. Tampoc no cal consultar Neon.
    if not any("OPEN" in md._pla(x.titol) for x in lectures):
        console.print("[dim]Cap partida d'open en directe.[/]")
        raise typer.Exit(4)

    # L'open en directe del club i els seus grups.
    division_id, grups = None, {}
    if dry_run:
        from fcb_opens.scraper.open_live import fetch_individuals_llistat, fetch_live_state
        from fcb_opens.snapshot_live import _state_payload

        for e in fetch_individuals_llistat():
            if "OPEN" in e.name.upper() and md._pla(club) in md._pla(e.name):
                st = fetch_live_state(e.division_id)
                if st.phases:
                    division_id, grups = e.division_id, md.grups_del_payload(_state_payload(st, ""))
                    break
    else:
        from fcbillar.cloud_sync import _upsert, get_client

        sb = get_client()
        for r in (
            sb.table("open_live").select("fcb_division_id,name,payload_json").execute().data or []
        ):
            if md._pla(club) in md._pla(r.get("name") or ""):
                p = r["payload_json"]
                division_id, grups = (
                    r["fcb_division_id"],
                    md.grups_del_payload(json.loads(p) if isinstance(p, str) else p),
                )
                break
    if division_id is None:
        console.print(f"[yellow]Cap open en directe de {club}: no es desa res.[/]")
        raise typer.Exit(4)
    files = [
        f
        for x in lectures
        if x.estat in ("joc", "pausa")
        and (f := md.fila_per_al_grup(x, division_id, grups)) is not None
    ]
    for f in files:
        console.print(
            f"  {f['group_label']}: {f['player_a']} {f['car_a']} - {f['car_b']} {f['player_b']}"
            f" ({f['entrades']} e.){' · acabada' if f['finished'] else ''}"
        )
    if dry_run or not files:
        console.print(
            f"[green]{len(files)} marcadors{' (dry-run, no es desa)' if dry_run else ''}[/]"
        )
        return
    _upsert(sb, "open_live_scores", files, "video_id", _prog)
    # El club torna a engegar sovint l'emissió d'una partida, amb un vídeo nou: la
    # fila del vídeo anterior quedava i la partida sortia dues vegades a «En joc
    # ara» (Yáñez–Deibis, grup U de Sant Adrià, 2026-11-29). Fora les de l'open
    # que ja no són cap emissió en directe.
    vius = sorted({f["video_id"] for f in files})
    sb.table("open_live_scores").delete().eq("fcb_division_id", division_id).not_.in_(
        "video_id", vius
    ).execute()


@app.command("avisa-prova")
def avisa_prova_cmd() -> None:
    """Envia un avís de prova a cada dispositiu subscrit i diu què ha respost el
    servei de push. Cal VAPID_PRIVATE_KEY a l'entorn. Es llança a mà des del
    workflow «Avisos: prova d'enviament»."""
    from fcbillar.avisos import avisa_prova
    from fcbillar.cloud_sync import get_client

    def _prog(level: str, msg: str) -> None:
        console.print(f"[dim]  {msg}[/]" if level == "ok" else f"[yellow]{msg}[/]")

    counts = avisa_prova(get_client(), _prog)
    console.print(f"[green]avisos de prova: {', '.join(f'{k}={v}' for k, v in counts.items())}[/]")
    if not counts["acceptats"]:
        raise typer.Exit(1)


@app.command("project-open-ranking")
def project_open_ranking_cmd(
    pdf: str = typer.Argument(..., help="PDF 'RÀNQUING INICIAL' de l'open"),
    season: str | None = typer.Option(None, "--season", help="Temporada, ex: 2025-2026"),
    division_id: int | None = typer.Option(
        None,
        "--division-id",
        help="fcb_division_id sintètic (negatiu). Per defecte, derivat del nom de l'open.",
    ),
    modality: str | None = typer.Option(
        None, "--modality", help="Modalitat (per defecte, derivada del nom o 'Tres Bandes')."
    ),
    horaris: str | None = typer.Option(
        None,
        "--horaris",
        help="PDF 'HORARIS' de l'open: enganxa dia/billar/hores a cada grup.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="No publica; només mostra el resum."),
    json_out: bool = typer.Option(
        False, "--json", help="Imprimeix una línia JSON final amb el resum (per al watcher)."
    ),
) -> None:
    """Genera un OPEN EN CURS *projectat* des del rànquing inicial (abans del sorteig FCB).

    Parseja el PDF oficial 'RÀNQUING INICIAL', genera els grups de TOTES les fases
    (reglament Art. VIII-IX; la sembra de l'Art. XVIII ja ve aplicada per la
    federació a la columna Posició) i el publica a `fcbillar.open_live` amb un
    `fcb_division_id` sintètic NEGATIU i el marcador `projected`. El web el mostra
    com un open 'En directe' amb el badge 'projecció · no oficial'. Quan la federació
    publiqui els grups reals, la propera `publish-live-opens` el substitueix pel
    seguiment real (mateix nom) i esborra la projecció.
    Cal NEON_DATA_API_URL i NEON_SERVICE_ROLE_TOKEN (al .env o a l'entorn).
    """
    import zlib
    from datetime import datetime, timezone
    from pathlib import Path

    from fcb_opens.projection import (
        build_projection_from_seeded,
        projection_to_live_payload,
    )
    from fcb_opens.scraper.ranking_inicial_pdf import parse_ranking_inicial_pdf
    from fcbillar.cloud_sync import (
        _enrich_live_payload,
        _open_modality,
        _upsert,
        get_client,
    )

    pdf_path = Path(pdf)
    if not pdf_path.exists():
        console.print(f"[red]No existeix el PDF: {pdf_path}[/]")
        raise typer.Exit(code=1)

    ranking = parse_ranking_inicial_pdf(pdf_path)
    n = ranking.num_players
    if n == 0:
        console.print("[red]No s'ha llegit cap jugador del PDF (format inesperat?).[/]")
        raise typer.Exit(code=1)

    schedule_by_group: dict[str, dict] | None = None
    if horaris:
        horaris_path = Path(horaris)
        if not horaris_path.exists():
            console.print(f"[red]No existeix el PDF d'horaris: {horaris_path}[/]")
            raise typer.Exit(code=1)
        from fcb_opens.scraper.horaris_pdf import parse_horaris_pdf

        schedule_by_group = parse_horaris_pdf(horaris_path)
        console.print(f"[dim]Horaris: {len(schedule_by_group)} grups amb dia/billar/hores.[/]")

    try:
        proj = build_projection_from_seeded(ranking, season=season)
    except NotImplementedError as exc:
        console.print(
            f"[red]No es pot projectar amb N={n} inscrits: {exc}[/]\n"
            f"[dim]El generador cobreix N parell dins [64,128].[/]"
        )
        raise typer.Exit(code=1) from exc

    name = proj["name"]
    if division_id is None:
        # id sintètic estable i negatiu: el mateix open sempre cau a la mateixa
        # fila, així una re-càrrega ACTUALITZA en lloc de duplicar.
        division_id = -(zlib.crc32(name.encode("utf-8")) % 2_000_000 + 1)
    elif division_id >= 0:
        console.print(
            "[yellow]Avís: --division-id hauria de ser negatiu per no xocar amb divisions reals de la FCB.[/]"
        )

    mod = modality or _open_modality(name) or "Tres Bandes"
    struct = " · ".join(f"{v} {k}" for k, v in proj["structure"].items())
    console.print(
        f"[bold]{name}[/]\n"
        f"[dim]{n} inscrits · {struct} + Fase Final · modalitat: {mod} · id sintètic: {division_id}[/]"
    )
    for w in proj.get("warnings", []):
        mark = "⛔" if w["level"] == "error" else "⚠️" if w["level"] == "warning" else "ℹ️"
        console.print(f"[dim]  {mark} {w['message']}[/]")

    if dry_run:
        console.print("[dim]DRY-RUN: no s'ha publicat res.[/]")
        if json_out:
            import json as _json

            typer.echo(
                _json.dumps(
                    {
                        "division_id": division_id,
                        "open_name": name,
                        "n_players": n,
                        "modality": mod,
                        "dry_run": True,
                    }
                )
            )
        return

    sb = get_client()
    fetched_at = datetime.now(timezone.utc).isoformat()
    payload = projection_to_live_payload(
        proj,
        division_id=division_id,
        fetched_at=fetched_at,
        schedule_by_group=schedule_by_group,
    )
    try:
        _enrich_live_payload(payload, sb, open_name=name, division_id=division_id)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[yellow]No s'han pogut resoldre els enllaços de jugador: {exc}[/]")

    row = {
        "fcb_division_id": division_id,
        "name": name,
        "modality": mod,
        "payload_json": payload,
        "captured_at": fetched_at,
        "updated_at": fetched_at,
    }
    try:
        _upsert(
            sb, "open_live", [row], "fcb_division_id", lambda _l, m: console.print(f"[dim]  {m}[/]")
        )
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error publicant a open_live: {exc}[/]")
        raise typer.Exit(code=1) from exc

    n_links = len(payload.get("player_ids") or {})
    console.print(
        f"[green]OK: open projectat publicat a open_live (id {division_id}, "
        f"{n_links} jugadors enllaçats).[/]\n"
        f"[dim]Visible a la PWA: /opens/directe/{division_id}[/]"
    )
    if json_out:
        import json as _json

        typer.echo(
            _json.dumps(
                {
                    "division_id": division_id,
                    "open_name": name,
                    "n_players": n,
                    "modality": mod,
                    "n_links": n_links,
                }
            )
        )


@app.command("remove-projected-open")
def remove_projected_open_cmd(
    division_id: int | None = typer.Argument(
        None,
        help="id sintètic negatiu a esborrar. Sense argument, --all esborra totes les projeccions.",
    ),
    all_: bool = typer.Option(
        False, "--all", help="Esborra TOTES les projeccions (files amb id negatiu)."
    ),
) -> None:
    """Retira una projecció d'open (o totes) de `open_live`.

    Escapatòria manual: normalment `publish-live-opens` ja retira la projecció
    quan la federació publica el sorteig real, però si els noms no casen la pots
    treure a mà aquí.
    """
    from fcbillar.cloud_sync import get_client

    sb = get_client()
    q = sb.table("open_live").delete()
    if all_:
        q = q.lt("fcb_division_id", 0)
    elif division_id is not None:
        if division_id >= 0:
            console.print("[red]Aquesta comanda només esborra projeccions (id negatiu).[/]")
            raise typer.Exit(code=1)
        q = q.eq("fcb_division_id", division_id)
    else:
        console.print("[red]Indica un id negatiu o --all.[/]")
        raise typer.Exit(code=1)
    try:
        res = q.execute()
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]Error esborrant: {exc}[/]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]OK: {len(res.data or [])} projeccio(ns) retirada(es).[/]")


@app.command("set-open-prize-ranking")
def set_open_prize_ranking_cmd(
    division_id: int = typer.Argument(..., help="fcb_division_id de l'open en curs"),
    num_seq: int | None = typer.Option(
        None, "--num-seq", help="num_seq del rànquing 3B a aplicar als premis"
    ),
    month: str | None = typer.Option(
        None, "--month", help="Mes del rànquing 3B (AAAA-MM); es resol a num_seq"
    ),
    clear: bool = typer.Option(
        False, "--clear", help="Treu el pin (torna al darrer rànquing publicat)"
    ),
) -> None:
    """Fixa quin rànquing de 3 bandes s'usa per als PREMIS d'un open (el vigent en
    el moment de la convocatòria). La propera `publish-live-opens` l'hi aplicarà i
    el web ho mostrarà per a tothom. Sense pin → darrer rànquing publicat."""
    from fcbillar.cloud_sync import get_client, set_open_prize_num_seq

    if clear:
        set_open_prize_num_seq(division_id, None)
        console.print(
            f"[green]Pin tret per a la divisió {division_id} (s'usarà el darrer rànquing).[/]"
        )
        return

    seq = num_seq
    if seq is None and month:
        try:
            year, mon = (int(x) for x in month.split("-"))
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]--month ha de ser AAAA-MM (ex: 2026-04). Rebut: {month!r}[/]")
            raise typer.Exit(code=1) from exc
        rows = (
            get_client()
            .table("rankings")
            .select("num_seq")
            .eq("modalitat_codi", 1)
            .eq("any_pub", year)
            .eq("mes_pub", mon)
            .execute()
        ).data or []
        if not rows:
            console.print(f"[red]No hi ha rànquing 3B publicat per {year}-{mon:02d}.[/]")
            raise typer.Exit(code=1)
        seq = int(rows[0]["num_seq"])
    if seq is None:
        console.print("[red]Cal indicar --num-seq N o --month AAAA-MM (o --clear).[/]")
        raise typer.Exit(code=1)

    set_open_prize_num_seq(division_id, seq)
    console.print(
        f"[green]Divisió {division_id}: premis amb rànquing 3B num_seq={seq}. "
        f"Republica amb 'fcbillar publish-live-opens'.[/]"
    )


@app.command("ingest-copa")
def ingest_copa_cmd(
    edicio: int = typer.Argument(
        None, help="ID d'edició de la Copa (ex: 7). Sense id, les que la federació té obertes."
    ),
    jornada: int | None = typer.Option(
        None, "--jornada", help="Limita a una jornada concreta (per defecte, totes)"
    ),
    cache: bool = typer.Option(
        False, "--cache", help="Permet servir HTML de la cache (per defecte, fresc)"
    ),
) -> None:
    """Ingest d'una edició de Copa: jornades, grups, encontres i partides.

    Sense id s'ingereixen les edicions del llistat de la federació
    (`copa/llistat`), que és el que fa la reingesta nocturna. Fins a l'octubre de
    2026 la nocturna duia l'edició escrita —la 7, de la 2025-26—: la tornava a
    baixar sencera cada nit, vuitanta peticions per a una copa acabada, i el dia
    que la federació n'obrís una de nova no l'hauria demanat ningú.

    Si el llistat és buit no hi ha res a fer i surt bé: la Copa es juga al maig i
    al juny, i la resta de l'any no n'hi ha cap d'oberta. Si la pàgina no porta
    el llistat, o una fila no diu de quina edició és, surt amb 1.
    """
    settings = get_settings()
    if edicio is None:
        from fcbillar.scraper import urls as U
        from fcbillar.scraper.parsers import parse_copa_llistat

        with ScraperClient(settings) as client:
            llistat = parse_copa_llistat(client.fetch_html(U.copa_llistat(), use_cache=False))
        if llistat is None:
            console.print(
                "[red]La pàgina de copes no porta el llistat (taula «Copa / Estat»): "
                "ha canviat de forma. No sé si n'hi ha cap d'oberta.[/]"
            )
            raise typer.Exit(1)
        obertes, descartades = llistat
        darrera = (
            ensure_schema(settings.db_path)
            .execute("SELECT MAX(edicio_id) FROM copa_jornades")
            .fetchone()[0]
        )
        if descartades:
            console.print(
                f"[red]{len(descartades)} copes al llistat sense id d'edició que sàpiga "
                f"llegir ({', '.join(descartades)}). L'última que tenim és la {darrera}: "
                "mira-ho al portal i passa-la a mà, `fcbillar ingest-copa <id>`.[/]"
            )
            raise typer.Exit(1)
        if not obertes:
            console.print(
                f"[green]Cap copa oberta al llistat de la federació.[/] "
                f"[dim]L'última ingerida és l'edició {darrera}; no es torna a baixar.[/]"
            )
            return
        console.print(
            "[cyan]Copes obertes: "
            + ", ".join(f"{c.edicio_id} {c.nom} ({c.estat})" for c in obertes)
            + "[/]"
        )
        fallades = 0
        for c in obertes:
            try:
                ingest_copa_cmd(edicio=c.edicio_id, jornada=jornada, cache=cache)
            except typer.Exit as surt:
                fallades += 1 if surt.exit_code else 0
        if fallades:
            raise typer.Exit(1)
        return

    ja_en_tenia = (
        ensure_schema(settings.db_path)
        .execute("SELECT COUNT(*) FROM copa_jornades WHERE edicio_id = ?", (edicio,))
        .fetchone()[0]
    )
    with ScraperClient(settings) as client:
        result = ingest_copa_edicio(
            client, edicio, jornada=jornada, use_cache=cache, settings=settings
        )
    if not result.jornades and ja_en_tenia and jornada is None:
        # D'una edició que ja teníem no en surt ni una jornada: la pàgina ha
        # canviat o el portal no respon. Una copa acabada d'obrir, sense
        # jornades encara, no és cap error.
        console.print(
            f"[red]Copa edició {edicio}: cap jornada, i a la base de dades n'hi ha "
            f"{ja_en_tenia}. La font ha desaparegut o ha canviat de forma.[/]"
        )
        raise typer.Exit(1)
    console.print(
        f"[green]OK copa edició {edicio}: {result.jornades} jornades, "
        f"{result.grups} grups, {result.encontres} encontres, "
        f"{result.partides} partides.[/]"
    )


@app.command("open-import-inscrits")
def open_import_inscrits_cmd(
    pdf: str = typer.Argument(..., help="Ruta al PDF 'LLISTAT D'INSCRITS PER CLUBS'"),
    season: str = typer.Option("2025-2026", "--season", help="Temporada de l'Open"),
    name: str = typer.Option(
        "",
        "--name",
        help="Nom de l'Open (per defecte, el llegit del PDF)",
    ),
) -> None:
    """Importa el llistat d'inscrits d'un Open i en genera el quadre projectat.

    Sembra el camp segons l'Art. XVIII i construeix l'estructura de fases/grups
    (Art. VIII-IX) abans que la federació publiqui els grups. El resultat es
    desa a la BD d'opens (data/fcb_opens.db) i es veu a la pestanya Opens.
    """
    import re as _re
    from datetime import datetime, timezone
    import json as _json

    from fcb_opens import db as _odb
    from fcb_opens.paths import resolve_db_path
    from fcb_opens.projection import build_projection
    from fcb_opens.scraper.inscrits_pdf import parse_inscrits_pdf

    inscrits = parse_inscrits_pdf(pdf)
    if not inscrits.entries:
        console.print("[red]No s'ha pogut llegir cap inscrit del PDF.[/]")
        raise typer.Exit(code=1)

    # Resol cada nom d'inscrit → fcb_id del jugador ja existent a FCBillar, perquè
    # el quadre projectat enllaci a la fitxa del jugador. El PDF de vegades omet
    # l'espai després de la coma ("COGNOM,NOM"); provem també la variant normalitzada.
    settings = get_settings()
    fcb_conn = ensure_schema(settings.db_path)
    repo = Repository(fcb_conn)

    def _resolve_fcb_id(nom: str) -> str | None:
        fid = repo.get_player_fcb_id_by_nom(nom)
        if fid:
            return fid
        alt = _re.sub(r",\s*", ", ", nom)
        return repo.get_player_fcb_id_by_nom(alt) if alt != nom else None

    # Punts actuals al Rànquing Català d'Opens (suma dels últims 5 opens) per nom,
    # per donar context a cada cap de sèrie. Best-effort: si la BD d'opens no en té,
    # el mapa queda buit i no passa res.
    db_path = resolve_db_path()
    _odb.init_db(db_path)
    conn = _odb.connect(db_path)
    points_by_name: dict[str, int] = {}
    try:
        from fcb_opens.reglament.ranquing_opens import compute_opens_ranking

        for entry in compute_opens_ranking(conn):
            points_by_name[entry.display_name] = entry.total_points
    except Exception:  # noqa: BLE001 — context only, never block the import
        points_by_name = {}

    try:
        proj = build_projection(
            inscrits,
            season=season,
            resolve_fcb_id=_resolve_fcb_id,
            opens_points_by_name=points_by_name,
        )
    except NotImplementedError as exc:
        fcb_conn.close()
        conn.close()
        console.print(
            f"[red]No es pot generar el quadre per a {len(inscrits.entries)} inscrits: {exc}[/]"
        )
        raise typer.Exit(code=1) from exc
    fcb_conn.close()
    n_linked = sum(1 for s in proj["seeds"] if s.get("fcb_id"))
    open_name = name or proj["name"]
    proj["name"] = open_name

    try:
        existing = _odb.find_projection_by_name(conn, open_name)
        proj_id = _odb.save_projection(
            conn,
            name=open_name,
            season=season,
            num_inscriptions=proj["num_inscriptions"],
            source_pdf=pdf,
            payload_json=_json.dumps(proj, ensure_ascii=False),
            created_at=datetime.now(timezone.utc).isoformat(),
            replace_id=existing["id"] if existing else None,
        )
    finally:
        conn.close()

    struct = ", ".join(f"{k}={v}" for k, v in proj["structure"].items())
    console.print(
        f"[green]OK '{open_name}': {proj['num_inscriptions']} inscrits "
        f"({n_linked} enllaçats a fitxa), estructura {struct} → projecció #{proj_id} desada.[/]"
    )


@app.command("ingest-nacional")
def ingest_nacional_cmd(
    pdfs: list[str] = typer.Argument(..., help="PDF de jornada o de classificació de jugadors."),
    divisio: str = typer.Option("1", "--divisio", help="honor, 1 o 2."),
    temporada: str | None = typer.Option(
        None, "--temporada", help="«2026-2027». Si no es diu, surt de la data de les jornades."
    ),
) -> None:
    """Desa PDF de la Lliga Nacional de la RFEB.

    La federació espanyola no té web de competició: penja un PDF per jornada i un
    amb la classificació de jugadors. Se n'hi poden passar uns quants de cop, de
    la mateixa divisió; cadascun es reconeix sol.

    Si un PDF no es pot llegir, s'avisa i no se'n desa res d'aquell: els altres
    segueixen. Tot va a les taules `nacional_*`, a part de la federació catalana.
    """
    from fcbillar import lliga_nacional as LN

    conn = ensure_schema(get_settings().db_path)
    de_jugadors: list[str] = []
    calendaris: list[str] = []
    errors = 0
    for pdf in pdfs:
        try:
            jornada = LN.llegeix_jornada(pdf)
        except LN.FormatDesconegut as e_jornada:
            # No és una jornada: potser és la classificació de jugadors o el
            # calendari, que no diuen de quina temporada són i s'han de desar
            # quan ja se sap.
            try:
                LN.llegeix_classificacio_de_jugadors(pdf)
            except LN.FormatDesconegut:
                try:
                    LN.llegeix_calendari(pdf)
                except LN.FormatDesconegut:
                    console.print(f"[red]{pdf}: no l'he pogut llegir[/] ({e_jornada})")
                    errors += 1
                    continue
                calendaris.append(pdf)
                continue
            de_jugadors.append(pdf)
            continue
        desada = LN.desa_jornada(conn, jornada, divisio, temporada)
        temporada = temporada or desada
        encontres = sum(len(g.encontres) for g in jornada.grups)
        console.print(
            f"  jornada {jornada.numero} ({jornada.data or 'sense data'}): "
            f"{len(jornada.grups)} grups, {encontres} encontres · {desada}"
        )

    for pdf in de_jugadors:
        if temporada is None:
            console.print(
                f"[red]{pdf}: és una classificació de jugadors i no sé de quina temporada.[/] "
                "Passa-la amb --temporada o juntament amb una jornada."
            )
            errors += 1
            continue
        n = LN.desa_classificacio_de_jugadors(
            conn, LN.llegeix_classificacio_de_jugadors(pdf), divisio, temporada
        )
        console.print(f"  classificació de jugadors: {n} jugadors · {temporada}")

    # El calendari, l'últim: només omple les jornades que no tenen resultat.
    for pdf in calendaris:
        del_calendari = LN.llegeix_calendari(pdf)
        desada = temporada or next(
            (LN.temporada_de(e.data) for e in del_calendari if e.data is not None), None
        )
        if desada is None:
            console.print(f"[red]{pdf}: és un calendari i no sé de quina temporada.[/]")
            errors += 1
            continue
        n = LN.desa_calendari(conn, del_calendari, divisio, desada)
        console.print(f"  calendari: {n} encontres per jugar · {desada}")
    conn.close()
    if errors:
        raise typer.Exit(1)


@app.command("nacional-historic")
def nacional_historic_cmd(
    carpetes: list[str] = typer.Argument(  # noqa: B008
        ..., help="Carpetes amb PDF, de menys a més preferent: l'última mana."
    ),
    abans_de: str = typer.Option(
        "2026-2027", "--abans-de", help="Primera temporada que NO es toca (la que és en curs)."
    ),
) -> None:
    """Carrega a la BBDD local temporades passades de la Lliga Nacional.

    No publica res: després, `fcbillar publish-nacional`. Tornar-ho a executar
    reemplaça el que ja hi ha, no ho duplica.
    """
    from collections import Counter
    from pathlib import Path

    from fcbillar.nacional_historic import carrega

    conn = ensure_schema(get_settings().db_path)
    res = carrega(conn, [Path(c) for c in carpetes], abans_de)
    conn.close()
    for r in res:
        if r.estat != "desat":
            console.print(f"[dim]{r.estat}[/] {r.fitxer}: {r.detall}")
    console.print(dict(Counter(r.estat for r in res)))


@app.command("rfeb-individuals")
def rfeb_individuals_cmd(
    carpeta: str = typer.Argument(  # noqa: B008
        ..., help="Carpeta amb els PDF de la web vella de la RFEB (una subcarpeta per any)."
    ),
    detall: bool = typer.Option(  # noqa: B008
        False, "--detall", help="Una línia per cada fitxer no desat, no només el resum."
    ),
) -> None:
    """Carrega les classificacions finals dels campionats individuals de la RFEB.

    Campionats i Grans Premis d'Espanya i opens de totes les modalitats de
    carambola. Una prova es desa sencera o no es desa; tornar-ho a executar
    la reemplaça, no la duplica, i si dos fitxers són la mateixa prova només
    se'n desa un.
    """
    from pathlib import Path

    from fcbillar.rfeb_individuals_carrega import carrega, cobertura, per_categoria, resum

    arrel = Path(carpeta)
    if not arrel.is_dir():
        console.print(f"[red]No existeix la carpeta {carpeta}[/]")
        raise typer.Exit(1)
    conn = ensure_schema(get_settings().db_path)
    res = carrega(conn, arrel)
    if detall:
        for r in res:
            if r.estat != "desat":
                console.print(f"[dim]{r.estat}[/] {r.fitxer}: {r.motiu} {r.detall}")
    for estat, motius in resum(res).items():
        console.print(f"[bold]{estat}[/] ({sum(motius.values())})")
        for motiu, n in motius.most_common():
            if estat != "desat":
                console.print(f"  {n:4d}  {motiu}")

    cob = cobertura(conn)
    modalitats = sorted({m for fila in cob.values() for m in fila})
    taula = Table(title="Proves desades per temporada i modalitat")
    taula.add_column("temporada")
    for m in modalitats:
        taula.add_column(m, justify="right")
    taula.add_column("total", justify="right")
    for temporada, fila in cob.items():
        taula.add_row(
            temporada,
            *(str(fila.get(m, "")) for m in modalitats),
            str(sum(fila.values())),
        )
    console.print(taula)
    console.print("Per categoria:", per_categoria(conn))
    conn.close()


@app.command("rfeb-palmares")
def rfeb_palmares_cmd(
    totes: bool = typer.Option(  # noqa: B008
        False, "--totes", help="També les que coincideixen, no només les que no quadren."
    ),
) -> None:
    """Contrasta el podi de cada Campionat d'Espanya carregat amb el palmarès de medalles.

    No corregeix res: només diu quins campionats tenen un podi diferent al de la
    llista de medalles de la RFEB, i quins no hi són.
    """
    from collections import Counter

    from fcbillar.rfeb_palmares import compara

    conn = ensure_schema(get_settings().db_path)
    res = compara(conn)
    conn.close()
    console.print(dict(Counter(c.estat for c in res)))
    for c in res:
        if c.estat == "coincideix" and not totes:
            continue
        console.print(
            f"[bold]{c.estat}[/] {c.prova_id} ({c.any_edicio or '?'})",
            f"  palmarès:      {', '.join(c.palmares) or '-'}",
            f"  classificació: {', '.join(c.classificacio) or '-'}",
            sep="\n",
        )


@app.command("nacional-candidats")
def nacional_candidats_cmd(
    pdfs: list[str] = typer.Argument(  # noqa: B008
        None, help="Classificacions de jugadors en PDF, de la divisió de `--divisio`."
    ),
    divisio: str = typer.Option("1", "--divisio", help="honor, 1 o 2. Només amb PDF."),
    sortida: str = typer.Option("fonts/nacional/fitxes.csv", "--sortida"),
    al_final: bool = typer.Option(  # noqa: B008
        False,
        "--al-final",
        help="Afegeix els nous al final del CSV, sense reordenar-lo (un diff petit).",
    ),
) -> None:
    """Proposa quins jugadors de la Lliga Nacional són a la fitxa del cens català.

    Llegeix els noms de la BBDD local i, si n'hi passes, de les classificacions
    de jugadors en PDF. També els del palmarès (`fcbillar palmares`): els de la
    RFEB i, del CEB, els de país ES. Els candidats nous s'afegeixen al CSV amb
    `validat` buit; els que ja hi són, validats o no, no es toquen. Un lligam
    només val quan hi poses «si».
    """
    from fcbillar.lliga_nacional import llegeix_classificacio_de_jugadors
    from fcbillar.nacional_fitxes import (
        JugadorCens,
        JugadorRfeb,
        candidats,
        escriu_candidats,
    )

    conn = ensure_schema(get_settings().db_path)
    rfeb = {
        JugadorRfeb(nom=n, equip=e, divisio=d)
        for n, e, d in conn.execute(
            "SELECT jugador, equip, divisio FROM nacional_jugadors "
            "UNION SELECT jugador, equip, divisio FROM nacional_alineacions"
        )
    }
    # Els campionats individuals: només els de la federació catalana, que són
    # els que poden tenir fitxa al cens. A `equip` hi va la prova.
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rfeb_classificacions'"
    ).fetchone():
        rfeb |= {
            JugadorRfeb(nom=n, equip=t, divisio="individual")
            for n, t in conn.execute(
                "SELECT c.jugador, p.titol FROM rfeb_classificacions c "
                "JOIN rfeb_proves p ON p.id = c.prova_id WHERE c.fed = 'CAT'"
            )
        }
    # Les partides dels fulls de desenvolupament i de les eliminatòries: tots
    # els jugadors, perquè la majoria de fulls no diuen la federació.
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rfeb_partides'"
    ).fetchone():
        rfeb |= {
            JugadorRfeb(nom=n, equip=t, divisio="partides")
            for n, t in conn.execute(
                "SELECT x.jugador, p.titol FROM (SELECT prova_id, jugador_a AS jugador "
                "FROM rfeb_partides UNION SELECT prova_id, jugador_b FROM rfeb_partides) x "
                "JOIN rfeb_proves p ON p.id = x.prova_id"
            )
        }
    # El palmarès (medalles dels campionats d'Espanya i d'Europa).
    from fcbillar.palmares import jugadors_per_candidats

    rfeb |= {
        JugadorRfeb(
            nom=n,
            equip=c or "",
            divisio={"rfeb": "palmares", "fcb": "palmares-fcb"}.get(f, "palmares-ceb"),
        )
        for n, c, f in jugadors_per_candidats(conn)
    }
    for pdf in pdfs or []:
        rfeb |= {
            JugadorRfeb(nom=j.jugador, equip=j.equip, divisio=divisio)
            for j in llegeix_classificacio_de_jugadors(pdf)
        }
    cens = [
        JugadorCens(fcb_id=i, nom=n, club=c or "")
        for i, n, c in conn.execute(
            "SELECT p.fcb_id, p.nom, cl.nom FROM players p "
            "LEFT JOIN clubs cl ON cl.id = p.club_id "
            "WHERE p.fcb_id IS NOT NULL AND p.fcb_id NOT LIKE 'name:%'"
        )
    ]
    conn.close()
    trobats = candidats(sorted(rfeb, key=lambda r: (r.divisio, r.nom)), cens)
    if al_final:
        from fcbillar.palmares import afegeix_candidats

        ja, nous = afegeix_candidats(trobats, sortida)
    else:
        ja, nous = escriu_candidats(trobats, sortida)
    console.print(
        f"{len(rfeb)} jugadors de la Nacional, {len(trobats)} candidats: "
        f"{nous} de nous a {sortida} ({ja} ja hi eren)."
    )


@app.command("palmares")
def palmares_cmd(
    carpeta: str = typer.Option("fonts/palmares", "--carpeta", help="On viuen els PDF."),
    baixa: bool = typer.Option(  # noqa: B008
        False, "--baixa", help="Baixa primer els PDF que falten (rfeb.org i eurobillard.org)."
    ),
    forca: bool = typer.Option(  # noqa: B008
        False, "--forca", help="Amb --baixa, també els que ja hi són."
    ),
    desa: bool = typer.Option(  # noqa: B008
        True, "--desa/--no-desa", help="Desa les medalles a la BBDD local o només les compta."
    ),
    detall: bool = typer.Option(  # noqa: B008
        False, "--detall", help="Mostra totes les línies que no s'han pogut llegir."
    ),
) -> None:
    """Llegeix el palmarès dels campionats d'Espanya (RFEB) i d'Europa (CEB).

    Els PDF del «medallero» de la RFEB i dels «Rolls of Honors» del CEB. Cada
    competició es reemplaça sencera: tornar-ho a executar no duplica res. El que
    no es pot llegir no s'endevina: surt a la llista de línies sense llegir.
    """
    from fcbillar import palmares as P

    if baixa:
        fallats = P.baixa(carpeta, forca=forca, log=lambda m: console.print(f"[dim]{m}[/]"))
        for f in fallats:
            console.print(f"[red]No s'ha pogut baixar {f}[/]")
    informes = P.llegeix_carpeta(carpeta)
    if not informes:
        console.print(f"[red]Cap PDF a {carpeta} (usa --baixa)[/]")
        raise typer.Exit(1)
    taula = Table(title="Palmarès llegit")
    for c in ("fitxer", "edicions", "medalles", "sense llegir"):
        taula.add_column(c, justify="left" if c == "fitxer" else "right")
    for i in informes:
        taula.add_row(i.fitxer, str(i.edicions), str(len(i.medalles)), str(len(i.no_llegit)))
    console.print(taula)
    for i in informes:
        for on, que in i.no_llegit if detall else i.no_llegit[:5]:
            console.print(f"[yellow]{i.fitxer} {on}:[/] {que}")
    if desa:
        conn = ensure_schema(get_settings().db_path)
        n = P.desa(conn, informes)
        conn.close()
        console.print(f"{n} medalles desades.")


@app.command("nacional-alineacions")
def nacional_alineacions_cmd(
    pdf: str = typer.Argument(..., help="L'«orden de fuerza» d'una divisió, en PDF."),
    sortida: str = typer.Argument(..., help="On escriure el CSV net (alineacions.csv)."),
) -> None:
    """Treu les alineacions d'un «orden de fuerza» i les deixa en un CSV net.

    El PDF porta adreces, telèfons i correus de directius, i per això no es pot
    guardar al repositori. D'aquí en surt un CSV amb només grup, equip, ordre i
    jugador, que sí que s'hi pot guardar: és el que llegeix el procés de cada nit.
    """
    from fcbillar import lliga_nacional as LN

    alineacions = LN.llegeix_alineacions(pdf)
    LN.escriu_alineacions_csv(alineacions, sortida)
    equips = {(a.grup, a.equip) for a in alineacions}
    console.print(f"  {len(alineacions)} jugadors de {len(equips)} equips → {sortida}")


@app.command("nacional-puja")
def nacional_puja_cmd(
    pdf: str = typer.Argument(..., help="El PDF que algú ha pujat des de l'aplicació."),
    divisio: str = typer.Option("1", "--divisio", help="honor, 1 o 2."),
    arrel: str = typer.Option("fonts/nacional", "--arrel", help="On viuen les fonts."),
    sortida: str | None = typer.Option(
        None, "--sortida", help="Fitxer JSON on deixar què ha passat, per a l'aplicació."
    ),
) -> None:
    """Reconeix un PDF de la Lliga Nacional i el deixa on el llegeix la ingesta.

    És el primer pas del que passa quan un administrador puja un document des de
    l'aplicació (vegeu `.github/workflows/nacional-puja.yml`). Si no és cap dels
    documents que sabem llegir, no desa res i surt amb error. De l'«orden de
    fuerza» només en queda el CSV net: vegeu `reconeix_i_desa`.
    """
    import json as _json

    from fcbillar import lliga_nacional as LN

    try:
        r = LN.reconeix_i_desa(pdf, divisio, arrel)
        estat = {
            "estat": "reconegut",
            "tipus": r.tipus,
            "temporada": r.temporada,
            "divisio": r.divisio,
            "fitxer": r.fitxer,
            "resum": r.resum,
        }
    except (LN.FormatDesconegut, ValueError) as e:
        estat = {"estat": "error", "error": str(e)}
    if sortida:
        Path(sortida).write_text(_json.dumps(estat, ensure_ascii=False), encoding="utf-8")
    if estat["estat"] == "error":
        console.print(f"[red]No l'he pogut llegir:[/] {estat['error']}")
        raise typer.Exit(1)
    console.print(f"  {estat['resum']} → {estat['fitxer']}")


@app.command("publish-rfeb-individuals")
def publish_rfeb_individuals_cmd() -> None:
    """Publica les classificacions dels campionats individuals de la RFEB."""
    from fcbillar.cloud_sync import publica_si_hi_es, publish_rfeb_individuals

    # Només importava: la publicació no es feia (restes d'una fusió).
    def _prog(level: str, msg: str) -> None:
        console.print(f"  {msg}" if level != "warn" else f"[yellow]{msg}[/]")

    counts = publica_si_hi_es(
        "rfeb_individuals", lambda: publish_rfeb_individuals(on_progress=_prog), _prog
    )
    console.print(", ".join(f"{k}={v}" for k, v in counts.items()) or "res a publicar")
    if any(v < 0 for v in counts.values()):
        raise typer.Exit(1)


def _valida_rfeb(conn) -> None:
    """Treu el que la classificació oficial desmenteix i diu què ha tret."""
    from fcbillar.rfeb_valida import valida_totes

    for v in valida_totes(conn):
        if not v.partides_fora:
            continue
        console.print(
            f"[yellow]{v.prova_id}[/]: {v.partides_fora} de {v.partides} partides fora"
            + (f" · fases que eren resums: {', '.join(v.fases_fora)}" if v.fases_fora else "")
            + (
                f" · per sobre de la classificació: {', '.join(v.jugadors_fora)}"
                if v.jugadors_fora
                else ""
            )
        )


@app.command("rfeb-fulls")
def rfeb_fulls_cmd(
    config: str = typer.Option("fonts/rfeb/fulls.csv", "--config"),  # noqa: B008
    carpeta: str = typer.Option("fonts/rfeb/fulls", "--carpeta"),  # noqa: B008
    baixa: str = typer.Option(  # noqa: B008
        "", "--baixa", help="«vius»: torna a baixar els fulls en curs; «tots»: tots."
    ),
    nomes_vius: bool = typer.Option(  # noqa: B008
        False, "--nomes-vius", help="Només carrega els fulls de proves en curs (la nit)."
    ),
) -> None:
    """Carrega les partides dels fulls de Google de desenvolupament de la RFEB.

    Els fulls són a `fonts/rfeb/fulls.csv` i les seves pestanyes, en CSV, a
    `fonts/rfeb/fulls/`. Amb `--baixa vius` es tornen a baixar els de les proves
    que encara es juguen. Cada prova es reemplaça sencera.
    """
    from fcbillar.rfeb_fulls import baixa as baixa_fulls
    from fcbillar.rfeb_fulls import desa, llegeix_config, partides_del_full

    fulls = llegeix_config(config)
    if nomes_vius:
        fulls = [f for f in fulls if f.viu]
    if baixa:
        errors = baixa_fulls(fulls, carpeta, nomes_vius=baixa != "tots")
        for e in errors:
            console.print(f"[yellow]no s'ha pogut baixar[/] {e}")
    from fcbillar.rfeb_fulls import sense_repetides

    conn = ensure_schema(get_settings().db_path)
    total = 0
    # Una prova pot venir de més d'un full (la fase de grups i la final en
    # fulls a part): s'ajunten abans de desar, o el segon esborraria el primer.
    per_prova: dict[str, tuple] = {}
    for full in fulls:
        partides = partides_del_full(full, carpeta)
        if not partides:
            console.print(f"[yellow]sense partides[/] {full.temporada} {full.titol}")
            continue
        primer, totes = per_prova.get(full.prova_id, (full, []))
        per_prova[full.prova_id] = (primer, totes + partides)
    for primer, partides in per_prova.values():
        partides = sense_repetides(partides)
        comptes: dict[tuple[str, str], int] = {}
        for p in partides:
            comptes[(p.fase, p.grup)] = comptes.get((p.fase, p.grup), 0) + 1
            p.ordre = comptes[(p.fase, p.grup)]
        desa(conn, primer, partides)
        total += len(partides)
        console.print(f"  {primer.temporada} {primer.titol}: {len(partides)} partides")
    _valida_rfeb(conn)
    conn.commit()
    conn.close()
    console.print(f"{total} partides de {len(fulls)} fulls")


@app.command("rfeb-fases")
def rfeb_fases_cmd(
    carpeta: str = typer.Argument(  # noqa: B008
        "data/cache/rfeb_individuals", help="La mateixa carpeta de PDF de `rfeb-individuals`."
    ),
    detall: bool = typer.Option(False, "--detall", help="Una línia per PDF."),  # noqa: B008
) -> None:
    """Carrega les partides dels PDF de fases de la web vella de la RFEB (2012-2024).

    Cal haver carregat abans les classificacions (`rfeb-individuals`): cada fase
    es desa a la seva prova. Tornar-ho a executar la reemplaça.
    """
    from collections import Counter
    from pathlib import Path

    from fcbillar.rfeb_fases_pdf import carrega

    arrel = Path(carpeta)
    if not arrel.is_dir():
        console.print(f"[red]No existeix la carpeta {carpeta}[/]")
        raise typer.Exit(1)
    conn = ensure_schema(get_settings().db_path)
    res = carrega(conn, arrel)
    _valida_rfeb(conn)
    conn.commit()
    conn.close()
    if detall:
        for r in res:
            console.print(
                f"  {r.fitxer}: {r.partides} partides, {r.descartats} blocs fora {r.motiu}"
            )
    motius = Counter(r.motiu or "llegit" for r in res)
    console.print(
        f"{sum(r.partides for r in res)} partides de {sum(1 for r in res if r.partides)} PDF; "
        + ", ".join(f"{m}: {n}" for m, n in motius.most_common())
    )


@app.command("rfeb-antiga")
def rfeb_antiga_cmd(
    carpeta: str = typer.Argument(  # noqa: B008
        "data/cache/rfeb_antiga", help="On viuen (o es baixen) els PDF de `0HOME/PDF`."
    ),
    baixa: bool = typer.Option(  # noqa: B008
        False, "--baixa", help="Baixa primer de Wayback els PDF de la llista que falten."
    ),
) -> None:
    """Carrega les partides de la web de la RFEB d'abans del 2012 (2008-2011).

    Només els PDF de la llista `PROVES` de `rfeb_antiga_partides`, amb la prova de
    cadascun tal com la dóna el medaller. Tornar-ho a executar reemplaça cada prova.
    """
    from pathlib import Path

    from fcbillar import rfeb_antiga_partides as A

    arrel = Path(carpeta)
    if baixa:
        from fcbillar import rfeb_wayback as W

        volguts = {f"0HOME/PDF/{rel}" for p in A.PROVES for rel, _, _ in p.fitxers}
        captures = [c for c in W.llista("rfeb.org/0HOME/PDF/*") if W.ruta_local(c.url) in volguts]
        for cami, estat in W.baixa(captures, arrel).items():
            if estat != "ok":
                console.print(f"[yellow]{cami}: {estat}[/]")
    conn = ensure_schema(get_settings().db_path)
    res = A.carrega(conn, arrel)
    conn.commit()
    conn.close()
    for r in res:
        classif = r.motiu.startswith("classificació")
        color = "dim" if not r.motiu or (classif and r.partides) else "yellow"
        console.print(
            f"[{color}]{r.prova} {r.fitxer}: {r.partides} {'jugadors' if classif else 'partides'}, "
            f"{r.descartats} descartats{' · ' + r.motiu if r.motiu else ''}[/]"
        )
    console.print(
        f"{sum(r.partides for r in res if not r.motiu.startswith('classificació'))} partides."
    )


@app.command("publish-rfeb-partides")
def publish_rfeb_partides_cmd() -> None:
    """Publica les partides una a una de les proves de la RFEB."""
    from fcbillar.cloud_sync import publica_si_hi_es, publish_rfeb_partides

    def _prog(level: str, msg: str) -> None:
        console.print(f"  {msg}" if level != "warn" else f"[yellow]{msg}[/]")

    counts = publica_si_hi_es(
        "rfeb_partides", lambda: publish_rfeb_partides(on_progress=_prog), _prog
    )
    console.print(", ".join(f"{k}={v}" for k, v in counts.items()) or "res a publicar")
    if any(v < 0 for v in counts.values()):
        raise typer.Exit(1)


@app.command("publish-palmares")
def publish_palmares_cmd() -> None:
    """Publica el palmarès (medalles de la RFEB i del CEB) llegit amb `fcbillar palmares`."""
    from fcbillar.cloud_sync import publica_si_hi_es, publish_palmares

    def _prog(level: str, msg: str) -> None:
        console.print(f"  {msg}" if level != "warn" else f"[yellow]{msg}[/]")

    counts = publica_si_hi_es(
        "palmares_medalles", lambda: publish_palmares(on_progress=_prog), _prog
    )
    console.print(", ".join(f"{k}={v}" for k, v in counts.items()) or "res a publicar")
    if any(v < 0 for v in counts.values()):
        raise typer.Exit(1)


@app.command("umb-descarrega")
def umb_descarrega_cmd(
    carpeta: str = typer.Option("data/cache/umb", "--carpeta"),  # noqa: B008
    maxim: int = typer.Option(  # noqa: B008
        450, "--maxim", help="Últim id d'esdeveniment que es prova."
    ),
    sense_descobrir: bool = typer.Option(  # noqa: B008
        False, "--sense-descobrir", help="Reutilitza esdeveniments.json sense recórrer els ids."
    ),
    ceb: bool = typer.Option(  # noqa: B008
        True, "--ceb/--sense-ceb", help="Baixa també els campionats d'Europa d'eurobillard.org."
    ),
    carpeta_ceb: str = typer.Option("data/cache/ceb", "--carpeta-ceb"),  # noqa: B008
) -> None:
    """Descobreix les proves de umb-carom.org i en baixa els PDF de resultats.

    En sèrie i amb pausa d'un segon. Només es baixa el que falta: es pot tornar a
    executar sense repetir res.
    """
    from pathlib import Path

    from fcbillar.umb_descarrega import carrega_esdeveniments, descarrega, descobreix

    cache = Path(carpeta)
    evs = carrega_esdeveniments(cache) if sense_descobrir else descobreix(cache, maxim)
    amb_pdf = [e for e in evs if e.pdfs]
    console.print(f"{len(evs)} esdeveniments, {len(amb_pdf)} amb PDF de resultats")
    nous, ja, errors = descarrega(cache, amb_pdf)
    console.print(f"PDF: {nous} de nous, {ja} que ja hi eren, {len(errors)} errors")
    for e in errors:
        console.print(f"[yellow]no s'ha pogut baixar[/] {e}")
    if ceb:
        from fcbillar.ceb import descobreix as descobreix_ceb

        europeus = descobreix_ceb(Path(carpeta_ceb))
        console.print(f"CEB: {len(europeus)} proves individuals a {carpeta_ceb}")


@app.command("umb-carrega")
def umb_carrega_cmd(
    carpeta: str = typer.Option("data/cache/umb", "--carpeta"),  # noqa: B008
    carpeta_ceb: str = typer.Option("data/cache/ceb", "--carpeta-ceb"),  # noqa: B008
    carpeta_antic: str = typer.Option(  # noqa: B008
        "data/cache/eb_antic", "--carpeta-antic", help="PDF del web vell d'eurobillard.org."
    ),
    carpeta_kozoom: str = typer.Option(  # noqa: B008
        "data/cache/kozoom", "--carpeta-kozoom", help="Còpies de Kozoom (`kozoom-descarrega`)."
    ),
    detall: bool = typer.Option(False, "--detall", help="Els errors de cada PDF."),  # noqa: B008
) -> None:
    """Carrega a la BBDD local els resultats de la UMB baixats amb `umb-descarrega`.

    Després de la UMB i la CEB, les proves de Kozoom: omplen les que no hi són i
    afegeixen partides a les que només tenen classificació.

    Una prova es reemplaça sencera, no es duplica. Un PDF il·legible queda a la
    llista d'errors i no atura la resta.
    """
    from pathlib import Path

    from fcbillar.umb_carrega import carrega, cobertura, per_motiu, resum

    arrel = Path(carpeta)
    if not arrel.is_dir():
        console.print(f"[red]No existeix la carpeta {carpeta}[/]")
        raise typer.Exit(1)
    conn = ensure_schema(get_settings().db_path)
    res = carrega(conn, arrel)
    if Path(carpeta_antic).is_dir():
        res += carrega(conn, Path(carpeta_antic))
    if Path(carpeta_ceb).is_dir():
        from fcbillar.umb_carrega import carrega_ceb

        res += carrega_ceb(conn, Path(carpeta_ceb))
    if (Path(carpeta_kozoom) / "proves.json").exists():
        from fcbillar import kozoom_carrega

        kz = Path(carpeta_kozoom)
        res += kozoom_carrega.carrega(conn, kz, kozoom_carrega.seleccio(kz))
    console.print(dict(per_motiu(res)))
    for r in res:
        if r.estat == "buit":
            console.print(f"[dim]{r.estat}[/] {r.esdeveniment} {r.nom}: {r.detall}")
        if r.errors and (detall or r.estat == "buit"):
            for e in r.errors:
                console.print(f"  [yellow]{r.esdeveniment}[/] {e}")
    console.print("PDF amb error:", sum(len(r.errors) for r in res))
    cob = cobertura(conn)
    disciplines = sorted({d for fila in cob.values() for d in fila})
    taula = Table(title="Proves desades per any i disciplina")
    taula.add_column("any")
    for d in disciplines:
        taula.add_column(d, justify="right")
    for any_, fila in cob.items():
        taula.add_row(any_, *(str(fila.get(d, "")) for d in disciplines))
    console.print(taula)
    console.print(resum(conn))
    conn.close()


@app.command("kozoom-descarrega")
def kozoom_descarrega_cmd(
    carpeta: str = typer.Option("data/cache/kozoom", "--carpeta"),  # noqa: B008
    id_max: int = typer.Option(  # noqa: B008
        0, "--id-max", help="Només proves fins a aquest id de Kozoom (17500 és de finals del 2016)."
    ),
) -> None:
    """Baixa del Wayback les partides de les proves de Kozoom que interessen.

    Primer l'inventari de totes les proves arxivades (hores, la primera vegada),
    després les partides de les triades. Només es baixa el que falta.
    """
    from pathlib import Path

    from fcbillar.kozoom_carrega import descarrega, inventaria, seleccio

    cache = Path(carpeta)
    inventaria(cache, id_max=id_max or None)
    ids = seleccio(cache)
    console.print(f"{len(ids)} proves triades")
    console.print(descarrega(cache, ids))


@app.command("kozoom-espanya")
def kozoom_espanya_cmd(
    carpeta: str = typer.Option("data/cache/kozoom", "--carpeta"),  # noqa: B008
    noves: str = typer.Option(  # noqa: B008
        "data/kozoom_espanya_noves.db", "--noves", help="Proves que la RFEB no té."
    ),
    partides: str = typer.Option(  # noqa: B008
        "data/kozoom_espanya_partides.db",
        "--partides",
        help="Partides per a proves de la RFEB que no en tenen cap.",
    ),
    baixa: bool = typer.Option(False, "--baixa", help="Baixa abans les partides del Wayback."),  # noqa: B008
) -> None:
    """Les proves espanyoles de Kozoom, cap a les taules de la RFEB (àmbit Espanya).

    Compara amb les proves de la RFEB del núvol i escriu dues bases que es
    publiquen per separat: `--noves` amb `publish-rfeb-individuals` i
    `publish-rfeb-partides`, i `--partides` només amb `publish-rfeb-partides`.
    """
    import sqlite3
    from pathlib import Path

    from fcbillar.cloud_sync import get_client
    from fcbillar.kozoom_carrega import descarrega, seleccio_espanya
    from fcbillar.kozoom_espanya import carrega

    cache = Path(carpeta)
    ids = seleccio_espanya(cache)
    if baixa:
        console.print(descarrega(cache, ids))
    sb = get_client()

    def _tot(taula: str, cols: str) -> list[dict]:
        out: list[dict] = []
        while True:
            d = sb.table(taula).select(cols).range(len(out), len(out) + 999).execute().data
            out += d
            if len(d) < 1000:
                return out

    existents = _tot("rfeb_proves", "*")
    compte: dict[str, int] = {}
    for r in _tot("rfeb_partides", "prova_id"):
        compte[r["prova_id"]] = compte.get(r["prova_id"], 0) + 1
    for r in existents:
        r["partides"] = compte.get(r["id"], 0)
    for f in (noves, partides):
        Path(f).unlink(missing_ok=True)
    res = carrega(cache, ids, existents, sqlite3.connect(noves), sqlite3.connect(partides))
    for r in res:
        console.print(f"{r.pid:>6} {r.estat:<9} {r.nom} {r.detall}")


@app.command("ceb-antic-descarrega")
def ceb_antic_descarrega_cmd(
    carpeta: str = typer.Option("data/cache/eb_antic", "--carpeta"),  # noqa: B008
) -> None:
    """Baixa del Wayback els PDF de resultats del web vell d'eurobillard.org (2007-2014)."""
    from pathlib import Path

    from fcbillar.eurobillard_antic import descarrega

    evs, errors = descarrega(Path(carpeta))
    console.print(f"{len(evs)} proves; {len(errors)} errors")
    for e in errors:
        console.print(f"  [yellow]{e}[/]")


@app.command("umb-candidats")
def umb_candidats_cmd(
    sortida: str = typer.Option("fonts/internacional/fitxes.csv", "--sortida"),  # noqa: B008
    sense: str = typer.Option(  # noqa: B008
        "fonts/internacional/espanyols_sense_candidat.csv",
        "--sense-candidat",
        help="Espanyols sense lligam ni candidat, per revisar a mà.",
    ),
) -> None:
    """Proposa quins jugadors espanyols de la UMB són a la fitxa del cens català.

    Els candidats nous s'afegeixen al CSV amb `validat` buit; els que ja hi són,
    validats o no, no es toquen. Un lligam només val quan hi poses «si».
    """
    from collections import Counter

    from fcbillar.nacional_fitxes import JugadorCens
    from fcbillar.umb_fitxes import (
        escriu_candidats,
        escriu_sense_candidat,
        jugadors_espanyols,
        lligams_validats,
        proposa,
        sense_candidat,
    )

    conn = ensure_schema(get_settings().db_path)
    jugadors, sense_id = jugadors_espanyols(conn)
    cens = [
        JugadorCens(fcb_id=i, nom=n, club=c or "")
        for i, n, c in conn.execute(
            "SELECT p.fcb_id, p.nom, cl.nom FROM players p "
            "LEFT JOIN clubs cl ON cl.id = p.club_id "
            "WHERE p.fcb_id IS NOT NULL AND p.fcb_id NOT LIKE 'name:%'"
        )
    ]
    trobats = proposa(jugadors, cens)
    ja, nous = escriu_candidats(trobats, sortida)
    files = sense_candidat(
        conn,
        jugadors,
        {j.umb_id for j, _, _ in trobats},
        lligams_validats(sortida),
        cens,
    )
    escriu_sense_candidat(files, sense)
    conn.close()
    console.print(f"{len(files)} espanyols sense lligam ni candidat a {sense}.")
    console.print(
        f"{len(jugadors)} jugadors espanyols amb id UMB ({sense_id} sense id), "
        f"{len(trobats)} candidats: {nous} de nous a {sortida} ({ja} ja hi eren)."
    )
    console.print("Per motiu:", dict(Counter(m for _, m, _ in trobats)))


@app.command("publish-umb")
def publish_umb_cmd() -> None:
    """Publica els resultats de la UMB i els lligams validats amb el cens."""
    from fcbillar.cloud_sync import publica_si_hi_es, publish_umb

    def _prog(level: str, msg: str) -> None:
        console.print(f"  {msg}" if level != "warn" else f"[yellow]{msg}[/]")

    counts = publica_si_hi_es("umb", lambda: publish_umb(on_progress=_prog), _prog)
    console.print(", ".join(f"{k}={v}" for k, v in counts.items()) or "res a publicar")
    if any(v < 0 for v in counts.values()):
        raise typer.Exit(1)


@app.command("publish-nacional")
def publish_nacional_cmd(
    abans_de: str = typer.Option(
        None,
        "--abans-de",
        help="Publica només les temporades anteriors a aquesta (`2026-2027`). Per pujar "
        "l'històric des d'un PC que no té la temporada en curs al dia.",
    ),
) -> None:
    """Publica només la Lliga Nacional. La resta del núvol no es toca.

    Per al procés curt que corre quan algú puja un PDF: tornar a publicar-ho tot
    trigaria un quart d'hora per ensenyar una jornada.
    """
    from fcbillar.cloud_sync import publica_si_hi_es, publish_nacional

    def _prog(level: str, msg: str) -> None:
        console.print(f"  {msg}" if level != "warn" else f"[yellow]{msg}[/]")

    counts = publica_si_hi_es(
        "nacional", lambda: publish_nacional(on_progress=_prog, abans_de=abans_de), _prog
    )
    console.print(", ".join(f"{k}={v}" for k, v in counts.items()) or "res a publicar")
    if any(v < 0 for v in counts.values()):
        raise typer.Exit(1)


@app.command("ingest-nacional-fonts")
def ingest_nacional_fonts_cmd(
    arrel: str = typer.Argument("fonts/nacional", help="Carpeta amb <temporada>/<divisió>/*.pdf."),
) -> None:
    """Desa tots els PDF de la Lliga Nacional que hi ha al repositori.

    Mentre la RFEB no els pengi al seu web, els PDF de la temporada en curs es
    guarden a `fonts/nacional/<temporada>/<divisió>/` i el procés de cada nit els
    torna a llegir tots. És idempotent: cada jornada reemplaça la seva.
    """
    from pathlib import Path as _Path

    carpetes = sorted(p for p in _Path(arrel).glob("*/*") if p.is_dir())
    if not carpetes:
        console.print(f"[yellow]Cap carpeta de PDF a {arrel}[/]")
        return
    errors = 0
    for carpeta in carpetes:
        pdfs = sorted(str(p) for p in carpeta.glob("*.pdf"))
        if not pdfs and not (carpeta / "alineacions.csv").exists():
            continue
        console.print(f"[bold]{carpeta.parent.name} · divisió {carpeta.name}[/]")
        try:
            ingest_nacional_cmd(pdfs=pdfs, divisio=carpeta.name, temporada=carpeta.parent.name)
        except typer.Exit:
            errors += 1
        # Les alineacions no venen del PDF sinó del CSV net que se n'ha tret:
        # vegeu `nacional-alineacions`.
        csv_alineacions = carpeta / "alineacions.csv"
        if csv_alineacions.exists():
            from fcbillar import lliga_nacional as LN

            conn = ensure_schema(get_settings().db_path)
            n = LN.desa_alineacions(
                conn,
                LN.llegeix_alineacions_csv(csv_alineacions),
                carpeta.name,
                carpeta.parent.name,
            )
            conn.close()
            console.print(f"  alineacions: {n} jugadors")
    if errors:
        raise typer.Exit(1)


@app.command("ingest-divisions-individual")
def ingest_divisions_individual_cmd(
    pdf: str = typer.Argument(..., help="PDF de divisions del campionat individual."),
    club: str = typer.Option("BANYOLES", "--club", help="Part del nom del club a seguir."),
    temporada: str = typer.Option(None, "--temporada", help=_AJUDA_TEMPORADA),
) -> None:
    """Quan juga cada jugador del club el campionat individual.

    Creua dues coses que fins ara no es parlaven: el PDF de divisions, que diu a
    quina divisió juga cadascú, i el calendari esportiu ja ingerit, que diu quin
    cap de setmana es juga cada fase de cada divisió. En surt la data de cada
    jugador, que no diu cap dels dos documents per separat.

    Al calendari només hi van les fases classificatòries, que les juga tothom de
    la divisió. La final no: només hi arriba qui passa les prèvies, i per tant
    només se sap la data de qui hi entra directament.
    """
    from fcbillar.campionat_individual import cites, fases_del_calendari, ingest
    from fcbillar.campionat_individual import resum_per_divisio
    from fcbillar.divisions_individual import desa, llegeix, per_club, traspassos

    conn = ensure_schema(get_settings().db_path)
    temporada = _temporada(conn, temporada)
    # El `fcb_id` I el nom: no sempre són iguals -el Sant Adrià té el `fcb_id`
    # escurçat, «SANT ADRIÀ» per «C.B.SANT ADRIÀ»- i el tall del club es fa amb
    # la forma més llarga que casi. Amb només el `fcb_id`, el «C.B.» d'aquell
    # club se n'anava al nom de 21 jugadors.
    clubs = [x for r in conn.execute("SELECT fcb_id, nom FROM clubs") for x in r if x]

    inscrits, rebutjades = llegeix(pdf, clubs)
    if not inscrits:
        console.print(f"[red]No he pogut llegir cap inscrit de {pdf}[/]")
        raise typer.Exit(1)
    console.print(f"  {len(inscrits)} inscrits llegits")

    # El desat reemplaça la temporada sencera d'aquesta font. Si del PDF ens
    # n'hem deixat una línia, la reemplaçaríem per una llista incompleta i
    # ningú no se n'assabentaria: val més no tocar res. Passa quan hi ha un club
    # que no és al cens, que és el motiu habitual.
    if rebutjades:
        for linia in rebutjades:
            console.print(f"  [yellow]sense interpretar:[/] {linia}")
        console.print(
            f"\n[red]{len(rebutjades)} línies sense interpretar: no deso res.[/] "
            "Segurament hi ha un club que no és al cens; afegeix-l'hi i torna-ho a provar."
        )
        raise typer.Exit(1)

    # Desar-los abans de res: el PDF diu a quina divisió i amb quin club juga
    # cadascú, i això val molt més que les dates. És la font oficial dels
    # traspassos i la que dona la categoria de cada jugador.
    console.print(f"  {desa(conn, inscrits, temporada)} inscrits desats")
    canvis = traspassos(conn, temporada)
    if canvis:
        console.print(f"\n[bold]Fitxatges ({len(canvis)})[/]")
        for jugador, abans, ara in canvis:
            console.print(f"  {jugador:34} [dim]{abans}[/] → {ara}")

    fases = fases_del_calendari(conn, temporada)
    if not fases:
        console.print(
            f"[red]Cap fase al calendari de la temporada {temporada}. "
            f"Executa abans `fcbillar ingest-calendari --font FCB`.[/]"
        )
        raise typer.Exit(1)
    for linia in resum_per_divisio(fases):
        console.print(f"  {linia}")

    meus = per_club(inscrits, club)
    if not meus:
        console.print(f"[red]Cap jugador amb «{club}» al club.[/] N'hi ha de:")
        for c in sorted({i.club for i in inscrits}):
            console.print(f"    {c}")
        raise typer.Exit(1)
    console.print(f"\n  {len(meus)} jugadors del {club}:")
    for i in meus:
        console.print(f"    {i.divisio:6s} #{i.posicio:<4d} {i.jugador}")

    les_cites = cites(meus, fases)
    n = ingest(conn, les_cites, temporada)
    console.print(f"\n[green]{n} cites a calendari_events[/]")


@app.command("ingest-calendari-lliga")
def ingest_calendari_lliga_cmd(
    carpeta: str = typer.Argument(
        None, help="Carpeta amb els PDF. Si no la poses, els busca al web de la federació."
    ),
    club: str = typer.Option("BANYOLES", "--club", help="Part del nom del club a seguir."),
    temporada: str = typer.Option(
        None,
        "--temporada",
        help="Ex. 2026/2027. Per defecte, la més nova que tingui calendaris al web.",
    ),
    ics_a: str = typer.Option(
        None, "--ics", help="Desa també un .ics per importar a un calendari."
    ),
) -> None:
    """Ingesta els calendaris oficials de grup: encontres del club amb data.

    La federació publica un PDF per grup, i és l'única font que diu EL DIA de
    cada jornada; el calendari esportiu general només diu la setmana, i la
    intranet no publica ni els grups. Sense arguments els busca al web:

        fcbillar ingest-calendari-lliga --ics data/billar.ics

    i amb una carpeta llegeix els PDF que hi hagi, per si vols provar-ne un o
    la federació canvia de lloc:

        fcbillar ingest-calendari-lliga ~/Descarregues

    Les dates es contrasten entre grups. Si un PDF repeteix la mateixa data a
    mitja graella —com el de 2a divisió grup A de la 2026-27, que la federació
    va publicar amb la data de la primera jornada a totes— se li posen les dels
    grups que sí que la porten bé, perquè les jornades són comunes a la lliga.

    Si algun grup surt amb forats no es desa res. Un calendari incomplet no
    s'assembla a un error: s'assembla a un calendari, i qui el mira no té cap
    manera de saber que li falta el seu encontre.

    La temporada, si no es diu, és la més nova que tingui calendaris publicats.
    I si al web hi ha documents que semblen calendaris de grup i no s'han sabut
    reconèixer pel nom, es desa el que sí que s'ha llegit i se surt amb 1: és
    la manera de veure que la federació els ha canviat de nom.
    """
    from pathlib import Path

    from fcbillar.calendari_lliga import (
        calendaris_sense_llegir,
        dates_de_referencia,
        desa_grups,
        descobreix_grups,
        esmena_dates,
        ics,
        ingest,
        llegeix,
        problemes,
        temporada_mes_nova,
    )

    sense_llegir: list[str] = []
    if carpeta:
        origens = [(p.name, p) for p in sorted(Path(carpeta).glob("*.pdf"))]
        temporada = _temporada(ensure_schema(get_settings().db_path), temporada)
    else:
        import httpx

        from fcbillar.scraper.client import USER_AGENT
        from fcbillar.scraper.urls import web_sitemap_documents

        with httpx.Client(
            follow_redirects=True, timeout=120.0, headers={"User-Agent": USER_AGENT}
        ) as client:
            sitemap = client.get(web_sitemap_documents()).text
            sense_llegir = calendaris_sense_llegir(sitemap)
            temporada = temporada or temporada_mes_nova(sitemap)
            if temporada is None:
                console.print(
                    "[red]Cap calendari de grup al sitemap de documents de la federació.[/]"
                )
                for slug in sense_llegir:
                    console.print(f"  [red]no reconegut pel nom:[/] {slug}")
                raise typer.Exit(1)
            publicats = descobreix_grups(temporada, client=client)
            console.print(
                f"[bold]{len(publicats)}[/] calendaris de grup de la {temporada} publicats al web"
            )
            origens = [(c.etiqueta, client.get(c.url).content) for c in publicats]

    calendaris = []
    for nom, origen in origens:
        try:
            cal = llegeix(origen)
        except Exception as e:
            # Un PDF que no sigui d'aquests no ha d'aturar la resta.
            console.print(f"  [dim]{nom}: no és un calendari de grup ({e})[/]")
            continue
        if cal.encontres:
            calendaris.append(cal)

    if not calendaris:
        console.print(f"[red]Cap calendari de grup a {carpeta or 'el web de la federació'}[/]")
        raise typer.Exit(1)

    referencia = dates_de_referencia(calendaris)
    esmenats = []
    for cal in calendaris:
        nou = esmena_dates(cal, referencia)
        canviades = sum(
            1 for a, b in zip(cal.encontres, nou.encontres, strict=True) if a.data != b.data
        )
        marca = f" [yellow]({canviades} dates esmenades)[/]" if canviades else ""
        console.print(
            f"  {cal.divisio} grup {cal.grup}: {len(cal.equips)} equips, "
            f"{len(cal.encontres)} encontres{marca}"
        )
        esmenats.append(nou)

    forats = [(cal, p) for cal in esmenats if (p := problemes(cal))]
    if forats:
        console.print("\n[red]No es desa res: hi ha grups que no quadren.[/]")
        for cal, p in forats:
            console.print(f"  [red]{cal.divisio} grup {cal.grup}[/]: {'; '.join(p)}")
        raise typer.Exit(1)

    conn = ensure_schema(get_settings().db_path)
    n = ingest(conn, esmenats, club, temporada)
    console.print(f"[green]{n} encontres del {club} a calendari_events[/]")
    # I el grup sencer, que és el que permet ensenyar la temporada que comença
    # amb la mateixa forma que una de jugada: qui hi ha a cada grup i la graella
    # de totes les jornades, no només les nostres.
    ng = desa_grups(conn, esmenats, temporada)
    console.print(f"[green]{ng} encontres de tots els grups a lliga_calendari[/]")

    if ics_a:
        Path(ics_a).write_text(ics(esmenats, club), encoding="utf-8")
        console.print(f"[green]{ics_a}[/] — importa'l al calendari que vulguis")

    if sense_llegir:
        console.print(
            f"\n[red]{len(sense_llegir)} documents del web semblen calendaris de grup i no "
            "els he reconegut pel nom[/] (la federació els deu haver reanomenat):"
        )
        for slug in sense_llegir:
            console.print(f"  [red]{slug}[/]")
        raise typer.Exit(1)


@app.command("ingest-calendari")
def ingest_calendari_cmd(
    url: str = typer.Option(
        None, "--url", help="URL del PDF (per defecte, la RFEB de la temporada en curs)."
    ),
    fitxer: str = typer.Option(None, "--fitxer", help="Llegeix un PDF local en lloc de baixar-lo."),
    font: str = typer.Option(
        "RFEB", "--font", help="Federació que publica el calendari: RFEB | FCB."
    ),
    versio: str = typer.Option(
        None, "--versio", help="Revisió del PDF de la FCB ('V-1'): no la diu enlloc."
    ),
    force: bool = typer.Option(
        False, "--force", help="Reparseja encara que el PDF no hagi canviat."
    ),
) -> None:
    """Ingesta el calendari esportiu federatiu (PDF) i n'apunta els canvis.

    Pensat per executar-se periòdicament: les federacions van publicant revisions
    del mateix fitxer. Si no ha canviat res, no fa feina; si ha canviat, llista què
    s'ha mogut respecte de la revisió anterior.

    Sense `--url` ni `--fitxer` busca a la biblioteca de mitjans de la RFEB la
    revisió més nova de la temporada en curs I de la següent: la del curs vinent
    es publica al juliol, molt abans que se n'acabi l'actual.

    El de la FCB va a part perquè la graella és una altra, però tampoc no li cal
    res: se'l busca al gestor de fitxers del WordPress i n'agafa la revisió més
    nova de la temporada més nova.

        fcbillar ingest-calendari --font FCB

    Amb `--fitxer` es llegeix un PDF concret, que serveix per a una revisió que
    encara no hagin penjat o per rellegir-ne una de vella.
    """
    from pathlib import Path

    import httpx

    from fcbillar.calendari_fed import ingest_calendari, temporada_actual

    if fitxer:
        # `--url` continua servint amb `--fitxer`: no s'hi baixa res, però queda
        # desat d'on surt el PDF i la web hi pot enllaçar.
        feines: list[tuple[str | None, bytes | None]] = [(url, Path(fitxer).read_bytes())]
    elif url:
        feines = [(url, None)]
    elif font.upper() == "FCB":
        # Cada federació publica el seu calendari on vol. La RFEB té una URL
        # previsible per temporada; la FCB el desa al gestor de fitxers del seu
        # WordPress amb identificadors que no es poden endevinar, i s'ha de
        # buscar. Sense aquesta branca s'hi baixava el PDF de la RFEB i es
        # parsejava com si fos de la FCB, que són graelles diferents.
        from fcbillar.calendari_fed import descobreix_fcb

        trobats = descobreix_fcb()
        if not trobats:
            console.print(
                "[red]No he trobat cap calendari de la FCB publicat.[/] "
                "Passa-li `--fitxer` amb el PDF si el tens a mà."
            )
            raise typer.Exit(1)
        for c in trobats:
            console.print(f"  [dim]publicat:[/] {c.temporada} {c.versio or 's/v'} — {c.url}")
        # Només la temporada més nova: les velles ja les tenim i tornar-les a
        # ingerir només mouria dates cap enrere.
        cal = trobats[0]
        versio = versio or cal.versio
        feines = [(cal.url, None)]
    else:
        from fcbillar.calendari_fed import descobreix_rfeb

        any_actual = temporada_actual()
        vigents = {f"{a}/{a + 1}" for a in (any_actual, any_actual + 1)}
        trobats = [c for c in descobreix_rfeb() if c.temporada in vigents]
        if not trobats:
            console.print(
                "[red]No he trobat el calendari de la RFEB de la temporada a la seva "
                "biblioteca de mitjans.[/] Passa-li `--url` o `--fitxer`."
            )
            raise typer.Exit(1)
        for c in trobats:
            v = ".".join(map(str, c.versio))
            console.print(f"  [dim]publicat:[/] {c.temporada} v{v} — {c.url}")
        feines = [(c.url, None) for c in trobats]

    fets = 0
    for u, dades in feines:
        try:
            res = ingest_calendari(
                get_settings().db_path,
                url=u,
                font=font,
                force=force,
                pdf_bytes=dades,
                versio=versio,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404 and len(feines) > 1:
                console.print(f"[dim]{u}: encara no publicat (404).[/]")
                continue
            console.print(f"[red]Error ingestant el calendari: {exc}[/]")
            raise typer.Exit(code=1) from exc
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]Error ingestant el calendari: {exc}[/]")
            raise typer.Exit(code=1) from exc
        fets += 1

        if res["estat"] == "sense-canvis":
            console.print(f"[dim]Calendari {font} sense canvis ({res['motiu']}).[/]")
            continue
        console.print(
            f"[green]Calendari {font} {res['temporada']} {res.get('versio') or ''} "
            f"({res.get('data_versio') or 's/d'}): {res['n_events']} esdeveniments, "
            f"{res['n_canvis']} canvis.[/]"
        )
        canvis = res.get("canvis") or []
        if canvis:
            taula = Table(title=f"Canvis del calendari {res['temporada']}")
            taula.add_column("Setmana")
            taula.add_column("Què")
            taula.add_column("Canvi")
            taula.add_column("Abans/Després")
            for c in canvis[:50]:
                que = " · ".join(p for p in (c.disciplina, c.ambit, c.tipus) if p)
                if c.tipus_canvi == "modificacio":
                    detall = f"{c.abans} → {c.despres}"
                else:
                    detall = c.despres or f"(treta) {c.abans}"
                taula.add_row(c.setmana.isoformat(), que, c.tipus_canvi, detall)
            console.print(taula)
            if len(canvis) > 50:
                console.print(f"[dim]…i {len(canvis) - 50} canvis més.[/]")
    # Font FCB: aquí, només detecció. Serveix per saber quan la federació catalana
    # penja una revisió nova al seu web i deixar-ne apuntada la URL; ingestar-la és
    # un pas a part (`--font FCB --fitxer`), perquè fins ara el PDF ha arribat abans
    # per altres vies que no pas al /media/ de fcbillar.cat. Mai fatal.
    if not fitxer and not url:
        try:
            from fcbillar.calendari_fed import registra_fcb

            res_fcb = registra_fcb(get_settings().db_path)
            for c in res_fcb["calendaris"]:
                console.print(f"[dim]  FCB {c.temporada} {c.versio or ''}: {c.nom_fitxer}[/]")
            if not res_fcb["trobats"]:
                console.print("[dim]  FCB: cap calendari enllaçat al web.[/]")
            elif res_fcb["nous"]:
                console.print(f"[green]FCB: {res_fcb['nous']} calendari(s) nou(s) detectat(s).[/]")
        except Exception as exc:  # noqa: BLE001
            console.print(f"[yellow]Avís: no s'ha pogut comprovar el calendari de la FCB: {exc}[/]")

    if not fets:
        console.print("[yellow]Cap calendari disponible per ingestar.[/]")
        raise typer.Exit(code=1)


@app.command("arxiva-lliga-en-viu")
def arxiva_lliga_en_viu_cmd(
    temporada: str = typer.Option(..., "--temporada", help="La que s'arxiva, ex. 2025-2026."),
    lliga: str = typer.Option("LLIGA CATALANA TRES BANDES", "--lliga"),
    lliga_id: int = typer.Option(
        0, "--lliga-id", help="L'id de la federació. Per defecte, el de la temporada."
    ),
    aplica: bool = typer.Option(False, "--aplica", help="Fes-ho. Sense això només ho ensenya."),
) -> None:
    """Passa una classificació en viu a l'històric, que és d'on beu el selector de temporades.

    `publish_lliga` ja ho fa sol amb les temporades passades que encara no hi
    són; aquesta comanda és per veure-ho abans o per forçar-ne una.

    L'importador històric (`scripts/import_lliga_standings.py`) fa una altra
    cosa i ara mateix no serveix per a això: llegeix les pàgines d'historial del
    web vell, que ja no existeixen.
    """
    from fcbillar import en_curs
    from fcbillar.cloud_sync import (
        NOM_A_L_HISTORIC,
        ArxiuImpossible,
        desa_a_l_historic,
        files_per_arxivar,
        get_client,
        ja_arxivada,
        taules_de_lliga,
    )

    if lliga not in NOM_A_L_HISTORIC.values():
        console.print(
            f"[red]No conec la lliga {lliga!r}.[/] Són: {sorted(NOM_A_L_HISTORIC.values())}"
        )
        raise typer.Exit(1)
    taules = taules_de_lliga(lliga)
    conn = ensure_schema(get_settings().db_path)
    sb = get_client()

    if not lliga_id:
        from fcbillar.cloud_sync import _totes_amb

        # Totes les files: amb les temporades passades n'hi ha més de mil.
        vives = {
            r["lliga_id"] for r in _totes_amb(lambda: sb.table(taules.standings).select("lliga_id"))
        }
        de_la_temporada = [
            i
            for i in sorted(vives)
            if (a := en_curs.any_d_inici_de_lliga_id(conn, i)) is not None
            and en_curs.amb_guio(a) == temporada
        ]
        if len(de_la_temporada) != 1:
            console.print(
                f"[red]A {taules.standings} hi ha les lligues {sorted(vives)} i "
                f"{len(de_la_temporada)} són de la {temporada}.[/] Digues quina amb --lliga-id."
            )
            raise typer.Exit(1)
        lliga_id = de_la_temporada[0]

    if ja_arxivada(conn, sb, temporada, lliga):
        console.print(
            f"[yellow]La temporada {temporada} ja és a l'històric.[/] "
            f"No la torno a escriure: si l'has de refer, esborra-la abans."
        )
        raise typer.Exit(1)
    try:
        rows = files_per_arxivar(conn, sb, lliga_id, temporada, taules=taules)
    except ArxiuImpossible as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from exc
    if not rows:
        console.print(f"[red]La lliga {lliga_id} no té cap classificació en viu per arxivar.[/]")
        raise typer.Exit(1)

    table = Table(title=f"{temporada} cap a l'històric" + ("" if aplica else " (assaig en sec)"))
    table.add_column("Divisió")
    table.add_column("Grup")
    table.add_column("Equips", justify="right")
    per_grup: dict[tuple[str, str], int] = {}
    for _t, _l, d, g, *_ in rows:
        per_grup[(d, g)] = per_grup.get((d, g), 0) + 1
    for (d, g), n in sorted(per_grup.items()):
        table.add_row(d, g, str(n))
    console.print(table)

    if not aplica:
        console.print(f"[yellow]{len(rows)} files. Torna-hi amb --aplica.[/]")
        return
    desa_a_l_historic(conn, rows)
    console.print(
        f"[green]OK {len(rows)} files desades a l'històric local.[/] "
        f"Ara `fcbillar publish --lliga-hist` per pujar-les."
    )


@app.command("ingest-inscrits-lliga")
def ingest_inscrits_lliga_cmd(
    lliga: int = typer.Option(
        0, "--lliga", help="Id de lliga de la federació. Per defecte, totes les obertes."
    ),
    temporada: str = typer.Option(None, "--temporada", help=_AJUDA_TEMPORADA),
    ranking_id: int = typer.Option(
        0, "--ranking", help="Rànquing amb què contrastar les mitjanes. 0 = no contrastar."
    ),
) -> None:
    """De qui està fet cada club a la lliga, tal com ho publica la federació.

    Des del setembre de 2026 la federació publica els jugadors que cada club
    inscriu a cada lliga, amb la mitjana i una etiqueta per als fitxatges. És la
    font oficial del que `plantilles` estimava a partir de qui havia jugat.

    Un fitxatge surt a dues llistes —al seu club sense marca i al club que se
    l'endú amb marca— i això no és cap error: són les dues cares del mateix
    fitxatge. El que sí que ho és va a la taula d'avisos del final.
    """
    from fcbillar.inscrits_lliga import (
        assigna_clubs_desconeguts,
        clubs_sense_jugadors,
        desa,
        llegeix_clubs,
        llegeix_inscrits,
        llegeix_lligues,
        mitjanes_del_ranquing,
        retira_lligues_tancades,
        revisa,
    )

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    mitjanes = mitjanes_del_ranquing(conn, ranking_id) if ranking_id else None

    with ScraperClient(settings) as client:
        obertes, descartades = llegeix_lligues(client)
        if not obertes:
            console.print("[red]Cap lliga oberta al llistat de la federació.[/]")
            raise typer.Exit(1)
        # El llistat que s'acaba de llegir és el que diu quina temporada és.
        from fcbillar.en_curs import desa_lligues_obertes

        desa_lligues_obertes(conn, obertes)
        temporada = _temporada(conn, temporada)
        console.print(f"[dim]Temporada {temporada}[/]")

        # Retirar el que ja no és al llistat només es pot fer si el llistat s'ha
        # entès SENCER. Una fila que no s'ha sabut llegir dona una llista curta
        # però no buida: passa per bona, i llavors les lligues que hi falten
        # s'esborrarien encara que segueixin obertes. Amb una de descartada val
        # més quedar-se files de més -es veuen i es resolen la propera vegada-
        # que esborrar-ne de bones.
        if descartades:
            console.print(
                f"  [yellow]{len(descartades)} files del llistat no s'han sabut llegir[/] "
                f"({', '.join(descartades[:3])}…): no retiro cap lliga."
            )
        else:
            # El llistat sencer, abans de filtrar per --lliga: amb la llista
            # retallada esborraríem totes les altres.
            tancades = retira_lligues_tancades(conn, temporada, {o.lliga_id for o in obertes})
            for lliga_id, quants in sorted(tancades.items()):
                console.print(
                    f"  [yellow]lliga {lliga_id}: {quants} inscrits retirats[/] "
                    f"(ja no és al llistat de la federació)"
                )

        if lliga:
            obertes = [o for o in obertes if o.lliga_id == lliga]
            if not obertes:
                console.print(f"[red]La lliga {lliga} no és al llistat d'obertes.[/]")
                raise typer.Exit(1)

        avisos_totals = []
        for oberta in obertes:
            console.print()
            console.print(f"[bold]{oberta.nom}[/] ({oberta.modalitat}, id {oberta.lliga_id})")
            info = llegeix_clubs(client, oberta)
            inscrits = llegeix_inscrits(client, info)
            if not inscrits:
                # Passa de debò: el setembre de 2026 la lliga de 4 Modalitats
                # tenia 29 equips inscrits i cap jugador a cap dels 20 clubs.
                # No és un error nostre i no ha d'aturar la resta.
                console.print(
                    f"  [yellow]{info.equips} equips de {len(info.clubs)} clubs, "
                    f"però cap jugador publicat.[/] No deso res d'aquesta lliga."
                )
                continue
            n = desa(conn, info, inscrits, temporada)
            fitxatges = sum(1 for i in inscrits if i.fitxatge)
            console.print(
                f"  [green]{n} inscrits[/] a "
                f"{len({i.club for i in inscrits})} de {len(info.clubs)} clubs · "
                f"{info.equips} equips · {fitxatges} fitxatges"
            )
            # Un club que no contesta no s'esborra, es deixa com estava. Dir-ho
            # és l'única manera que algú sàpiga que aquella composició és vella.
            muts = clubs_sense_jugadors(info, inscrits)
            if muts:
                console.print(
                    f"  [yellow]{len(muts)} clubs sense cap jugador publicat[/] "
                    f"(no els toco): {', '.join(muts)}"
                )
            avisos_totals += [(oberta.nom, a) for a in revisa(inscrits, mitjanes)]

        # Qui s'acaba de federar encara no és al cens de llicències i es queda
        # sense club, però la llista d'inscrits SÍ que diu de quin club juga.
        # Sense això, qualsevol pantalla que filtri per club el deixa fora.
        nous = assigna_clubs_desconeguts(conn, temporada)
        if nous:
            console.print()
            console.print(f"[bold]Club assignat des dels inscrits ({len(nous)})[/]")
            for jugador, club in sorted(nous.items())[:10]:
                console.print(f"  {jugador:36} [dim]→[/] {club}")
            if len(nous) > 10:
                console.print(f"  [dim]… i {len(nous) - 10} més[/]")

    if not avisos_totals:
        console.print()
        console.print("[green]Cap contradicció.[/]")
        return
    taula = Table(title=f"Contradiccions ({len(avisos_totals)})")
    taula.add_column("Tipus")
    taula.add_column("Jugador")
    taula.add_column("Clubs")
    taula.add_column("Detall")
    for _, a in avisos_totals:
        taula.add_row(a.tipus, a.jugador, " + ".join(a.clubs), a.detall)
    console.print()
    console.print(taula)


@app.command("plantilles")
def plantilles_cmd(
    temporada: str = typer.Option(
        None, "--temporada", help="La del llistat de divisions. " + _AJUDA_TEMPORADA
    ),
    ranking_id: int = typer.Option(
        0, "--ranking", help="Rànquing de referència. Per defecte, l'últim abans de la 1a jornada."
    ),
) -> None:
    """Recalcula de qui està fet cada club, estimat.

    L'ordre de la graella de cada club és el del rànquing, i el rànquing que
    mana és **l'últim publicat abans que comenci la lliga**: si s'agafés el més
    recent, l'ordre canviaria a mitja temporada i el que va veure algú al
    setembre deixaria de quadrar amb el que veu al gener.

    És una estimació —la federació no publica plantilles— i va marcada com a tal
    a la interfície.
    """
    from fcbillar.plantilles import desa, plantilles

    conn = ensure_schema(get_settings().db_path)
    temporada = _temporada(conn, temporada)
    if not ranking_id:
        fila = conn.execute(
            """
            SELECT id, data_pub FROM rankings
             WHERE modalitat_id = 1
               AND data_pub < (SELECT MIN(data) FROM lliga_calendari WHERE data IS NOT NULL)
             ORDER BY data_pub DESC LIMIT 1
            """
        ).fetchone()
        if fila is None:
            console.print("[red]No hi ha cap rànquing de tres bandes anterior a la 1a jornada.[/]")
            raise typer.Exit(1)
        ranking_id, data_pub = fila
        console.print(f"  rànquing de referència: {ranking_id} ({data_pub})")

    jugadors = plantilles(conn, ranking_id, temporada)
    sense_fitxa = sum(1 for j in jugadors if j.player_fcb_id is None)
    sense_mitjana = sum(1 for j in jugadors if j.mitjana is None)
    n = desa(conn, jugadors, temporada)
    clubs = len({j.club for j in jugadors})
    console.print(
        f"  [green]{n} jugadors a {clubs} clubs[/] "
        f"({sense_fitxa} acabats de federar, {sense_mitjana} sense mitjana)"
    )


@app.command("afiliacions")
def afiliacions_cmd(
    temporada: str = typer.Option(None, "--temporada", help=_AJUDA_TEMPORADA),
    sense_xarxa: bool = typer.Option(
        False, "--sense-xarxa", help="Només refà la part de lliga, del que ja hi ha a la BD."
    ),
) -> None:
    """Amb quin club juga cadascú CADA competició d'aquesta temporada.

    Un jugador no té un club: en té un per competició. Es pot anar fitxat a la
    lliga per un club i jugar el campionat individual pel de sempre, i es pot
    anar fitxat a la lliga de tres bandes per un club i a la de 4 Modalitats per
    un altre. `players.club_id` és una columna sola i no ho pot dir.

    La part de lliga surt de `lliga_inscrits`, que ja hi ha a la base de dades
    (`fcbillar ingest-inscrits-lliga`). La de l'individual surt dels PDF del
    sorteig de cada fase, que és l'única font que diu el club: el portal no el
    publica a cap pàgina del campionat.
    """
    import httpx

    from fcbillar import afiliacions as A
    from fcbillar import sorteig_fase as S
    from fcbillar.db.repository import Repository

    conn = ensure_schema(get_settings().db_path)
    temporada = _temporada(conn, temporada)
    repo = Repository(conn)
    avisos: list[str] = []

    files, av = A.de_la_lliga(conn, temporada)
    avisos += av
    n = A.desa(conn, files)
    per_modalitat: dict[str, int] = {}
    for f in files:
        per_modalitat[f.modalitat] = per_modalitat.get(f.modalitat, 0) + 1
    detall = ", ".join(f"{m or '?'}: {q}" for m, q in sorted(per_modalitat.items()))
    console.print(f"  [green]lliga: {n} afiliacions[/] ({detall or 'cap lliga ingerida'})")
    if not files:
        console.print(
            "  [yellow]Cap inscrit de lliga a la BD: corre primer "
            "`fcbillar ingest-inscrits-lliga`.[/]"
        )

    # Si la base de dades ja té afiliacions de l'individual d'aquesta temporada,
    # és que al web hi havia sortejos. Que ara no n'hi hagi cap no és «encara no
    # n'han publicat»: és que han canviat de lloc o de nom.
    tenia_individual = conn.execute(
        "SELECT COUNT(*) FROM afiliacions WHERE temporada = ? AND competicio = 'INDIVIDUAL'",
        (temporada,),
    ).fetchone()[0]
    sortejos_perduts = False

    if not sense_xarxa:
        from fcbillar.scraper.client import USER_AGENT

        with httpx.Client(
            follow_redirects=True, timeout=60.0, headers={"User-Agent": USER_AGENT}
        ) as client:
            publicats = S.descobreix(client)
            console.print(f"  {len(publicats)} sortejos de fase publicats al web")
            sortejos_perduts = bool(tenia_individual) and not publicats
            totes: list[A.Afiliacio] = []
            for pub in publicats:
                desti = get_settings().cache_dir / pub.nom_fitxer
                if not desti.exists():
                    desti.parent.mkdir(parents=True, exist_ok=True)
                    desti.write_bytes(client.get(pub.url).content)
                sorteig = S.llegeix(desti)
                fil, av = A.del_sorteig(repo, sorteig, temporada, pub.modalitat)
                avisos += av
                totes += fil
                console.print(
                    f"    [dim]{sorteig.titol}: {len(fil)} jugadors, {len(sorteig.grups)} grups[/]"
                )
                if sorteig.regla:
                    console.print(f"      [dim]{sorteig.regla}[/]")
            # Les fases d'una mateixa modalitat comparteixen clau, o sigui que
            # s'han de desar juntes: desar-les una a una faria que l'última
            # esborrés les altres.
            if totes:
                console.print(
                    f"  [green]individual: {A.desa(conn, totes)} afiliacions[/] "
                    f"({len({f.club for f in totes})} clubs)"
                )

    # I el club de la temporada va a `players.club_id`, que és d'on el treu tot
    # el que ensenya «el club de» algú. Hi quedava el d'on venia l'última cosa
    # ingerida, que per a qui no ha jugat res aquest any és el de fa temporades.
    n_players, canvis_club = A.aplica_a_players(conn, temporada)
    console.print(f"  [green]{n_players} fitxes amb el club actualitzat[/]")
    for linia in canvis_club[:40]:
        console.print(f"    [dim]{linia}[/]")
    if len(canvis_club) > 40:
        console.print(f"    [dim]… i {len(canvis_club) - 40} més[/]")

    canvis = A.canvia_de_club(conn, temporada)
    if canvis:
        console.print()
        console.print(f"[bold]{len(canvis)} jugadors amb club diferent segons la competició[/]")
        for jugador, clubs in canvis:
            detall = " · ".join(f"{k}: {v}" for k, v in sorted(clubs.items()))
            console.print(f"  {jugador} — {detall}")

    if avisos:
        console.print()
        console.print(f"[yellow]{len(avisos)} coses per revisar[/]")
        for a in avisos:
            console.print(f"  [yellow]{a}[/]")

    if sortejos_perduts:
        console.print(
            f"\n[red]Cap sorteig de fase al web, i la base de dades té {tenia_individual} "
            f"afiliacions de l'individual de la {temporada} que en van sortir. La federació "
            "els ha canviat de lloc o de nom (`sorteig_fase.descobreix`).[/]"
        )
        raise typer.Exit(1)


@app.command("sql-categoria-federativa")
def sql_categoria_federativa_cmd(
    club: str = typer.Option("C.B.BANYOLES", "--club", help="Club del qual generar-ho."),
    temporada: str = typer.Option(None, "--temporada", help=_AJUDA_TEMPORADA),
    federacio: str = typer.Option("fcb", "--federacio", help="`federations.id` a NouProjecte."),
    surt: str = typer.Option("", "--surt", help="Fitxer on desar-ho."),
) -> None:
    """El SQL que posa la categoria d'aquesta temporada als socis de NouProjecte.

    La categoria surt del PDF de divisions, que és el que reparteix els jugadors
    per divisions al campionat individual. NouProjecte ja té la columna
    (`member_federation_licenses.category_federacio`), o sigui que no cal cap
    migració d'esquema: és una actualització de dades.

    NO s'executa res. La política de NouProjecte és que cap SQL s'aplica sense
    que l'admin l'hagi validat, i aquesta comanda només l'escriu.

    El fitxer que en surt es comprova a si mateix: si el nombre de llicències
    que casen no és el que esperem, es planta dins de la transacció en comptes
    d'actualitzar-ne quatre i deixar-ho a mitges. És la manera de saber que els
    números de llicència de NouProjecte no s'escriuen igual que els nostres,
    que és l'única cosa que pot fallar aquí i que no es veu.
    """
    conn = ensure_schema(get_settings().db_path)
    temporada = _temporada(conn, temporada)
    files = conn.execute(
        """
        SELECT i.jugador, i.divisio, i.definitiva, p.fcb_id
          FROM inscrits_individual i
          LEFT JOIN players p ON p.nom = i.jugador
         WHERE i.temporada = ? AND i.club = ?
         ORDER BY i.posicio
        """,
        (temporada, canonic(club)),
    ).fetchall()
    if not files:
        console.print(
            f"[red]Cap inscrit del {canonic(club)} a la temporada {temporada}.[/] "
            f"Executa abans `fcbillar ingest-divisions-individual`."
        )
        raise typer.Exit(1)

    amb, sense = [f for f in files if f[3]], [f for f in files if not f[3]]
    # La coma va ABANS del comentari. Si va al final de la línia queda dins del
    # `--` i la llista de valors es converteix en un error de sintaxi.
    valors = "\n  ".join(
        f"('{lic}', '{div}')"
        + ("," if i < len(amb) - 1 else "")
        + f"  -- {jugador}"
        + ("" if defin else "  [mitjana provisional]")
        for i, (jugador, div, defin, lic) in enumerate(amb)
    )
    nota_sense = "".join(
        f"\n--   {j} ({d})" + ("  [mitjana provisional]" if not fi else "") for j, d, fi, _ in sense
    )
    sql = f"""-- Categoria federativa {temporada} dels socis del {canonic(club)}.
-- Generat per `fcbillar sql-categoria-federativa`. NO s'ha executat.
--
-- Surt del PDF de divisions de la FCB, que és el document amb què la federació
-- reparteix els jugadors per divisions al campionat individual.
--
-- No canvia cap taula ni cap columna: `member_federation_licenses.category_federacio`
-- ja existeix. Per tant no cal `NOTIFY pgrst`.
{"--" if not sense else f"-- SENSE LLICÈNCIA a la nostra base, i per tant fora d'aquí ({len(sense)}):{nota_sense}"}

BEGIN;

-- La llista va a una taula temporal, no repetida a cada sentència: així el
-- mira-t'ho, la comprovació i l'actualització diuen exactament el mateix.
CREATE TEMP TABLE categoria_nova (
  license_number TEXT PRIMARY KEY,
  categoria      TEXT NOT NULL
) ON COMMIT DROP;

INSERT INTO categoria_nova (license_number, categoria) VALUES
  {valors}
;

-- Mira-ho abans de deixar-ho anar: qui queda tocat i què tenia.
SELECT c.license_number, m.nom || ' ' || m.cognoms AS soci,
       l.category_federacio AS tenia, c.categoria AS passa_a
  FROM categoria_nova c
  JOIN member_federation_licenses l
    ON l.license_number = c.license_number AND l.federation_id = '{federacio}'
  JOIN members m ON m.id = l.member_id
 ORDER BY c.categoria, soci;

-- Si els números de llicència no s'escriuen igual als dos costats, l'UPDATE no
-- casaria res i no es veuria. Això ho fa visible abans de tocar cap fila.
DO $$
DECLARE n integer;
BEGIN
  SELECT count(*) INTO n
    FROM categoria_nova c
    JOIN member_federation_licenses l
      ON l.license_number = c.license_number AND l.federation_id = '{federacio}';
  IF n <> {len(amb)} THEN
    RAISE EXCEPTION
      'Esperava % llicències del {federacio} i n''he trobat %. No actualitzo res: '
      'mira si els números de llicència s''escriuen igual als dos costats.',
      {len(amb)}, n;
  END IF;
END $$;

UPDATE member_federation_licenses AS l
   SET category_federacio = c.categoria
  FROM categoria_nova c
 WHERE l.license_number = c.license_number
   AND l.federation_id = '{federacio}';

COMMIT;
"""
    if surt:
        Path(surt).write_text(sql, encoding="utf-8")
        console.print(f"[green]Escrit a {surt}[/] — {len(amb)} llicències.")
    else:
        console.print(sql)
    if sense:
        console.print(
            f"[yellow]{len(sense)} inscrit(s) sense llicència a la nostra base, "
            f"fora del SQL:[/] {', '.join(j for j, _, _, _ in sense)}"
        )


@app.command("lligues-passades")
def lligues_passades_cmd(
    lliga: list[int] = typer.Option(  # noqa: B008 — el patró de typer
        None, "--lliga", help="Només aquestes (es pot repetir). Per defecte, totes les passades."
    ),
    ingereix: bool = typer.Option(
        False,
        "--ingereix",
        help="Abans d'analitzar, torna a llegir de la web les lligues sense noms de grup, "
        "sense resultats o sense dates.",
    ),
    forca_ingesta: bool = typer.Option(
        False,
        "--forca-ingesta",
        help="Amb --ingereix, torna a llegir de la web totes les lligues triades, encara que "
        "tinguin resultats (a les velles hi falten encontres sencers).",
    ),
    aplica: bool = typer.Option(
        False, "--aplica", help="Publica les que superen l'anàlisi. Sense això, només analitza."
    ),
    informe: Path = typer.Option(  # noqa: B008 — el patró de typer
        Path("data/lligues-passades.md"), "--informe", help="On deixa l'informe de l'anàlisi."
    ),
) -> None:
    """Analitza i (amb --aplica) publica les lligues de temporades passades.

    Cap lliga es publica sense passar abans per `lligues_passades.analitza`:
    classificació contra l'oficial de la federació, encontre per encontre i
    partida per partida. L'informe diu què s'ha trobat i per què una lliga no
    surt. Les lligues de la temporada en curs no es toquen mai des d'aquí.
    """
    from fcbillar import cloud_sync
    from fcbillar import lligues_passades as lp

    settings = get_settings()
    conn = ensure_schema(settings.db_path)
    vives = lp.lligues_en_curs(conn)
    passades = lp.lligues_passades(conn)
    triades = sorted(set(lliga)) if lliga else passades
    prohibides = [i for i in triades if i in vives or i not in passades]
    if prohibides:
        console.print(
            f"[red]{prohibides}: no són lligues passades de la base local "
            f"(les d'ara són {sorted(vives)}).[/]"
        )
        raise typer.Exit(1)

    def prog(nivell: str, missatge: str) -> None:
        color = {"ok": "green", "warn": "yellow"}.get(nivell, "red")
        console.print(f"  [{color}]{missatge}[/]")

    if ingereix:
        for lliga_id in triades:
            sense_noms = not conn.execute(
                "SELECT 1 FROM lliga_noms WHERE lliga_id = ? LIMIT 1", (lliga_id,)
            ).fetchone()
            n, sense_res, sense_data = conn.execute(
                "SELECT COUNT(*), SUM(p_match_local IS NULL), SUM(data IS NULL) "
                "FROM encontres_lliga WHERE lliga_id = ?",
                (lliga_id,),
            ).fetchone()
            if n and (
                forca_ingesta
                or (sense_res or 0) / n > lp.MAX_SENSE_RESULTAT
                or (sense_data or 0) / n > 0.5
            ):
                console.print(f"[cyan]Lliga {lliga_id}: es torna a ingerir de la web[/]")
                try:
                    ingest_lliga_cmd(lliga_id=lliga_id, modalitat=1, create_missing_players=False)
                except typer.Exit as surt:
                    if surt.exit_code:
                        console.print(f"[red]Lliga {lliga_id}: la ingesta ha fallat[/]")
            elif sense_noms:
                console.print(f"[cyan]Lliga {lliga_id}: es llegeixen els noms dels grups[/]")
                with ScraperClient(settings) as client:
                    tree = discover_lliga(client, lliga_id, depth=2)
                _desa_noms_de_lliga(conn, lliga_id, tree)
        conn = ensure_schema(settings.db_path)

    informes = []
    for lliga_id in triades:
        grups = [
            tuple(r)
            for r in conn.execute(
                "SELECT DISTINCT divisio_id, grup_id FROM encontres_lliga "
                "WHERE lliga_id = ? AND grup_id <> 0 ORDER BY 1, 2",
                (lliga_id,),
            )
        ]
        oficial = cloud_sync._fetch_official_lliga_standings(grups, prog, lliga_id)
        inf = lp.analitza(conn, lliga_id, oficial)
        informes.append(inf)
        estat = "[green]es pot publicar[/]" if inf.publicable else "[red]NO es publica[/]"
        console.print(
            f"Lliga {lliga_id} ({inf.temporada}, {inf.mena}): {inf.encontres} encontres, "
            f"{inf.partides} partides, {len(inf.errors)} errors, "
            f"{len(inf.incidencies) - len(inf.errors)} avisos → {estat}"
        )
        for e in inf.errors[:5]:
            console.print(f"    [red]{e.tipus}[/] {e.on}: {e.detall}")

    informe.parent.mkdir(parents=True, exist_ok=True)
    informe.write_text(lp.informe_markdown(informes), encoding="utf-8")
    console.print(f"[cyan]Informe: {informe}[/]")

    if not aplica:
        console.print("[yellow]Només anàlisi: no s'ha publicat res (--aplica per publicar).[/]")
        return
    fallades = 0
    for inf in informes:
        if not inf.publicable:
            continue
        console.print(f"[cyan]Publicant la lliga {inf.lliga_id} ({inf.temporada}, {inf.mena})[/]")
        try:
            counts = lp.publica(settings.db_path, inf, prog)
            console.print(f"  [green]comprovat al núvol[/] {counts}")
        except Exception as exc:
            # Una lliga que falla no atura les altres; surt amb 1 al final.
            fallades += 1
            console.print(f"  [red]{exc}[/]")
    if fallades:
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
