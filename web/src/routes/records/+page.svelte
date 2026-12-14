<script lang="ts">
	import { onMount } from 'svelte';
	import { db } from '$lib/db';
	import AvisError from '$lib/components/AvisError.svelte';

	type GameDetail = {
		kind?: 'game';
		game_id: string;
		modalitat_codi: number;
		data: string | null;
		rival: string;
		caramboles: number;
		caramboles_rival: number;
		entrades: number;
	};
	type RankingDetail = {
		kind: 'ranking';
		modalitat_codi: number;
		num_seq: number;
		any_pub: number | null;
		mes_pub: number | null;
		posicio: number | null;
	};
	type Detail = GameDetail | RankingDetail;
	type Rec = { categoria: string; ordre: number; player_fcb_id: string | null; jugador: string; valor: string; detall: string | null };
	let recs = $state<Rec[]>([]);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let selMod = $state('');

	async function carrega() {
		loading = true;
		error = null;
		const { data, error: e } = await db
			.from('records')
			.select('categoria, ordre, player_fcb_id, jugador, valor, detall')
			.order('categoria')
			.order('ordre');
		if (e) error = e.message;
		else recs = (data ?? []) as Rec[];
		loading = false;
	}
	onMount(carrega);

	const ORDER = ['Tres Bandes', 'Lliure', 'Banda', 'Quadre 47/2', 'Quadre 71/2'];
	const mods = $derived(
		[...new Set(recs.map((r) => r.categoria.split(' · ')[0]))].sort(
			(a, b) => (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99)
		)
	);
	$effect(() => {
		if (!selMod && mods.length) selMod = mods[0];
	});
	const cats = $derived([
		...new Set(recs.filter((r) => r.categoria.startsWith(selMod + ' ·')).map((r) => r.categoria))
	]);
	const shortCat = (c: string) => c.split(' · ')[1] ?? c;
	function detail(raw: string | null): Detail | null {
		if (!raw) return null;
		try {
			return JSON.parse(raw) as Detail;
		} catch {
			return null;
		}
	}
	const fmtDate = (s: string | null) => s ? s.split('-').reverse().join('/') : '';
	const fmtRanking = (d: RankingDetail) => {
		const date = d.any_pub && d.mes_pub ? `${String(d.mes_pub).padStart(2, '0')}/${d.any_pub}` : '';
		const position = d.posicio ? ` · posició ${d.posicio}` : '';
		return `Rànquing ${d.num_seq}${date ? ` · ${date}` : ''}${position}`;
	};
	const playerHref = (fcbId: string, d: Detail | null) =>
		`/jugador/${fcbId}?mod=${d?.modalitat_codi ?? ''}${d && d.kind !== 'ranking' ? `&game=${d.game_id}` : ''}`;

	// Pestanya subratllada, com a la resta de la web. Res de píndoles.
	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;
</script>

<h1 class="fcb-titol mb-3 text-2xl font-bold leading-tight">Rècords</h1>

{#if loading}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
{:else if error}
	<AvisError missatge="No s'han pogut carregar els rècords." detall={error} onretry={carrega} />
{:else if recs.length === 0}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Encara no hi ha rècords calculats.</p>
{:else}
	<div class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
		{#each mods as m}
			<button type="button" onclick={() => (selMod = m)} aria-pressed={selMod === m} class={pestanya(selMod === m)}>{m}</button>
		{/each}
	</div>

	<div class="space-y-4 lg:grid lg:grid-cols-2 lg:gap-4 lg:space-y-0">
		{#each cats as cat}
			<div class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
				<div class="border-b border-slate-100 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-xs font-semibold text-slate-500 dark:text-slate-400">
					{shortCat(cat)}
				</div>
				<ul>
					{#each recs.filter((r) => r.categoria === cat) as r (r.ordre)}
						{@const d = detail(r.detall)}
						<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
							<span class="w-5 shrink-0 text-center text-xs font-semibold tabular-nums {r.ordre === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.ordre}</span>
							{#if r.player_fcb_id}
								<a href={playerHref(r.player_fcb_id, d)} class="min-w-0 flex-1 active:underline">
									<div class="truncate text-sm font-medium leading-tight">{r.jugador}</div>
									{#if d?.kind === 'ranking'}
										<div class="truncate text-xs text-slate-500 dark:text-slate-400">{fmtRanking(d)}</div>
									{:else if d}
										<div class="truncate text-xs text-slate-500 dark:text-slate-400">{fmtDate(d.data)} · vs {d.rival} · {d.caramboles}–{d.caramboles_rival} / {d.entrades} ent.</div>
									{/if}
								</a>
							{:else}
								<span class="min-w-0 flex-1 truncate text-sm">{r.jugador}</span>
							{/if}
							<span class="shrink-0 font-mono text-sm font-bold tabular-nums">{r.valor}</span>
						</li>
					{/each}
				</ul>
			</div>
		{/each}
	</div>
{/if}
