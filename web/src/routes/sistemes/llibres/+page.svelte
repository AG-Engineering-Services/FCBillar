<script lang="ts">
	let { data } = $props();
</script>

<svelte:head><title>Llibres · Sistemes · FCBillar</title></svelte:head>

<header class="mb-5">
	<h1 class="text-xl font-bold md:text-2xl">Llibres</h1>
	<p class="mt-1 max-w-prose text-sm text-slate-600 dark:text-slate-300">
		D'on surten les fitxes. Cada fitxa cita la pàgina de cada llibre, i aquí es veu quins sistemes
		explica cadascun, de més a menys.
	</p>
</header>

<ul class="space-y-2">
	{#each data.llibres as l (l.id)}
		<li class="border-b border-slate-200 pb-2 dark:border-slate-800">
			<details>
				<summary class="flex min-h-11 cursor-pointer flex-wrap items-baseline gap-x-3 py-1.5">
					<span class="font-semibold">{l.titol}</span>
					<span class="text-sm text-slate-600 dark:text-slate-300">{l.autor}</span>
					<span class="text-sm text-slate-500 dark:text-slate-400">
						{l.sistemes.length === 1 ? '1 sistema' : `${l.sistemes.length} sistemes`}
					</span>
				</summary>
				<ul class="mt-1 mb-2 flex flex-wrap gap-x-4 gap-y-1 pl-4 text-sm">
					{#each l.sistemes as id (id)}
						<li>
							<a href="/sistemes/{id}" class="inline-block py-1 text-sky-700 hover:underline dark:text-sky-300"
								>{data.noms[id] ?? id}</a
							>
						</li>
					{/each}
				</ul>
			</details>
		</li>
	{/each}
</ul>
