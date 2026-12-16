<script lang="ts">
	import AvisError from '$lib/components/AvisError.svelte';
	import ClubsOpens from '$lib/components/ClubsOpens.svelte';
	import FasesOpen from '$lib/components/FasesOpen.svelte';
	import {
		clauJugador,
		construeix,
		esGrupReal,
		faseJugada,
		type OpenGrupFila,
		type Reproduccio
	} from '$lib/reproduccio';
	import { esOpen3B, puntsOpen } from '$lib/clubsOpens';
	import { mitjana3 } from '$lib/formats';
	import { page } from '$app/stores';
	import {
		db,
		type Open,
		type OpenClassification,
		type OpenFase,
		type OpenFaseRanquing
	} from '$lib/db';

	const openId = $derived(Number($page.params.open_id));
	let open = $state<Open | null>(null);
	let rows = $state<OpenClassification[]>([]);
	let partides = $state<any[]>([]);
	let fases = $state<OpenFase[]>([]);
	let ranquing = $state<OpenFaseRanquing[]>([]);
	let grups = $state.raw<OpenGrupFila[]>([]);
	let faseOberta = $state<number | null>(null);
	// Sense proxy: `construeix` i el component comparen partides per identitat.
	let rep = $state.raw<Reproduccio>({ fases: [], passos: [] });
	let idDe = $state.raw(new Map<string, string>());
	let expanded = $state<string | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let q = $state('');
	const filteredRows = $derived(
		q.trim() ? rows.filter((r) => norm(r.jugador).includes(norm(q.trim()))) : rows
	);

	$effect(() => {
		const id = openId;
		if (!Number.isNaN(id)) load(id);
	});

	async function load(id: number) {
		loading = true;
		error = null;
		expanded = null;
		try {
			const [{ data: o }, { data: cl, error: e }, op, { data: fs }, { data: rq }, { data: gr }] =
				await Promise.all([
					db.from('opens').select('*').eq('open_id', id).maybeSingle(),
					db.from('open_classifications').select('*').eq('open_id', id).order('posicio'),
					loadAllGames(id),
					db.from('open_fases').select('*').eq('open_id', id).order('ordre'),
					// El .range() és explícit perquè PostgREST talla a mil files en
					// silenci: una pre-prèvia de 2a divisió en porta 42, però un
					// campionat amb vuit divisions en pot portar moltes més.
					db
						.from('open_fase_ranquing')
						.select('*')
						.eq('open_id', id)
						.order('fase_id')
						.order('posicio')
						.range(0, 4999),
					db
						.from('open_grups')
						.select('fase_id,grup_nom,data,jugadors')
						.eq('open_id', id)
						.range(0, 4999)
				]);
			if (e) throw e;
			open = (o ?? null) as Open | null;
			rows = (cl ?? []) as OpenClassification[];
			partides = op;
			fases = (fs ?? []) as OpenFase[];
			ranquing = ((rq ?? []) as OpenFaseRanquing[]).filter((r) => esGrupReal(r.grup_nom));
			grups = (gr ?? []) as OpenGrupFila[];
			rep = construeix(fases, grups, op);
			const ids = new Map<string, string>();
			for (const r of [...rows, ...ranquing])
				if (r.jugador && r.player_fcb_id) ids.set(clauJugador(r.jugador), String(r.player_fcb_id));
			for (const g of grups)
				for (const j of g.jugadors ?? [])
					if (j.jugador && j.player_fcb_id) ids.set(clauJugador(j.jugador), String(j.player_fcb_id));
			idDe = ids;
			// S'obre l'última ronda amb rànquing, que és la que algú vol veure:
			// la que s'acaba de jugar i decideix qui passa.
			// Si la darrera ronda és sorteig pur, s'obre la darrera que ja té resultats.
			const jugades = fasesAmbRanquing.filter((f) =>
				faseJugada(ranquing.filter((r) => r.fase_id === f.fase_id))
			);
			faseOberta = (jugades.at(-1) ?? fasesAmbRanquing.at(-1))?.fase_id ?? null;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	}

	async function loadAllGames(id: number) {
		const pageSize = 1000;
		const result: any[] = [];
		for (let from = 0; ; from += pageSize) {
			const { data, error: gamesError } = await db
				.from('open_partides')
				.select('*')
				.eq('open_id', id)
				.order('fase_id')
				.order('ordre')
				.range(from, from + pageSize - 1);
			if (gamesError) throw gamesError;
			result.push(...(data ?? []));
			if (!data || data.length < pageSize) return result;
		}
	}

	function norm(s: string | null): string {
		return (s ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase().trim();
	}
	function gamesOf(nom: string) {
		const n = norm(nom);
		return partides
			.filter((p) => norm(p.jugador_local) === n || norm(p.jugador_visitant) === n)
			.map((p) => {
				const loc = norm(p.jugador_local) === n;
				return {
					opp: loc ? p.jugador_visitant : p.jugador_local,
					my: loc ? p.caramboles_local : p.caramboles_visitant,
					oppc: loc ? p.caramboles_visitant : p.caramboles_local,
					ent: p.entrades
				};
			});
	}
	function toggle(nom: string) {
		expanded = expanded === nom ? null : nom;
	}

	/** Les fases que tenen rànquing, de la primera a l'última. */
	const fasesAmbRanquing = $derived(
		fases.filter((f) => ranquing.some((r) => r.fase_id === f.fase_id))
	);
	const ranquingDeLaFase = $derived(ranquing.filter((r) => r.fase_id === faseOberta));
	/** Una ronda sortejada però sense cap partida jugada no té rànquing que ensenyar. */
	const faseSenseJugar = $derived(ranquingDeLaFase.length > 0 && !faseJugada(ranquingDeLaFase));
	const grupsSorteig = $derived(
		grups.filter((g) => g.fase_id === faseOberta && esGrupReal(g.grup_nom))
	);
	/** Quants grups té la fase oberta: serveix per dir quants primers, quants segons… */
	const grupsDeLaFase = $derived(
		new Set(ranquingDeLaFase.map((r) => r.grup_nom).filter(Boolean)).size
	);

	/**
	 * On es trenca la llista entre una posició de grup i la següent.
	 *
	 * És l'única cosa que fa llegible aquest rànquing: sense la ratlla, «tots els
	 * primers i després tots els segons» sembla una llista qualsevol de 33 noms.
	 * Amb ella es veu d'un cop on acaben els primers, que és el que la federació
	 * fa servir per repartir les places.
	 */
	function primerDelSeuLloc(r: OpenFaseRanquing, i: number): boolean {
		return i === 0 || ranquingDeLaFase[i - 1].posicio_grup !== r.posicio_grup;
	}
	// Pestanya subratllada, com a la resta de la web. Res de píndoles.
	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;
</script>

<a href="/opens" class="mb-2 inline-flex items-center gap-1 text-sm text-slate-500 dark:text-slate-400">
	<span aria-hidden="true">←</span> Opens
</a>

{#if error}
	<AvisError missatge="No s'ha pogut carregar l'open." detall={error} onretry={() => location.reload()} />
{:else}
	<h1 class="fcb-titol mb-1 text-2xl font-bold leading-tight">
		{open ? open.nom.replace(/\s*-\s*[ÚU]NICA\s*$/i, '').trim() : '…'}
	</h1>
	{#if partides.length}
		<p class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
			<a
				href="/opens/{openId}/reproduccio"
				class="inline-flex min-h-11 items-center rounded bg-sky-600 px-3 text-sm font-semibold text-white hover:bg-sky-700"
				>Reprodueix l'open</a
			>
			<span>Toca un jugador per veure el desglòs de partides.</span>
		</p>
	{/if}

	{#if !loading && fasesAmbRanquing.length}
		<section class="mb-4">
			<h2 class="mb-1 text-lg font-bold">Rondes</h2>
			<p class="mb-2 text-xs leading-snug text-slate-500 dark:text-slate-400">
				Els grups d'una ronda es juguen per separat i la federació no publica cap
				ordre entre ells. Aquí van ordenats com ella els ordena: primer la posició
				dins del grup, després els punts de la ronda, i a igualtat de tots dos la
				mitjana. Serveix per veure qui passa quan se n'emporten «els millors
				segons».
			</p>
			<div class="mb-2 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
				{#each fasesAmbRanquing as f (f.fase_id)}
					<button
						onclick={() => (faseOberta = f.fase_id)}
						aria-pressed={faseOberta === f.fase_id}
						class={pestanya(faseOberta === f.fase_id)}
					>
						{f.nom}
					</button>
				{/each}
			</div>
			{#if faseSenseJugar}
				<p class="rounded-xl bg-slate-50 px-3 py-3 text-sm text-slate-600 ring-1 ring-slate-200 dark:bg-slate-800/60 dark:text-slate-300 dark:ring-slate-700">
					Aquesta ronda encara no s'ha jugat: no hi ha cap partida amb resultat, així que no hi ha rànquing. Hi ha {ranquingDeLaFase.length} jugadors{grupsDeLaFase ? ` repartits en ${grupsDeLaFase} grups` : ''}.
				</p>
				{#if grupsSorteig.length}
					<ul class="mt-2 grid gap-x-4 sm:grid-cols-2">
						{#each grupsSorteig as g (g.grup_nom)}
							<li class="border-b border-slate-200 py-1.5 text-sm dark:border-slate-800">
								<span class="font-semibold">{g.grup_nom}</span>
								{#if g.data}<span class="text-xs text-slate-500 dark:text-slate-400"> · {g.data.slice(0, 10).split('-').reverse().join('/')}</span>{/if}
								<span class="block text-xs text-slate-600 dark:text-slate-300">{(g.jugadors ?? []).map((j) => j.jugador?.split(',')[0]).filter(Boolean).join(' · ')}</span>
							</li>
						{/each}
					</ul>
				{/if}
			{:else if ranquingDeLaFase.length}
				<div
					class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800"
				>
					<div
						class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400"
					>
						<span class="w-5 text-center">#</span>
						<span class="flex-1">Jugador</span>
						<span class="w-14 text-center">Grup</span>
						<span class="w-8 text-right">Pts</span>
						<span class="w-12 text-right">Mitj.</span>
					</div>
					<ul>
						{#each ranquingDeLaFase as r, i (r.jugador)}
							{#if primerDelSeuLloc(r, i) && i > 0}
								<li
									class="border-y border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/60 px-3 py-1 text-xs font-semibold text-slate-500 dark:text-slate-400"
								>
									{r.posicio_grup}a posició de grup
								</li>
							{/if}
							<li
								class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0"
							>
								<span class="w-5 shrink-0 text-center text-sm font-semibold tabular-nums text-slate-500 dark:text-slate-400">{r.posicio}</span>
								<div class="min-w-0 flex-1">
									{#if r.player_fcb_id}
										<a href="/jugador/{r.player_fcb_id}" class="block truncate text-sm font-medium leading-tight underline decoration-slate-300 dark:decoration-slate-600">{r.jugador}</a>
									{:else}
										<span class="block truncate text-sm font-medium leading-tight">{r.jugador}</span>
									{/if}
									{#if r.club}<span class="block truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</span>{/if}
								</div>
								<span class="w-14 shrink-0 text-center text-xs text-slate-500 dark:text-slate-400">{r.grup_nom ?? '—'}</span>
								<span class="w-8 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts ?? 0}</span>
								<span class="w-12 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{mitjana3(r.mitjana)}</span>
							</li>
						{/each}
					</ul>
				</div>
				<p class="mt-1 text-xs text-slate-500 dark:text-slate-400">
					{ranquingDeLaFase.length} jugadors en {grupsDeLaFase} grups. Qui no ha jugat cap
					partida hi surt sense mitjana.
				</p>
			{/if}
		</section>
	{/if}

	{#if loading}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
	{:else if rows.length === 0}
		<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">
			{rep.fases.length
				? 'La federació encara no ha publicat la classificació final. A sota hi ha com va cada fase.'
				: 'Sense classificació disponible.'}
		</p>
	{:else}
		<h2 class="mb-2 text-lg font-bold">Classificació</h2>
		{#if rows.length > 10}
			<input
				bind:value={q}
				inputmode="search"
				placeholder="Cerca jugador…"
				aria-label="Cerca jugador"
				class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2 px-3 text-sm shadow-sm"
			/>
		{/if}
		<div class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400">
				<span class="w-5 text-center">#</span>
				<span class="flex-1">Jugador</span>
				<span class="w-7 text-center">PJ</span>
				<span class="w-12 text-right">Mitj.</span>
				<span class="w-8 text-right">Pts</span>
			</div>
			<ul>
				{#each filteredRows as r (r.player_fcb_id)}
					<li class="border-b border-slate-100 dark:border-slate-800 last:border-0">
						<button onclick={() => toggle(r.jugador ?? '')} class="flex w-full items-center gap-2 px-3 py-2 text-left active:bg-slate-50 dark:active:bg-slate-800/50">
							<span class="w-5 shrink-0 text-center text-sm font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
							<div class="min-w-0 flex-1">
								<div class="truncate text-sm font-medium leading-tight">{r.jugador}</div>
								{#if r.club}<div class="truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</div>{/if}
							</div>
							<span class="w-7 shrink-0 text-center text-sm tabular-nums text-slate-500 dark:text-slate-400">{r.partides}</span>
							<span class="w-12 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{mitjana3(r.mitjana_general)}</span>
							<span class="w-8 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
						</button>
						{#if expanded === r.jugador}
							<div class="border-t border-slate-100 dark:border-slate-800 bg-slate-50/60 dark:bg-slate-800/60 px-3 py-2">
								{#each gamesOf(r.jugador ?? '') as g}
									<div class="flex items-center gap-2 py-0.5 text-xs">
										<span class="flex-1 truncate">vs {g.opp}</span>
										<span class="font-mono tabular-nums {g.my > g.oppc ? 'font-bold text-emerald-600 dark:text-emerald-400' : 'text-slate-500 dark:text-slate-400'}">{g.my}–{g.oppc}</span>
										<span class="w-12 text-right text-slate-500 dark:text-slate-400">{g.ent} ent</span>
									</div>
								{:else}
									<p class="py-1 text-xs text-slate-500 dark:text-slate-400">No hi ha partides desglossades disponibles per aquest jugador.</p>
								{/each}
								{#if r.player_fcb_id}
									<a href="/jugador/{r.player_fcb_id}" class="mt-1 inline-block text-xs text-slate-500 dark:text-slate-400 underline">Fitxa completa →</a>
								{/if}
							</div>
						{/if}
					</li>
				{/each}
			</ul>
		</div>
		{#if open && esOpen3B(open.nom)}
			<section class="mt-4">
				<h2 class="mb-1 text-sm font-semibold">Clubs</h2>
				<ClubsOpens
					opens={[
						{
							open_id: open.open_id,
							nom: open.nom,
							en_joc: false,
							inscrits: rows.map((r) => ({
								id: r.player_fcb_id,
								nom: r.jugador ?? '',
								club: r.club ?? '',
								posicio: r.posicio,
								punts: r.posicio ? puntsOpen(r.posicio) : null
							}))
						}
					]}
				/>
			</section>
		{/if}
	{/if}

	{#if !loading && rep.fases.length}
		<section class="mt-6">
			<h2 class="mb-1 text-lg font-bold">Fases</h2>
			<p class="mb-2 text-xs leading-snug text-slate-500 dark:text-slate-400">
				Com ha anat l'open, dels primers grups a l'última ronda jugada.
			</p>
			<FasesOpen {rep} {idDe} />
		</section>
	{/if}
{/if}
