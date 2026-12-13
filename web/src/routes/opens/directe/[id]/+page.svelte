<script module lang="ts">
	import type { OpenLiveRow, RankingInicialRow } from '$lib/db';
	// Cache per divisió: en tornar enrere des d'una fitxa de jugador, la pàgina
	// es repinta a l'instant (contingut complet) i la restauració d'scroll de
	// SvelteKit recupera el punt on era l'usuari sense esperar la xarxa.
	const rowCache = new Map<number, OpenLiveRow>();
	const phaseCache = new Map<number, number>();
</script>

<script lang="ts">
	import ClubsOpens from '$lib/components/ClubsOpens.svelte';
	import { inscritsDelDirecte } from '$lib/clubsOpens';
	import { onMount, onDestroy } from 'svelte';
	import { page } from '$app/stores';
	import { db, isWalkover, isDecided, type OpenLivePhase, type OpenLiveGroup, type OpenLiveMatch, type OpenLiveScore, type OpenLiveClassRow } from '$lib/db';

	const id0 = Number($page.params.id);
	let row = $state<OpenLiveRow | null>(rowCache.get(id0) ?? null);
	let loading = $state(rowCache.get(id0) == null);
	let error = $state<string | null>(null);
	let selectedPhase = $state<number | null>(phaseCache.get(id0) ?? null);
	let scores = $state<OpenLiveScore[]>([]);
	let showClassif = $state(false); // pestanya "Classificació" (paral·lela a les fases)
	let classifClubs = $state(false); // dins la classificació: jugadors (per defecte) o clubs
	let showRanking = $state(false); // pestanya "Rànquing inicial"
	let timer: ReturnType<typeof setInterval> | null = null;
	let scoresTimer: ReturnType<typeof setInterval> | null = null;

	const divisionId = $derived(Number($page.params.id));
	const payload = $derived(row?.payload_json ?? null);
	const phases = $derived(payload?.phases ?? []);
	// Open PROJECTAT (rànquing inicial, abans del sorteig oficial FCB).
	const projected = $derived(!!payload?.projected);
	const rankingInicial = $derived(payload?.ranking_inicial ?? []);
	// Trams del rànquing inicial per la fase on entra cada jugador, en l'ordre del PDF.
	const rankingTrams = $derived.by(() => {
		const out: { fase: string; rows: RankingInicialRow[] }[] = [];
		for (const r of rankingInicial) {
			const last = out[out.length - 1];
			if (last && last.fase === r.entry_phase) last.rows.push(r);
			else out.push({ fase: r.entry_phase, rows: [r] });
		}
		return out;
	});

	// Classificació provisional (jugadors ELIMINATS, per tram segons la fase on cauen),
	// agrupada per ronda i ordenada pel millor lloc. Es va omplint a mesura que cauen.
	// Un cop jugada alguna partida K.O., els trams del quadre (i els qui encara hi
	// són) s'ordenen per la mitjana i la tacada de la ronda, no per les de l'open.
	const RONDES_KO = new Set(['TRENTADOSENS', 'SETZENS', 'VUITENS', 'QUARTS', 'SEMIFINALS', 'FINAL']);
	const koJugat = $derived(
		(payload?.phases ?? []).some((ph) => ph.kind === 'ko' && (ph.ko_matches ?? []).some((m) => m.is_played))
	);
	const perRonda = (round: string) => RONDES_KO.has(round) || (round === 'EN JOC' && koJugat);

	const classByRound = $derived.by(() => {
		const m = new Map<string, OpenLiveClassRow[]>();
		for (const r of payload?.classification ?? []) {
			if (!m.has(r.round_label)) m.set(r.round_label, []);
			m.get(r.round_label)!.push(r);
		}
		return [...m.entries()]
			.map(([round, rows]) => ({ round, rows: rows.slice().sort((a, b) => a.position - b.position) }))
			.sort((a, b) => a.rows[0].position - b.rows[0].position);
	});


	// --- Premis per banda de rànquing 3B (recàlcul al navegador) ----------------
	// El payload porta rank3b/prize precalculats amb el DARRER rànquing publicat,
	// però el premi s'ha de calcular amb el rànquing vigent EN EL MOMENT DE LA
	// CONVOCATÒRIA (sovint no és el darrer). L'usuari tria quina seqüència del
	// rànquing de TRES BANDES (modalitat_codi=1) s'aplica i ho recalculem aquí,
	// sense dependre de cap republicació. Només per a opens de 3 bandes.
	const CA_MONTHS = ['Gener','Febrer','Març','Abril','Maig','Juny','Juliol','Agost','Setembre','Octubre','Novembre','Desembre'];
	const is3b = $derived(
		/TRES\s*BANDES|3\s*BANDES|\b3B\b/i.test(payload?.name ?? '') || row?.modality === 'Tres Bandes'
	);
	
	type RankSeq = { num_seq: number; any_pub: number | null; mes_pub: number | null };
	let rankSeqs = $state<RankSeq[]>([]);
	let selectedSeq = $state<number | null>(null);
	let posByFcbId = $state<Map<string, number>>(new Map());
	// Mitjana general del rànquing de la modalitat de l'open, per fcb_id. Per a
	// tres bandes, la de la seqüència triada; per a la resta, la del darrer rànquing.
	let mitjRankByFcbId = $state<Map<string, number>>(new Map());
	const CODI_PER_MODALITAT: Record<string, number> = {
		'Tres Bandes': 1, Lliure: 2, 'Quadre 47/2': 3, Banda: 4, 'Quadre 71/2': 6
	};

	// A igualtat de sèrie major, mana la 2a, després la 3a, i així.
	function cmpSeries(a: number[] | undefined, b: number[] | undefined): number {
		const n = Math.max(a?.length ?? 0, b?.length ?? 0);
		for (let i = 0; i < n; i++) {
			const d = (b?.[i] ?? 0) - (a?.[i] ?? 0);
			if (d) return d;
		}
		return 0;
	}
	
	const seqLabel = (s: RankSeq) =>
		s.mes_pub && s.any_pub ? `${CA_MONTHS[(s.mes_pub - 1) % 12]} ${s.any_pub}` : `#${s.num_seq}`;
	const seqKey = (div: number) => `fcb_open_prize_seq_${div}`;
	
	async function loadRankSeqs() {
		const { data } = await db
			.from('rankings')
			.select('num_seq, any_pub, mes_pub')
			.eq('modalitat_codi', 1)
			.order('num_seq', { ascending: false });
		rankSeqs = (data ?? []) as RankSeq[];
		if (selectedSeq === null && rankSeqs.length) {
			let stored: number | null = null;
			try {
				const raw = localStorage.getItem(seqKey(divisionId));
				if (raw != null) stored = Number(raw);
			} catch { /* ignore */ }
			// Prioritat: tria desada al navegador > rànquing fixat al publicador
			// (payload.prize_num_seq, el de la convocatòria) > darrer publicat.
			const pinned = payload?.prize_num_seq ?? null;
			selectedSeq =
				stored != null && rankSeqs.some((s) => s.num_seq === stored)
					? stored
					: pinned != null && rankSeqs.some((s) => s.num_seq === pinned)
						? pinned
						: rankSeqs[0].num_seq;
		}
	}
	
	async function loadRankEntries(seq: number) {
		const { data } = await db
			.from('ranking_entries')
			.select('player_fcb_id, posicio, mitjana_general')
			.eq('modalitat_codi', 1)
			.eq('num_seq', seq);
		const m = new Map<string, number>();
		const mj = new Map<string, number>();
		for (const r of (data ?? []) as { player_fcb_id: string | null; posicio: number | null; mitjana_general: number | null }[]) {
			if (r.player_fcb_id == null) continue;
			if (r.posicio != null) m.set(String(r.player_fcb_id), Number(r.posicio));
			if (r.mitjana_general != null) mj.set(String(r.player_fcb_id), Number(r.mitjana_general));
		}
		posByFcbId = m;
		mitjRankByFcbId = mj;
	}

	// Modalitats que no són tres bandes: mitjanes del darrer rànquing publicat.
	async function loadRankMitjanes(codi: number) {
		const { data: seqs } = await db
			.from('rankings')
			.select('num_seq')
			.eq('modalitat_codi', codi)
			.order('num_seq', { ascending: false })
			.limit(1);
		const seq = (seqs ?? [])[0]?.num_seq;
		if (seq == null) return;
		const { data } = await db
			.from('ranking_entries')
			.select('player_fcb_id, mitjana_general')
			.eq('modalitat_codi', codi)
			.eq('num_seq', seq);
		const mj = new Map<string, number>();
		for (const r of (data ?? []) as { player_fcb_id: string | null; mitjana_general: number | null }[]) {
			if (r.player_fcb_id != null && r.mitjana_general != null) mj.set(String(r.player_fcb_id), Number(r.mitjana_general));
		}
		mitjRankByFcbId = mj;
	}

	function rankMitjana(name: string): number | null {
		const id = payload?.player_ids?.[name];
		return id != null ? (mitjRankByFcbId.get(String(id)) ?? null) : null;
	}
	
	function onSelectSeq(seq: number) {
		selectedSeq = seq;
		try { localStorage.setItem(seqKey(divisionId), String(seq)); } catch { /* ignore */ }
		loadRankEntries(seq);
	}
	
	// rank3b + premi per banda recalculats per a la seqüència triada (per jugador).
	// Reprodueix la lògica del publicador (cloud_sync._enrich_live_payload): millor
	// classificat (posició més petita) de la banda 61-180 i de la 181+/sense rànquing.
	const prizeByPlayer = $derived.by(() => {
		const out = new Map<string, { rank3b?: number; prize?: string }>();
		if (!is3b || posByFcbId.size === 0) return out;
		const ids = payload?.player_ids ?? {};
		let bestA: { pos: number; name: string } | null = null;
		let bestB: { pos: number; name: string } | null = null;
		for (const r of payload?.classification ?? []) {
			const fid = ids[r.player_name];
			const pos3b = fid != null ? posByFcbId.get(String(fid)) : undefined;
			const entry: { rank3b?: number; prize?: string } = {};
			if (pos3b != null) entry.rank3b = pos3b;
			out.set(r.player_name, entry);
			if (typeof r.position !== 'number') continue;
			if (pos3b != null && pos3b >= 61 && pos3b <= 180) {
				if (bestA === null || r.position < bestA.pos) bestA = { pos: r.position, name: r.player_name };
			} else if (pos3b == null || pos3b >= 181) {
				if (bestB === null || r.position < bestB.pos) bestB = { pos: r.position, name: r.player_name };
			}
		}
		if (bestA) out.get(bestA.name)!.prize = 'Millor 61-180';
		if (bestB) out.get(bestB.name)!.prize = 'Millor 181+';
		return out;
	});
	
	// Valors a mostrar: recalculats si tenim rànquing triat, si no els del payload.
	function effClass(r: OpenLiveClassRow): { rank3b?: number; prize?: string } {
		return is3b && posByFcbId.size ? (prizeByPlayer.get(r.player_name) ?? {}) : { rank3b: r.rank3b, prize: r.prize };
	}

	// Millor sèrie major del torneig (màxim de totes les partides jugades).
	const bestSerie = $derived.by(() => {
		// Premi de millor sèrie: NOMÉS per als jugadors que NO queden entre els 8
		// primers classificats (els llocs 1-8 ja tenen premi propi).
		const top8 = new Set(
			(payload?.classification ?? [])
				.filter((r) => r.position <= 8)
				.map((r) => canonName(r.player_name))
		);
		let best = 0;
		const who: string[] = [];
		const consider = (name: string | null | undefined, sm: number) => {
			if (!name || !sm) return;
			if (top8.has(canonName(name))) return; // fora els 8 millors classificats
			if (sm > best) { best = sm; who.length = 0; who.push(name); }
			else if (sm === best && !who.includes(name)) who.push(name);
		};
		for (const ph of phases) {
			for (const g of ph.groups) for (const mm of g.matches) {
				if (!mm.is_played) continue;
				consider(mm.player_a, mm.serie_major_a);
				consider(mm.player_b, mm.serie_major_b);
			}
			for (const mm of ph.ko_matches) {
				if (!mm.is_played) continue;
				consider(mm.player_a, mm.serie_major_a);
				consider(mm.player_b, mm.serie_major_b);
			}
		}
		return best > 0 ? { sm: best, players: who } : null;
	});

	// Marcadors en viu (OCR) per grup. Normalitzem l'etiqueta (de vegades "T",
	// de vegades "Grup T") perquè casi amb el grup de la classificació.
	const normGroup = (s: string | null) => (s ?? '').replace(/grup\s*/i, '').toUpperCase().trim();
	// Només marcadors FRESCS: si fa més de 12 min que no es refresquen, la partida
	// pot haver acabat o estar en pausa → no mostrem un valor potser obsolet.
	const FRESH_MS = 12 * 60 * 1000;

	// Un marcador OCR és OBSOLET si, segons el payload oficial, ja no hi pot haver
	// partida en joc en aquell grup: el grup ja està tancat (totes les partides
	// jugades) o el mateix emparellament ja consta com a partida disputada. Passa
	// quan el worker d'OCR deixa el marcador congelat (el stream continua amb una
	// altra taula o s'atura sense que en detecti el final). Sense aquest filtre un
	// grup acabat surt com a "en joc" tot i que ja no s'hi juga res.
	function scoreIsStale(sc: OpenLiveScore): boolean {
		if (sc.finished) return true;
		const gk = normGroup(sc.group_label);
		const pair = [canonName(sc.player_a), canonName(sc.player_b)].sort().join('|');
		for (const ph of phases) {
			for (const g of ph.groups) {
				if (normGroup(g.label) !== gk) continue;
				if (groupClosed(g)) return true;
				// Totes les partides d'aquest emparellament ja jugades. «Totes» i no
				// «alguna»: en un grup amb un no-presentat els dos presents juguen dos
				// cops, i la primera, ja jugada, amagava el marcador de la segona
				// (Mancipe–Villar, grup AE de Sant Adrià, 2026-11-29).
				const seves = g.matches.filter(
					(m) => [canonName(m.player_a), canonName(m.player_b)].sort().join('|') === pair
				);
				if (seves.length && seves.every((m) => m.is_played)) return true;
			}
		}
		return false;
	}

	// Marcadors EN VIU vàlids: frescos i encara coherents amb el payload oficial.
	// Una sola fila per parella, la més recent: quan el club torna a engegar
	// l'emissió d'una partida hi ha un vídeo nou, i la fila del vídeo anterior
	// encara és fresca uns minuts.
	const liveScores = $derived.by(() => {
		const perParella = new Map<string, OpenLiveScore>();
		for (const s of scores) {
			if (Date.now() - new Date(s.captured_at).getTime() >= FRESH_MS || scoreIsStale(s)) continue;
			const k = normGroup(s.group_label) + '|' + [canonName(s.player_a), canonName(s.player_b)].sort().join('|');
			const ara = perParella.get(k);
			if (!ara || ara.captured_at < s.captured_at) perParella.set(k, s);
		}
		// Per grup, com a la federació: A…Z i després AA, AB… (no per billar).
		return [...perParella.values()].sort((a, b) => {
			const ga = normGroup(a.group_label);
			const gb = normGroup(b.group_label);
			return ga.length - gb.length || ga.localeCompare(gb);
		});
	});
	function liveForGroup(label: string): OpenLiveScore[] {
		const k = normGroup(label);
		return liveScores.filter((s) => normGroup(s.group_label) === k);
	}

	// Recorda la fase seleccionada per divisió (per restaurar-la en tornar enrere).
	$effect(() => {
		if (selectedPhase !== null) phaseCache.set(divisionId, selectedPhase);
	});

	function playerHref(name: string): string | null {
		const id = payload?.player_ids?.[name];
		return id ? `/jugador/${id}` : null;
	}

	// Marcadors en viu (OCR): taula minúscula, és el que canvia més sovint → es
	// refresca tot sol cada 30 s (independent del payload pesat de la federació).
	function loadScores() {
		db
			.from('open_live_scores')
			.select('*')
			.eq('fcb_division_id', divisionId)
			.then(({ data }) => (scores = (data ?? []) as OpenLiveScore[]));
	}

	async function load() {
		const { data, error: e } = await db
			.from('open_live')
			.select('*')
			.eq('fcb_division_id', divisionId)
			.maybeSingle();
		if (e) {
			error = e.message;
		} else if (!data) {
			error = 'Aquest Open ja no està en curs.';
			row = null;
			rowCache.delete(divisionId);
		} else {
			row = data as OpenLiveRow;
			rowCache.set(divisionId, row);
			error = null;
			if (selectedPhase === null) {
				// Obre a la primera fase INCOMPLETA (encara en joc), no a una de ja
				// tancada. Si totes estan acabades, mostra l'última.
				const ph = row.payload_json.phases ?? [];
				const firstIncomplete = ph.findIndex((p) => phaseStatus(p) !== 'done');
				selectedPhase = firstIncomplete >= 0 ? firstIncomplete : Math.max(0, ph.length - 1);
			}
			// Premis 3B: carrega les seqüències del rànquing i les posicions del mes triat.
			const nm3b = (row.payload_json?.name ?? '').toUpperCase();
			if (/TRES\s*BANDES|3\s*BANDES|3B/.test(nm3b) || row.modality === 'Tres Bandes') {
				if (!rankSeqs.length) await loadRankSeqs();
				if (selectedSeq != null && posByFcbId.size === 0) await loadRankEntries(selectedSeq);
			} else if (mitjRankByFcbId.size === 0) {
				const codi = CODI_PER_MODALITAT[row.modality ?? ''];
				if (codi != null) loadRankMitjanes(codi);
			}
		}
		// Marcadors en viu (OCR) — no bloqueja; es refresca a cada poll.
		loadScores();
		loading = false;
	}

	onMount(() => {
		load();
		// Payload de la federació (pesat, canvia lent): cada 90 s.
		timer = setInterval(() => {
			if (document.visibilityState === 'visible') load();
		}, 90_000);
		// Marcadors en viu (lleuger, canvia sovint): cada 30 s.
		scoresTimer = setInterval(() => {
			if (document.visibilityState === 'visible') loadScores();
		}, 30_000);
		// En tornar a obrir l'app (o la pestanya), refresca de seguida: si no,
		// s'esperava la tongada següent, fins a 30 s els marcadors i 90 s la resta.
		document.addEventListener('visibilitychange', alTornar);
	});
	function alTornar() {
		if (document.visibilityState !== 'visible') return;
		loadScores();
		load();
	}
	onDestroy(() => {
		if (timer) clearInterval(timer);
		if (scoresTimer) clearInterval(scoresTimer);
		if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', alTornar);
	});

	function agoText(iso: string): string {
		const ms = Date.now() - new Date(iso).getTime();
		const min = Math.floor(ms / 60000);
		if (min < 1) return 'ara mateix';
		if (min < 60) return `fa ${min} min`;
		const h = Math.floor(min / 60);
		return `fa ${h} h`;
	}

	// Horari de grup (opens projectats): "dg 19/07" + etiqueta del tipus de partida.
	const WD = ['dg', 'dl', 'dt', 'dc', 'dj', 'dv', 'ds'];
	function fmtGroupDay(iso: string | null): string {
		if (!iso) return '';
		const [y, m, d] = iso.split('-').map(Number);
		if (!y || !m || !d) return '';
		const wd = WD[new Date(y, m - 1, d).getDay()];
		return `${wd} ${String(d).padStart(2, '0')}/${String(m).padStart(2, '0')}`;
	}
	const MATCH_TYPE: Record<string, string> = { '2-3': '2n·3r', '1-P': '1r·perd', '1-G': '1r·guany' };
	const matchTypeLabel = (t: string) => MATCH_TYPE[t] ?? t;

	// Nom escurçat amb «…», tret que qui crida demani `break-words`: a les
	// eliminatòries el nom es veu sencer i, si no hi cap, salta de línia.
	const talla = (cls: string) => (cls.includes('break-words') ? 'break-words' : 'truncate');
	const canonName = (s: string | null | undefined) =>
		(s ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toUpperCase().replace(/[^A-Z0-9]/g, '');

	// Un grup està TANCAT (places decidides) quan totes les partides estan jugades,
	// O BÉ —grup de 3 amb un jugador que NO es presenta— quan les partides jugades
	// són totes del MATEIX parell: els 2 presents juguen dos cops i el grup queda
	// tancat amb 2 partides, encara que la federació mantingui n_matches_total=3.
	function groupClosed(g: OpenLiveGroup): boolean {
		if (g.n_matches_total > 0 && g.n_matches_played === g.n_matches_total) return true;
		const played = (g.matches ?? []).filter((m) => m.is_played && m.player_a && m.player_b);
		if (played.length >= 2) {
			const pairs = new Set(played.map((m) => [canonName(m.player_a), canonName(m.player_b)].sort().join('|')));
			if (pairs.size === 1) return true; // totes les jugades són el mateix parell → no-show
		}
		return false;
	}

	function phaseStatus(p: OpenLivePhase): 'done' | 'active' | 'pending' {
		if (p.kind === 'group') {
			const total = p.groups.reduce((a, g) => a + g.n_matches_total, 0);
			const played = p.groups.reduce((a, g) => a + g.n_matches_played, 0);
			if (total === 0 || played === 0) return 'pending';
			return p.groups.every(groupClosed) ? 'done' : 'active';
		}
		if (p.ko_matches.length === 0) return 'pending';
		// Decidides, no jugades: una ronda amb incompareixences ja està tancada.
		const done = p.ko_matches.filter(isDecided).length;
		if (done === 0) return 'pending';
		return done === p.ko_matches.length ? 'done' : 'active';
	}

	// Posició d'un jugador dins el seu grup segons els classificats provisionals
	// (1 = guanyador de grup). Retorna 0 si no hi és.
	function provPos(phase: OpenLivePhase, group: string, name: string): number {
		const q = phase.provisional_qualifiers.find(
			(x) => x.player_name === name && x.group_label === group
		);
		return q?.position_in_group ?? 0;
	}

	// Costat guanyador d'una partida KO decidida: per punts i, si empaten (la FCB
	// no sempre omple la columna PUNTS al KO), per caramboles. null si no decidida
	// o empat real (es resol per observacions, que aquí no pintem).
	function koWinnerSide(m: OpenLiveMatch): 'a' | 'b' | null {
		if (!isDecided(m)) return null;
		if (m.punts_a !== m.punts_b) return m.punts_a > m.punts_b ? 'a' : 'b';
		if (m.caramboles_a !== m.caramboles_b) return m.caramboles_a > m.caramboles_b ? 'a' : 'b';
		return null;
	}

	// Cognoms (vista de partides en directe): el nom ve "COGNOM1 [COGNOM2], NOM" →
	// mostrem tot el tros abans de la coma (els DOS cognoms, compostos inclosos com
	// "DE LA HOZ") i deixem fora el nom de pila.
	function surnamesOnly(name: string | null | undefined): string {
		if (!name || name === '—') return name ?? '—';
		return (name.includes(',') ? name.split(',')[0] : name).trim() || name;
	}
</script>

<!-- Nom de jugador: enllaç a la fitxa si el podem resoldre, si no text pla. -->
{#snippet playerNom(name: string, cls: string)}
	{@const href = playerHref(name)}
	{#if href}
		<a {href} class="{cls} hover:underline active:underline">{name}</a>
	{:else}
		<span class={cls}>{name}</span>
	{/if}
{/snippet}
{#snippet player(name: string, cls: string)}
	{@render playerWith(name, name, cls)}
{/snippet}

<!-- Nom (o el text que es passi) + mitjana general del rànquing, si en té. La
     mitjana no s'escurça mai: si no hi cap, s'escurça el nom. -->
{#snippet playerWith(name: string, label: string, cls: string)}
	{@const href = playerHref(name)}
	{@const rm = rankMitjana(name)}
	{#if rm == null}
		{#if href}
			<a {href} class="{cls} hover:underline active:underline">{label}</a>
		{:else}
			<span class={cls}>{label}</span>
		{/if}
	{:else}
		<span class="{cls} inline-flex min-w-0 max-w-full items-baseline gap-1 {cls.includes('text-right') ? 'justify-end' : ''}">
			{#if href}
				<a {href} class="{talla(cls)} hover:underline active:underline">{label}</a>
			{:else}
				<span class={talla(cls)}>{label}</span>
			{/if}
			<span class="shrink-0 font-mono text-[10px] font-normal text-slate-500 dark:text-slate-400" title="Mitjana general del rànquing">{rm.toFixed(3)}</span>
		</span>
	{/if}
{/snippet}

<!-- Igual que player() però mostra els dos COGNOMS, sense el nom (partides en directe). -->
<!-- Només cognoms i sense la mitjana del rànquing: és el de «En joc ara», on el que
     compta és el marcador. -->
<!-- Jugador d'una partida jugada: al costat, la mitjana d'AQUELLA partida
     (caramboles / entrades), no la del rànquing. -->
{#snippet playerPartida(name: string, car: number, entrades: number | null, cls: string)}
	{@const href = playerHref(name)}
	<span class="{cls} inline-flex min-w-0 max-w-full items-baseline gap-1 {cls.includes('text-right') ? 'justify-end' : ''}">
		{#if href}
			<a {href} class="{talla(cls)} hover:underline active:underline">{name}</a>
		{:else}
			<span class={talla(cls)}>{name}</span>
		{/if}
		{#if entrades}<span class="shrink-0 font-mono text-[10px] font-normal text-slate-500 dark:text-slate-400" title="Mitjana de la partida">{(car / entrades).toFixed(3)}</span>{/if}
	</span>
{/snippet}
{#snippet playerShort(name: string, cls: string)}
	{@const href = playerHref(name)}
	{#if href}
		<a {href} class="{cls} hover:underline active:underline">{surnamesOnly(name)}</a>
	{:else}
		<span class={cls}>{surnamesOnly(name)}</span>
	{/if}
{/snippet}

<!-- Una fila d'emparellament KO. `calc` = aparellament calculat (no publicat per la FCB). -->
<!-- Sota el nom, a les rondes K.O.: la mitjana del rànquing i la que el jugador
     va fer a la fase anterior, que és la que l'ordena a la ronda (1r contra l'últim). -->
{#snippet koMitjanes(name: string, prev: Map<string, number>, prevLabel: string, right: boolean)}
	{@const rm = rankMitjana(name)}
	{@const pm = prev.get(name)}
	<span class="min-w-0 flex-1 font-mono text-[10px] text-slate-500 dark:text-slate-400 {right ? 'text-right' : ''}">
		{#if rm != null}<span title="Mitjana general del rànquing">rànq. {rm.toFixed(3)}</span>{/if}{#if rm != null && pm}<span class="mx-1" aria-hidden="true">·</span>{/if}{#if pm}<span title="Mitjana a {prevLabel.toLowerCase()}">{prevLabel.toLowerCase()} {pm.toFixed(3)}</span>{/if}
	</span>
{/snippet}
{#snippet koMatch(m: OpenLiveMatch, calc: boolean, prev: Map<string, number>, prevLabel: string)}
	{@const wo = isWalkover(m)}
	{@const w = koWinnerSide(m)}
	{@const decided = m.is_played || wo}
	{@const aCls = decided ? (w === 'a' ? 'font-semibold text-emerald-600 dark:text-emerald-400' : w === 'b' ? 'text-red-600 dark:text-red-400' : '') : ''}
	{@const bCls = decided ? (w === 'b' ? 'font-semibold text-emerald-600 dark:text-emerald-400' : w === 'a' ? 'text-red-600 dark:text-red-400' : '') : ''}
	<li class="border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
		<div class="flex items-start justify-between gap-2 text-sm">
			{#if m.player_a && m.is_played}{@render playerPartida(m.player_a, m.caramboles_a, m.entrades, 'min-w-0 flex-1 break-words ' + aCls)}{:else if m.player_a}{@render playerNom(m.player_a, 'min-w-0 flex-1 break-words ' + aCls)}{:else}<span class="min-w-0 flex-1 break-words italic text-slate-500 dark:text-slate-400">per decidir</span>{/if}
			{#if wo}
				<span class="shrink-0 font-mono text-2xs font-semibold uppercase text-slate-500 dark:text-slate-400">w.o.</span>
			{:else if m.is_played}
				<span class="shrink-0 font-mono text-xs">{m.caramboles_a}–{m.caramboles_b}</span>
			{:else}
				<span class="shrink-0 font-mono text-xs text-slate-500 dark:text-slate-400">vs</span>
			{/if}
			{#if m.player_b && m.is_played}{@render playerPartida(m.player_b, m.caramboles_b, m.entrades, 'min-w-0 flex-1 break-words text-right ' + bCls)}{:else if m.player_b}{@render playerNom(m.player_b, 'min-w-0 flex-1 break-words text-right ' + bCls)}{:else}<span class="min-w-0 flex-1 break-words text-right italic text-slate-500 dark:text-slate-400">per decidir</span>{/if}
		</div>
		{#if m.player_a || m.player_b}
			<div class="flex justify-between gap-2">
				{@render koMitjanes(m.player_a, prev, prevLabel, false)}
				{@render koMitjanes(m.player_b, prev, prevLabel, true)}
			</div>
		{/if}
		{#if wo}
			<div class="mt-0.5 text-center text-2xs text-slate-500 dark:text-slate-400">no presentat · passa de ronda sense jugar</div>
		{:else if m.is_played}
			<div class="mt-0.5 text-center text-2xs text-slate-500 dark:text-slate-400">{m.entrades} ent.</div>
		{:else}
			<div class="mt-0.5 text-center text-2xs {calc ? 'text-sky-600 dark:text-sky-400' : 'text-amber-600 dark:text-amber-400'}">{calc ? 'calculat' : 'pendent'}</div>
		{/if}
	</li>
{/snippet}

<a href="/opens" class="mb-3 inline-block text-sm text-slate-500 dark:text-slate-400 active:underline">‹ Opens</a>

{#if loading}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
{:else if error}
	<div class="rounded-lg border border-amber-200 dark:border-amber-900/50 bg-amber-50 dark:bg-amber-950/40 px-3 py-2 text-sm text-amber-800 dark:text-amber-300">{error}</div>
{:else if row && payload}
	<div class="mb-3">
		<div class="flex flex-wrap items-center gap-2">
			<h1 class="text-lg font-bold leading-tight">{payload.name}</h1>
			{#if row.modality}
				<span class="shrink-0 rounded bg-slate-100 dark:bg-slate-800 px-2 py-0.5 text-2xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">{row.modality}</span>
			{/if}
			{#if projected}
				<span class="shrink-0 rounded bg-amber-100 dark:bg-amber-900/40 px-2 py-0.5 text-2xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">Projecció · no oficial</span>
			{:else}
				<span class="shrink-0 rounded bg-emerald-100 dark:bg-emerald-900/40 px-2 py-0.5 text-2xs font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-300">En directe</span>
			{/if}
		</div>
		<p class="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
			{#if projected}Sorteig <strong>projectat</strong> · encara no oficial{:else}Actualitzat {agoText(row.captured_at)} · es refresca sol{/if}
		</p>
	</div>

	{#if projected}
		<div class="mb-3 flex items-start gap-2 rounded-lg border border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 px-3 py-2 text-[11px] leading-snug text-amber-800 dark:text-amber-300">
			<span class="mt-0.5 shrink-0">⚠</span>
			<span>
				Quadre <strong>projectat</strong> a partir del rànquing inicial (sembra de
				l'Art. XVIII i fases del reglament){payload?.num_inscriptions ? ` · ${payload.num_inscriptions} inscrits` : ''}.
				<strong>No és el sorteig oficial</strong>: quan la federació el publiqui, aquesta
				pàgina passarà a mostrar el seguiment real. Els grups de cada fase es mostren
				amb la sembra; els guanyadors de fases inferiors i els emparellaments de la
				fase final apareixen com a pendents.
			</span>
		</div>
	{/if}

	{#if bestSerie}
		<div class="mb-3 rounded-xl bg-violet-50 dark:bg-violet-950/40 px-3 py-2 ring-1 ring-violet-200 dark:ring-violet-900/50">
			<div class="flex items-center justify-between gap-2">
				<span class="text-[11px] font-semibold uppercase tracking-wide text-violet-700 dark:text-violet-300" title="Millor sèrie major d'entre els jugadors que no queden entre els 8 primers">Millor sèrie<span class="font-normal normal-case"> (fora top 8)</span></span>
				<span class="shrink-0 font-mono text-lg font-bold leading-none text-violet-700 dark:text-violet-300">{bestSerie.sm}</span>
			</div>
			<div class="mt-1 flex flex-col gap-0.5 text-sm leading-snug">
				{#each bestSerie.players as p}<span class="truncate">{@render player(p, 'font-bold')}</span>{/each}
			</div>
		</div>
	{/if}

	<div class="mb-3 flex flex-wrap gap-1.5">
		{#each phases as p, i}
			{@const st = phaseStatus(p)}
			<button
				type="button"
				onclick={() => { selectedPhase = i; showClassif = false; showRanking = false; }}
				aria-pressed={selectedPhase === i && !showClassif && !showRanking}
				class="min-h-11 rounded-lg border px-2.5 py-1 text-xs font-medium {selectedPhase === i && !showClassif && !showRanking ? 'ring-2 ring-slate-400 dark:ring-slate-600' : ''} {p.projected
					? 'border-dashed border-amber-400 dark:border-amber-700 bg-amber-50/70 dark:bg-amber-950/30 text-amber-600 dark:text-amber-400'
					: st === 'done'
						? 'border-emerald-300 dark:border-emerald-900/50 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300'
						: st === 'active'
							? 'border-amber-300 dark:border-amber-900/50 bg-amber-50 dark:bg-amber-950/40 text-amber-700 dark:text-amber-300'
							: 'border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/50 text-slate-500 dark:text-slate-400'}"
			>
				{p.label}
				{p.projected ? '· proj' : st === 'done' ? '✓' : st === 'active' ? '●' : '○'}
			</button>
		{/each}
		{#if classByRound.length}
			<button
				type="button"
				onclick={() => { showClassif = true; showRanking = false; }}
				aria-pressed={showClassif}
				class="min-h-11 rounded-lg border px-2.5 py-1 text-xs font-medium {showClassif ? 'ring-2 ring-slate-400 dark:ring-slate-600 ' : ''}border-violet-300 dark:border-violet-900/50 bg-violet-50 dark:bg-violet-950/40 text-violet-700 dark:text-violet-300"
			>
				Classificació
			</button>
		{/if}
		{#if rankingInicial.length}
			<button
				type="button"
				onclick={() => { showRanking = true; showClassif = false; }}
				aria-pressed={showRanking}
				class="min-h-11 rounded-lg border px-2.5 py-1 text-xs font-medium {showRanking ? 'ring-2 ring-slate-400 dark:ring-slate-600 ' : ''}border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-700 dark:text-slate-200"
			>
				Rànquing inicial
			</button>
		{/if}
	</div>

	{#if showRanking}
		{@render rankingView()}
	{:else if showClassif}
		{@render classifView()}
	{:else if selectedPhase !== null && phases[selectedPhase]}
		{@const phase = phases[selectedPhase]}
		<!-- Ronda K.O. que la FCB encara no ha llistat, després d'una altra ronda
		     K.O.: surt dels guanyadors d'aquella ronda, no del rànquing inicial. -->
		{@const prevKo = phase.kind === 'ko' && selectedPhase > 0 && phases[selectedPhase - 1].kind === 'ko' ? phases[selectedPhase - 1] : null}
		{#if phase.projected && prevKo}
			<div class="mb-3 flex items-start gap-2 rounded-lg border border-dashed border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 px-3 py-2 text-[11px] leading-snug text-amber-800 dark:text-amber-300">
				<span class="mt-0.5 shrink-0" aria-hidden="true">⚠</span>
				<span>Ronda <strong>projectada</strong>: la federació encara no l'ha publicada. Surt dels guanyadors de {prevKo.label.toLowerCase()} i, quan la federació la publiqui, aquí es veuran els emparellaments i els resultats reals.</span>
			</div>
		{:else if phase.projected}
			<div class="mb-3 flex items-start gap-2 rounded-lg border border-dashed border-amber-300 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/40 px-3 py-2 text-[11px] leading-snug text-amber-800 dark:text-amber-300">
				<span class="mt-0.5 shrink-0" aria-hidden="true">⚠</span>
				<span>Fase <strong>projectada</strong> des del rànquing inicial (sembra de l'Art. XVIII, amb els horaris oficials). La federació encara no l'ha publicada al seu web en directe; quan ho faci, aquí es veuran els grups i els resultats reals.</span>
			</div>
		{/if}
		{#if phase.kind === 'group'}
			{@const quals = phase.provisional_qualifiers
				.slice()
				.sort((a, b) => a.position_in_group - b.position_in_group || b.punts - a.punts || b.mitjana - a.mitjana || b.serie_major - a.serie_major || cmpSeries(a.series, b.series) || a.player_name.localeCompare(b.player_name))}
			{@const nSeconds = quals.filter((q) => q.position_in_group > 1).length}
			{@const phaseComplete = phase.groups.every(groupClosed)}
			<!-- Partides en joc d'aquesta ronda (marcador llegit de l'emissió de cada billar);
			     sense cap partida en joc a la ronda, el bloc no surt. -->
			{@const liveNow = liveScores
				.filter((sc) => phase.groups.some((g) => normGroup(g.label) === normGroup(sc.group_label)))
				.map((sc) => ({ sc, grp: sc.group_label || '—' }))}
			{#if liveNow.length}
				<div class="mb-3 rounded-xl bg-red-50 p-3 ring-1 ring-red-200 dark:bg-red-950/40 dark:ring-red-900/50">
					<div class="mb-1.5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-red-700 dark:text-red-400">
						<span class="relative inline-flex h-1.5 w-1.5" aria-hidden="true"><span class="absolute inline-flex h-full w-full rounded-full bg-red-500 opacity-75 motion-safe:animate-ping"></span><span class="relative inline-flex h-1.5 w-1.5 rounded-full bg-red-500"></span></span>
						En joc ara ({liveNow.length})
					</div>
					<ul class="space-y-1">
						{#each liveNow as { sc, grp } (sc.video_id)}
							{@const aW = (sc.car_a ?? 0) > (sc.car_b ?? 0)}
							{@const bW = (sc.car_b ?? 0) > (sc.car_a ?? 0)}
							{@const warm = sc.car_a == null && sc.car_b == null}
							<li class="flex items-center gap-2 text-xs">
								<span class="w-6 shrink-0 rounded bg-white/70 text-center font-mono text-2xs text-slate-500 dark:bg-slate-800 dark:text-slate-400">{grp.replace('Grup ', '')}</span>
								{@render playerShort(sc.player_a ?? '—', 'min-w-0 flex-1 truncate font-bold ' + (aW ? 'text-emerald-600 dark:text-emerald-400' : bW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
								{#if warm}<span class="shrink-0 rounded bg-amber-100 px-1.5 text-2xs font-semibold uppercase text-amber-700 dark:bg-amber-900/50 dark:text-amber-300">escalfament</span>{:else}<span class="shrink-0 font-mono font-bold text-slate-700 dark:text-slate-200">{sc.car_a}–{sc.car_b}</span>{/if}
								{@render playerShort(sc.player_b ?? '—', 'min-w-0 flex-1 truncate text-right font-bold ' + (bW ? 'text-emerald-600 dark:text-emerald-400' : aW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
								{#if sc.entrades}<span class="shrink-0 font-mono text-2xs text-slate-500 dark:text-slate-400">{sc.entrades}e</span>{/if}
								<a href="https://www.youtube.com/watch?v={sc.video_id}" target="_blank" rel="noopener" title="Veure a YouTube" class="shrink-0 text-red-600 hover:opacity-80 dark:text-red-400"><svg viewBox="0 0 24 24" class="h-4 w-4" fill="currentColor" aria-hidden="true"><path d="M23.5 6.2a3 3 0 0 0-2.11-2.12C21.5 3.55 12 3.55 12 3.55s-9.5 0-11.39.53A3 3 0 0 0 .5 6.2 31.4 31.4 0 0 0 0 12a31.4 31.4 0 0 0 .5 5.8 3 3 0 0 0 2.11 2.12C4.5 20.45 12 20.45 12 20.45s9.5 0 11.39-.53A3 3 0 0 0 23.5 17.8 31.4 31.4 0 0 0 24 12a31.4 31.4 0 0 0-.5-5.8zM9.55 15.57V8.43L15.82 12z"/></svg></a>
							</li>
						{/each}
					</ul>
					<p class="mt-1.5 text-2xs leading-tight text-red-700/70 dark:text-red-400/70">Lectura automàtica del marcador (OCR): pot portar un cert retard i tenir errors puntuals respecte al resultat real.</p>
				</div>
			{/if}
			{#if quals.length}
				<div class="mb-3 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 p-3 ring-1 ring-emerald-200 dark:ring-emerald-900/50">
					<div class="mb-1.5 flex items-center gap-2">
						<span class="text-xs font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
							Classificats per a la següent ronda ({quals.length}){#if nSeconds} · 1rs + {nSeconds} {nSeconds === 1 ? 'millor 2n' : 'millors 2ns'}{/if}
						</span>
						{#if !phaseComplete}
							<span class="shrink-0 rounded bg-amber-100 dark:bg-amber-900/40 px-1.5 py-0.5 text-2xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">Provisional</span>
						{/if}
					</div>
					<!-- Capçalera de columnes (només PC/tablet) -->
					<div class="hidden items-center gap-2 border-b border-emerald-200/70 dark:border-emerald-900/50 px-1 pb-1 text-2xs font-semibold uppercase tracking-wider text-emerald-700/70 dark:text-emerald-300 md:flex">
						<span class="w-4 text-right">#</span>
						<span class="w-6">Gr</span>
						<span class="flex-1">Jugador</span>
						<span class="w-8 text-right">PJ</span>
						<span class="w-8 text-right">Pts</span>
						<span class="w-12 text-right">C</span>
						<span class="w-12 text-right">E</span>
						<span class="w-14 text-right">Mitjana</span><span class="w-10 text-right" title="Sèrie major (desempat a igualtat de mitjana)">SM</span>
					</div>
					<ol class="space-y-0.5">
						{#each quals as q, i}
							{@const grp = phase.groups.find((gg) => gg.label === q.group_label)}
							{@const sure = q.position_in_group > 1 ? phaseComplete : !!grp && groupClosed(grp)}
							<li class="flex items-center gap-2 text-sm {q.position_in_group > 1 ? '-mx-1 rounded bg-amber-50/70 dark:bg-amber-950/40 px-1' : ''}">
								<span class="w-4 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400">{i + 1}</span>
								<span class="w-6 shrink-0 rounded bg-white/70 dark:bg-slate-900/70 text-center font-mono text-2xs text-slate-500 dark:text-slate-400">{q.group_label.replace('Grup ', '')}</span>
								<span class="flex min-w-0 flex-1 items-center gap-1">
									{@render player(q.player_name, 'truncate ' + (sure ? 'font-bold' : ''))}
									{#if q.position_in_group > 1}<span class="shrink-0 rounded bg-amber-100 dark:bg-amber-900/40 px-1 text-2xs font-semibold uppercase text-amber-700 dark:text-amber-300" title="Millor 2n: classificat per omplir la següent ronda">2n</span>{/if}{#if sure}<span class="shrink-0 text-emerald-600 dark:text-emerald-400" title={q.position_in_group > 1 ? 'Classificat com a millor 2n' : 'Classificació assegurada (grup acabat)'}>✓</span>{/if}
								</span>
								<!-- Estadístiques completes: només PC/tablet -->
								<span class="hidden w-8 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 md:inline">{q.pj ?? 0}</span>
								<span class="w-8 shrink-0 text-right font-mono text-[11px] font-semibold text-slate-700 dark:text-slate-200">{q.punts}</span>
								<span class="hidden w-12 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 md:inline">{q.caramboles ?? 0}</span>
								<span class="hidden w-12 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 md:inline">{q.entrades ?? 0}</span>
								<span class="w-14 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400">{q.mitjana.toFixed(3)}</span><span class="hidden w-10 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 md:inline" title="Sèrie major">{q.serie_major ?? 0}</span>
							</li>
						{/each}
					</ol>
					<p class="mt-1.5 text-2xs text-slate-500 dark:text-slate-400">Tots els 1rs de grup + els millors 2ns que calguin per omplir la següent ronda. ✓ = plaça assegurada. 2n = millor segon. SM = sèrie major (desempat a igualtat de mitjana).</p>
				</div>
			{/if}
			<div class="grid gap-2.5 sm:grid-cols-2">
				{#each phase.groups as g (g.label)}
					{@const done = groupClosed(g)}
					{@const played = g.matches.filter((m) => m.is_played)}
					<div class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 {liveForGroup(g.label).length ? 'ring-red-200 dark:ring-red-900/50' : done ? 'ring-emerald-200 dark:ring-emerald-900/50' : 'ring-slate-200 dark:ring-slate-800'}">
						<div class="flex items-center justify-between gap-2 px-3 py-1.5 {done ? 'bg-emerald-50 dark:bg-emerald-950/40' : 'bg-slate-50 dark:bg-slate-800/50'}">
							<span class="text-sm font-semibold">{g.label}</span>
							<span class="text-[11px] {done ? 'text-emerald-700 dark:text-emerald-300' : 'text-amber-700 dark:text-amber-300'}">{g.n_matches_played}/{done ? g.n_matches_played : g.n_matches_total}</span>
						</div>
						{#if g.schedule}
							<div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-3 pt-1 text-2xs text-slate-500 dark:text-slate-400">
								{#if g.schedule.date}<span class="font-semibold">{fmtGroupDay(g.schedule.date)}</span>{/if}
								{#if g.schedule.billar}<span class="rounded bg-slate-100 dark:bg-slate-800 px-1 font-medium">Billar {g.schedule.billar}</span>{/if}
								{#each g.schedule.matches as m}
									<span class="tabular-nums"><span class="text-slate-500 dark:text-slate-400">{matchTypeLabel(m.type)}</span> {m.time}</span>
								{/each}
							</div>
						{:else if g.venue}<div class="px-3 pt-1 text-2xs text-slate-500 dark:text-slate-400">{g.venue}</div>{/if}
						{#if g.taula_corregida}
							<p class="px-3 pt-1 text-2xs text-amber-700 dark:text-amber-300">
								Taula calculada amb els marcadors: la de la federació no hi quadra.
							</p>
						{/if}
						{#if g.standings.length}
							<ol class="px-2 py-1">
								{#each g.standings as s, idx}
									{@const pos = provPos(phase, g.label, s.player_name)}
									<li class="flex items-center gap-2 rounded px-1 py-1 {pos === 1 ? 'bg-emerald-50 dark:bg-emerald-950/40' : pos >= 2 ? 'bg-amber-50/60 dark:bg-amber-950/40' : ''}">
										<span class="w-4 text-center text-xs font-mono {pos === 1 ? 'text-emerald-600 dark:text-emerald-400' : pos >= 2 ? 'text-amber-600 dark:text-amber-400' : 'text-slate-500 dark:text-slate-400'}">{pos === 1 ? '▸' : idx + 1}</span>
										<span class="flex min-w-0 flex-1 items-center gap-1">
											{@render player(s.player_name, 'truncate text-sm' + (s.incoming ? ' text-sky-700 dark:text-sky-300' : ''))}
											{#if s.incoming}<span class="shrink-0 rounded bg-sky-100 dark:bg-sky-900/40 px-1 text-2xs font-semibold uppercase tracking-wider text-sky-700 dark:text-sky-300" title="{s.seed_rank ? s.seed_rank + 'è ' : ''}classificat de la ronda anterior{s.from_group ? ' (de ' + s.from_group.replace('Grup ', '') + ')' : ''}: la FCB encara no l'ha col·locat oficialment">▸ {s.seed_rank ? s.seed_rank + 'è cl.' : 'class.'}</span>{/if}
										</span>
										<span class="shrink-0 font-mono text-[11px] text-slate-500 dark:text-slate-400">{s.mitjana.toFixed(3)}</span>
										<span class="w-5 shrink-0 text-right font-mono text-sm font-semibold">{s.punts}</span>
									</li>
								{/each}
							</ol>
							{#if g.standings.some((s) => s.incoming)}
								<p class="px-3 pb-2 text-2xs leading-tight text-slate-500 dark:text-slate-400">
									▸ = classificat de la ronda anterior que la FCB encara no ha col·locat oficialment.
								</p>
							{/if}
						{:else}
							<p class="px-3 py-2 text-xs text-slate-500 dark:text-slate-400">Sense classificació encara.</p>
						{/if}
						{#if liveForGroup(g.label).length}
								<div class="border-t border-red-100 dark:border-red-900/50 px-3 py-2">
									<div class="mb-1 flex items-center gap-1 text-2xs font-semibold uppercase tracking-wide text-red-600 dark:text-red-400">
										<span class="relative inline-flex h-1.5 w-1.5" aria-hidden="true">
											<span class="absolute inline-flex h-full w-full rounded-full bg-red-500 opacity-75 motion-safe:animate-ping"></span>
											<span class="relative inline-flex h-1.5 w-1.5 rounded-full bg-red-500"></span>
										</span>
										En joc ara
									</div>
									<ul class="space-y-1.5">
										{#each liveForGroup(g.label) as sc (sc.video_id)}
											{@const aW = (sc.car_a ?? 0) > (sc.car_b ?? 0)}
											{@const bW = (sc.car_b ?? 0) > (sc.car_a ?? 0)}
											<li>
												<div class="flex items-center justify-between gap-2 text-xs">
													{@render playerShort(sc.player_a ?? '—', 'min-w-0 flex-1 truncate font-bold ' + (aW ? 'text-emerald-600 dark:text-emerald-400' : bW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
													<span class="shrink-0 font-mono font-bold text-slate-700 dark:text-slate-200">{sc.car_a}–{sc.car_b}</span>
													{@render playerShort(sc.player_b ?? '—', 'min-w-0 flex-1 truncate text-right font-bold ' + (bW ? 'text-emerald-600 dark:text-emerald-400' : aW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
												</div>
												<div class="mt-0.5 flex items-center justify-center gap-2 text-2xs text-slate-500 dark:text-slate-400">
													{#if sc.entrades}<span>{sc.entrades} ent.</span>{/if}
													<a href="https://www.youtube.com/watch?v={sc.video_id}" target="_blank" rel="noopener" title="Veure a YouTube" class="inline-flex items-center gap-0.5 font-semibold text-red-600 hover:underline active:underline dark:text-red-400">
														<svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="currentColor" aria-hidden="true"><path d="M23.5 6.2a3 3 0 0 0-2.11-2.12C21.5 3.55 12 3.55 12 3.55s-9.5 0-11.39.53A3 3 0 0 0 .5 6.2 31.4 31.4 0 0 0 0 12a31.4 31.4 0 0 0 .5 5.8 3 3 0 0 0 2.11 2.12C4.5 20.45 12 20.45 12 20.45s9.5 0 11.39-.53A3 3 0 0 0 23.5 17.8 31.4 31.4 0 0 0 24 12a31.4 31.4 0 0 0-.5-5.8zM9.55 15.57V8.43L15.82 12z"/></svg>
														vídeo
													</a>
												</div>
											</li>
										{/each}
									</ul>
								</div>
							{/if}
							{#if played.length}
							<div class="border-t border-slate-100 dark:border-slate-800 px-3 py-2">
								<div class="mb-1 text-2xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
									Partides disputades
								</div>
								<ul class="space-y-1.5">
									{#each played as m}
										{@const aWin = m.caramboles_a > m.caramboles_b}
										{@const bWin = m.caramboles_b > m.caramboles_a}
										<li>
											<div class="flex items-center justify-between gap-2 text-xs">
												{@render playerPartida(m.player_a, m.caramboles_a, m.entrades, 'min-w-0 flex-1 truncate font-bold ' + (aWin ? 'text-emerald-600 dark:text-emerald-400' : bWin ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
												<span class="shrink-0 font-mono font-bold text-slate-700 dark:text-slate-200">{m.caramboles_a}–{m.caramboles_b}</span>
												{@render playerPartida(m.player_b, m.caramboles_b, m.entrades, 'min-w-0 flex-1 truncate text-right font-bold ' + (bWin ? 'text-emerald-600 dark:text-emerald-400' : aWin ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
											</div>
											{#if m.entrades}<div class="text-center text-2xs text-slate-500 dark:text-slate-400">{m.entrades} ent.</div>{/if}
										</li>
									{/each}
								</ul>
							</div>
						{/if}
					</div>
				{/each}
			</div>
		{:else}
			<!-- Fase KO: classificats per a la SEGÜENT ronda + emparellaments.
			     Cada fase mostra qui n'ha sortit classificat, igual que les fases de
			     grups: els guanyadors d'aquesta ronda són el pool sembrat de la
			     següent, o sigui `provisional_players` de la fase de després. -->
			{@const official = phase.ko_matches}
			{@const calc = phase.provisional_matches ?? []}
			<!-- La mitjana de cada jugador a la fase anterior: és la que el sembra a
			     aquesta ronda (`provisional_players`). Els reservats no en tenen. -->
			{@const prevMitj = new Map((phase.provisional_players ?? []).filter((p) => p.mitjana).map((p) => [p.name, p.mitjana]))}
			{@const prevLabel = selectedPhase > 0 ? phases[selectedPhase - 1].label : ''}
			{@const next = selectedPhase != null ? phases[selectedPhase + 1] : undefined}
			{@const seeds = next?.provisional_players ?? []}
			<!-- Cada partida de la ronda dóna un classificat: el total esperat són
			     els emparellaments, oficials i calculats. -->
			{@const esperats = official.length + calc.length}
			<!-- Partides en joc d'aquesta ronda (marcador llegit de l'emissió de cada
			     billar), casades pels dos noms: les K.O. no tenen grup. -->
			{@const parellesKo = new Set([...official, ...calc].map((m) => [canonName(m.player_a), canonName(m.player_b)].sort().join('|')))}
			{@const liveKo = liveScores.filter((sc) => parellesKo.has([canonName(sc.player_a), canonName(sc.player_b)].sort().join('|')))}
			{#if liveKo.length}
				<div class="mb-3 rounded-xl bg-red-50 p-3 ring-1 ring-red-200 dark:bg-red-950/40 dark:ring-red-900/50">
					<div class="mb-1.5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-red-700 dark:text-red-400">
						<span class="relative inline-flex h-1.5 w-1.5" aria-hidden="true"><span class="absolute inline-flex h-full w-full rounded-full bg-red-500 opacity-75 motion-safe:animate-ping"></span><span class="relative inline-flex h-1.5 w-1.5 rounded-full bg-red-500"></span></span>
						En joc ara ({liveKo.length})
					</div>
					<ul class="space-y-1">
						{#each liveKo as sc (sc.video_id)}
							{@const aW = (sc.car_a ?? 0) > (sc.car_b ?? 0)}
							{@const bW = (sc.car_b ?? 0) > (sc.car_a ?? 0)}
							{@const warm = sc.car_a == null && sc.car_b == null}
							<li class="flex items-center gap-2 text-xs">
								{@render playerShort(sc.player_a ?? '—', 'min-w-0 flex-1 truncate font-bold ' + (aW ? 'text-emerald-600 dark:text-emerald-400' : bW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
								{#if warm}<span class="shrink-0 rounded bg-amber-100 px-1.5 text-2xs font-semibold uppercase text-amber-700 dark:bg-amber-900/50 dark:text-amber-300">escalfament</span>{:else}<span class="shrink-0 font-mono font-bold text-slate-700 dark:text-slate-200">{sc.car_a}–{sc.car_b}</span>{/if}
								{@render playerShort(sc.player_b ?? '—', 'min-w-0 flex-1 truncate text-right font-bold ' + (bW ? 'text-emerald-600 dark:text-emerald-400' : aW ? 'text-red-600 dark:text-red-400' : 'text-slate-900 dark:text-slate-100'))}
								{#if sc.entrades}<span class="shrink-0 font-mono text-2xs text-slate-500 dark:text-slate-400">{sc.entrades}e</span>{/if}
								<a href="https://www.youtube.com/watch?v={sc.video_id}" target="_blank" rel="noopener" title="Veure a YouTube" class="shrink-0 text-red-600 hover:opacity-80 dark:text-red-400"><svg viewBox="0 0 24 24" class="h-4 w-4" fill="currentColor" aria-hidden="true"><path d="M23.5 6.2a3 3 0 0 0-2.11-2.12C21.5 3.55 12 3.55 12 3.55s-9.5 0-11.39.53A3 3 0 0 0 .5 6.2 31.4 31.4 0 0 0 0 12a31.4 31.4 0 0 0 .5 5.8 3 3 0 0 0 2.11 2.12C4.5 20.45 12 20.45 12 20.45s9.5 0 11.39-.53A3 3 0 0 0 23.5 17.8 31.4 31.4 0 0 0 24 12a31.4 31.4 0 0 0-.5-5.8zM9.55 15.57V8.43L15.82 12z"/></svg></a>
							</li>
						{/each}
					</ul>
					<p class="mt-1.5 text-2xs leading-tight text-red-700/70 dark:text-red-400/70">Lectura automàtica del marcador (OCR): pot portar un cert retard i tenir errors puntuals respecte al resultat real.</p>
				</div>
			{/if}
			{#if seeds.length}
				<div class="mb-3 rounded-xl bg-sky-50 dark:bg-sky-950/40 p-3 ring-1 ring-sky-200 dark:ring-sky-900/50">
					<div class="mb-1.5 flex items-center gap-2">
						<span class="text-xs font-semibold uppercase tracking-wide text-sky-700 dark:text-sky-300">Classificats per a la següent ronda ({seeds.length}{#if esperats > seeds.length}/{esperats}{/if})</span>
						{#if (next?.ko_matches?.length ?? 0) === 0}<span class="shrink-0 rounded bg-amber-100 dark:bg-amber-900/40 px-1.5 py-0.5 text-2xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">Provisional</span>{/if}
					</div>
					<ol class="space-y-0.5">
						{#each seeds as s, i}
							<li class="flex items-center gap-2 text-sm">
								<span class="w-4 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400">{i + 1}</span>
								<span class="flex min-w-0 flex-1 items-center gap-1">
									{@render player(s.name, 'truncate')}
									{#if s.source === 'reservat'}<span class="shrink-0 rounded bg-violet-100 dark:bg-violet-900/40 px-1 text-2xs font-semibold uppercase text-violet-700 dark:text-violet-300" title="Cap de sèrie reservat (no juga la prèvia)">res</span>{/if}
									{#if s.source === 'walkover'}<span class="shrink-0 rounded bg-slate-200 dark:bg-slate-700 px-1 text-2xs font-semibold uppercase text-slate-600 dark:text-slate-300" title="Ha passat per incompareixença del rival: sense mitjana, manté la posició que tenia a la ronda anterior">w.o.</span>{/if}
								</span>
								{#if s.serie_major}<span class="hidden w-10 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 sm:inline" title="Sèrie major">{s.serie_major}</span>{/if}
								<span class="w-14 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400" title="Mitjana amb què entra a la ronda següent">{s.mitjana ? s.mitjana.toFixed(3) : '—'}</span>
							</li>
						{/each}
					</ol>
					<p class="mt-1.5 text-2xs leading-tight text-slate-500 dark:text-slate-400">Ordre per la mitjana d'<strong>aquesta</strong> ronda (sèrie major com a desempat). Fixa l'aparellament 1-N de <strong>{next?.label?.toLowerCase() ?? 'la ronda següent'}</strong>. <em>res</em> = cap de sèrie reservat (no juga la prèvia). <em>w.o.</em> = ha passat per incompareixença del rival: sense mitjana, manté la posició de la ronda anterior.</p>
				</div>
			{/if}

			{#if official.length === 0 && calc.length === 0}
				<p class="py-4 text-center text-sm text-slate-500 dark:text-slate-400">Encara no hi ha emparellaments d'aquesta ronda.</p>
			{:else}
				{#if prevKo}
					<p class="mb-1.5 text-2xs text-sky-600 dark:text-sky-400">Guanyadors de {prevKo.label.toLowerCase()}, ordenats per la mitjana que hi han fet (la del costat del nom és la general del rànquing): el 1r contra l'últim, el 2n contra el penúltim…{#if calc.some((m) => !m.player_a || !m.player_b)} Mentre {prevKo.label.toLowerCase()} es juguin, els llocs que falten surten «per decidir» i l'ordre pot canviar.{/if}</p>
				{:else if calc.some((m) => !m.player_a || !m.player_b)}
					<!-- Ronda que la FCB encara no ha llistat, amb la d'abans a mitges: els
					     llocs que falten surten «per decidir» (vegeu _projecta_rondes_ko). -->
					<p class="mb-1.5 text-2xs text-sky-600 dark:text-sky-400">Calculats amb els classificats que ja se saben, ordenats per la mitjana de la ronda anterior: el 1r contra l'últim, el 2n contra el penúltim… Canvien a mesura que s'acaben partides.</p>
				{:else if calc.length && phase.projected}
					<p class="mb-1.5 text-2xs text-sky-600 dark:text-sky-400">Calculats amb els classificats provisionals de la prèvia, en ordre de classificació. Canvien mentre la prèvia es jugui.</p>
				{:else if calc.length}
					<p class="mb-1.5 text-2xs text-sky-600 dark:text-sky-400">{official.length ? 'Oficials + calculats (mentre la federació no publiqui la resta).' : 'Emparellaments calculats: la federació encara no els ha publicat.'}</p>
				{/if}
				<ul class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
					<!-- A la fase projectada, els setzens amb classificat van primer: els
					     que encara diuen «Guanyador kè de Prèvies» són els darrers llocs. -->
					{#if phase.projected}
						{#each calc as m}{@render koMatch(m, true, prevMitj, prevLabel)}{/each}
						{#each official as m}{@render koMatch(m, false, prevMitj, prevLabel)}{/each}
					{:else}
						{#each official as m}{@render koMatch(m, false, prevMitj, prevLabel)}{/each}
						{#each calc as m}{@render koMatch(m, true, prevMitj, prevLabel)}{/each}
					{/if}
				</ul>
			{/if}
		{/if}
	{/if}

{/if}

{#snippet rankingView()}
	<div class="rounded-xl bg-white dark:bg-slate-900 p-3 ring-1 ring-slate-200 dark:ring-slate-800">
		<div class="mb-2">
			<h2 class="text-sm font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200">Rànquing inicial</h2>
			<p class="mt-0.5 text-2xs leading-tight text-slate-500 dark:text-slate-400">L'ordre de sembra que publica la federació: decideix a quina fase entra cadascú i a quin grup cau. {rankingInicial.length} inscrits.</p>
		</div>
		<div class="space-y-3">
			{#each rankingTrams as tram (tram.fase + tram.rows[0].posicio)}
				{@const lo = tram.rows[0].posicio}
				{@const hi = tram.rows[tram.rows.length - 1].posicio}
				<div>
					<h3 class="mb-1 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300">
						<span>{tram.fase === 'Fase Final' ? 'Directes a la fase final' : `Entren a ${tram.fase.toLowerCase()}`}</span>
						<span class="font-mono font-normal text-slate-500 dark:text-slate-400">{lo}–{hi}</span>
					</h3>
					<ol class="space-y-0.5">
						{#each tram.rows as r (r.posicio)}
							<li class="flex items-center gap-2 text-sm">
								<span class="w-8 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400">{r.posicio}</span>
								<span class="flex min-w-0 flex-1 flex-col leading-tight sm:flex-row sm:items-baseline sm:gap-2">
									{@render player(r.player_name, 'truncate')}
									<span class="truncate text-2xs text-slate-500 dark:text-slate-400">{r.club}</span>
								</span>
								<span class="hidden w-20 shrink-0 text-right text-2xs text-slate-500 dark:text-slate-400 sm:inline" title="Posició al rànquing català d'opens">{r.ranking_position ? `${r.ranking_position}è opens` : r.ranquing_estat}</span>
								<span class="hidden w-10 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 sm:inline" title="Punts del rànquing d'opens">{r.punts ?? ''}</span>
								<span class="w-12 shrink-0 text-right font-mono text-[11px] font-semibold text-slate-700 dark:text-slate-200" title="Mitjana">{r.mitjana ? r.mitjana.toFixed(3) : '—'}</span>
							</li>
						{/each}
					</ol>
				</div>
			{/each}
		</div>
		<p class="mt-2 text-2xs leading-tight text-slate-500 dark:text-slate-400">Columnes: número de sembra, jugador i club, posició al rànquing d'opens (o «Definitiva» / «Provisional» si no hi és), punts d'opens i mitjana.</p>
	</div>
{/snippet}

{#snippet classifView()}
	{#if is3b && payload}
		<div class="mb-2 inline-flex rounded-lg bg-slate-100 dark:bg-slate-800 p-0.5 text-sm" role="group" aria-label="Classificació de">
			<button
				type="button"
				onclick={() => (classifClubs = false)}
				aria-pressed={!classifClubs}
				class="min-h-11 rounded-md px-3 py-1 font-medium {!classifClubs ? 'bg-white dark:bg-slate-700 shadow-sm' : 'text-slate-500 dark:text-slate-400'}"
				>Jugadors</button
			>
			<button
				type="button"
				onclick={() => (classifClubs = true)}
				aria-pressed={classifClubs}
				class="min-h-11 rounded-md px-3 py-1 font-medium {classifClubs ? 'bg-white dark:bg-slate-700 shadow-sm' : 'text-slate-500 dark:text-slate-400'}"
				>Clubs</button
			>
		</div>
	{/if}
	{#if classifClubs && is3b && payload}
		<section class="rounded-xl bg-white dark:bg-slate-900 p-3 ring-1 ring-slate-200 dark:ring-slate-800">
			<h2 class="mb-1 text-sm font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200">Classificació provisional de clubs</h2>
			<ClubsOpens opens={[{ open_id: payload.division_id, nom: payload.name, en_joc: true, inscrits: inscritsDelDirecte(payload) }]} />
		</section>
	{:else}
	<div class="rounded-xl bg-white dark:bg-slate-900 p-3 ring-1 ring-slate-200 dark:ring-slate-800">
		<div class="mb-2">
			<h2 class="text-sm font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200">Classificació provisional</h2>
			{#if koJugat}
				<p class="mt-0.5 text-2xs leading-tight text-slate-500 dark:text-slate-400">A dalt, els jugadors encara EN JOC; a sota, els eliminats per la ronda on cauen. Dins de cada ronda del quadre, ordenats per la mitjana feta en aquella ronda i, a igualtat, per la tacada (t). Tot és provisional (*) fins a la classificació definitiva.</p>
			{:else}
				<p class="mt-0.5 text-2xs leading-tight text-slate-500 dark:text-slate-400">A dalt, els jugadors encara EN JOC: primer els caps de sèrie (reservats) pel rànquing d'opens, després els classificats de la prèvia per ordre de classificació. A sota, els ja eliminats per la ronda on cauen. Tot és provisional (*) fins a la classificació definitiva.</p>
			{/if}
		</div>
		{#if is3b && rankSeqs.length}
			<div class="mb-2 flex flex-wrap items-center gap-2 text-[11px]">
				<label for="prize-seq" class="font-medium text-slate-600 dark:text-slate-300">Rànquing premis:</label>
				<select
					id="prize-seq"
					class="rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-2 py-1 text-[11px]"
					bind:value={selectedSeq}
					onchange={() => { if (selectedSeq != null) onSelectSeq(selectedSeq); }}
				>
					{#each rankSeqs as s, i (s.num_seq)}
						<option value={s.num_seq}>{seqLabel(s)}{i === 0 ? ' · darrer' : ''}</option>
					{/each}
				</select>
				<span class="text-slate-500 dark:text-slate-400">premis per banda recalculats al navegador segons el rànquing de la convocatòria</span>
			</div>
		{/if}
		<div class="space-y-3">
			{#each classByRound as tier (tier.round)}
				{@const alive = tier.round === 'EN JOC'}
				{@const lo = tier.rows[0].position}
				{@const hi = tier.rows[tier.rows.length - 1].position}
				<div>
					<div class="mb-1 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-wider {alive ? 'text-emerald-600 dark:text-emerald-400' : 'text-slate-500 dark:text-slate-400'}">
						<span>{alive ? 'Encara en competició' : tier.round}</span>
						<span class="font-mono font-normal text-slate-500 dark:text-slate-400">llocs {lo === hi ? lo : `${lo}–${hi}`}</span>
						{#if alive}<span class="rounded bg-amber-100 dark:bg-amber-900/40 px-1 text-2xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-300">provisional</span>{/if}
					</div>
					<ol class="space-y-0.5">
						{#each tier.rows as r (r.player_name)}
							{@const ec = effClass(r)}
							{@const deRonda = perRonda(tier.round) && r.mitjana_ronda != null}
							<li class="flex items-center gap-2 text-sm">
								<span class="w-8 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400">{r.position}{#if r.is_provisional_position}<span class="text-amber-500 dark:text-amber-400" title="Posició provisional">*</span>{/if}</span>
								<span class="flex min-w-0 flex-1 items-baseline gap-1 truncate">
									<!-- Sense la mitjana del rànquing al costat del nom: la de la columna
									     és la de l'open, i dos números sense etiqueta es confonien. -->
									{@render playerNom(r.player_name, (!alive && r.position <= 8 ? 'font-semibold ' : '') + 'truncate')}
									{#if ec.rank3b}<span class="shrink-0 font-mono text-2xs text-slate-500 dark:text-slate-400" title="Posició al rànquing de 3 bandes">({ec.rank3b})</span>{/if}
								</span>
								{#if ec.prize}<span class="shrink-0 rounded bg-violet-100 dark:bg-violet-900/40 px-1 text-2xs font-semibold uppercase text-violet-700 dark:text-violet-300" title="Premi especial (opens 3 bandes): millor classificat de la seva banda del rànquing">{ec.prize}</span>{/if}
								{#if !alive && r.position <= 8}<span class="shrink-0 rounded bg-yellow-100 dark:bg-yellow-900/40 px-1 text-2xs font-semibold uppercase text-yellow-700 dark:text-yellow-300" title="Premi: {r.position === 1 ? '1r' : r.position === 2 ? '2n' : r.position <= 4 ? '3r-4t' : '5è-8è'} classificat">premi</span>{/if}
								{#if deRonda}
								<span
									class="shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400"
									title="Mitjana i tacada a la ronda: són les que ordenen. Mitjana de l'open: {r.mitjana ? r.mitjana.toFixed(3) : '—'}"
								>{r.mitjana_ronda ? r.mitjana_ronda.toFixed(3) : '—'}<span class="ml-1 text-2xs">t{r.serie_ronda ?? 0}</span></span>
								{:else}
								<span
								class="w-12 shrink-0 text-right font-mono text-[11px] text-slate-500 dark:text-slate-400 sm:w-14"
								title={r.entrades
									? `Mitjana de l'open: ${r.caramboles} caramboles en ${r.entrades} entrades · ${r.partides} ${r.partides === 1 ? 'partida' : 'partides'}`
									: "Mitjana de l'open"}
							>{r.mitjana ? r.mitjana.toFixed(3) : '—'}</span>
								{/if}
							{#if r.partides}
								<span class="hidden w-7 shrink-0 text-right font-mono text-2xs text-slate-500 dark:text-slate-400 sm:inline" title="Partides jugades a l'open">{r.partides}pj</span>
							{/if}
								<span class="w-10 shrink-0 text-right font-mono text-[11px] font-semibold text-slate-700 dark:text-slate-200" title={alive ? 'Punts pendents: encara en competició' : 'Punts de rànquing segons el lloc (reglament dels opens)'}>{alive ? '—' : r.open_points}</span>
							</li>
						{/each}
					</ol>
				</div>
			{/each}
		</div>
		<p class="mt-2 text-2xs leading-tight text-slate-500 dark:text-slate-400"><span class="text-amber-500 dark:text-amber-400">*</span> provisional · (n) = rànquing 3B · <span class="text-violet-600 dark:text-violet-300">premi</span> per posició (1-8) o per banda de rànquing. Punts segons el reglament. La mitjana és la de <strong>tot l'open</strong> (totes les partides jugades) i <em>pj</em> les partides.</p>
	</div>
	{/if}
{/snippet}
