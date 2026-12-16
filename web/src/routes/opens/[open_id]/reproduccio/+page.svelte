<script lang="ts">
	import AvisError from '$lib/components/AvisError.svelte';
	import { page } from '$app/stores';
	import { onDestroy } from 'svelte';
	import { follows } from '$lib/follows';
	import { mitjana3 } from '$lib/formats';
	import { db, type Open, type OpenFase, type OpenPartida } from '$lib/db';
	import {
		classificacio,
		clauJugador,
		construeix,
		jugada,
		jugadorsDeLaFase,
		type FaseRep,
		type OpenGrupFila,
		type Reproduccio
	} from '$lib/reproduccio';

	const openId = $derived(Number($page.params.open_id));
	let open = $state<Open | null>(null);
	// Sense proxy: les partides es comparen per identitat, i un $state profund en
	// donaria una còpia diferent per cada camí per on s'hi arriba.
	let rep = $state.raw<Reproduccio>({ fases: [], passos: [] });
	/** De nom (clau) a id de jugador, per marcar els que segueix qui mira. */
	let idDe = $state(new Map<string, string>());
	let loading = $state(true);
	let error = $state<string | null>(null);

	/** Quantes partides s'han jugat: 0 és abans de la primera. */
	let pas = $state(0);
	let jugant = $state(false);
	let velocitat = $state(1200);
	let rellotge: ReturnType<typeof setInterval> | null = null;

	$effect(() => {
		const id = openId;
		if (!Number.isNaN(id)) load(id);
	});

	async function totes<T>(taula: string, select: string, id: number): Promise<T[]> {
		const out: T[] = [];
		for (let from = 0; ; from += 1000) {
			const { data, error: e } = await db
				.from(taula)
				.select(select)
				.eq('open_id', id)
				.range(from, from + 999);
			if (e) throw e;
			out.push(...((data ?? []) as T[]));
			if (!data || data.length < 1000) return out;
		}
	}

	async function load(id: number) {
		loading = true;
		error = null;
		atura();
		try {
			const [{ data: o, error: eo }, fases, grups, partides, classif, ranq] = await Promise.all([
				db.from('opens').select('*').eq('open_id', id).maybeSingle(),
				totes<OpenFase>('open_fases', '*', id),
				totes<OpenGrupFila>('open_grups', 'fase_id,grup_nom,data,jugadors', id),
				totes<OpenPartida>('open_partides', '*', id),
				totes<{ jugador: string | null; player_fcb_id: string | null }>('open_classifications', 'jugador,player_fcb_id', id),
				totes<{ jugador: string | null; player_fcb_id: string | null }>('open_fase_ranquing', 'jugador,player_fcb_id', id)
			]);
			if (eo) throw eo;
			open = (o ?? null) as Open | null;
			rep = construeix(fases, grups, partides);
			const ids = new Map<string, string>();
			for (const r of [...classif, ...ranq]) if (r.jugador && r.player_fcb_id) ids.set(clauJugador(r.jugador), String(r.player_fcb_id));
			for (const g of grups)
				for (const j of g.jugadors ?? []) if (j.jugador && j.player_fcb_id) ids.set(clauJugador(j.jugador), String(j.player_fcb_id));
			idDe = ids;
			pas = 0;
		} catch (e) {
			error = (e as Error).message;
		} finally {
			loading = false;
		}
	}

	const total = $derived(rep.passos.length);
	const jugades = $derived(new Set(rep.passos.slice(0, pas).map((s) => s.partida)));
	const darrer = $derived(pas > 0 ? rep.passos[pas - 1] : null);
	/** La fase que es mira: la de la darrera partida jugada, o la primera. */
	const iFase = $derived.by(() => {
		if (!darrer) return 0;
		return Math.max(0, rep.fases.findIndex((f) => f.fase_id === darrer.fase_id));
	});
	const fase = $derived<FaseRep | undefined>(rep.fases[iFase]);
	const faseAcabada = $derived(!!fase && fase.partides.every((p) => jugades.has(p)));
	/** Qui passa: els que surten a la fase següent, un cop acabada aquesta. */
	const passen = $derived(faseAcabada && rep.fases[iFase + 1] ? jugadorsDeLaFase(rep.fases[iFase + 1]) : new Set<string>());
	const inici = (f: FaseRep) => rep.passos.findIndex((s) => s.fase_id === f.fase_id);

	const seguit = (nom: string | null) => {
		const id = nom ? idDe.get(clauJugador(nom)) : undefined;
		return !!id && $follows.includes(id);
	};

	function avança() {
		if (pas < total) pas += 1;
		if (pas >= total) atura();
	}
	function reprodueix() {
		if (pas >= total) pas = 0;
		jugant = true;
		rellotge = setInterval(avança, velocitat);
	}
	function atura() {
		jugant = false;
		if (rellotge) clearInterval(rellotge);
		rellotge = null;
	}
	function canviaVelocitat(ms: number) {
		velocitat = ms;
		if (jugant) {
			atura();
			reprodueix();
		}
	}
	onDestroy(atura);

	// Quan la reproducció entra en una fase nova, la seva pestanya ha de quedar a la vista.
	let barraFases = $state<HTMLDivElement>();
	$effect(() => {
		// Només en horitzontal: qui està mirant els grups més avall no ha de saltar a dalt.
		const barra = barraFases;
		const actiu = barra?.querySelectorAll('button')[iFase];
		if (!barra || !actiu) return;
		const esq = actiu.offsetLeft - barra.offsetLeft;
		if (esq < barra.scrollLeft || esq + actiu.offsetWidth > barra.scrollLeft + barra.clientWidth) {
			barra.scrollLeft = esq - 16;
		}
	});

	function tecla(e: KeyboardEvent) {
		const t = e.target as HTMLElement;
		if (t.closest('input, select, textarea')) return;
		if (e.key === 'ArrowRight') {
			atura();
			avança();
		} else if (e.key === 'ArrowLeft') {
			atura();
			if (pas > 0) pas -= 1;
		}
	}

	const nomCurt = (n: string | null) => (n ?? '—').split(',')[0];
	const guanya = (p: OpenPartida, local: boolean) =>
		jugada(p) && (local ? p.caramboles_local! > p.caramboles_visitant! : p.caramboles_visitant! > p.caramboles_local!);
	const titol = $derived(open ? open.nom.replace(/\s*-\s*[ÚU]NICA\s*$/i, '').trim() : '…');

	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;
	const boto =
		'min-h-11 min-w-11 rounded border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-800 hover:bg-slate-50 disabled:opacity-40 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:hover:bg-slate-800';
	const botoPrincipal =
		'min-h-11 flex-1 rounded border border-sky-700 bg-sky-600 px-3 text-sm font-semibold text-white hover:bg-sky-700 dark:border-sky-400';
</script>

<svelte:window onkeydown={tecla} />
<svelte:head><title>{titol} · Reproducció · Resultats Billar</title></svelte:head>

<a href="/opens/{openId}" class="mb-2 inline-flex items-center gap-1 text-sm text-slate-500 dark:text-slate-400">
	<span aria-hidden="true">←</span> {open ? titol : 'Open'}
</a>

{#if error}
	<AvisError missatge="No s'ha pogut carregar l'open." detall={error} onretry={() => location.reload()} />
{:else if loading}
	<p class="py-6 text-sm text-slate-500 dark:text-slate-400">Carregant les partides de l'open…</p>
{:else if !total}
	<h1 class="fcb-titol mb-1 text-2xl font-bold leading-tight">{titol}</h1>
	<p class="py-4 text-sm text-slate-600 dark:text-slate-300">
		Aquest open encara no té cap partida amb resultat. Quan se'n jugui alguna, la podràs reproduir aquí.
	</p>
{:else}
	<h1 class="fcb-titol mb-0.5 text-2xl font-bold leading-tight">{titol}</h1>
	<p class="mb-3 text-sm text-slate-600 dark:text-slate-300">
		Reproducció partida a partida, en l'ordre en què es van jugar.
	</p>

	<div bind:this={barraFases} class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
		{#each rep.fases as f, i (f.fase_id)}
			<button type="button" class={pestanya(i === iFase)} aria-pressed={i === iFase} onclick={() => { atura(); pas = inici(f); }}>
				{f.nom}
			</button>
		{/each}
	</div>

	<!-- La darrera partida: és el que acaba de passar. -->
	<section class="mb-4 border-b border-slate-300 pb-3 dark:border-slate-700" aria-live="polite">
		{#if darrer}
			{@const p = darrer.partida}
			<p class="mb-1 text-xs font-semibold text-slate-500 dark:text-slate-400">
				Partida {pas} de {total} · {fase?.nom}{darrer.grup ? ` · ${darrer.grup}` : ''}
			</p>
			<div class="flex items-center gap-2">
				<span class="min-w-0 flex-1 truncate text-right {guanya(p, true) ? 'font-bold' : 'text-slate-600 dark:text-slate-300'}">{p.jugador_local}</span>
				<span class="fcb-marcador shrink-0 text-2xl font-extrabold tabular-nums">{p.caramboles_local ?? '–'}<span class="px-1 text-slate-400">–</span>{p.caramboles_visitant ?? '–'}</span>
				<span class="min-w-0 flex-1 truncate {guanya(p, false) ? 'font-bold' : 'text-slate-600 dark:text-slate-300'}">{p.jugador_visitant}</span>
			</div>
			{#if p.entrades}<p class="mt-0.5 text-center text-xs text-slate-500 dark:text-slate-400">{p.entrades} entrades</p>{/if}
		{:else}
			<p class="text-sm text-slate-600 dark:text-slate-300">
				{total} partides. Prem <b>Reprodueix</b> per veure-les una darrere l'altra, o <b>Següent</b> per anar-hi a poc a poc.
			</p>
		{/if}
	</section>

	{#if fase?.tipus === 'grups'}
		<div class="grid gap-3 sm:grid-cols-2">
			{#each fase.grups as g (g.nom)}
				{@const jugadesGrup = g.partides.filter((p) => jugades.has(p))}
				{@const files = classificacio(g.jugadors, jugadesGrup)}
				<section class="fcb-grup min-w-0 border-t-2 {darrer?.grup === g.nom && darrer.fase_id === fase.fase_id ? 'border-sky-600 dark:border-sky-400' : 'border-slate-400 dark:border-slate-500'}">
					<div class="flex items-baseline justify-between py-1">
						<h2 class="font-bold">{g.nom}</h2>
						<span class="text-xs text-slate-500 dark:text-slate-400">{jugadesGrup.length} de {g.partides.length} partides</span>
					</div>
					<ol class="border-t border-slate-300 dark:border-slate-700">
						{#each files as f, i (f.jugador)}
							{@const passa = passen.has(clauJugador(f.jugador))}
							<li class="flex items-center gap-2 border-b border-slate-200 px-1 py-1 text-sm last:border-0 dark:border-slate-800 {passa ? 'font-semibold' : ''}{seguit(f.jugador) ? ' bg-amber-100 dark:bg-amber-950' : ''}">
								<span class="w-4 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{i + 1}</span>
								<span class="min-w-0 flex-1 truncate">{f.jugador}</span>
								{#if passa}<span class="shrink-0 text-xs text-sky-700 dark:text-sky-300">passa</span>{/if}
								<span class="w-12 shrink-0 text-right text-xs tabular-nums text-slate-500 dark:text-slate-400">{f.pj ? mitjana3(f.mitjana) : '—'}</span>
								<span class="w-5 shrink-0 text-right text-sm font-semibold tabular-nums">{f.punts}</span>
							</li>
						{/each}
					</ol>
					<ul class="space-y-0.5 py-2 text-xs">
						{#each g.partides as p (p)}
							{@const feta = jugades.has(p)}
							<li class="flex items-center gap-2 rounded px-1 py-0.5 {darrer?.partida === p ? 'bg-sky-50 dark:bg-sky-950' : ''}">
								<span class="min-w-0 flex-1 truncate text-right {feta && guanya(p, true) ? 'font-bold' : ''}">{nomCurt(p.jugador_local)}</span>
								{#if feta}
									<span class="shrink-0 font-bold tabular-nums">{p.caramboles_local}–{p.caramboles_visitant}</span>
								{:else}
									<span class="shrink-0 text-slate-500 dark:text-slate-400">per jugar</span>
								{/if}
								<span class="min-w-0 flex-1 truncate {feta && guanya(p, false) ? 'font-bold' : ''}">{nomCurt(p.jugador_visitant)}</span>
							</li>
						{/each}
					</ul>
				</section>
			{/each}
		</div>
	{:else if fase}
		<ul class="border-y border-slate-300 dark:border-slate-700">
			{#each fase.partides as p (p)}
				{@const feta = jugades.has(p)}
				<li class="flex items-center gap-2 border-b border-slate-200 px-1 py-2 text-sm last:border-0 dark:border-slate-800 {darrer?.partida === p ? 'bg-sky-50 dark:bg-sky-950' : ''}">
					<span class="min-w-0 flex-1 truncate text-right {feta && guanya(p, true) ? 'font-bold' : feta ? 'text-slate-500 dark:text-slate-400' : ''}{seguit(p.jugador_local) ? ' bg-amber-100 dark:bg-amber-950' : ''}">{p.jugador_local}</span>
					{#if feta}
						<span class="fcb-xifra shrink-0 font-bold tabular-nums">{p.caramboles_local}–{p.caramboles_visitant}</span>
					{:else}
						<span class="shrink-0 text-xs text-slate-500 dark:text-slate-400">per jugar</span>
					{/if}
					<span class="min-w-0 flex-1 truncate {feta && guanya(p, false) ? 'font-bold' : feta ? 'text-slate-500 dark:text-slate-400' : ''}{seguit(p.jugador_visitant) ? ' bg-amber-100 dark:bg-amber-950' : ''}">{p.jugador_visitant}</span>
				</li>
			{/each}
		</ul>
		{#if faseAcabada && iFase === rep.fases.length - 1 && darrer}
			{@const f = darrer.partida}
			<p class="mt-3 text-sm">
				Guanya l'open <b>{guanya(f, true) ? f.jugador_local : guanya(f, false) ? f.jugador_visitant : '—'}</b>.
			</p>
		{/if}
	{/if}

	<!-- Els controls queden a baix i a mà mentre es baixa pels grups. -->
	<div class="sticky bottom-0 z-10 -mx-3 mt-4 border-t border-slate-300 bg-[var(--ag-ground)] px-3 py-2 md:-mx-6 md:px-6 dark:border-slate-700">
		<input
			type="range"
			min="0"
			max={total}
			bind:value={pas}
			oninput={atura}
			aria-label="Partida de la reproducció"
			class="mb-2 w-full accent-sky-600"
		/>
		<div class="flex items-center gap-2">
			<button type="button" class={boto} onclick={() => { atura(); if (pas > 0) pas -= 1; }} disabled={pas === 0} aria-label="Partida anterior">‹</button>
			{#if jugant}
				<button type="button" class="{boto} flex-1" onclick={atura}>Atura</button>
			{:else}
				<button type="button" class={botoPrincipal} onclick={reprodueix}>
					{pas >= total ? 'Torna a començar' : pas ? 'Continua' : 'Reprodueix'}
				</button>
			{/if}
			<button type="button" class={boto} onclick={() => { atura(); avança(); }} disabled={pas >= total} aria-label="Partida següent">›</button>
			<label class="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
				<span class="sr-only sm:not-sr-only">Velocitat</span>
				<select
					class="min-h-11 min-w-24 rounded border border-slate-300 bg-white px-2 text-sm dark:border-slate-600 dark:bg-slate-900"
					value={velocitat}
					onchange={(e) => canviaVelocitat(Number((e.target as HTMLSelectElement).value))}
				>
					<option value={2500}>Lenta</option>
					<option value={1200}>Normal</option>
					<option value={400}>Ràpida</option>
				</select>
			</label>
		</div>
		<p class="mt-1 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">Partida {pas} de {total}</p>
	</div>
{/if}
