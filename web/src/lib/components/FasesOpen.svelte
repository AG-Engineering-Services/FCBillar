<script lang="ts">
	// Com ha anat l'open fase a fase, amb totes les partides que s'han jugat:
	// la foto final de la reproducció. Les fases i els grups es fan igual que
	// allà (`construeix`), també als opens antics on s'han de deduir.
	import { mitjana3 } from '$lib/formats';
	import type { OpenPartida } from '$lib/db';
	import {
		classificacio,
		clauJugador,
		jugada,
		jugadorsDeLaFase,
		type Reproduccio
	} from '$lib/reproduccio';

	let { rep, idDe }: { rep: Reproduccio; idDe: Map<string, string> } = $props();

	// S'obre la darrera fase: en un open acabat és la final, i en un de
	// mig jugar és la que s'està jugant.
	let triada = $state<number | null>(null);
	const iFase = $derived.by(() => {
		const i = rep.fases.findIndex((f) => f.fase_id === triada);
		return i >= 0 ? i : rep.fases.length - 1;
	});
	const fase = $derived(rep.fases[iFase]);
	const seguent = $derived(rep.fases[iFase + 1]);
	/** Qui passa: els que surten a la fase següent. Sense fase següent, ningú. */
	const passen = $derived(seguent ? jugadorsDeLaFase(seguent) : new Set<string>());

	/** 2026-11-22 → 22/11/2026. */
	const dataDma = (d: string) => d.slice(0, 10).split('-').reverse().join('/');
	const nomCurt = (n: string | null) => (n ?? '—').split(',')[0];
	const guanya = (p: OpenPartida, local: boolean) =>
		jugada(p) &&
		(local ? p.caramboles_local! > p.caramboles_visitant! : p.caramboles_visitant! > p.caramboles_local!);
	const id = (nom: string | null) => (nom ? idDe.get(clauJugador(nom)) : undefined);
	const final = $derived.by(() => {
		const darrera = rep.fases.at(-1);
		if (darrera?.tipus !== 'ko' || darrera.partides.length !== 1) return null;
		const p = darrera.partides[0];
		return guanya(p, true) ? p.jugador_local : guanya(p, false) ? p.jugador_visitant : null;
	});

	const pestanya = (actiu: boolean) =>
		`-mb-px min-h-11 shrink-0 whitespace-nowrap border-b-2 px-2.5 text-sm ${
			actiu
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'
		}`;
</script>

{#snippet nomJugador(nom: string, curt = false)}
	{@const i = id(nom)}
	{#if i}
		<a href="/jugador/{i}" class="underline decoration-slate-300 dark:decoration-slate-600">{curt ? nomCurt(nom) : nom}</a>
	{:else}
		{curt ? nomCurt(nom) : nom}
	{/if}
{/snippet}

<div class="mb-3 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
	{#each rep.fases as f, i (f.fase_id)}
		<button type="button" class={pestanya(i === iFase)} aria-pressed={i === iFase} onclick={() => (triada = f.fase_id)}>
			{f.nom}
		</button>
	{/each}
</div>

{#if fase?.tipus === 'grups'}
	<p class="mb-2 text-xs text-slate-500 dark:text-slate-400">
		{fase.grups.length === 1 ? '1 grup.' : `${fase.grups.length} grups.`}
		{#if seguent}Els marcats amb «passa» van jugar {seguent.nom}.{/if}
		L'ordre dins del grup és per punts i mitjana: la federació hi aplica desempats que aquí no es poden refer.
	</p>
	<div class="grid gap-3 sm:grid-cols-2">
		{#each fase.grups as g (g.nom)}
			{@const jugades = g.partides.filter(jugada)}
			{@const files = classificacio(g.jugadors, jugades)}
			<section class="fcb-grup min-w-0 border-t-2 border-slate-400 dark:border-slate-500">
				<div class="flex items-baseline justify-between gap-2 py-1">
					<h3 class="font-bold">{g.nom}</h3>
					{#if jugades.length < g.partides.length}
						<span class="text-xs text-slate-500 dark:text-slate-400">{jugades.length} de {g.partides.length} partides</span>
					{:else if g.data}
						<span class="text-xs text-slate-500 dark:text-slate-400">{dataDma(g.data)}</span>
					{/if}
				</div>
				<ol class="border-t border-slate-300 dark:border-slate-700">
					{#each files as f, i (f.jugador)}
						{@const passa = passen.has(clauJugador(f.jugador))}
						<li class="flex items-center gap-2 border-b border-slate-200 px-1 py-1 text-sm last:border-0 dark:border-slate-800 {passa ? 'font-semibold' : ''}">
							<span class="w-4 text-center text-xs tabular-nums text-slate-500 dark:text-slate-400">{i + 1}</span>
							<span class="min-w-0 flex-1 truncate">{@render nomJugador(f.jugador)}</span>
							{#if passa}<span class="shrink-0 text-xs text-sky-700 dark:text-sky-300">passa</span>{/if}
							<span class="w-12 shrink-0 text-right text-xs tabular-nums text-slate-500 dark:text-slate-400">{f.pj ? mitjana3(f.mitjana) : '—'}</span>
							<span class="w-5 shrink-0 text-right text-sm font-semibold tabular-nums">{f.punts}</span>
						</li>
					{/each}
				</ol>
				<ul class="space-y-0.5 py-2 text-xs">
					{#each g.partides as p (p)}
						{@const feta = jugada(p)}
						<li class="flex items-center gap-2 px-1 py-0.5">
							<span class="min-w-0 flex-1 truncate text-right {feta && guanya(p, true) ? 'font-bold' : ''}">{nomCurt(p.jugador_local)}</span>
							{#if feta}
								<span class="shrink-0 font-bold tabular-nums">{p.caramboles_local}–{p.caramboles_visitant}</span>
							{:else}
								<span class="shrink-0 text-slate-500 dark:text-slate-400">per jugar</span>
							{/if}
							<span class="min-w-0 flex-1 truncate {feta && guanya(p, false) ? 'font-bold' : ''}">{nomCurt(p.jugador_visitant)}</span>
							{#if feta && p.entrades}<span class="w-10 shrink-0 text-right text-slate-500 dark:text-slate-400">{p.entrades} e.</span>{/if}
						</li>
					{/each}
				</ul>
			</section>
		{/each}
	</div>
{:else if fase}
	<ul class="border-y border-slate-300 dark:border-slate-700">
		{#each fase.partides as p (p)}
			{@const feta = jugada(p)}
			<li class="flex items-center gap-2 border-b border-slate-200 px-1 py-2 text-sm last:border-0 dark:border-slate-800">
				<span class="min-w-0 flex-1 truncate text-right {feta && guanya(p, true) ? 'font-bold' : feta ? 'text-slate-500 dark:text-slate-400' : ''}">{@render nomJugador(p.jugador_local ?? '—')}</span>
				{#if feta}
					<span class="fcb-xifra shrink-0 font-bold tabular-nums">{p.caramboles_local}–{p.caramboles_visitant}</span>
				{:else}
					<span class="shrink-0 text-xs text-slate-500 dark:text-slate-400">per jugar</span>
				{/if}
				<span class="min-w-0 flex-1 truncate {feta && guanya(p, false) ? 'font-bold' : feta ? 'text-slate-500 dark:text-slate-400' : ''}">{@render nomJugador(p.jugador_visitant ?? '—')}</span>
			</li>
		{/each}
	</ul>
	{#if iFase === rep.fases.length - 1 && final}
		<p class="mt-3 text-sm">Guanya l'open <b>{final}</b>.</p>
	{/if}
{/if}
