<script lang="ts">
	import type { SistemaIndex } from '$lib/sistemes/tipus';

	let { data } = $props();

	const normalitza = (s: string) =>
		s.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();

	let cerca = $state('');
	const terme = $derived(normalitza(cerca.trim()));

	const tots = $derived(
		data.families.flatMap((f) => f.sistemes.map((s) => ({ ...s, familia: f.nom })))
	);
	const resultats = $derived(
		terme
			? tots.filter((s) =>
					normalitza([s.nom, ...s.alies, s.trajectoria].join(' ')).includes(terme)
				)
			: []
	);
	const total = $derived(tots.length);

	const principals = (ss: SistemaIndex[]) => ss.filter((s) => s.prioritat !== 'curiositat');
	const curiositats = (ss: SistemaIndex[]) => ss.filter((s) => s.prioritat === 'curiositat');
</script>

<svelte:head><title>Sistemes de tres bandes · FCBillar</title></svelte:head>

<header class="mb-5">
	<h1 class="text-xl font-bold md:text-2xl">Sistemes de tres bandes</h1>
	<p class="mt-1 max-w-prose text-sm text-slate-600 dark:text-slate-300">
		{total} sistemes explicats a partir de {data.llibres.length} llibres i reculls. Quan un sistema surt
		a més d'un llibre, la fitxa els creua i diu on no coincideixen. Cada família comença pels
		essencials.
	</p>
</header>

<div class="mb-6">
	<label for="cerca-sistema" class="mb-1 block text-sm font-medium">Busca un sistema</label>
	<input
		id="cerca-sistema"
		type="search"
		bind:value={cerca}
		placeholder="Plus, 5 i mig, Tüzül, L-C-L…"
		autocomplete="off"
		class="min-h-11 w-full rounded-md border border-slate-300 bg-white px-3 text-base text-slate-900 placeholder:text-slate-500 focus:border-sky-600 focus:outline-none focus:ring-2 focus:ring-sky-600/40 sm:max-w-md dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-400"
	/>
</div>

{#snippet fila(s: SistemaIndex & { familia?: string })}
	<li>
		<a
			href="/sistemes/{s.id}"
			class="block rounded-md px-3 py-2.5 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-sky-600 dark:hover:bg-slate-800"
		>
			<span class="flex flex-wrap items-baseline gap-x-2">
				<span class="font-semibold text-slate-900 dark:text-slate-100">{s.nom}</span>
				{#if s.prioritat === 'essencial'}
					<span class="text-xs font-medium text-sky-700 dark:text-sky-300">Essencial</span>
				{/if}
				{#if s.familia}
					<span class="text-xs text-slate-500 dark:text-slate-400">{s.familia}</span>
				{/if}
			</span>
			<span class="mt-0.5 line-clamp-2 block text-sm text-slate-600 dark:text-slate-300">{s.resum}</span>
		</a>
	</li>
{/snippet}

{#if terme}
	<section aria-live="polite">
		<h2 class="mb-2 text-sm text-slate-600 dark:text-slate-300">
			{resultats.length === 1 ? '1 sistema' : `${resultats.length} sistemes`} amb «{cerca.trim()}»
		</h2>
		{#if resultats.length}
			<ul class="-mx-3">
				{#each resultats as s (s.id)}{@render fila(s)}{/each}
			</ul>
		{:else}
			<p class="text-sm text-slate-600 dark:text-slate-300">
				Cap nom ni àlies conté aquest text. Prova amb una part del nom o amb la trajectòria, per
				exemple «LKL».
			</p>
		{/if}
	</section>
{:else}
	<nav aria-label="Famílies" class="mb-6 flex flex-wrap gap-x-4 gap-y-1 text-sm">
		{#each data.families as f (f.id)}
			<a href="#{f.id}" class="py-1 text-sky-700 hover:underline dark:text-sky-300">{f.nom}</a>
		{/each}
	</nav>

	{#each data.families as f (f.id)}
		<section id={f.id} class="mb-8 scroll-mt-4 border-t border-slate-200 pt-5 dark:border-slate-800">
			<h2 class="text-lg font-bold">{f.nom}</h2>
			<p class="mt-1 mb-3 max-w-prose text-sm text-slate-600 dark:text-slate-300">{f.introduccio}</p>
			<ul class="-mx-3">
				{#each principals(f.sistemes) as s (s.id)}{@render fila(s)}{/each}
			</ul>
			{#if curiositats(f.sistemes).length}
				<details class="mt-2">
					<summary
						class="inline-flex min-h-11 cursor-pointer items-center text-sm font-medium text-slate-700 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
					>
						{curiositats(f.sistemes).length === 1
							? 'Mostra 1 curiositat'
							: `Mostra ${curiositats(f.sistemes).length} curiositats`}
					</summary>
					<ul class="-mx-3 mt-1">
						{#each curiositats(f.sistemes) as s (s.id)}{@render fila(s)}{/each}
					</ul>
				</details>
			{/if}
		</section>
	{/each}
{/if}
