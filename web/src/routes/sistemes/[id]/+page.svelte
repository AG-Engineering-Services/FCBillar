<script lang="ts">
	import DiagramaSistema from '$lib/sistemes/DiagramaSistema.svelte';
	import { NOM_PRIORITAT } from '$lib/sistemes/tipus';

	let { data } = $props();
	const f = $derived(data.fitxa);

	const teNumeracio = $derived(!!f.numeracio.descripcio || f.numeracio.taules.length > 0);
	const teExecucio = $derived(!!(f.execucio.efecte || f.execucio.cop || f.execucio.presa_bola));

	// Índex de la fitxa: només les seccions que tenen contingut.
	const seccions = $derived(
		[
			{ id: 'quan', label: 'Quan es fa servir', hi: !!f.quan },
			{ id: 'formula', label: 'Fórmula', hi: !!f.formula.text },
			{ id: 'numeracio', label: 'Numeració', hi: teNumeracio },
			{ id: 'execucio', label: 'Com es tira', hi: teExecucio },
			{ id: 'passos', label: 'Pas a pas', hi: f.passos.length > 0 },
			{ id: 'exemples', label: 'Exemples', hi: f.exemples.length > 0 },
			{ id: 'correccions', label: 'Correccions', hi: f.correccions.length > 0 },
			{ id: 'errors', label: 'Errors habituals', hi: f.errors_habituals.length > 0 },
			{ id: 'consells', label: 'Consells', hi: f.consells.length > 0 },
			{ id: 'discrepancies', label: 'On no coincideixen els llibres', hi: f.discrepancies.length > 0 },
			{ id: 'fonts', label: 'Fonts', hi: f.fonts.length > 0 }
		].filter((s) => s.hi)
	);

	const h2 = 'scroll-mt-4 text-lg font-bold';
	const text = 'max-w-prose text-slate-700 dark:text-slate-300';
</script>

<svelte:head><title>{f.nom} · Sistemes · FCBillar</title></svelte:head>

<div class="lg:grid lg:grid-cols-[1fr_14rem] lg:gap-10">
	<article class="min-w-0">
		<header class="mb-6">
			<p class="text-sm">
				<a href="/sistemes#{f.familia}" class="inline-block py-2 text-sky-700 hover:underline dark:text-sky-300"
					>{f.familia_nom}</a
				>
				{#if f.pare && data.noms[f.pare]}
					<span class="text-slate-500 dark:text-slate-400">· variant de</span>
					<a href="/sistemes/{f.pare}" class="inline-block py-2 text-sky-700 hover:underline dark:text-sky-300"
						>{data.noms[f.pare]}</a
					>
				{/if}
			</p>
			<h1 class="mt-1 text-2xl font-bold md:text-3xl">{f.nom}</h1>
			{#if f.alies.length}
				<p class="mt-1 text-sm text-slate-600 dark:text-slate-300">
					També dit: {f.alies.join(' · ')}
				</p>
			{/if}
			<dl class="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm">
				<div class="flex gap-1.5">
					<dt class="text-slate-500 dark:text-slate-400">Prioritat</dt>
					<dd class="font-medium">{NOM_PRIORITAT[f.prioritat]}</dd>
				</div>
				{#if f.trajectoria}
					<div class="flex gap-1.5">
						<dt class="text-slate-500 dark:text-slate-400">Trajectòria</dt>
						<dd class="font-medium">{f.trajectoria}</dd>
					</div>
				{/if}
			</dl>
			<p class="mt-4 max-w-prose text-base leading-relaxed text-slate-800 dark:text-slate-200">
				{f.resum}
			</p>
		</header>

		<div class="space-y-9">
			{#if f.quan}
				<section id="quan">
					<h2 class={h2}>Quan es fa servir</h2>
					<p class="mt-2 {text}">{f.quan}</p>
				</section>
			{/if}

			{#if f.formula.text}
				<section id="formula">
					<h2 class={h2}>Fórmula</h2>
					<div
						class="mt-2 rounded-lg border border-sky-200 bg-sky-50 p-4 dark:border-sky-900 dark:bg-sky-950/40"
					>
						<p class="text-base font-semibold leading-relaxed text-slate-900 dark:text-slate-100">
							{f.formula.text}
						</p>
						{#if f.formula.variables.length}
							<dl class="mt-3 grid gap-x-4 gap-y-1.5 text-sm sm:grid-cols-[auto_1fr]">
								{#each f.formula.variables as v (v.nom)}
									<dt class="font-semibold text-sky-800 dark:text-sky-300">{v.nom}</dt>
									<dd class="mb-1 text-slate-700 sm:mb-0 dark:text-slate-300">{v.significat}</dd>
								{/each}
							</dl>
						{/if}
					</div>
				</section>
			{/if}

			{#if teNumeracio}
				<section id="numeracio">
					<h2 class={h2}>Numeració</h2>
					{#if f.numeracio.descripcio}<p class="mt-2 {text}">{f.numeracio.descripcio}</p>{/if}
					{#each f.numeracio.taules as t, i (i)}
						<div class="mt-4 overflow-x-auto">
							<table class="w-full min-w-[16rem] max-w-xl text-sm">
								<caption class="mb-1 text-left font-semibold">{t.banda}</caption>
								<thead>
									<tr class="border-b border-slate-300 text-left dark:border-slate-700">
										<th scope="col" class="py-1.5 pr-4 font-medium text-slate-500 dark:text-slate-400">Punt</th>
										<th scope="col" class="py-1.5 font-medium text-slate-500 dark:text-slate-400">Valor</th>
									</tr>
								</thead>
								<tbody>
									{#each t.valors as v, j (j)}
										<tr class="border-b border-slate-100 dark:border-slate-800">
											<td class="py-1.5 pr-4">{v.punt}</td>
											<td class="py-1.5 font-medium tabular-nums">{v.valor}</td>
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					{/each}
				</section>
			{/if}

			{#if teExecucio}
				<section id="execucio">
					<h2 class={h2}>Com es tira</h2>
					<dl class="mt-2 max-w-prose space-y-3">
						{#if f.execucio.efecte}
							<div><dt class="font-semibold">Efecte</dt><dd class={text}>{f.execucio.efecte}</dd></div>
						{/if}
						{#if f.execucio.cop}
							<div><dt class="font-semibold">Cop</dt><dd class={text}>{f.execucio.cop}</dd></div>
						{/if}
						{#if f.execucio.presa_bola}
							<div>
								<dt class="font-semibold">Presa de bola</dt>
								<dd class={text}>{f.execucio.presa_bola}</dd>
							</div>
						{/if}
					</dl>
				</section>
			{/if}

			{#if f.passos.length}
				<section id="passos">
					<h2 class={h2}>Pas a pas</h2>
					<ol class="mt-2 max-w-prose list-decimal space-y-1.5 pl-6 text-slate-700 dark:text-slate-300">
						{#each f.passos as p, i (i)}<li>{p}</li>{/each}
					</ol>
				</section>
			{/if}

			{#if f.exemples.length}
				<section id="exemples">
					<h2 class={h2}>Exemples</h2>
					<p class="mt-1 text-sm text-slate-600 dark:text-slate-300">
						Blanca: la teva bola. La línia clara és el recorregut de la blanca; la groga, el de la
						groga quan es mou. Taula vista des de dalt, amb la numeració de diamants al marc.
					</p>
					<div class="mt-4 space-y-8">
						{#each f.exemples as e, i (i)}
							<div class="grid gap-4 md:grid-cols-2 md:items-start">
								<div>
									<h3 class="font-semibold">Exemple {i + 1}</h3>
									<p class="mt-1 {text}">{e.enunciat}</p>
									{#if e.calcul}
										<p class="mt-2 rounded-md bg-slate-100 px-3 py-2 text-sm text-slate-800 dark:bg-slate-800 dark:text-slate-200">
											{e.calcul}
										</p>
									{/if}
								</div>
								{#if e.diagrama}<DiagramaSistema diagrama={e.diagrama} />{/if}
							</div>
						{/each}
					</div>
				</section>
			{/if}

			{#if f.correccions.length}
				<section id="correccions">
					<h2 class={h2}>Correccions</h2>
					<dl class="mt-2 max-w-prose divide-y divide-slate-200 dark:divide-slate-800">
						{#each f.correccions as c, i (i)}
							<div class="py-2.5">
								<dt class="font-semibold">{c.cas}</dt>
								<dd class="mt-0.5 {text}">{c.ajust}</dd>
							</div>
						{/each}
					</dl>
				</section>
			{/if}

			{#if f.errors_habituals.length}
				<section id="errors">
					<h2 class={h2}>Errors habituals</h2>
					<ul class="mt-2 max-w-prose list-disc space-y-1.5 pl-6 text-slate-700 dark:text-slate-300">
						{#each f.errors_habituals as e, i (i)}<li>{e}</li>{/each}
					</ul>
				</section>
			{/if}

			{#if f.consells.length}
				<section id="consells">
					<h2 class={h2}>Consells</h2>
					<ul class="mt-2 max-w-prose list-disc space-y-1.5 pl-6 text-slate-700 dark:text-slate-300">
						{#each f.consells as c, i (i)}<li>{c}</li>{/each}
					</ul>
				</section>
			{/if}

			{#if f.discrepancies.length}
				<section id="discrepancies">
					<h2 class={h2}>On no coincideixen els llibres</h2>
					<dl class="mt-2 max-w-prose divide-y divide-slate-200 dark:divide-slate-800">
						{#each f.discrepancies as d, i (i)}
							<div class="py-2.5">
								<dt class="font-semibold">{d.tema}</dt>
								<dd class="mt-0.5 {text}">{d.explicacio}</dd>
							</div>
						{/each}
					</dl>
				</section>
			{/if}

			{#if f.fonts.length}
				<section id="fonts">
					<h2 class={h2}>Fonts</h2>
					<ul class="mt-2 max-w-prose space-y-3">
						{#each f.fonts as font, i (i)}
							{@const llibre = data.titols[font.font]}
							<li class="text-sm">
								<p>
									<span class="font-semibold">{llibre?.titol ?? font.font}</span>
									{#if font.pagines}<span class="text-slate-600 dark:text-slate-300">, p. {font.pagines}</span>{/if}
								</p>
								{#if font.nom_original}
									<p class="text-slate-600 dark:text-slate-300">Hi surt com a «{font.nom_original}»</p>
								{/if}
								{#if font.aporta}<p class="mt-0.5 text-slate-700 dark:text-slate-300">{font.aporta}</p>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if f.relacionats.length}
				<section id="relacionats">
					<h2 class={h2}>Sistemes relacionats</h2>
					<ul class="mt-2 flex flex-wrap gap-2">
						{#each f.relacionats as r (r)}
							<li>
								<a
									href="/sistemes/{r}"
									class="inline-flex min-h-11 items-center rounded-sm bg-slate-100 px-3 text-sm text-slate-800 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
									>{data.noms[r] ?? r}</a
								>
							</li>
						{/each}
					</ul>
				</section>
			{/if}
		</div>
	</article>

	<nav aria-label="En aquesta fitxa" class="hidden lg:block">
		<div class="sticky top-4 border-l border-slate-200 pl-4 text-sm dark:border-slate-800">
			<p class="mb-2 font-semibold">En aquesta fitxa</p>
			<ul class="space-y-1.5">
				{#each seccions as s (s.id)}
					<li><a href="#{s.id}" class="text-slate-600 hover:text-sky-700 dark:text-slate-300 dark:hover:text-sky-300">{s.label}</a></li>
				{/each}
			</ul>
		</div>
	</nav>
</div>
