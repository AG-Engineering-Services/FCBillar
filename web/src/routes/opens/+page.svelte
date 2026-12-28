<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/stores';
	import { db, tipusOf, visibles, isDecided, esForaDelCircuit, type Open, type OpenLiveRow } from '$lib/db';
	import { ADMIN_EMAIL, esAdminLocal, marcaAdmin } from '$lib/admin';
	import AvisError from '$lib/components/AvisError.svelte';
	import ClubsOpens from '$lib/components/ClubsOpens.svelte';
	import { esOpen3B, inscritsDelDirecte, mateixOpen, nomOpenComparable, OPENS_GENERAL, puntsOpen, type OpenClubs } from '$lib/clubsOpens';

	let opens = $state<Open[]>([]);
	let liveOpens = $state<OpenLiveRow[]>([]);
	let ranking = $state<any[]>([]);
	let ronda = $state<number | 'calc' | null>(null);
	let q = $state('');
	let cat = $state<'opens' | 'ranking' | 'clubs'>('opens');
	let season = $state<string | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);

	const seasons = $derived(
		[...new Set(opens.map((o) => (o as any).temporada).filter(Boolean) as string[])].sort().reverse()
	);
	$effect(() => {
		if (season == null && seasons.length) season = seasons[0];
	});

	let expandedPlayer = $state<string | null>(null);

	// Admin: generar un open PROJECTAT des del rànquing inicial.
	// Puja el PDF 'RÀNQUING INICIAL' a la cua (fcbillar.open_projection_requests);
	// el watcher del PC el genera i el publica a open_live com a open projectat.
	// Només s'ensenya amb la marca d'admin (vegeu $lib/admin) i demana el correu
	// autoritzat, que també valida la RLS al servidor.
	let esAdmin = $state(false);
	$effect(() => {
		esAdmin = esAdminLocal($page.url);
	});
	let showAdmin = $state(false);
	let adminSeason = $state('');
	let adminCorreu = $state('');
	let adminFiles = $state<FileList | undefined>();
	let uploadState = $state<'idle' | 'sending' | 'ok' | 'denied' | 'error'>('idle');
	let uploadMsg = $state('');

	function fileToBase64(file: File): Promise<string> {
		return new Promise((resolve, reject) => {
			const reader = new FileReader();
			reader.onload = () => resolve(((reader.result as string).split(',', 2)[1]) ?? '');
			reader.onerror = () => reject(reader.error);
			reader.readAsDataURL(file);
		});
	}

	async function submitProjection(ev: SubmitEvent) {
		ev.preventDefault();
		const file = adminFiles?.[0];
		if (!file) return;
		if (adminCorreu.trim().toLowerCase() !== ADMIN_EMAIL) {
			uploadState = 'denied';
			uploadMsg = 'Correu no autoritzat.';
			return;
		}
		marcaAdmin();
		uploadState = 'sending';
		uploadMsg = '';
		try {
			const pdf_base64 = await fileToBase64(file);
			const { error: e } = await db.from('open_projection_requests').insert({
				requested_email: ADMIN_EMAIL,
				source: 'opens/upload',
				season: adminSeason.trim() || null,
				file_name: file.name,
				pdf_base64
			});
			if (e) {
				uploadState = 'error';
				uploadMsg = `No s'ha pogut encuar: ${e.message}`;
			} else {
				uploadState = 'ok';
				uploadMsg = "Petició enviada. La projecció es generarà al PC en pocs minuts i apareixerà a «En directe».";
			}
		} catch (err) {
			uploadState = 'error';
			uploadMsg = `Error llegint el PDF: ${(err as Error).message}`;
		}
	}

	function norm(s: string): string {
		return s.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
	}

	// --- Nivell al rànquing VIGENT de 3 bandes --------------------------------
	// Columna de context al rànquing d'opens: els punts d'open diuen fins on has
	// arribat, no a quin nivell jugues. Mitjana general i posició del rànquing
	// publicat més recent (modalitat 1 = 3 bandes), independentment de la ronda
	// d'opens que es miri amb l'slider.
	const CA_MONTHS = ['gener', 'febrer', 'març', 'abril', 'maig', 'juny',
		'juliol', 'agost', 'setembre', 'octubre', 'novembre', 'desembre'];
	type Rank3B = { mitjana: number | null; posicio: number | null };
	let rank3bByFcbId = $state<Map<string, Rank3B>>(new Map());
	let rank3bLabel = $state('');

	async function loadRank3b() {
		const { data: snaps } = await db
			.from('rankings')
			.select('num_seq, any_pub, mes_pub')
			.eq('modalitat_codi', 1)
			.order('num_seq', { ascending: false })
			.limit(1);
		const snap = snaps?.[0];
		if (!snap) return;
		rank3bLabel =
			snap.mes_pub && snap.any_pub
				? `${CA_MONTHS[(snap.mes_pub - 1) % 12]} ${snap.any_pub}`
				: `#${snap.num_seq}`;
		// Paginat: el rànquing de 3 bandes pot passar del límit de 1000 files.
		const m = new Map<string, Rank3B>();
		for (let from = 0; ; from += 1000) {
			const { data } = await db
				.from('ranking_full')
				.select('player_fcb_id, posicio, mitjana_general')
				.eq('modalitat_codi', 1)
				.eq('num_seq', snap.num_seq)
				.range(from, from + 999);
			if (!data?.length) break;
			for (const r of data as {
				player_fcb_id: string | null;
				posicio: number | null;
				mitjana_general: number | null;
			}[]) {
				if (r.player_fcb_id != null)
					m.set(String(r.player_fcb_id), {
						mitjana: r.mitjana_general == null ? null : Number(r.mitjana_general),
						posicio: r.posicio == null ? null : Number(r.posicio)
					});
			}
			if (data.length < 1000) break;
		}
		rank3bByFcbId = m;
	}

	// '—' per als qui no surten al darrer rànquing (sense partides a la finestra).
	function mitjanaOf(fcbId: string | null | undefined): string {
		const v = fcbId == null ? undefined : rank3bByFcbId.get(String(fcbId))?.mitjana;
		return v == null ? '—' : v.toFixed(3);
	}
	function posicio3bOf(fcbId: string | null | undefined): string {
		const v = fcbId == null ? undefined : rank3bByFcbId.get(String(fcbId))?.posicio;
		return v == null ? '' : `#${v}`;
	}

	const genRanking = $derived(ranking.filter((r) => r.genere === 'general'));
	const rondes = $derived([...new Set(genRanking.map((r) => r.ronda as number))].sort((a, b) => a - b));

	// --- Rànquing d'opens CALCULAT (open en curs) -----------------------------
	// Quan un open de 3 bandes s'està jugant, la finestra publicada ja l'inclou
	// però sense classificació definitiva, i el pas del PDF oficial la desalinea
	// (el PDF encara llista la finestra anterior amb el mateix nombre d'opens →
	// «corren els opens però no els punts»). Per això NO fem servir la ronda
	// publicada amb l'open en curs: en construïm una de CALCULADA a partir de la
	// darrera ronda NETA (sense l'open en curs), deixant-hi els 4 opens acabats
	// més recents i afegint-hi l'open en curs amb els punts de la classificació
	// provisional EN DIRECTE (open_live). Marcat «calculat · subjecte a errors».
	// Un open projectat duu el nom del PDF, que de vegades no diu la modalitat
	// («X CIUTAT DE SANT ADRIA»): per això també mana la columna `modality`.
	function is3BLive(o: OpenLiveRow): boolean {
		const u = norm(o.name);
		if (u.includes('femeni') || esForaDelCircuit(o.name)) return false;
		return /tres ?bandes|3 ?bandes|\b3b\b/.test(u) || o.modality === 'Tres Bandes';
	}
	const liveCD = $derived(liveOpens.find(is3BLive) ?? null);

	// {fcb_id -> {pts, pos, nom, club}} d'un open en directe. `open_points` ja ve
	// calculat al payload per a TOTHOM (eliminats per posició final, encara en joc
	// per la posició provisional; open_live.py:_alive_classification_rows).
	function provPointsFromLive(r: OpenLiveRow) {
		const ids = r.payload_json?.player_ids ?? {};
		// `viu`: encara és al quadre (setzens o més enllà). Els seus punts són els
		// del lloc que li dona l'ordre de sembra, no un resultat: es marquen «projectat».
		const m = new Map<string, { pts: number; pos: number; nom: string; club: string; viu: boolean }>();
		for (const c of r.payload_json?.classification ?? []) {
			const fid = ids[c.player_name];
			if (!fid) continue;
			const prev = m.get(fid);
			if (!prev || c.position < prev.pos)
				m.set(fid, {
					pts: c.open_points,
					pos: c.position,
					nom: c.player_name,
					club: c.club,
					viu: c.round_label === 'EN JOC'
				});
		}
		return m;
	}

	// Noms (normalitzats) dels opens SENSE DATA de la finestra de cada ronda.
	// Els noms es repeteixen cada temporada («OPEN TRES BANDES SANT ADRIA»):
	// comparar només el nom amagava totes les edicions anteriors de l'slider.
	// L'open en curs és l'únic que el PDF oficial llista sense data.
	const rondaOpens = $derived.by(() => {
		const m = new Map<number, string[]>();
		for (const r of genRanking)
			if (!m.has(r.ronda))
				m.set(
					r.ronda,
					(r.detall ?? []).filter((d: any) => !d.data).map((d: any) => norm(d.open ?? ''))
				);
		return m;
	});
	const cdNorm = $derived(liveCD ? norm(liveCD.name).trim() : null);
	// La ronda més recent també pot portar l'open en curs AMB data: la publicació
	// la treu de les partides ja jugades i les posicions d'una classificació a
	// mig fer. Si el darrer open d'aquesta ronda és el que es juga ara, tampoc és
	// neta; si no, la calculada hi tornaria a afegir l'open i sortiria dues vegades.
	const darreraAmbCurs = $derived.by(() => {
		if (!cdNorm || !rondes.length) return null;
		const last = rondes[rondes.length - 1];
		const darrer = (genRanking.find((r) => r.ronda === last)?.detall ?? []).at(-1);
		return darrer && norm(darrer.open ?? '').trim() === cdNorm ? last : null;
	});
	// Rondes "netes": les que NO contenen l'open en curs (la que el conté ve
	// desalineada pel PDF oficial i no l'usem).
	const cleanRondes = $derived(
		cdNorm
			? rondes.filter(
					(rn) =>
						rn !== darreraAmbCurs &&
						!(rondaOpens.get(rn) ?? []).map((s) => s.trim()).includes(cdNorm)
				)
			: rondes
	);
	// Posicions de l'slider: rondes netes + (si hi ha open en curs) la calculada.
	const positions = $derived<(number | 'calc')[]>(liveCD ? [...cleanRondes, 'calc'] : rondes);
	$effect(() => {
		if (!positions.length) return;
		if (ronda == null || !positions.includes(ronda as number | 'calc'))
			ronda = positions[positions.length - 1];
	});
	const isCalc = $derived(ronda === 'calc');

	// Files de la ronda CALCULADA.
	const calcRows = $derived.by(() => {
		if (!liveCD || !cleanRondes.length) return [];
		const baseRonda = cleanRondes[cleanRondes.length - 1];
		const baseRows = genRanking
			.filter((r) => r.ronda === baseRonda)
			.sort((a, b) => a.posicio - b.posicio);
		if (!baseRows.length) return [];
		const L = (baseRows[0].detall ?? []).length;
		const keepStart = Math.max(0, L - 4); // els 4 opens acabats més recents
		const template = (baseRows[0].detall ?? []).slice(keepStart);
		const temp = baseRows[0].ronda_temp;
		const cdPts = provPointsFromLive(liveCD);
		const cdSlot = (pos: number | null, punts: number, viu = false) => ({
			open: liveCD.name, temp, data: null, pos, punts, prov: true, proj: viu
		});
		const present = new Set<string>();
		const rows: any[] = baseRows.map((r) => {
			const kept = (r.detall ?? []).slice(keepStart).map((d: any) => ({ ...d }));
			const cp = cdPts.get(r.player_fcb_id);
			const det = [...kept, cdSlot(cp ? cp.pos : null, cp ? cp.pts : 0, cp?.viu)];
			let total = 0, njug = 0, maxs = 0;
			for (const d of det) { const p = d.punts || 0; if (p > 0) njug++; total += p; maxs = Math.max(maxs, p); }
			present.add(r.player_fcb_id);
			return { ...r, ronda: 'calc', detall: det, punts: total, opens_jugats: njug, _max: maxs, _proj: !!cp?.viu };
		});
		// Jugadors que NOMÉS disputen l'open en curs.
		for (const [fid, p] of cdPts) {
			if (present.has(fid)) continue;
			const det = [
				...template.map((d: any) => ({ open: d.open, temp: d.temp, data: d.data ?? null, pos: null, punts: 0 })),
				cdSlot(p.pos, p.pts, p.viu)
			];
			rows.push({
				genere: 'general', ronda: 'calc', ronda_nom: liveCD.name, ronda_temp: temp,
				player_fcb_id: fid, jugador: p.nom, club: p.club,
				opens_jugats: p.pts > 0 ? 1 : 0, punts: p.pts, detall: det, _max: p.pts, _proj: p.viu
			});
		}
		return rows
			.filter((r) => r.punts > 0)
			.sort(
				(a, b) =>
					b.punts - a.punts ||
					(b._max ?? 0) - (a._max ?? 0) ||
					(a.jugador || '').localeCompare(b.jugador || '')
			)
			.map((r, i) => ({ ...r, posicio: i + 1 }));
	});

	const rondaRows = $derived(
		isCalc ? calcRows : genRanking.filter((r) => r.ronda === ronda).sort((a, b) => a.posicio - b.posicio)
	);
	const rondaInfo = $derived(isCalc ? null : genRanking.find((r) => r.ronda === ronda));

	// Comparació amb el rànquing d'abans, el de la posició anterior del selector:
	// qui ha pujat, qui ha baixat, qui hi entra i qui en surt.
	const rondaAnterior = $derived.by(() => {
		const i = positions.indexOf(ronda as number | 'calc');
		const prev = i > 0 ? positions[i - 1] : null;
		return typeof prev === 'number' ? prev : null;
	});
	const posAnterior = $derived(
		new Map(
			rondaAnterior == null
				? []
				: genRanking.filter((r) => r.ronda === rondaAnterior).map((r) => [r.player_fcb_id, r.posicio as number])
		)
	);
	const nomRondaAnterior = $derived(genRanking.find((r) => r.ronda === rondaAnterior)?.ronda_nom ?? '');
	/** Llocs guanyats (positiu) o perduts; `null` si abans no hi era. */
	function canviPosicio(r: { player_fcb_id: string; posicio: number }): number | null {
		const abans = posAnterior.get(r.player_fcb_id);
		return abans == null ? null : abans - r.posicio;
	}
	const surten = $derived.by(() => {
		if (rondaAnterior == null) return [];
		const ara = new Set(rondaRows.map((r) => r.player_fcb_id));
		return genRanking
			.filter((r) => r.ronda === rondaAnterior && !ara.has(r.player_fcb_id))
			.sort((a, b) => a.posicio - b.posicio);
	});
	// Ronda PUBLICADA provisional: la federació ja té la classificació final de
	// l'open més recent però encara no n'ha actualitzat el rànquing oficial, així
	// que `publish_open_ranking` n'ha calculat els punts des de la classificació i
	// ha marcat la ronda provisional=true. Estil ambre, com la ronda calculada.
	const rondaProvisional = $derived(!isCalc && !!(rondaInfo as any)?.provisional);
	const amber = $derived(isCalc || rondaProvisional);
	function stepRonda(d: number) {
		const i = positions.indexOf(ronda as number | 'calc');
		if (i < 0) return;
		ronda = positions[Math.min(positions.length - 1, Math.max(0, i + d))];
	}

	// Tipus de torneig: prioritza el camp publicat; fallback a la regla compartida
	// (tipusOf de $lib/db, mirall de fcbillar.torneig_naming).
	const clean = (nom: string) => nom.replace(/\s*-\s*[ÚU]NICA\s*$/i, '').trim();

	// Resum d'una línia d'un Open en directe: fase activa (o l'última amb dades)
	// i progrés de partides, per mostrar-ho a la targeta sense obrir el detall.
	function liveSummary(r: OpenLiveRow): string {
		// Open projectat (encara sense sorteig oficial): resumeix inscrits + estructura.
		if (r.payload_json?.projected) {
			const n = r.payload_json.num_inscriptions;
			const s = r.payload_json.structure;
			const st = s ? Object.entries(s).map(([k, v]) => `${v} ${k}`).join(' · ') : '';
			return `${n ? `${n} inscrits` : 'projecció'}${st ? ' · ' + st : ''} · sorteig no oficial`;
		}
		const phases = r.payload_json?.phases ?? [];
		const active = phases.find((p) => p.is_active) ?? [...phases].reverse().find((p) => {
			if (p.kind === 'group') return p.groups.some((g) => g.n_matches_total > 0);
			return p.ko_matches.length > 0;
		});
		if (!active) return 'sorteig publicat';
		if (active.kind === 'group') {
			const played = active.groups.reduce((a, g) => a + g.n_matches_played, 0);
			const total = active.groups.reduce((a, g) => a + g.n_matches_total, 0);
			return `${active.label} · ${played}/${total} partides`;
		}
		// Decidides, no jugades: si no, dues incompareixences deixaven l'open
		// encallat als setzens («14/16») encara que ja s'hagués jugat la final.
		const done = active.ko_matches.filter(isDecided).length;
		return `${active.label} · ${done}/${active.ko_matches.length}`;
	}

	// Pestanya subratllada, com a la resta de la web. Res de píndoles.
	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;

	onMount(async () => {
		// Opens en directe (no bloqueja la resta si falla).
		db
			.from('open_live')
			.select('*')
			.order('fcb_division_id')
			.then(({ data }) => (liveOpens = (data ?? []) as OpenLiveRow[]));
		loadRank3b();     // columna de nivell 3B: tampoc bloqueja
		try {
			const { data, error: e } = await db.from('opens').select('*').order('nom');
			if (e) throw e;
			opens = visibles((data ?? []) as Open[]);
			// open_ranking pot superar el límit de 1000 files: paginem. L'ordre ha
			// de ser total: només amb la ronda, dues pàgines es trepitjaven (files
			// repetides i d'altres perdudes, i la ronda deixava de pintar-se).
			const all: any[] = [];
			for (let from = 0; ; from += 1000) {
				const { data: rk } = await db
					.from('open_ranking')
					.select('*')
					.order('ronda', { ascending: false })
					.order('genere')
					.order('posicio')
					.order('player_fcb_id')
					.range(from, from + 999);
				if (!rk?.length) break;
				all.push(...rk);
				if (rk.length < 1000) break;
			}
			ranking = all;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	});

	// --- Classificació GENERAL de CLUBS (pestanya «Clubs») ---------------------
	// Els darrers OPENS_GENERAL opens de 3 bandes, com el rànquing de jugadors.
	// Amb un open en curs, els darrers acabats + l'en curs amb la classificació
	// provisional d'open_live, que es mou a cada ronda.
	let clubsOpens = $state<OpenClubs[]>([]);
	let clubsLoading = $state(false);
	let clubsError = $state<string | null>(null);
	let clubsClau: string | null = null;
	const nomOpenNet = nomOpenComparable;

	// Els opens de la classificació general són els de l'última ronda del rànquing
	// de jugadors (cada fila porta la finestra a `detall`: nom, temporada i data).
	// Amb un open en curs, la ronda calculada: els 4 darrers de l'última ronda
	// neta més l'en curs. Sense rànquing publicat, els darrers per open_id.
	// Segueix el selector de ronda del rànquing individual (`ronda`): la mateixa
	// finestra d'opens a les dues pestanyes.
	function opensDeLaFinestra(): Open[] | null {
		const live = ronda === 'calc' ? liveOpens.find(is3BLive) : undefined;
		const base = ronda === 'calc' ? cleanRondes.at(-1) : typeof ronda === 'number' ? ronda : rondes.at(-1);
		if (base == null) return null;
		const detall: { open?: string; temp?: string }[] =
			genRanking.find((r) => r.ronda === base)?.detall ?? [];
		const finestra = live ? detall.slice(Math.max(0, detall.length - (OPENS_GENERAL - 1))) : detall;
		const trobats = finestra
			.map((d) => opens.find((o) => (o as any).temporada === d.temp && mateixOpen(o.nom, d.open ?? '')))
			.filter((o): o is Open => !!o);
		return trobats.length ? trobats : null;
	}

	async function loadClubs() {
		clubsLoading = true;
		clubsError = null;
		try {
			// L'open en curs només hi entra a la ronda calculada (la darrera del selector).
			const live = ronda === 'calc' || !rondes.length ? (liveOpens.find(is3BLive) ?? null) : null;
			// L'open en curs també pot ser a `opens` (sense classificació final, o
			// amb la d'una edició anterior del mateix nom): l'ordre és l'open_id, i
			// només es descarta el de la temporada actual amb el mateix nom.
			const finestra = opensDeLaFinestra();
			// Del més recent al més antic.
			const candidats = finestra
				? [...finestra].reverse()
				: opens
						.filter((o) => tipusOf(o) === 'open' && esOpen3B(o.nom))
						.filter((o) => !(live && (o as any).temporada === seasons[0] && nomOpenNet(o.nom) === nomOpenNet(live.name)))
						.sort((a, b) => b.open_id - a.open_id)
						.slice(0, OPENS_GENERAL + 3); // marge pels que encara no tenen classificació
			const ids = candidats.map((o) => o.open_id);
			const files: any[] = [];
			for (let from = 0; ids.length; from += 1000) {
				const { data, error: e } = await db
					.from('open_classifications')
					.select('open_id,posicio,player_fcb_id,jugador,club')
					.in('open_id', ids)
					.order('open_id')
					.order('posicio')
					.order('player_fcb_id')
					.range(from, from + 999);
				if (e) throw e;
				if (!data?.length) break;
				files.push(...data);
				if (data.length < 1000) break;
			}
			const acabats: OpenClubs[] = candidats
				.map((o) => ({
					open_id: o.open_id,
					nom: o.nom,
					en_joc: false,
					inscrits: files
						.filter((f) => f.open_id === o.open_id)
						.map((f) => ({
							id: f.player_fcb_id,
							nom: f.jugador ?? '',
							club: f.club ?? '',
							posicio: f.posicio,
							punts: f.posicio ? puntsOpen(f.posicio) : null
						}))
				}))
				.filter((o) => o.inscrits.length)
				.slice(0, live ? OPENS_GENERAL - 1 : OPENS_GENERAL)
				.reverse();
			clubsOpens = live
				? [
						...acabats,
						{
							open_id: `live-${live.fcb_division_id}`,
							nom: live.name,
							en_joc: true,
							inscrits: inscritsDelDirecte(live.payload_json ?? {})
						}
					]
				: acabats;
		} catch (e) {
			clubsError = (e as Error).message;
		} finally {
			clubsLoading = false;
		}
	}
	// La clau inclou l'hora de la darrera foto en directe: quan el bucle publica una
	// ronda nova, la classificació es torna a calcular.
	$effect(() => {
		const clau = `${ronda}:` + liveOpens.map((o) => (o as any).captured_at ?? '').join('|');
		if (cat === 'clubs' && !loading && clubsClau !== clau) {
			clubsClau = clau;
			loadClubs();
		}
	});
	// Amb un open en curs i la pestanya oberta, es demana la foto en directe cada
	// dos minuts (el bucle la publica amb aquesta cadència).
	$effect(() => {
		if (cat !== 'clubs' || !liveOpens.length) return;
		const t = setInterval(() => {
			db.from('open_live')
				.select('*')
				.order('fcb_division_id')
				.then(({ data }) => {
					if (data) liveOpens = data as OpenLiveRow[];
				});
		}, 120_000);
		return () => clearInterval(t);
	});

	const filtered = $derived(
		opens
			.filter((o) => tipusOf(o) === 'open')
			.filter((o) => !season || (o as any).temporada === season)
			.filter((o) => (q.trim() ? norm(o.nom).includes(norm(q.trim())) : true))
	);
</script>

<!-- Opens en directe: targetes destacades quan n'hi ha en curs -->
{#if liveOpens.length}
	<section class="mb-4">
		<div class="mb-1.5 flex items-center gap-1.5">
			<span class="h-2 w-2 rounded-full bg-red-600 dark:bg-red-400" aria-hidden="true"></span>
			<h2 class="text-lg font-bold">En directe</h2>
		</div>
		<div class="grid gap-2 sm:grid-cols-2">
			{#each liveOpens as r (r.fcb_division_id)}
				<a
					href="/opens/directe/{r.fcb_division_id}"
					class="block rounded-xl bg-white dark:bg-slate-900 p-3 ring-1 ring-emerald-200 dark:ring-emerald-900/50 active:bg-emerald-50 dark:active:bg-emerald-950/40"
				>
					<div class="flex items-start justify-between gap-2">
						<div class="min-w-0 text-sm font-semibold leading-tight">{r.name}</div>
						<div class="flex shrink-0 items-center gap-1">
							{#if r.payload_json?.projected}
								<span class="text-xs font-semibold text-amber-700 dark:text-amber-300">projecció</span>
							{/if}
							{#if r.modality}
								<span class="text-xs text-slate-500 dark:text-slate-400">{r.modality}</span>
							{/if}
						</div>
					</div>
					<div class="mt-1 text-xs text-slate-500 dark:text-slate-400">{liveSummary(r)}</div>
				</a>
			{/each}
		</div>
	</section>
{/if}

<div class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
	<button type="button" onclick={() => (cat = 'opens')} aria-pressed={cat === 'opens'} class={pestanya(cat === 'opens')}>Opens</button>
	<button type="button" onclick={() => (cat = 'ranking')} aria-pressed={cat === 'ranking'} class={pestanya(cat === 'ranking')}>Rànquing</button>
	<button type="button" onclick={() => (cat = 'clubs')} aria-pressed={cat === 'clubs'} class={pestanya(cat === 'clubs')}>Clubs</button>
</div>

{#if cat === 'opens' && seasons.length > 1}
	<select
		bind:value={season}
		aria-label="Temporada"
		class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2.5 px-3 text-sm shadow-sm"
	>
		{#each seasons as s}<option value={s}>Temporada {s}</option>{/each}
	</select>
{/if}

{#if cat !== 'clubs'}
<input
	bind:value={q}
	inputmode="search"
	placeholder="Cerca…"
	aria-label={cat === 'opens' ? 'Cerca open' : 'Cerca jugador'}
	class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2.5 px-3 text-sm shadow-sm"
/>
{/if}

{#if error}
	<AvisError missatge="No s'han pogut carregar els opens." detall={error} onretry={() => location.reload()} />
{:else if loading}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
{:else if cat === 'clubs'}
	{#if clubsError}
		<AvisError missatge="No s'ha pogut carregar la classificació de clubs." detall={clubsError} onretry={() => loadClubs()} />
	{:else if clubsLoading && !clubsOpens.length}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
	{:else}
		{#if positions.length}{@render selectorRonda()}{/if}
		<ClubsOpens opens={clubsOpens} temporada />
	{/if}
{:else if cat === 'ranking'}
	{#if rondes.length === 0}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Sense rànquing d'opens.</p>
	{:else}
		{#if isCalc}
				<p class="mb-3 max-w-prose text-xs leading-snug text-slate-600 dark:text-slate-300">
					<strong class="text-amber-700 dark:text-amber-300">Rànquing calculat, no oficial.</strong> Inclou <strong>{liveCD?.name}</strong> en directe amb els punts de la classificació provisional (els qui encara juguen, segons l'ordre de la darrera fase acabada). Els qui no el disputen hi tenen 0. Pot contenir errors fins que l'open sigui definitiu.
				</p>
			{:else if rondaProvisional}
				<p class="mb-3 max-w-prose text-xs leading-snug text-slate-600 dark:text-slate-300">
					<strong class="text-amber-700 dark:text-amber-300">Rànquing provisional.</strong> Inclou <strong>{rondaInfo?.ronda_nom}</strong> amb els punts de la seva <strong>classificació final</strong>. La federació encara no n'ha actualitzat el rànquing oficial; subjecte a canvis (penalitzacions per incompareixença, desempats) quan es publiqui.
				</p>
			{/if}
			{@render selectorRonda()}
		<div class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs text-slate-500 dark:text-slate-400">
				<span class="w-8 text-center">#</span>
				<span class="flex-1">Jugador</span>
				<span class="w-7 text-center">Op.</span>
				<span class="w-12 text-right" title="Mitjana general i posició al rànquing vigent de 3 bandes{rank3bLabel ? ` (${rank3bLabel})` : ''}">3B</span>
				<span class="w-10 text-right">Punts</span>
			</div>
			<ul>
				{#each rondaRows.filter((r) => !q.trim() || norm(r.jugador ?? '').includes(norm(q.trim()))) as r (r.player_fcb_id)}
					{@const dp = canviPosicio(r)}
					<li class="border-b border-slate-100 dark:border-slate-800 last:border-0">
						<div class="flex items-center gap-2 px-3 py-2">
							<span class="w-8 shrink-0 text-center leading-tight tabular-nums">
								<span class="block text-sm font-semibold {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
								{#if rondaAnterior != null}
									{#if dp == null}
										<span class="block text-xs font-semibold text-sky-700 dark:text-sky-300" title="No era al rànquing anterior">nou</span>
									{:else if dp > 0}
										<span class="block text-xs font-semibold text-emerald-700 dark:text-emerald-400" title="Puja {dp} {dp === 1 ? 'lloc' : 'llocs'}">▲ {dp}</span>
									{:else if dp < 0}
										<span class="block text-xs font-semibold text-red-600 dark:text-red-400" title="Baixa {-dp} {dp === -1 ? 'lloc' : 'llocs'}">▼ {-dp}</span>
									{/if}
								{/if}
							</span>
							<div class="min-w-0 flex-1">
								<a href="/jugador/{r.player_fcb_id}" class="block truncate text-sm font-medium leading-tight active:underline">{r.jugador}</a>
								{#if r.club}<div class="truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</div>{/if}
								{#if r._proj}<div class="truncate text-xs font-medium text-amber-700 dark:text-amber-400">En joc · punts projectats</div>{/if}
							</div>
							<span class="w-7 shrink-0 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.opens_jugats}</span>
							<div
								class="w-12 shrink-0 text-right leading-tight"
								title="Rànquing vigent de 3 bandes{rank3bLabel ? ` (${rank3bLabel})` : ''}: mitjana i posició"
							>
								<div class="font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{mitjanaOf(r.player_fcb_id)}</div>
								{#if posicio3bOf(r.player_fcb_id)}
									<div class="font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{posicio3bOf(r.player_fcb_id)}</div>
								{/if}
							</div>
							<button
								type="button"
								onclick={() => (expandedPlayer = expandedPlayer === r.player_fcb_id ? null : r.player_fcb_id)}
								aria-expanded={expandedPlayer === r.player_fcb_id}
								aria-label="{r.punts} punts{r._proj ? ' projectats' : ''}: detall per open"
								class="flex min-h-11 w-12 shrink-0 items-center justify-end gap-0.5 font-mono text-sm font-bold tabular-nums"
							>
								{r.punts}
								<span aria-hidden="true" class="text-xs text-slate-500 dark:text-slate-400">{expandedPlayer === r.player_fcb_id ? '▴' : '▾'}</span>
							</button>
						</div>
						{#if expandedPlayer === r.player_fcb_id && r.detall?.length}
							<div class="space-y-0.5 bg-slate-50 dark:bg-slate-800/50 px-3 pb-2 pl-11 pt-1">
								{#each r.detall as d}
									<div class="flex items-center justify-between gap-2 text-xs {d.pos || d.penal || d.absent || d.punts ? '' : 'opacity-50'}">
										<span class="min-w-0 truncate {d.penal ? 'font-medium text-red-500 dark:text-red-400' : d.prov ? 'font-medium text-amber-600 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'}">
											{d.open}{d.temp ? ` ${d.temp}` : ''} · {d.penal
												? 'no presentat'
												: d.absent
													? 'absència justif.'
													: d.pos
														? `${d.pos}è${d.proj ? ' (projectat)' : d.prov ? ' (prov.)' : ''}`
														: d.punts
															? 'classif. pendent'
															: 'no inscrit'}
										</span>
										<span class="shrink-0 font-mono font-semibold {d.penal ? 'text-red-500 dark:text-red-400' : d.prov ? 'text-amber-600 dark:text-amber-400' : 'text-slate-700 dark:text-slate-200'}">{d.punts}</span>
									</div>
								{/each}
							</div>
						{/if}
					</li>
				{/each}
			</ul>
		</div>
		{#if surten.length && !q.trim()}
			<details class="mt-2 px-1 text-sm">
				<summary class="min-h-11 cursor-pointer py-2 font-semibold text-slate-700 dark:text-slate-200">
					{surten.length} {surten.length === 1 ? 'jugador surt' : 'jugadors surten'} del rànquing
				</summary>
				<ul class="pb-2 text-xs text-slate-600 dark:text-slate-300">
					{#each surten as r (r.player_fcb_id)}
						<li class="flex gap-2 py-0.5">
							<span class="w-8 text-center tabular-nums text-slate-500 dark:text-slate-400">{r.posicio}</span>
							<a href="/jugador/{r.player_fcb_id}" class="truncate hover:underline">{r.jugador}</a>
						</li>
					{/each}
				</ul>
			</details>
		{/if}
		{#if rondaAnterior != null}
			<p class="px-1 pt-2 text-center text-xs text-slate-500 dark:text-slate-400">
				▲ ▼ = llocs pujats o baixats respecte del rànquing anterior{nomRondaAnterior ? ` (fins a ${nomRondaAnterior})` : ''}.
			</p>
		{/if}
		<p class="px-1 py-2 text-center text-xs text-slate-500 dark:text-slate-400">Rànquing Català d'Opens 3 Bandes · suma dels 5 darrers opens (Art. XVIII). <strong>Op.</strong> = opens jugats. <strong>3B</strong> = mitjana general i posició al rànquing vigent de 3 bandes{rank3bLabel ? ` (${rank3bLabel})` : ''}.{isCalc ? ' Ronda CALCULADA: els 4 darrers opens acabats + l’open en curs amb punts provisionals en directe. Punts projectats: qui encara és al quadre hi té els punts del lloc que li dona l’ordre de sembra; canvien a cada ronda.' : rondaProvisional ? ' Ronda PROVISIONAL: punts de la classificació final del darrer open, pendent que la federació actualitzi el rànquing oficial.' : ''}</p>
	{/if}
{:else if filtered.length === 0}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Cap open.</p>
{:else}
	<ul class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
		{#each filtered as o (o.open_id)}
			<li class="border-b border-slate-100 dark:border-slate-800 last:border-0">
				<a href="/opens/{o.open_id}" class="flex items-center gap-3 px-3 py-1.5 active:bg-slate-50 dark:active:bg-slate-800/50">
					<div class="min-w-0 flex-1 truncate text-sm font-medium leading-tight">{clean(o.nom)}</div>
					<span class="shrink-0 text-slate-300 dark:text-slate-600" aria-hidden="true">›</span>
				</a>
			</li>
		{/each}
	</ul>
	<p class="px-1 py-3 text-center text-xs text-slate-500 dark:text-slate-400">
		{filtered.length} opens
	</p>
{/if}

{#if esAdmin}
<section class="mt-8 border-t border-slate-100 dark:border-slate-800 pt-3">
	<button
		type="button"
		onclick={() => (showAdmin = !showAdmin)}
		aria-expanded={showAdmin}
		class="min-h-11 text-xs text-slate-500 dark:text-slate-400 active:underline"
	>
		<span aria-hidden="true">{showAdmin ? '▾' : '▸'}</span> Admin · generar open des del rànquing inicial
	</button>
	{#if showAdmin}
		<form
			onsubmit={submitProjection}
			class="mt-2 space-y-3 rounded-xl bg-slate-50 dark:bg-slate-900 p-3 text-sm ring-1 ring-slate-200 dark:ring-slate-800"
		>
			<p class="text-xs leading-snug text-slate-500 dark:text-slate-400">
				Puja el PDF <strong>«RÀNQUING INICIAL»</strong> d'un open. Es generaran
				automàticament els grups de totes les fases i apareixerà a
				<strong>«En directe»</strong> com a <em>projecció</em> (no oficial) fins que
				la federació publiqui el sorteig real.
			</p>
			<label class="block text-xs text-slate-600 dark:text-slate-300">
				Temporada
				<input
					bind:value={adminSeason}
					placeholder="2025-2026"
					class="mt-1 block w-44 rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 py-2 px-3 text-sm shadow-sm"
				/>
			</label>
			<label class="block text-xs text-slate-600 dark:text-slate-300">
				PDF del rànquing inicial
				<input
					type="file"
					accept="application/pdf,.pdf"
					required
					bind:files={adminFiles}
					class="mt-1 block w-full text-sm"
				/>
			</label>
			<label class="block text-xs text-slate-600 dark:text-slate-300">
				Correu autoritzat
				<input
					type="email"
					required
					autocomplete="email"
					bind:value={adminCorreu}
					class="mt-1 block w-full max-w-xs rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 py-2 px-3 text-sm shadow-sm"
				/>
			</label>
			<button
				type="submit"
				disabled={uploadState === 'sending'}
				class="min-h-11 rounded-lg bg-slate-900 dark:bg-slate-700 px-3 text-sm font-medium text-white disabled:opacity-50"
			>
				{uploadState === 'sending' ? 'Enviant…' : 'Genera la projecció'}
			</button>
			{#if uploadMsg}
				<p role="status" class="text-xs {uploadState === 'ok' ? 'text-emerald-600 dark:text-emerald-400' : uploadState === 'sending' ? 'text-slate-500 dark:text-slate-400' : 'text-red-600 dark:text-red-400'}">
					{uploadMsg}
				</p>
			{/if}
		</form>
	{/if}
</section>
{/if}

{#snippet selectorRonda()}
	<!-- Selector de ronda: el comparteixen el rànquing individual i el de clubs. -->
	<div class="mb-3 flex items-center justify-between gap-2 rounded-lg {amber ? 'bg-amber-600 dark:bg-amber-700' : 'bg-slate-900 dark:bg-slate-700'} px-2 py-2 text-white">
			<button type="button" onclick={() => stepRonda(-1)} class="min-h-11 min-w-11 rounded px-3 py-1 text-lg active:bg-slate-700" aria-label="Ronda anterior">‹</button>
			<div class="min-w-0 text-center">
				<div class="flex items-center justify-center gap-1.5 text-xs font-semibold">
						<span class="truncate">Fins a {isCalc ? (liveCD?.name ?? '') : (rondaInfo?.ronda_nom ?? '')}</span>
						{#if isCalc}<span class="shrink-0 text-xs font-semibold opacity-90">calculat</span>{:else if rondaProvisional}<span class="shrink-0 text-xs font-semibold opacity-90">provisional</span>{/if}
					</div>
				<div class="text-xs {amber ? 'text-amber-100' : 'text-slate-300'}">{isCalc ? 'en directe · calculat' : `${rondaInfo?.ronda_temp ?? ''} · ronda ${ronda}/${rondes.length}${rondaProvisional ? ' · provisional' : ''}`}</div>
			</div>
			<button type="button" onclick={() => stepRonda(1)} class="min-h-11 min-w-11 rounded px-3 py-1 text-lg active:bg-slate-700" aria-label="Ronda següent">›</button>
		</div>
{/snippet}
