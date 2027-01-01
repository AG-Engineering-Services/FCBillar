<script lang="ts">
	import { onMount, tick } from 'svelte';
	import AvisError from '$lib/components/AvisError.svelte';
	import {
		db,
		type LligaGroup,
		type StandingRow,
		type PlayerRankRow,
		type LligaInscrit,
		type EncontreCalendari
	} from '$lib/db';
	import { follows } from '$lib/follows';
	import {
		titulars,
		ENCONTRES_PER_FIAR_SE,
		encontresAvancats,
		jaHanJugat,
		lletraEquip,
		potJugarA,
		properaJornada,
		type EncontreDeJornada
	} from '$lib/titulars';
	import { clubDeLEquip } from '$lib/clubEquip';
	import { clauDivisio, clauGrup, clauNomGrup, comparaGrups } from '$lib/divisions';

	let groups = $state<LligaGroup[]>([]);
	let standings = $state<StandingRow[]>([]);
	let pranks = $state<PlayerRankRow[]>([]);
	let inscrits = $state<LligaInscrit[]>([]);
	let calendari = $state<EncontreCalendari[]>([]);
	let selDiv = $state<number | null>(null);
	let mode = $state<'equips' | 'jugadors'>('equips');
	let scope = $state<'grup' | 'categoria'>('grup');
	let q = $state('');
	let loading = $state(true);
	let error = $state<string | null>(null);

	function norm(s: string): string {
		return (s ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
	}
	const matchQ = (s: string | null) => !q.trim() || norm(s ?? '').includes(norm(q.trim()));

	onMount(async () => {
		try {
			// Primer els grups, que és el diccionari petit, i d'ells la lliga d'ara
			// (la federació estrena id cada temporada i sempre creix). Les taules en
			// viu guarden també les temporades passades -des del novembre de 2026,
			// totes des del 2014-15-, i el que segueix es demana NOMÉS d'aquesta
			// lliga: baixar-ho tot i filtrar aquí passava de les mil files que
			// PostgREST talla en silenci, i la temporada d'ara perdia jugadors.
			const { data: g, error: eg } = await db.from('lliga_groups').select('*').range(0, 9999);
			if (eg) throw eg;
			const totsElsGrups = (g ?? []) as LligaGroup[];
			const actual = totsElsGrups.length
				? Math.max(...totsElsGrups.map((x) => x.lliga_id))
				: -1;
			const divisionsActuals = [
				...new Set(totsElsGrups.filter((x) => x.lliga_id === actual).map((x) => x.divisio_id))
			];
			const [
				{ data: s, error: es },
				{ data: pr, error: ep },
				{ data: enc },
				{ data: ins },
				{ data: cal }
			] = await Promise.all([
				db.from('lliga_standings').select('*').eq('lliga_id', actual).order('posicio').range(0, 4999),
				db
					.from('lliga_player_rankings')
					.select('*')
					.eq('lliga_id', actual)
					.order('posicio')
					.range(0, 9999),
				// Els encontres no porten lliga_id: es demanen per les divisions de la
				// lliga d'ara, que tenen ids propis de cada temporada. El .range() és
				// explícit perquè PostgREST talla a mil files en silenci, i una
				// temporada sola ja en són 672.
				db.from('lliga_encontres').select('*').in('divisio_id', divisionsActuals).range(0, 19999),
				// Els inscrits del club: qui la federació diu que juga la lliga amb
				// cada club, que és més que qui ja hi ha jugat. El .range() és
				// explícit perquè PostgREST talla a mil files en silenci.
				db.from('lliga_inscrits').select('*').order('posicio').range(0, 4999),
				// El calendari de la temporada que comença. La federació no publica
				// els encontres fins que es juguen, o sigui que fins llavors això és
				// tot el que se'n sap: qui hi ha a cada grup, contra qui i quin dia.
				db.from('lliga_calendari').select('*').order('jornada').range(0, 4999)
			]);
			if (es) throw es;
			if (ep) throw ep;
			groups = totsElsGrups;
			standings = (s ?? []) as StandingRow[];
			pranks = (pr ?? []) as PlayerRankRow[];
			encontres = enc ?? [];
			inscrits = (ins ?? []) as LligaInscrit[];
			calendari = (cal ?? []) as EncontreCalendari[];
			// `lliga_standings_hist` i no `lliga_history`: la segona és una taula
			// morta que no escriu ningú i es va quedar al 2024-2025, o sigui que el
			// selector no s'actualitzava mai. La que s'omple a cada publicació és
			// aquesta, i a més porta el nom real del grup —«Final», «Promoció»—,
			// que l'altra no distingia.
			const { data: hs, error: eh } = await db
				.from('lliga_standings_hist')
				.select('temporada');
			// L'error s'ensenya: si es menja, el selector desapareix i ningú no
			// sap que hi hauria d'haver històric.
			if (eh) throw eh;
			histSeasons = [...new Set((hs ?? []).map((r) => r.temporada as string))]
				.filter((t) => t !== currentSeason)
				.sort()
				.reverse();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	});

	// `lliga_groups` és el diccionari dels grup_id de TOTES les temporades: hi ha
	// de quedar-hi, perquè `lliga_encontres` es guarda els encontres de totes i
	// sense el nom del grup es quedarien orfes. La que sí que és només de la
	// temporada en curs és `lliga_standings`, i per això la temporada que
	// s'ensenya surt d'aquí i no del rellotge.
	// La més alta de les que hi ha: la federació estrena id cada temporada i sempre
	// creix. `lliga_standings` en porta més d'una -l'aplicació del club penja el
	// seguiment de les passades- i aquí només s'ensenya la d'ara.
	const lligaActual = $derived(
		standings.length ? Math.max(...standings.map((s) => s.lliga_id)) : null
	);
	// Els grups que NOMÉS coneixem pel calendari.
	//
	// La federació no dona d'alta els encontres al web fins que es juguen, o
	// sigui que al setembre la classificació només porta els grups que ja ha
	// penjat -enguany, Honor Grup A i prou. El PDF del calendari, en canvi, diu
	// qui hi ha a cada grup, contra qui i quin dia, i això es pot ensenyar amb la
	// mateixa forma: tots els equips a zero i les jornades senceres.
	//
	// Se n'exclou el que ja té competició publicada: quan la federació el penja,
	// mana ella. Els identificadors són NEGATIUS perquè no en tenen cap de real i
	// així no poden xocar amb els de debò.
	interface GrupProvisional {
		divisio: string;
		grup: string;
		divisioId: number;
		grupId: number;
		equips: string[];
		encontres: EncontreCalendari[];
	}

	/** «1a DIVISIÓ» → «1A», «GRUP B» → «B»: com es diuen les dues fonts. */
	const grupsProvisionals = $derived.by(() => {
		const publicats = new Set(
			groups
				.filter((g) => g.lliga_id === lligaActual)
				.map((g) => clauGrup(g.divisio_nom ?? '', g.grup_nom ?? ''))
		);
		const per = new Map<string, EncontreCalendari[]>();
		for (const e of calendari) {
			if (publicats.has(clauGrup(e.divisio, e.grup))) continue;
			const clau = `${e.divisio}|${e.grup}`;
			const llista = per.get(clau);
			if (llista) llista.push(e);
			else per.set(clau, [e]);
		}
		return [...per.entries()]
			.sort(([a], [b]) => {
				const [da, ga] = a.split('|');
				const [db, gb] = b.split('|');
				return comparaGrups({ divisio: da, grup: ga }, { divisio: db, grup: gb });
			})
			.map(([clau, encontres], i) => {
				const [divisio, grup] = clau.split('|');
				return {
					divisio,
					grup,
					divisioId: -(i + 1),
					grupId: -(i + 1),
					equips: [...new Set(encontres.flatMap((e) => [e.local, e.visitant]))].sort(),
					encontres
				} as GrupProvisional;
			});
	});

	const divisions = $derived.by(() => {
		const m = new Map<number, string>();
		for (const g of groups.filter((g) => g.lliga_id === lligaActual)) if (!m.has(g.divisio_id)) m.set(g.divisio_id, g.divisio_nom ?? `Div ${g.divisio_id}`);
		const publicades = [...m.entries()].map(([id, nom]) => ({ id, nom })).sort((a, b) => a.id - b.id);
		// Les del calendari, darrere: primer el que ja es juga. I una divisió que
		// ja hi és no s'hi torna a posar: la intranet en diu 'HONOR' i el PDF
		// 'Honor', i comparant els noms tal qual sortien totes dues.
		const jaHi = new Set(publicades.map((d) => clauDivisio(d.nom)));
		const delCalendari = new Map<number, string>();
		for (const g of grupsProvisionals) {
			if (jaHi.has(clauDivisio(g.divisio))) continue;
			jaHi.add(clauDivisio(g.divisio));
			delCalendari.set(g.divisioId, g.divisio);
		}
		return [...publicades, ...[...delCalendari].map(([id, nom]) => ({ id, nom }))];
	});

	$effect(() => {
		if (selDiv == null && divisions.length) selDiv = divisions[0].id;
	});

	/** El club del cens que hi ha darrere d'un nom d'equip, si se sap. */
	const clubsDelCens = $derived([...new Set(inscrits.map((i) => i.club))]);
	const fcbIdPerClub = $derived(
		new Map(inscrits.filter((i) => i.club_fcb_id).map((i) => [i.club, i.club_fcb_id!]))
	);

	const divGroups = $derived.by(() => {
		if (selDiv == null) return [];
		const clauSel = clauDivisio(divisions.find((d) => d.id === selDiv)?.nom);
		const publicats = groups.filter((g) => g.lliga_id === lligaActual && g.divisio_id === selDiv);

		// Els grups que només tenim del calendari van amb els publicats, no a
		// part: de l'Honor de la 26/27 la intranet en publica el grup A i del B
		// només se'n sap pel PDF, i són la mateixa divisió.
		const delCalendari = grupsProvisionals
			.filter((g) => clauDivisio(g.divisio) === clauSel)
			.map((g) => ({
				lliga_id: lligaActual ?? 0,
				divisio_id: selDiv,
				grup_id: g.grupId,
				divisio_nom: g.divisio,
				grup_nom: `Grup ${g.grup}`
			}));

		return [...publicats, ...delCalendari].sort((a, b) => {
			// La final, l'última: no és un grup de la fase regular.
			const fa = (a.grup_nom ?? '').toUpperCase().startsWith('FINAL') ? 1 : 0;
			const fb = (b.grup_nom ?? '').toUpperCase().startsWith('FINAL') ? 1 : 0;
			return fa - fb || clauNomGrup(a.grup_nom).localeCompare(clauNomGrup(b.grup_nom));
		});
	});

	function teamRows(gid: number): StandingRow[] {
		// Els grups que només tenim del calendari: tots els equips a zero, per
		// ordre alfabètic. Encara no s'ha jugat res, i posar-los una posició seria
		// inventar-se una classificació.
		if (gid < 0) {
			const g = grupsProvisionals.find((x) => x.grupId === gid);
			return (g?.equips ?? []).filter(matchQ).map((equip, i) => {
				const club = clubDeLEquip(equip, clubsDelCens);
				return {
					lliga_id: lligaActual ?? 0,
					divisio_id: selDiv ?? 0,
					grup_id: gid,
					posicio: i + 1,
					equip,
					club_fcb_id: club ? (fcbIdPerClub.get(club) ?? null) : null,
					pj: 0,
					g: 0,
					e: 0,
					p: 0,
					punts: 0,
					pf: 0,
					pc: 0
				} satisfies StandingRow;
			});
		}
		return standings
			.filter((s) => s.divisio_id === selDiv && s.grup_id === gid && matchQ(s.equip))
			.sort((a, b) => (a.posicio ?? 99) - (b.posicio ?? 99));
	}
	function playerRows(gid: number): PlayerRankRow[] {
		// Al rànquing individual només hi entra qui ha jugat: d'un grup que encara
		// no ha començat no n'hi ha cap.
		if (gid < 0) return [];
		return pranks
			.filter((s) => s.divisio_id === selDiv && s.grup_id === gid && matchQ(s.jugador))
			.sort((a, b) => (a.posicio ?? 99) - (b.posicio ?? 99));
	}
	function count(gid: number): number {
		return mode === 'equips' ? teamRows(gid).length : playerRows(gid).length;
	}
	// Rànquing individual de tota la categoria (tots els grups de la divisió, reordenats).
	const divPlayers = $derived(
		pranks
			.filter((p) => p.divisio_id === selDiv && matchQ(p.jugador))
			.sort((a, b) => (b.punts ?? 0) - (a.punts ?? 0) || (b.mitjana ?? 0) - (a.mitjana ?? 0))
	);

	// Qui juga a un equip: la classificació diu com va el conjunt i això diu de qui
	// està fet.
	//
	// Surt de la llista d'INSCRITS de la federació i no del rànquing individual.
	// El rànquing només porta qui ja ha jugat, o sigui que a l'inici de temporada
	// el modal sortia buit; i la llista d'inscrits, a més, ve amb l'ordre que la
	// federació fixa per a tot l'any, que és el que decideix a quins equips del
	// club pot jugar cadascú.
	let equipObert = $state<StandingRow | null>(null);
	/**
	 * Qui se'n va fitxat a un altre club: la seva fila d'origen no compta.
	 *
	 * Un fitxatge vol dir que algú juga el campionat individual amb el seu club i la
	 * lliga amb un altre, i la federació el publica a les DUES llistes: a la del seu
	 * club sense marca i a la del que se l'endú amb `(Fitxatge)`.
	 *
	 * Deixar-hi les dues volia dir que a la llista del club d'origen sortia com un
	 * inscrit més i sense res que ho digués —la marca és a l'altra fila—, o sigui que
	 * l'equip ensenyava algú que aquesta temporada no hi juga. Són nou jugadors, i
	 * cinc són el número 1 o el 2 del seu club.
	 *
	 * La clau porta la lliga: qui va fitxat a la de tres bandes pot jugar la de 4
	 * Modalitats amb el seu club de sempre, i allà la seva fila val.
	 */
	const fitxatsFora = $derived(
		new Set(inscrits.filter((i) => i.fitxatge).map((i) => `${i.lliga_id}|${i.jugador}`))
	);
	const jugadorsDeLEquip = $derived(
		equipObert
			? inscrits
					// Per `club_fcb_id` als dos costats. Comparar el nom del club contra
					// l'identificador semblava funcionar perquè a gairebé tots coincideixen,
					// però a un no; i les taules arrosseguen noms d'abans d'unificar els
					// clubs, o sigui que hi havia equips que obrien el modal buit.
					.filter(
						(p) =>
							p.club_fcb_id != null &&
							p.club_fcb_id === equipObert!.club_fcb_id &&
							p.lliga_id === equipObert!.lliga_id &&
							// Qui se'n va fitxat juga amb l'altre club, no amb aquest.
							(p.fitxatge || !fitxatsFora.has(`${p.lliga_id}|${p.jugador}`))
					)
					.sort((a, b) => a.posicio - b.posicio)
			: []
	);
	/** Un nom de jugador per comparar: sense accents, minúscules i espais simples. */
	const clauJugador = (nom: string) => norm(nom).replace(/\s+/g, ' ').trim();
	/** Quantes partides ha jugat cadascú amb l'equip obert, i quants encontres porta. */
	let partidesEquip = $state<{ perJugador: Map<string, number>; encontres: number } | null>(null);
	const perAlineacions = $derived((partidesEquip?.encontres ?? 0) >= ENCONTRES_PER_FIAR_SE);
	/**
	 * Qui ja ha jugat la propera jornada de l'equip obert amb un altre equip del
	 * club, que l'ha avançada: clau del jugador → equip amb què l'ha jugada.
	 */
	let avancada = $state<{ jornada: number; perJugador: Map<string, string> } | null>(null);
	/**
	 * Els quatre que és més probable que formin AQUEST equip: fins al tercer
	 * encontre, per la regla de la federació; després, els que més hi juguen.
	 */
	const titularsDeLEquip = $derived(
		equipObert
			? titulars(
					equipObert.equip,
					jugadorsDeLEquip,
					partidesEquip?.perJugador,
					partidesEquip?.encontres ?? 0,
					clauJugador,
					// Qui ja ha jugat la jornada amb un altre equip no s'espera en aquest.
					new Set(avancada?.perJugador.keys() ?? [])
				)
			: new Set<string>()
	);
	/** La lletra de l'equip obert, per saber qui hi pot jugar per l'ordre de la federació. */
	const lletraOberta = $derived(equipObert ? lletraEquip(equipObert.equip) : 'A');
	/** De «C.B.MATARÓ A», «A»; si el nom no porta lletra, el nom sencer. */
	const nomCurtEquip = (equip: string) => /\s([A-F])$/.exec(equip)?.[1] ?? equip;
	async function carregaAvancada(r: StandingRow) {
		avancada = null;
		const tots = encontres as EncontreDeJornada[];
		const jornada = properaJornada(r.equip, tots);
		if (jornada == null || r.club_fcb_id == null) return;
		const delClub = new Set(
			standings
				.filter((x) => x.club_fcb_id === r.club_fcb_id && x.lliga_id === r.lliga_id)
				.map((x) => x.equip)
		);
		const jugats = encontresAvancats(jornada, delClub, tots);
		if (!jugats.length) return;
		const { data, error: e } = await db
			.from('lliga_partides')
			.select('encontre_id,jugador_local,jugador_visitant')
			.in(
				'encontre_id',
				jugats.map((x) => x.encontre_id)
			)
			.range(0, 999);
		if (e || equipObert !== r) return;
		const perJugador = jaHanJugat(jugats, delClub, data ?? [], clauJugador);
		if (perJugador.size) avancada = { jornada, perJugador };
	}
	// <dialog> natiu: tanca amb Escape i deixa inert la pàgina del darrere.
	let dlgEquip = $state<HTMLDialogElement>();
	let obridorEquip: HTMLElement | null = null;
	async function obreEquip(r: StandingRow, ev: MouseEvent) {
		obridorEquip = ev.currentTarget as HTMLElement;
		equipObert = r;
		partidesEquip = null;
		await tick();
		dlgEquip?.showModal();
		// A part i sense esperar-la: si falla, la llista es veu igual, sense la marca.
		void carregaAvancada(r);
		// Les partides dels encontres que ja ha jugat aquest equip: qui jugava de
		// local era de l'equip local, i el visitant, del visitant.
		type EncontreEquip = {
			encontre_id: number;
			equip_local: string;
			equip_visitant: string;
			gols_local: number | null;
		};
		type FilaPartida = {
			encontre_id: number;
			jugador_local: string | null;
			jugador_visitant: string | null;
			caramboles_local: number | null;
			caramboles_visitant: number | null;
		};
		const seus = (encontres as EncontreEquip[]).filter(
			(e) => (e.equip_local === r.equip || e.equip_visitant === r.equip) && e.gols_local != null
		);
		if (!seus.length) return;
		const aCasa = new Map(seus.map((e) => [e.encontre_id, e.equip_local === r.equip]));
		const { data, error: ePartides } = await db
			.from('lliga_partides')
			.select('encontre_id,jugador_local,jugador_visitant,caramboles_local,caramboles_visitant')
			.in('encontre_id', [...aCasa.keys()])
			.range(0, 4999);
		if (ePartides || equipObert !== r) return;
		const perJugador = new Map<string, number>();
		const ambPartides = new Set<number>();
		for (const p of (data ?? []) as FilaPartida[]) {
			if (p.caramboles_local == null || p.caramboles_visitant == null) continue;
			const nom = aCasa.get(p.encontre_id) ? p.jugador_local : p.jugador_visitant;
			if (!nom) continue;
			const k = clauJugador(nom);
			perJugador.set(k, (perJugador.get(k) ?? 0) + 1);
			ambPartides.add(p.encontre_id);
		}
		partidesEquip = { perJugador, encontres: ambPartides.size };
	}
	function tancaEquip() {
		equipObert = null;
		obridorEquip?.focus();
	}

	let collapsed = $state(new Set<number>());
	function toggle(id: number) {
		const s = new Set(collapsed);
		s.has(id) ? s.delete(id) : s.add(id);
		collapsed = s;
	}

	// Resultats per jornada
	let encontres = $state<any[]>([]);

	// Temporada actual (billar: setembre-juny) i selector històric.
	const currentSeason = (() => {
		const d = new Date();
		const y = d.getMonth() + 1 >= 8 ? d.getFullYear() : d.getFullYear() - 1;
		return `${y}-${y + 1}`;
	})();
	let season = $state(currentSeason);
	let histSeasons = $state<string[]>([]);
	let history = $state<
		{
			lliga: string;
			divisio: string;
			/** «A», «B», «Final», «Promoció»… Cada fase té la seva classificació. */
			grup: string;
			posicio: number;
			equip: string;
			pm: number;
			pp: number;
		}[]
	>([]);
	$effect(() => {
		if (season !== currentSeason) loadHistory(season);
	});
	async function loadHistory(s: string) {
		const { data } = await db
			.from('lliga_standings_hist')
			.select('lliga, divisio, grup, posicio, equip, pm, pp')
			.eq('temporada', s)
			.order('lliga')
			.order('divisio')
			.order('grup')
			.order('posicio');
		history = (data ?? []) as typeof history;
	}
	// El grup forma part de la clau: una divisió té grup A, grup B, la promoció i
	// la final, i cadascuna té la seva classificació. Ajuntar-les en una de sola
	// barrejaria quatre taules diferents amb posicions repetides.
	const histGroups = $derived(
		[...new Set(history.map((r) => `${r.lliga}||${r.divisio}||${r.grup}`))].map((k) => ({
			lliga: k.split('||')[0],
			divisio: k.split('||')[1],
			grup: k.split('||')[2],
			rows: history.filter((r) => `${r.lliga}||${r.divisio}||${r.grup}` === k)
		}))
	);
	let jornadaSel = $state<Record<number, number>>({});
	let partidesCache = $state<Record<number, any[]>>({});
	let partidesError = $state<Record<number, boolean>>({});
	let expandedEnc = $state(new Set<number>());

	function gJornades(gid: number): number[] {
		if (gid < 0) {
			const g = grupsProvisionals.find((x) => x.grupId === gid);
			return [...new Set((g?.encontres ?? []).map((e) => e.jornada))].sort((a, b) => a - b);
		}
		return [
			...new Set(
				encontres
					.filter((e) => e.grup_id === gid && e.divisio_id === selDiv && e.jornada != null)
					.map((e) => e.jornada as number)
			)
		].sort((a, b) => a - b);
	}
	/**
	 * La jornada que s'ensenya de primer: la que s'està jugant o la que ve.
	 *
	 * Ensenyava l'última de la llista, i mentre només hi havia els encontres ja
	 * jugats això era el mateix. Des del setembre de 2026 hi ha el calendari
	 * SENCER —la federació publica les catorze jornades des del primer dia— i
	 * l'última de la llista és l'abril de l'any que ve.
	 *
	 * La regla, en ordre:
	 *
	 * 1. Si cap jornada no té cap resultat, la primera: la competició no ha
	 *    començat i el que toca és ensenyar per on comença.
	 * 2. Si n'hi ha, es mira la més avançada amb algún resultat, que és fins on ha
	 *    arribat la competició. Si encara li falten encontres, és la que s'està
	 *    jugant. Si està completa, la següent, que és la que ve.
	 *
	 * Es mira la més avançada amb resultats i no la primera incompleta perquè un
	 * encontre que no s'arriba a jugar mai —una retirada— deixaria la vista
	 * clavada a una jornada de fa mesos per sempre.
	 */
	function curJornada(gid: number): number | null {
		const js = gJornades(gid);
		if (!js.length) return null;
		if (jornadaSel[gid] != null) return jornadaSel[gid];
		if (gid < 0) return js[0]; // només calendari: no hi ha cap resultat

		const delGrup = encontres.filter((e) => e.grup_id === gid && e.divisio_id === selDiv);
		const jugada = (j: number) =>
			delGrup.some((e) => e.jornada === j && e.gols_local != null);
		const completa = (j: number) =>
			delGrup.some((e) => e.jornada === j) &&
			delGrup.every((e) => e.jornada !== j || e.gols_local != null);

		const ambResultats = js.filter(jugada);
		if (!ambResultats.length) return js[0];
		const ultima = ambResultats[ambResultats.length - 1];
		if (!completa(ultima)) return ultima;
		return js[Math.min(js.indexOf(ultima) + 1, js.length - 1)];
	}
	function encOf(gid: number): any[] {
		const j = curJornada(gid);
		if (gid < 0) {
			const g = grupsProvisionals.find((x) => x.grupId === gid);
			// Identificador NEGATIU: aquests encontres no en tenen cap de real
			// -la federació no en dona fins que es juguen- i així no poden xocar
			// amb els de debò. Buscar-ne les partides no en troba cap, que és el
			// que toca.
			return (g?.encontres ?? [])
				.filter((e) => e.jornada === j)
				.map((e, i) => ({
					encontre_id: gid * 1000 - i,
					jornada: e.jornada,
					data: e.data,
					equip_local: e.local,
					equip_visitant: e.visitant,
					gols_local: null,
					gols_visitant: null
				}));
		}
		return encontres.filter(
			(e) => e.grup_id === gid && e.divisio_id === selDiv && e.jornada === j
		);
	}
	function stepJornada(gid: number, dir: number) {
		const js = gJornades(gid);
		const i = js.indexOf(curJornada(gid) ?? js[js.length - 1]);
		jornadaSel = { ...jornadaSel, [gid]: js[Math.min(js.length - 1, Math.max(0, i + dir))] };
	}
	async function toggleEnc(encId: number) {
		const s = new Set(expandedEnc);
		if (s.has(encId)) {
			s.delete(encId);
			expandedEnc = s;
			return;
		}
		s.add(encId);
		expandedEnc = s;
		if (!partidesCache[encId]) await carregaPartides(encId);
	}
	async function carregaPartides(encId: number) {
		partidesError = { ...partidesError, [encId]: false };
		const { data, error: e } = await db
			.from('lliga_partides')
			.select('*')
			.eq('encontre_id', encId)
			.order('ordre');
		if (e) {
			partidesError = { ...partidesError, [encId]: true };
			return;
		}
		partidesCache = { ...partidesCache, [encId]: data ?? [] };
	}

	// Pestanya subratllada, com a la resta de la web: res de píndoles.
	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;
</script>

{#if error}
	<AvisError
		missatge="No s'han pogut carregar les classificacions de la lliga."
		detall={error}
		onretry={() => location.reload()}
	/>
{:else}
	{#if histSeasons.length}
		<select bind:value={season} aria-label="Temporada" class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2 px-3 text-sm shadow-sm">
			<option value={currentSeason}>Temporada {currentSeason} (actual)</option>
			{#each histSeasons as s}<option value={s}>Temporada {s}</option>{/each}
		</select>
	{/if}
	{#if season !== currentSeason}
		{#if histGroups.length === 0}
			<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Sense classificacions d'aquesta temporada.</p>
		{/if}
		{#each histGroups as grp}
			<section class="mb-4 overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
				<header class="border-b border-slate-100 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-xs font-semibold text-slate-500 dark:text-slate-400">{grp.lliga} · {grp.divisio} · {grp.grup}</header>
				<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400">
					<span class="w-5 text-center">#</span><span class="flex-1">Equip</span><span class="w-8 text-right">PM</span><span class="w-8 text-right">PP</span>
				</div>
				<ul>
					{#each grp.rows as r (r.equip + r.grup)}
						<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
							<span class="w-5 shrink-0 text-center text-xs font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
							<span class="min-w-0 flex-1 truncate text-sm">{r.equip}</span>
							<span class="w-8 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.pm}</span>
							<span class="w-8 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.pp}</span>
						</li>
					{/each}
				</ul>
			</section>
		{/each}
	{:else if loading}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
	{:else if divisions.length === 0}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Sense classificacions.</p>
	{:else}
	<div class="mb-2 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
		{#each divisions as d}
			<button
				type="button"
				onclick={() => (selDiv = d.id)}
				aria-pressed={d.id === selDiv}
				class={pestanya(d.id === selDiv)}>{d.nom}</button>
		{/each}
	</div>

	<div class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
		<button type="button" onclick={() => (mode = 'equips')} aria-pressed={mode === 'equips'} class={pestanya(mode === 'equips')}>Equips</button>
		<button type="button" onclick={() => (mode = 'jugadors')} aria-pressed={mode === 'jugadors'} class={pestanya(mode === 'jugadors')}>Jugadors</button>
	</div>

	<input
		bind:value={q}
		inputmode="search"
		placeholder={mode === 'equips' ? 'Filtra equip…' : 'Filtra jugador…'}
		aria-label={mode === 'equips' ? 'Filtra equip' : 'Filtra jugador'}
		class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2 px-3 text-sm shadow-sm"
	/>

	{#if mode === 'jugadors'}
		<div class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
			<button type="button" onclick={() => (scope = 'grup')} aria-pressed={scope === 'grup'} class={pestanya(scope === 'grup')}>Per grup</button>
			<button type="button" onclick={() => (scope = 'categoria')} aria-pressed={scope === 'categoria'} class={pestanya(scope === 'categoria')}>Tota la categoria</button>
		</div>
	{/if}

	{#if mode === 'jugadors' && scope === 'categoria'}
		<section class="mb-4 overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<header class="border-b border-slate-100 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-xs font-semibold text-slate-500 dark:text-slate-400">
				Categoria sencera · {divPlayers.length} jugadors
			</header>
			<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400">
				<span class="w-6 text-center">#</span>
				<span class="flex-1">Jugador</span>
				<span class="w-6 text-center">PJ</span>
				<span class="w-11 text-right">Mitj.</span>
				<span class="w-7 text-right">Pts</span>
			</div>
			<ul>
				{#each divPlayers as r, i (r.player_fcb_id)}
					<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0{$follows.includes(String(r.player_fcb_id)) ? ' bg-amber-100 dark:bg-amber-950' : ''}">
						<span class="w-6 shrink-0 text-center text-sm font-semibold tabular-nums {i === 0 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{i + 1}</span>
						<div class="min-w-0 flex-1">
							<a href="/jugador/{r.player_fcb_id}" class="block truncate text-sm font-medium leading-tight active:underline">{r.jugador}</a>
							{#if r.club}<div class="truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</div>{/if}
						</div>
						<span class="w-6 shrink-0 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.partides}</span>
						<span class="w-11 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.mitjana != null ? r.mitjana.toFixed(3) : '—'}</span>
						<span class="w-7 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
					</li>
				{/each}
			</ul>
		</section>
	{:else}
		{#each divGroups as g (g.grup_id)}
		<section class="mb-4 overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<button
				type="button"
				onclick={() => toggle(g.grup_id)}
				aria-expanded={!collapsed.has(g.grup_id)}
				class="flex min-h-11 w-full items-center gap-2 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-left text-xs font-semibold text-slate-500 dark:text-slate-400"
			>
				<span class="flex-1">
					{g.grup_nom ?? 'Grup'}
					{#if g.grup_id < 0}
						<span
							class="ml-1 text-xs font-semibold text-amber-700 dark:text-amber-300"
							title="Del PDF del calendari: la federació encara no ha publicat aquest grup. Les dates i els emparellaments poden canviar."
							>provisional</span
						>
					{/if}
				</span>
				<span class="font-normal text-slate-500 dark:text-slate-400">{count(g.grup_id)} {mode}</span>
				<span aria-hidden="true" class="text-slate-500 dark:text-slate-400 transition-transform {collapsed.has(g.grup_id) ? '' : 'rotate-90'}">›</span>
			</button>
			{#if !collapsed.has(g.grup_id)}
				{#if g.grup_id < 0}
					<p class="border-t border-slate-100 px-3 py-2 text-xs leading-snug text-slate-600 dark:border-slate-800 dark:text-slate-300">
						<strong class="text-amber-700 dark:text-amber-300">Provisional:</strong> surt del PDF del calendari perquè la federació encara no ha publicat aquest
						grup. Les dates i els emparellaments poden canviar.
					</p>
				{/if}
				{#if mode === 'equips'}
					<!-- Amb G-E-P, parcials, caramboles, entrades i mitjana ja no hi cap a
					     l'amplada d'un mòbil: la taula fa el seu propi scroll horitzontal i
					     el nom de l'equip queda fix a l'esquerra. -->
					<div class="overflow-x-auto border-t border-slate-100 dark:border-slate-800">
						<table class="w-full min-w-[34rem] text-sm tabular-nums">
							<thead class="text-xs font-semibold text-slate-500 dark:text-slate-400">
								<tr class="border-b border-slate-100 dark:border-slate-800">
									<th class="w-7 py-1.5 pl-3 text-center font-semibold">#</th>
									<th class="sticky left-0 bg-white py-1.5 pl-1 text-left font-semibold dark:bg-slate-900">Equip</th>
									<th class="w-8 py-1.5 text-center font-semibold" title="Encontres jugats">PJ</th>
									<th class="w-14 py-1.5 text-center font-semibold" title="Guanyats - empatats - perduts">G-E-P</th>
									<th class="w-14 py-1.5 text-center font-semibold" title="Punts parcials a favor - en contra (2 per partida guanyada, 1 per empatada)">Parc.</th>
									<th class="w-16 py-1.5 text-center font-semibold" title="Caramboles fetes - rebudes">Car.</th>
									<th class="w-11 py-1.5 text-right font-semibold" title="Entrades jugades">Entr.</th>
									<th class="w-12 py-1.5 text-right font-semibold" title="Mitjana general de l'equip: caramboles fetes / entrades">Mitj.</th>
									<th class="w-10 py-1.5 pr-3 text-right font-semibold">Pts</th>
								</tr>
							</thead>
							<tbody>
								{#each teamRows(g.grup_id) as r (r.equip)}
									<tr class="border-b border-slate-100 last:border-0 hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/60">
										<td class="py-2 pl-3 text-center font-semibold {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</td>
										<td class="sticky left-0 max-w-[11rem] bg-white py-2 pl-1 dark:bg-slate-900">
											<button type="button" onclick={(ev) => obreEquip(r, ev)} class="block min-h-11 w-full truncate text-left font-medium leading-tight" title="Qui hi juga">{r.equip}</button>
											{#if r.penalitzacio}<div class="text-xs font-medium text-red-700 dark:text-red-400" title="Sanció federativa: −{r.penalitzacio} {r.penalitzacio === 1 ? 'punt' : 'punts'}">−{r.penalitzacio} sanció</div>{/if}
										</td>
										<td class="py-2 text-center text-slate-500 dark:text-slate-400">{r.pj}</td>
										<td class="py-2 text-center text-xs text-slate-500 dark:text-slate-400">{r.g}-{r.e}-{r.p}</td>
										<td class="py-2 text-center text-xs text-slate-500 dark:text-slate-400">{r.ppf != null ? `${r.ppf}-${r.ppc}` : '—'}</td>
										<td class="py-2 text-center text-xs text-slate-500 dark:text-slate-400">{r.car_f != null ? `${r.car_f}-${r.car_c}` : '—'}</td>
										<td class="py-2 text-right text-xs text-slate-500 dark:text-slate-400">{r.entrades ?? '—'}</td>
										<td class="py-2 text-right font-mono text-xs text-slate-600 dark:text-slate-300">{r.entrades && r.car_f != null ? (r.car_f / r.entrades).toFixed(3) : '—'}</td>
										<td class="py-2 pr-3 text-right font-mono font-bold">{r.punts}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
					<p class="border-t border-slate-100 px-3 py-2 text-xs leading-snug text-slate-500 dark:border-slate-800 dark:text-slate-400">
						PJ: encontres jugats · G-E-P: guanyats, empatats i perduts · Parc.: punts parcials a favor i
						en contra (2 per partida guanyada, 1 per empatada) · Car.: caramboles fetes i rebudes ·
						Entr.: entrades · Mitj.: caramboles fetes per entrada. Toca un equip per veure qui hi juga.
					</p>
				{:else}
					<div class="flex items-center gap-2 border-y border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400">
						<span class="w-5 text-center">#</span>
						<span class="flex-1">Jugador</span>
						<span class="w-6 text-center">PJ</span> <span class="w-11 text-right">Mitj.</span>
						<span class="w-7 text-right">Pts</span>
					</div>
					<ul>
						{#each playerRows(g.grup_id) as r (r.player_fcb_id)}
							<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0{$follows.includes(String(r.player_fcb_id)) ? ' bg-amber-100 dark:bg-amber-950' : ''}">
								<span class="w-5 shrink-0 text-center text-sm font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
								<div class="min-w-0 flex-1">
									<a href="/jugador/{r.player_fcb_id}" class="block truncate text-sm font-medium leading-tight active:underline">{r.jugador}</a>
									{#if r.club}<div class="truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</div>{/if}
								</div>
								<span class="w-6 shrink-0 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.partides}</span> <span class="w-11 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.mitjana != null ? r.mitjana.toFixed(3) : '—'}</span>
								<span class="w-7 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
							</li>
						{/each}
					</ul>
				{/if}

				<!-- Resultats per jornada -->
				{#if gJornades(g.grup_id).length}
					<div class="border-t border-slate-100 dark:border-slate-800 bg-slate-50/60 dark:bg-slate-800/60 p-2">
						<div class="mb-2 flex items-center justify-between">
							<button type="button" onclick={() => stepJornada(g.grup_id, -1)} class="min-h-11 min-w-11 rounded-md px-3 py-1 text-base text-slate-500 dark:text-slate-400 active:bg-slate-200 dark:active:bg-slate-700" aria-label="Jornada anterior">‹</button>
							<span class="text-xs font-semibold text-slate-500 dark:text-slate-400">Jornada {curJornada(g.grup_id)}</span>
							<button type="button" onclick={() => stepJornada(g.grup_id, 1)} class="min-h-11 min-w-11 rounded-md px-3 py-1 text-base text-slate-500 dark:text-slate-400 active:bg-slate-200 dark:active:bg-slate-700" aria-label="Jornada següent">›</button>
						</div>
						<ul class="space-y-1">
							{#each encOf(g.grup_id) as e (e.encontre_id)}
								<li class="overflow-hidden rounded-lg bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
									<button type="button" onclick={() => toggleEnc(e.encontre_id)} aria-expanded={expandedEnc.has(e.encontre_id)} class="flex min-h-11 w-full items-center gap-2 px-2 py-1.5 text-xs">
										<span class="flex-1 truncate text-left font-medium">{e.equip_local}</span>
										<span class="shrink-0 rounded bg-slate-100 dark:bg-slate-800 px-1.5 font-mono tabular-nums {e.gols_local == null ? 'text-xs font-normal text-slate-500 dark:text-slate-400' : 'font-bold'}"
											>{e.gols_local == null
												? (e.data ?? 'per jugar')
												: `${e.gols_local}–${e.gols_visitant}`}</span
										>
										<span class="flex-1 truncate text-right font-medium">{e.equip_visitant}</span>
									</button>
									{#if expandedEnc.has(e.encontre_id)}
										<div class="border-t border-slate-100 dark:border-slate-800 px-2 py-1">
											{#if partidesError[e.encontre_id]}
												<p class="py-1 text-xs text-red-800 dark:text-red-300">
													No s'han pogut carregar les partides.
													<button type="button" onclick={() => carregaPartides(e.encontre_id)} class="min-h-11 font-semibold underline">Torna-ho a provar</button>
												</p>
											{:else if !partidesCache[e.encontre_id]}
												<p class="py-1 text-xs text-slate-500 dark:text-slate-400">Carregant partides…</p>
											{:else if partidesCache[e.encontre_id].length === 0}
												<p class="py-1 text-xs text-slate-500 dark:text-slate-400">La federació encara no ha publicat el detall d'aquest encontre.</p>
											{/if}
											{#each partidesCache[e.encontre_id] ?? [] as p}
												<div class="flex items-center gap-2 py-0.5 text-xs">
													<span class="flex-1 truncate text-left">{p.jugador_local}</span>
													<span class="shrink-0 font-mono tabular-nums">{p.caramboles_local}–{p.caramboles_visitant}</span>
													<span class="flex-1 truncate text-right">{p.jugador_visitant}</span>
													<span class="w-12 shrink-0 text-right text-slate-500 dark:text-slate-400">{p.entrades} ent</span>
												</div>
											{/each}
										</div>
									{/if}
								</li>
							{/each}
						</ul>
					</div>
				{/if}
			{/if}
		</section>
		{/each}
	{/if}
	{/if}
{/if}

<!--
	Qui juga a un equip. La llista ve del rànquing individual del grup i va per
	club: la federació no diu de quin equip és cada partida, o sigui que un club
	amb dos equips al mateix grup els ensenya tots junts.
-->
{#if equipObert}
	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
	<dialog
		bind:this={dlgEquip}
		aria-label="Jugadors de {equipObert.equip}"
		onclose={tancaEquip}
		onclick={(e) => e.target === e.currentTarget && dlgEquip?.close()}
		class="mx-auto mb-0 mt-auto max-h-[85vh] w-full max-w-md overflow-y-auto rounded-t-2xl bg-white p-0 text-slate-900 backdrop:bg-slate-900/50 dark:bg-slate-900 dark:text-slate-100 sm:m-auto sm:rounded-2xl"
	>
			<header
				class="sticky top-0 flex items-start justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900"
			>
				<div class="min-w-0">
					<h2 class="truncate font-semibold text-slate-900 dark:text-slate-100">
						{equipObert.equip}
					</h2>
					<p class="text-xs text-slate-500 dark:text-slate-400">
						{jugadorsDeLEquip.length}
						{jugadorsDeLEquip.length === 1 ? 'inscrit' : 'inscrits'} · per l'ordre de la federació
					</p>
				</div>
				<button
					type="button"
					onclick={() => dlgEquip?.close()}
					class="grid h-11 w-11 shrink-0 place-items-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
					aria-label="Tanca">✕</button
				>
			</header>

			{#if jugadorsDeLEquip.length === 0}
				<p class="px-4 py-8 text-center text-sm text-slate-500 dark:text-slate-400">
					La federació encara no ha publicat qui inscriu aquest club a la lliga.
				</p>
			{:else}
				<div
					class="flex items-center gap-2 border-b border-slate-100 px-4 py-1.5 text-xs font-semibold text-slate-500 dark:border-slate-800 dark:text-slate-400"
				>
					<span class="w-5 text-center">#</span>
					<span class="flex-1">Jugador</span>
					<span
						class="w-12 text-right"
						title="Mitjana d'inscripció: la del rànquing vigent de la modalitat. Un 0 vol dir que no hi surt."
						>Mitj.</span
					>
				</div>
				<ul>
					{#each jugadorsDeLEquip as p (p.jugador)}
						{@const noPot = !potJugarA(p.posicio, lletraOberta)}
						{@const jugatAmb = avancada?.perJugador.get(clauJugador(p.jugador))}
						<li
							class="flex items-center gap-2 border-b border-l-4 border-b-slate-100 px-4 py-2 last:border-b-0 dark:border-b-slate-800 {titularsDeLEquip.has(
								p.jugador
							)
								? 'border-l-emerald-600 bg-emerald-50 font-semibold dark:border-l-emerald-400 dark:bg-emerald-900'
								: 'border-l-transparent'} {noPot ? 'text-slate-500 dark:text-slate-400' : ''}"
						>
							<span class="w-5 shrink-0 text-center text-xs font-semibold tabular-nums text-slate-500 dark:text-slate-300"
								>{p.posicio}</span
							>
							<span class="min-w-0 flex-1 text-sm">
								<span class="block truncate">
									{p.jugador}
									{#if p.fitxatge}
										<span
											class="ml-1 text-xs font-normal text-sky-700 dark:text-sky-400"
											>fitxatge</span
										>
									{/if}
								</span>
								{#if noPot}
									<span class="block text-xs font-normal">No pot jugar a l'equip {lletraOberta}</span>
								{:else if jugatAmb}
									<span class="block text-xs font-semibold text-amber-700 dark:text-amber-300"
										>Ja ha jugat la jornada {avancada?.jornada} amb {nomCurtEquip(jugatAmb) === jugatAmb
											? jugatAmb
											: `l'equip ${nomCurtEquip(jugatAmb)}`}</span
									>
								{/if}
							</span>
							<span class="w-12 shrink-0 text-right font-mono text-sm tabular-nums"
								>{p.mitjana != null ? p.mitjana.toFixed(3) : '—'}</span
							>
						</li>
					{/each}
				</ul>
				<p class="px-4 py-3 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
					{#if perAlineacions}
						En verd, els quatre que més han jugat amb aquest equip aquesta temporada ({partidesEquip?.encontres}
						encontres).
					{:else}
						En verd, els quatre que s'esperen en aquest equip. Fins al tercer encontre es fa
						servir l'ordre que fixa la federació, que diu on pot jugar cadascú: del 1r al 3r
						només a l'A, del 4t al 8è a l'A i al B, del 9è al 12è fins al C, del 13è al 16è fins
						al D i del 17è endavant fins a l'E. Després, qui hi juga de debò.
					{/if}
					{#if avancada}
						En groc, qui ja ha jugat la jornada {avancada.jornada}, la propera d'aquest equip, amb un
						altre equip del club que l'ha avançada: no compta entre els quatre en verd.
					{/if}
					{#if lletraOberta !== 'A'}
						En gris, qui per l'ordre de la federació no pot jugar a l'equip {lletraOberta}.
					{/if}
					Mitj.: la mitjana del rànquing amb què la federació l'inscriu. Un 0 vol dir que no hi surt.
					Qui ve fitxat d'un altre club hi surt marcat i qui se'n va fitxat no hi
					surt, que la lliga la juga amb ells; el salt a la numeració és seu.
				</p>
			{/if}
	</dialog>
{/if}
