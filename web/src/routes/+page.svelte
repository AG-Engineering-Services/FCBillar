<script lang="ts">
	import AvisError from '$lib/components/AvisError.svelte';
	import { onMount } from 'svelte';
	import {
		db,
		type Modalitat,
		type Snapshot,
		type RankingRow,
		type ProvisionalRow
	} from '$lib/db';
	import { clubMatches, playerMatches } from '$lib/search';
	import { follows } from '$lib/follows';
	import { defensa, idDefensada, type Defensa, type PartidaDefensada } from '$lib/defensa';

	type SearchScope = 'tot' | 'jugador' | 'club';
	const SCOPES: { val: SearchScope; label: string }[] = [
		{ val: 'tot', label: 'Tot' },
		{ val: 'jugador', label: 'Jugador' },
		{ val: 'club', label: 'Club' }
	];

	// Fila mostrada: a la vista provisional, `posicio`/`mitjana_general` ja porten
	// el valor calculat i `ref*` el valor oficial vigent (per a les marques ▲▼).
	type Row = RankingRow & {
		refMitjana?: number | null;
		refPosicio?: number | null;
		partidesNoves?: number;
	};

	let modalitats = $state<Modalitat[]>([]);
	let snapshots = $state<Snapshot[]>([]);
	let rows = $state<Row[]>([]);
	// Projecció provisional de tota la modalitat (una fila per jugador). La taula
	// només conté el snapshot vigent, així que la carreguem sencera per modalitat.
	let prov = $state<Map<string, ProvisionalRow>>(new Map());
	// Què defensa cadascú a la propera partida (vegeu `$lib/defensa`).
	let defenses = $state<Map<string, Defensa>>(new Map());
	let selMod = $state<number | null>(null);
	// Posició de l'slider: el num_seq d'un rànquing oficial, o 'prov' per a la
	// projecció provisional (la posició més nova, a la dreta de l'oficial vigent).
	let selSeq = $state<number | 'prov' | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let search = $state('');
	let scope = $state<SearchScope>('tot');

	const MESOS = [
		'gener', 'febrer', 'març', 'abril', 'maig', 'juny',
		'juliol', 'agost', 'setembre', 'octubre', 'novembre', 'desembre'
	];
	function snapLabel(s: Snapshot): string {
		if (s.mes_pub && s.any_pub) {
			const m = MESOS[s.mes_pub - 1] ?? String(s.mes_pub);
			return `${m.charAt(0).toUpperCase()}${m.slice(1)} ${s.any_pub}`;
		}
		return `Rànquing #${s.num_seq}`;
	}

	// La projecció provisional s'ofereix a l'slider només si el proper rànquing
	// diferirà del vigent (algú ha jugat partides noves o canvia de posició).
	const hasProv = $derived(
		[...prov.values()].some(
			(p) =>
				(p.partides_post ?? 0) > 0 ||
				(p.posicio_provisional != null &&
					p.posicio_oficial != null &&
					p.posicio_provisional !== p.posicio_oficial)
		)
	);
	// Posicions de l'slider, de més nova (esquerra→dreta = més nova a la dreta).
	const positions = $derived(
		hasProv
			? (['prov', ...snapshots.map((s) => s.num_seq)] as (number | 'prov')[])
			: snapshots.map((s) => s.num_seq)
	);
	const posIndex = $derived(positions.findIndex((p) => p === selSeq));
	const hasNewer = $derived(posIndex > 0);
	const hasOlder = $derived(posIndex >= 0 && posIndex < positions.length - 1);
	const isProvView = $derived(selSeq === 'prov');
	const officialIndex = $derived(snapshots.findIndex((s) => s.num_seq === selSeq));
	const isLatestOfficial = $derived(officialIndex === 0);
	const currentLabel = $derived(snapshots[officialIndex] ? snapLabel(snapshots[officialIndex]) : '');
	const latestOfficialLabel = $derived(snapshots[0] ? snapLabel(snapshots[0]) : '');
	// Marques ▲▼ de projecció sobre l'oficial vigent (mateixa idea que la vista
	// provisional, però mostrades en línia al darrer rànquing oficial).
	const provActive = $derived(!isProvView && prov.size > 0 && selSeq === snapshots[0]?.num_seq);

	const searched = $derived.by(() => {
		const t = search.trim();
		if (!t) return rows;
		return rows.filter((r) => {
			const mp = scope !== 'club' && playerMatches(r.jugador, t);
			const mc = scope !== 'jugador' && clubMatches(r.club, t);
			return mp || mc;
		});
	});

	// Ordre de la llista. La POSICIÓ oficial no és sempre l'ordre de la mitjana:
	// la federació hi aplica els seus criteris (mínim de partides, desempats), i
	// per això val la pena poder veure el rànquing ordenat per PROMIG i comparar.
	// Sigui quin sigui l'ordre, cada fila segueix mostrant la seva posició oficial.
	type SortBy = 'posicio' | 'mitjana';
	let sortBy = $state<SortBy>('posicio');
	const filtered = $derived.by(() => {
		if (sortBy === 'posicio') return searched;
		return [...searched].sort(
			(a, b) =>
				(b.mitjana_general ?? -1) - (a.mitjana_general ?? -1) ||
				(a.posicio ?? Infinity) - (b.posicio ?? Infinity)
		);
	});

	// La bola groga (DESIGN.md): fons de fila per al club i per als seguits.
	const marcada = (r: Row) => $follows.includes(r.player_fcb_id);

	// Pestanya subratllada: la de les seccions, en petit. Res de píndoles.
	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100'
		}`;

	onMount(async () => {
		try {
			const { data, error: e } = await db
				.from('modalitats')
				.select('codi_fcb, nom')
				.order('codi_fcb');
			if (e) throw e;
			modalitats = data ?? [];
			selMod = modalitats.find((m) => m.codi_fcb === 1)?.codi_fcb ?? modalitats[0]?.codi_fcb ?? null;
			await loadSnapshots();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	});

	async function loadSnapshots() {
		if (selMod == null) return;
		const [snapsRes, provRes] = await Promise.all([
			db
				.from('rankings')
				.select('num_seq, any_pub, mes_pub')
				.eq('modalitat_codi', selMod)
				.order('num_seq', { ascending: false }),
			db
				.from('ranking_provisional')
				.select(
					'player_fcb_id, posicio_oficial, mitjana_oficial, posicio_provisional, mitjana_provisional, partides_post, window_game_ids'
				)
				.eq('modalitat_codi', selMod)
		]);
		if (snapsRes.error) {
			error = snapsRes.error.message;
			return;
		}
		snapshots = snapsRes.data ?? [];
		const m = new Map<string, ProvisionalRow>();
		for (const p of (provRes.data ?? []) as ProvisionalRow[]) m.set(p.player_fcb_id, p);
		prov = m;
		void loadDefenses(selMod, m);
		// Per defecte, el darrer rànquing oficial (amb les marques de projecció en
		// línia). La vista provisional sencera és una posició a la dreta.
		selSeq = snapshots[0]?.num_seq ?? null;
		await loadRows();
	}

	// A part i sense esperar-la: si falla, el rànquing es veu igual, sense la marca.
	async function loadDefenses(mod: number, files: Map<string, ProvisionalRow>) {
		defenses = new Map();
		const deQui = [...files.values()]
			.map((r) => ({ r, id: idDefensada(r, mod) }))
			.filter((x): x is { r: ProvisionalRow; id: string } => x.id != null);
		const ids = [...new Set(deQui.map((x) => x.id))].sort();
		const trams: string[][] = [];
		for (let i = 0; i < ids.length; i += 100) trams.push(ids.slice(i, i + 100));
		const respostes = await Promise.all(
			trams.map((t) =>
				db
					.from('games')
					.select('id, data_partida, player1_fcb_id, caramboles1, caramboles2, entrades')
					.in('id', t)
			)
		);
		if (mod !== selMod) return;
		const partides = new Map<string, PartidaDefensada>();
		for (const { data } of respostes)
			for (const g of (data ?? []) as PartidaDefensada[]) partides.set(g.id, g);
		const out = new Map<string, Defensa>();
		for (const { r, id } of deQui) {
			const d = defensa(r, partides.get(id));
			if (d) out.set(r.player_fcb_id, d);
		}
		defenses = out;
	}

	async function loadRows() {
		if (selMod == null || selSeq == null) {
			rows = [];
			return;
		}
		loading = true;

		// Vista PROVISIONAL: noms i valors oficials del rànquing vigent, amb la
		// posició/mitjana provisional sobreposada i reordenats per la provisional.
		if (selSeq === 'prov') {
			const latest = snapshots[0]?.num_seq ?? -1;
			const { data, error: e } = await db
				.from('ranking_full')
				.select('posicio, player_fcb_id, jugador, club, mitjana_general, partides')
				.eq('modalitat_codi', selMod)
				.eq('num_seq', latest);
			loading = false;
			if (e) {
				error = e.message;
				return;
			}
			rows = ((data ?? []) as RankingRow[])
				.map((r) => {
					const pv = prov.get(r.player_fcb_id);
					return {
						...r,
						posicio: pv?.posicio_provisional ?? r.posicio,
						mitjana_general: pv?.mitjana_provisional ?? r.mitjana_general,
						refPosicio: r.posicio,
						refMitjana: r.mitjana_general,
						partidesNoves: pv?.partides_post ?? 0
					} as Row;
				})
				.sort((a, b) => (a.posicio ?? Infinity) - (b.posicio ?? Infinity));
			return;
		}

		// Vista d'un rànquing OFICIAL.
		const { data, error: e } = await db
			.from('ranking_full')
			.select('posicio, player_fcb_id, jugador, club, mitjana_general, partides')
			.eq('modalitat_codi', selMod)
			.eq('num_seq', selSeq)
			.order('posicio', { ascending: true });
		loading = false;
		if (e) {
			error = e.message;
			return;
		}
		rows = (data ?? []) as Row[];
	}

	async function pickMod(codi: number) {
		if (codi === selMod) return;
		selMod = codi;
		search = '';
		scope = 'tot';
		await loadSnapshots();
	}

	async function step(delta: number) {
		const next = positions[posIndex + delta];
		if (next === undefined) return;
		selSeq = next;
		await loadRows();
	}
</script>

{#if error}
	<AvisError
		missatge="No s'han pogut carregar els rànquings."
		detall={error}
		onretry={() => location.reload()}
	/>
{/if}

<nav aria-label="Modalitat" class="-mx-3 mb-4 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 px-3 [scrollbar-width:none] dark:border-slate-700">
	{#each modalitats as m}
		<button type="button" onclick={() => pickMod(m.codi_fcb)} aria-pressed={m.codi_fcb === selMod} class={pestanya(m.codi_fcb === selMod)}>
			{m.nom}
		</button>
	{/each}
</nav>

<!-- Quin rànquing es mira: ‹ més antic · més recent / provisional › -->
{#if snapshots.length}
	<div class="mb-3 flex items-center gap-3">
		<button
			type="button"
			onclick={() => step(1)}
			disabled={!hasOlder}
			aria-label="Rànquing més antic"
			class="grid h-11 w-11 shrink-0 place-items-center border border-slate-300 text-lg text-slate-700 hover:border-slate-500 disabled:opacity-30 dark:border-slate-700 dark:text-slate-300"
		>‹</button>
		<div class="min-w-0 flex-1">
			{#if isProvView}
				<h1 class="fcb-titol truncate text-2xl font-bold leading-tight">Provisional calculat</h1>
				<p class="text-xs text-amber-700 dark:text-amber-300">Estimació, no oficial: pot tenir errors</p>
			{:else}
				<h1 class="fcb-titol truncate text-2xl font-bold leading-tight">{currentLabel}</h1>
				<p class="text-xs text-slate-500 dark:text-slate-400">
					{isLatestOfficial ? 'Rànquing oficial vigent' : `Oficial, ${snapshots.length - officialIndex} de ${snapshots.length}`}
				</p>
			{/if}
		</div>
		<button
			type="button"
			onclick={() => step(-1)}
			disabled={!hasNewer}
			aria-label="Rànquing més recent"
			title={hasNewer && positions[posIndex - 1] === 'prov' ? 'Projecció provisional' : 'Rànquing més recent'}
			class="grid h-11 w-11 shrink-0 place-items-center border border-slate-300 text-lg text-slate-700 hover:border-slate-500 disabled:opacity-30 dark:border-slate-700 dark:text-slate-300"
		>›</button>
	</div>

	<input
		bind:value={search}
		inputmode="search"
		placeholder="Cerca jugador o club…"
		aria-label="Cerca jugador o club"
		class="mb-2 w-full border-slate-300 bg-transparent px-3 py-2 text-sm dark:border-slate-700"
	/>
{/if}

<div class="mb-3 flex flex-wrap items-center gap-x-5 text-sm">
	<!-- Àmbit de la cerca: evita que cognoms com «Manresa» o «Olesa» es barregin amb clubs -->
	{#if search.trim()}
		<div class="flex items-center gap-1">
			<span class="text-slate-500 dark:text-slate-400">Cerca a</span>
			{#each SCOPES as s (s.val)}
				<button type="button" onclick={() => (scope = s.val)} aria-pressed={scope === s.val} class={pestanya(scope === s.val)}>
					{s.label}
				</button>
			{/each}
		</div>
	{/if}
	<!-- Posició oficial i promig no sempre coincideixen -->
	<div class="flex items-center gap-1">
		<span class="text-slate-500 dark:text-slate-400">Ordena per</span>
		<button type="button" onclick={() => (sortBy = 'posicio')} aria-pressed={sortBy === 'posicio'} class={pestanya(sortBy === 'posicio')}>Posició</button>
		<button type="button" onclick={() => (sortBy = 'mitjana')} aria-pressed={sortBy === 'mitjana'} class={pestanya(sortBy === 'mitjana')}>Promig</button>
	</div>
</div>

{#if isProvView}
	<p class="mb-3 max-w-prose text-xs leading-snug text-slate-600 dark:text-slate-300">
		<strong class="text-amber-700 dark:text-amber-300">Provisional, no oficial.</strong> El darrer oficial ({latestOfficialLabel})
		recalculat amb les partides de competicions en curs. Són càlculs automàtics i poden contenir errors.
	</p>
{:else if provActive}
	<p class="mb-3 max-w-prose text-xs leading-snug text-slate-500 dark:text-slate-400">
		A la dreta, la projecció del proper rànquing amb les partides de competicions en curs:
		▲ puja, ▼ baixa. Amb › arribes al rànquing provisional sencer.
	</p>
{/if}
{#if (isProvView || isLatestOfficial) && defenses.size}
	<p class="mb-3 max-w-prose text-xs leading-snug text-slate-500 dark:text-slate-400">
		<strong class="font-semibold text-slate-700 dark:text-slate-200">Defensa:</strong> la partida que li sortirà del càlcul quan en jugui una altra.
		Es marca si és molt <span class="font-semibold text-red-600 dark:text-red-400">alta</span> (li costarà mantenir la mitjana)
		o molt <span class="font-semibold text-emerald-700 dark:text-emerald-400">baixa</span> (ho té fàcil per pujar): un quart o més de diferència amb la seva mitjana.
	</p>
{/if}
{#if sortBy === 'mitjana'}
	<p class="mb-3 text-xs text-slate-500 dark:text-slate-400">Ordenat per promig. El número de l'esquerra continua sent la posició oficial.</p>
{/if}

{#if loading}
	<p class="py-6 text-sm text-slate-500 dark:text-slate-400">Carregant el rànquing…</p>
{:else if filtered.length === 0}
	<p class="py-6 text-sm text-slate-500 dark:text-slate-400">
		{search.trim() ? `Cap jugador ni club coincideix amb «${search.trim()}».` : 'Aquest rànquing no té jugadors.'}
	</p>
{:else}
	<div class="flex items-baseline gap-3 border-b border-slate-400 px-2 pb-1 text-xs font-semibold text-slate-500 dark:border-slate-500 dark:text-slate-400 lg:hidden" aria-hidden="true">
		<span class="w-7 text-right">Pos.</span>
		<span class="flex-1">Jugador i club</span>
		<span>Mitjana</span>
		{#if isProvView || provActive}<span class="w-14 text-right">Canvi</span>{/if}
	</div>
	<ul class="fcb-llista border-b border-slate-300 dark:border-slate-700 lg:columns-2 lg:gap-x-8 lg:border-t lg:border-slate-400">
		{#each filtered as r (r.player_fcb_id + '-' + r.posicio)}
			{@const pv = provActive ? prov.get(r.player_fcb_id) : undefined}
			{@const df = isProvView || isLatestOfficial ? defenses.get(r.player_fcb_id) : undefined}
			<li class="fcb-fila break-inside-avoid border-b border-slate-200 last:border-0 dark:border-slate-800 {marcada(r) ? 'bg-amber-100 dark:bg-amber-950' : ''}">
				<a href="/jugador/{r.player_fcb_id}" class="flex items-baseline gap-3 px-2 py-1.5 hover:bg-slate-100 dark:hover:bg-slate-800">
					<span class="w-7 shrink-0 text-right text-sm tabular-nums {isProvView ? 'text-amber-700 dark:text-amber-300' : 'text-slate-500 dark:text-slate-400'}">{r.posicio ?? '—'}</span>
					<span class="min-w-0 flex-1">
						<span class="block truncate text-sm font-semibold leading-tight">{r.jugador}</span>
						{#if r.club}<span class="block truncate text-xs text-slate-500 dark:text-slate-400">{r.club}</span>{/if}
						{#if isProvView && (r.partidesNoves ?? 0) > 0}
							<span class="block text-xs text-amber-700 dark:text-amber-300">
								+{r.partidesNoves} {r.partidesNoves === 1 ? 'partida nova' : 'partides noves'}
							</span>
						{/if}
						{#if df?.marca}
							<span class="block text-xs font-semibold {df.marca === 'alta' ? 'text-red-600 dark:text-red-400' : 'text-emerald-700 dark:text-emerald-400'}">
								Defensa una partida {df.marca}: {df.mitjana.toFixed(3)}
							</span>
						{/if}
					</span>
					<span class="fcb-xifra shrink-0 text-sm font-semibold tabular-nums">
						{r.mitjana_general != null ? r.mitjana_general.toFixed(3) : '—'}
					</span>
					{#if isProvView}
						{@render canvi((r.mitjana_general ?? 0) - (r.refMitjana ?? 0), (r.refPosicio ?? 0) - (r.posicio ?? 0))}
					{:else if pv && pv.partides_post > 0}
						{@render canvi((pv.mitjana_provisional ?? 0) - (pv.mitjana_oficial ?? 0), (pv.posicio_oficial ?? 0) - (pv.posicio_provisional ?? 0))}
					{:else if provActive}
						<span class="w-14 shrink-0"></span>
					{/if}
				</a>
			</li>
		{/each}
	</ul>
	<p class="py-3 text-xs text-slate-500 dark:text-slate-400">{filtered.length} jugadors</p>
{/if}

{#snippet canvi(dm: number, dp: number)}
	{@const mUp = dm > 0.0005}
	{@const mDown = dm < -0.0005}
	<span class="w-14 shrink-0 text-right text-xs leading-tight tabular-nums">
		<span class="block {mUp ? 'text-emerald-700 dark:text-emerald-400' : mDown ? 'text-red-600 dark:text-red-400' : 'text-slate-500 dark:text-slate-400'}"
			>{mUp ? `+${dm.toFixed(3)}` : mDown ? dm.toFixed(3) : '='}</span>
		<span class="block font-semibold {dp > 0 ? 'text-emerald-700 dark:text-emerald-400' : dp < 0 ? 'text-red-600 dark:text-red-400' : 'text-slate-500 dark:text-slate-400'}"
			>{dp > 0 ? `▲ ${dp}` : dp < 0 ? `▼ ${-dp}` : '–'}</span>
	</span>
{/snippet}
