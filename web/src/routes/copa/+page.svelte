<script lang="ts">
	import { onMount } from 'svelte';
	import AvisError from '$lib/components/AvisError.svelte';
	import {
		db,
		type CopaGroup,
		type CopaStanding,
		type PlayerRankRow
	} from '$lib/db';

	let groups = $state<CopaGroup[]>([]);
	let standings = $state<CopaStanding[]>([]);
	let pranks = $state<PlayerRankRow[]>([]);
	let selJornada = $state<number | null>(null);
	let mode = $state<'equips' | 'jugadors'>('equips');
	let q = $state('');
	let loading = $state(true);
	let error = $state<string | null>(null);

	function norm(s: string): string {
		return (s ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
	}
	const matchQ = (s: string | null) => !q.trim() || norm(s ?? '').includes(norm(q.trim()));

	onMount(async () => {
		try {
			const [
				{ data: g, error: eg },
				{ data: s, error: es },
				{ data: pr, error: ep },
				{ data: enc }
			] = await Promise.all([
				db.from('copa_groups').select('*'),
				db.from('copa_standings').select('*').order('posicio'),
				db.from('copa_player_rankings').select('*').order('posicio'),
				db.from('copa_encontres').select('*')
			]);
			if (eg) throw eg;
			if (es) throw es;
			if (ep) throw ep;
			groups = (g ?? []) as CopaGroup[];
			standings = (s ?? []) as CopaStanding[];
			pranks = (pr ?? []) as PlayerRankRow[];
			encontres = enc ?? [];
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	});

	const phases = $derived.by(() => {
		const m = new Map<number, { nom: string; ordre: number }>();
		for (const g of groups)
			if (!m.has(g.jornada))
				m.set(g.jornada, { nom: g.jornada_nom ?? `Fase ${g.jornada}`, ordre: g.ordre ?? g.jornada });
		return [...m.entries()]
			.map(([jornada, v]) => ({ jornada, ...v }))
			.sort((a, b) => a.ordre - b.ordre);
	});

	$effect(() => {
		if (selJornada == null && phases.length) selJornada = phases[0].jornada;
	});

	const phaseGroups = $derived(
		groups
			.filter((g) => g.jornada === selJornada)
			.sort((a, b) => (a.grup_nom ?? '').localeCompare(b.grup_nom ?? ''))
	);

	function rows(gid: number): CopaStanding[] {
		return standings
			.filter((s) => s.jornada === selJornada && s.grup_id === gid && matchQ(s.equip))
			.sort((a, b) => (a.posicio ?? 99) - (b.posicio ?? 99));
	}
	function playerRows(gid: number): PlayerRankRow[] {
		return pranks
			.filter((s) => s.jornada === selJornada && s.grup_id === gid)
			.sort((a, b) => (a.posicio ?? 99) - (b.posicio ?? 99));
	}
	function count(gid: number): number {
		return rows(gid).length;
	}
	// Rànquing de tota la competició (jornada=0, grup=0 sentinella).
	const compPlayers = $derived(
		pranks.filter((p) => matchQ(p.jugador)).sort((a, b) => (a.posicio ?? 99) - (b.posicio ?? 99))
	);

	let collapsed = $state(new Set<number>());
	function toggle(id: number) {
		const s = new Set(collapsed);
		s.has(id) ? s.delete(id) : s.add(id);
		collapsed = s;
	}

	// Resultats (encontres) per grup
	let encontres = $state<any[]>([]);
	let partidesCache = $state<Record<number, any[]>>({});
	let partidesError = $state<Record<number, boolean>>({});
	let expandedEnc = $state(new Set<number>());
	function encOf(gid: number): any[] {
		return encontres.filter((e) => e.jornada === selJornada && e.grup_id === gid);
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
			.from('copa_partides')
			.select('*')
			.eq('encontre_id', encId)
			.order('ordre');
		if (e) {
			partidesError = { ...partidesError, [encId]: true };
			return;
		}
		partidesCache = { ...partidesCache, [encId]: data ?? [] };
	}
</script>

{#if error}
	<AvisError
		missatge="No s'han pogut carregar les classificacions de la copa."
		detall={error}
		onretry={() => location.reload()}
	/>
{:else if loading}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Carregant…</p>
{:else if phases.length === 0}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Sense classificacions de copa.</p>
{:else}
	<div class="mb-3 inline-flex rounded-lg bg-slate-100 dark:bg-slate-800 p-0.5 text-sm">
		<button
			type="button"
			onclick={() => (mode = 'equips')}
			aria-pressed={mode === 'equips'}
			class="min-h-11 rounded-md px-3 py-1 font-medium {mode === 'equips' ? 'bg-white dark:bg-slate-700 shadow-sm' : 'text-slate-500 dark:text-slate-400'}"
			>Equips</button>
		<button
			type="button"
			onclick={() => (mode = 'jugadors')}
			aria-pressed={mode === 'jugadors'}
			class="min-h-11 rounded-md px-3 py-1 font-medium {mode === 'jugadors' ? 'bg-white dark:bg-slate-700 shadow-sm' : 'text-slate-500 dark:text-slate-400'}"
			>Jugadors</button>
	</div>

	<input
		bind:value={q}
		inputmode="search"
		placeholder={mode === 'equips' ? 'Filtra equip…' : 'Filtra jugador…'}
		aria-label={mode === 'equips' ? 'Filtra equip' : 'Filtra jugador'}
		class="mb-3 w-full rounded-lg border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 py-2 px-3 text-sm shadow-sm"
	/>

	{#if mode === 'jugadors'}
		<!-- Rànquing de tota la competició -->
		<section class="mb-4 overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<header class="border-b border-slate-100 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
				Rànquing de la Copa · {compPlayers.length} jugadors
			</header>
			<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-2xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
				<span class="w-6 text-center">#</span>
				<span class="flex-1">Jugador</span>
				<span class="w-6 text-center">PJ</span>
				<span class="w-11 text-right">Mitj.</span>
				<span class="w-7 text-right">Pts</span>
			</div>
			<ul>
				{#each compPlayers as r (r.player_fcb_id)}
					<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
						<span class="w-6 shrink-0 text-center text-sm font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
						<div class="min-w-0 flex-1">
							<a href="/jugador/{r.player_fcb_id}" class="block truncate text-sm font-medium leading-tight active:underline">{r.jugador}</a>
							{#if r.club}<div class="truncate text-[11px] text-slate-500 dark:text-slate-400">{r.club}</div>{/if}
						</div>
						<span class="w-6 shrink-0 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.partides}</span>
						<span class="w-11 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.mitjana != null ? r.mitjana.toFixed(3) : '—'}</span>
						<span class="w-7 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
					</li>
				{/each}
			</ul>
		</section>
	{:else}
		<div class="-mx-3 mb-3 flex gap-2 overflow-x-auto px-3 pb-1 [scrollbar-width:none]">
			{#each phases as f}
				<button
					type="button"
					onclick={() => (selJornada = f.jornada)}
					aria-pressed={f.jornada === selJornada}
					class="min-h-11 shrink-0 rounded-sm px-3.5 py-1.5 text-sm font-medium {f.jornada === selJornada
						? 'bg-sky-600 text-white dark:bg-sky-500 dark:text-slate-900'
						: 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 ring-1 ring-slate-200 dark:ring-slate-800'}">{f.nom}</button>
			{/each}
		</div>

		{#each phaseGroups as g (g.grup_id)}
		<section class="mb-4 overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
			<button
				type="button"
				onclick={() => toggle(g.grup_id)}
				aria-expanded={!collapsed.has(g.grup_id)}
				class="flex min-h-11 w-full items-center gap-2 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400"
			>
				<span class="flex-1">{g.grup_nom ?? 'Grup'}</span>
				<span class="font-normal normal-case text-slate-500 dark:text-slate-400">{count(g.grup_id)} {mode}</span>
				<span aria-hidden="true" class="text-slate-500 dark:text-slate-400 transition-transform {collapsed.has(g.grup_id) ? '' : 'rotate-90'}">›</span>
			</button>
			{#if !collapsed.has(g.grup_id)}
				{#if mode === 'equips'}
					<div class="flex items-center gap-2 border-y border-slate-100 dark:border-slate-800 px-3 py-1.5 text-2xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
						<span class="w-5 text-center">#</span>
						<span class="flex-1">Equip</span>
						<span class="w-12 text-right">Mitj.</span>
						<span class="w-9 text-right">Pts</span>
					</div>
					<ul>
						{#each rows(g.grup_id) as r (r.equip)}
							<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
								<span class="w-5 shrink-0 text-center text-sm font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
								<div class="min-w-0 flex-1 truncate text-sm font-medium leading-tight">{r.equip}</div>
								<span class="w-12 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.mitjana != null ? r.mitjana.toFixed(3) : '—'}</span>
								<span class="w-9 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
							</li>
						{/each}
					</ul>
				{:else}
					<div class="flex items-center gap-2 border-y border-slate-100 dark:border-slate-800 px-3 py-1.5 text-2xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
						<span class="w-5 text-center">#</span>
						<span class="flex-1">Jugador</span>
						<span class="w-12 text-right">Mitj.</span>
						<span class="w-8 text-right">Pts</span>
					</div>
					<ul>
						{#each playerRows(g.grup_id) as r (r.player_fcb_id)}
							<li class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-2 last:border-0">
								<span class="w-5 shrink-0 text-center text-sm font-semibold tabular-nums {r.posicio === 1 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{r.posicio}</span>
								<a href="/jugador/{r.player_fcb_id}" class="min-w-0 flex-1 truncate text-sm font-medium leading-tight active:underline">{r.jugador}</a>
								<span class="w-12 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{r.mitjana != null ? r.mitjana.toFixed(3) : '—'}</span>
								<span class="w-8 shrink-0 text-right font-mono text-sm font-bold tabular-nums">{r.punts}</span>
							</li>
						{/each}
					</ul>
				{/if}

				<!-- Resultats del grup -->
				{#if encOf(g.grup_id).length}
					<div class="border-t border-slate-100 dark:border-slate-800 bg-slate-50/60 dark:bg-slate-800/60 p-2">
						<ul class="space-y-1">
							{#each encOf(g.grup_id) as e (e.encontre_id)}
								<li class="overflow-hidden rounded-lg bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
									<button type="button" onclick={() => toggleEnc(e.encontre_id)} aria-expanded={expandedEnc.has(e.encontre_id)} class="flex min-h-11 w-full items-center gap-2 px-2 py-1.5 text-xs">
										<span class="flex-1 truncate text-left font-medium">{e.equip_local}</span>
										<span class="shrink-0 rounded bg-slate-100 dark:bg-slate-800 px-1.5 font-mono font-bold tabular-nums">{e.gols_local}–{e.gols_visitant}</span>
										<span class="flex-1 truncate text-right font-medium">{e.equip_visitant}</span>
									</button>
									{#if expandedEnc.has(e.encontre_id)}
										<div class="border-t border-slate-100 dark:border-slate-800 px-2 py-1">
											{#if partidesError[e.encontre_id]}
												<p class="py-1 text-[11px] text-red-800 dark:text-red-300">
													No s'han pogut carregar les partides.
													<button type="button" onclick={() => carregaPartides(e.encontre_id)} class="min-h-11 font-semibold underline">Torna-ho a provar</button>
												</p>
											{:else if !partidesCache[e.encontre_id]}
												<p class="py-1 text-[11px] text-slate-500 dark:text-slate-400">Carregant partides…</p>
											{:else if partidesCache[e.encontre_id].length === 0}
												<p class="py-1 text-[11px] text-slate-500 dark:text-slate-400">La federació encara no ha publicat el detall d'aquest encontre.</p>
											{/if}
											{#each partidesCache[e.encontre_id] ?? [] as p}
												<div class="flex items-center gap-2 py-0.5 text-[11px]">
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
