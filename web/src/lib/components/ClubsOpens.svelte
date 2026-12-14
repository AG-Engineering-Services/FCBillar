<script lang="ts">
	// Classificació de clubs als opens (vegeu $lib/clubsOpens): una fila per club,
	// i en obrir-la, els punts a cada open i els dels seus jugadors.
	import { classificaClubs, MAX_PER_OPEN, nomCurtOpen, type OpenClubs } from '$lib/clubsOpens';

	let { opens, temporada = false }: { opens: OpenClubs[]; temporada?: boolean } = $props();

	let ordre = $state<'punts' | 'inscrit'>('punts');
	// Quants jugadors de cada club sumen a cada open. Per defecte, MAX_PER_OPEN.
	const OPCIONS = [MAX_PER_OPEN, 6, 8, 10, Infinity];
	let maxim = $state(MAX_PER_OPEN);
	const tots = $derived(maxim === Infinity);
	let obert = $state<string | null>(null);

	const files = $derived.by(() => {
		const f = classificaClubs(opens, maxim);
		if (ordre === 'inscrit') f.sort((a, b) => b.per_inscrit - a.per_inscrit || b.punts - a.punts);
		return f;
	});
	const enJoc = $derived(opens.some((o) => o.en_joc));
	const fmt = (n: number) => n.toLocaleString('ca-ES', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
</script>

{#if !files.length}
	<p class="py-6 text-center text-sm text-slate-500 dark:text-slate-400">Encara no hi ha punts de cap club.</p>
{:else}
	<p class="mb-2 text-xs leading-snug text-slate-500 dark:text-slate-400">
		A cada open, cada club suma els punts d'open (article XVII del reglament) {tots ? 'de tots els seus jugadors' : `dels seus ${maxim} millors jugadors`}{temporada ? `, i la classificació general compta els ${opens.length} opens de la ronda triada al selector, els mateixos que el rànquing de jugadors` : ''}.
		<em>Per inscrit</em> divideix els punts de tots els inscrits, també els que no sumen, pel nombre d'inscripcions.
		{#if enJoc}L'open en curs hi compta amb la classificació provisional: els punts dels jugadors encara en joc (<span class="text-amber-600 dark:text-amber-400">*</span>) canvien a cada ronda.{/if}
	</p>
	<div class="mb-2 flex flex-wrap items-center gap-2 text-xs">
		<span id="clubs-maxim" class="font-medium text-slate-600 dark:text-slate-300">Sumen per club:</span>
		<div class="flex border-b border-slate-300 dark:border-slate-700" role="group" aria-labelledby="clubs-maxim">
			{#each OPCIONS as n (n)}
				<button
					type="button"
					class="-mb-px min-h-11 min-w-11 border-b-2 px-2 text-sm {maxim === n ? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100' : 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'}"
					aria-pressed={maxim === n}
					onclick={() => (maxim = n)}>{n === Infinity ? 'Tots' : n}</button
				>
			{/each}
		</div>
	</div>
	<div class="overflow-hidden rounded-xl bg-white dark:bg-slate-900 ring-1 ring-slate-200 dark:ring-slate-800">
		<div class="flex items-center gap-2 border-b border-slate-100 dark:border-slate-800 px-3 py-1.5 text-xs font-semibold text-slate-500 dark:text-slate-400">
			<span class="w-6 text-center">#</span>
			<span class="flex-1">Club</span>
			<span class="w-8 text-right" title="Inscripcions">Ins.</span>
			<button
				type="button"
				class="min-h-11 w-14 text-right {ordre === 'inscrit' ? 'font-semibold text-sky-700 dark:text-sky-300' : ''}"
				aria-pressed={ordre === 'inscrit'}
				onclick={() => (ordre = 'inscrit')}>Per ins.</button
			>
			<button
				type="button"
				class="min-h-11 w-14 text-right {ordre === 'punts' ? 'font-semibold text-sky-700 dark:text-sky-300' : ''}"
				aria-pressed={ordre === 'punts'}
				onclick={() => (ordre = 'punts')}>Punts</button
			>
		</div>
		<ol>
			{#each files as f, i (f.clau)}
				<li class="border-b border-slate-100 dark:border-slate-800 last:border-0">
					<button
						type="button"
						class="flex min-h-11 w-full items-center gap-2 px-3 py-2 text-left active:bg-slate-50 dark:active:bg-slate-800"
						aria-expanded={obert === f.clau}
						onclick={() => (obert = obert === f.clau ? null : f.clau)}
					>
						<span class="w-6 shrink-0 text-center text-sm font-semibold tabular-nums {i === 0 ? 'text-slate-900 dark:text-slate-100' : 'text-slate-500 dark:text-slate-400'}">{i + 1}</span>
						<span class="min-w-0 flex-1 break-words text-sm font-medium leading-tight">{f.club}</span>
						<span class="w-8 shrink-0 text-right text-xs tabular-nums text-slate-500 dark:text-slate-400">{f.inscripcions}</span>
						<span class="w-14 shrink-0 text-right font-mono text-xs tabular-nums text-slate-500 dark:text-slate-400">{fmt(f.per_inscrit)}</span>
						<span class="w-14 shrink-0 text-right text-sm font-semibold tabular-nums">
							{f.punts}{#if f.punts_provisionals}<span class="text-amber-600 dark:text-amber-400" title="Inclou {f.punts_provisionals} punts provisionals de jugadors encara en joc">*</span>{/if}
						</span>
					</button>
					{#if obert === f.clau}
						<div class="space-y-2 bg-slate-50 dark:bg-slate-800/50 px-3 py-2 text-xs">
							{#if temporada && opens.length > 1}
								<ul class="flex flex-wrap gap-1.5" aria-label="Punts a cada open">
									{#each opens as o, k (o.open_id)}
										<li class="rounded bg-white dark:bg-slate-900 px-1.5 py-0.5 ring-1 ring-slate-200 dark:ring-slate-700">
											<span class="text-slate-500 dark:text-slate-400">{nomCurtOpen(o.nom)}{o.en_joc ? ' · en joc' : ''}</span>
											<span class="ml-1 font-semibold tabular-nums">{f.per_open[k] ?? '—'}</span>
										</li>
									{/each}
								</ul>
							{/if}
							<ul class="space-y-0.5">
								{#each f.jugadors as j (j.nom)}
									<li class="flex items-baseline gap-2">
										<span class="min-w-0 flex-1 break-words">{j.nom}</span>
										{#if temporada}<span class="shrink-0 text-xs text-slate-500 dark:text-slate-400">{j.opens} {j.opens === 1 ? 'open' : 'opens'}</span>{/if}
										{#if j.fora}<span class="shrink-0 text-xs text-slate-500 dark:text-slate-400" title="Punts que no sumen: aquell open no era dels {maxim} millors del club">+{j.fora} no sumen</span>{/if}
										<span class="w-12 shrink-0 text-right font-semibold tabular-nums">{j.punts}{#if j.viu}<span class="text-amber-600 dark:text-amber-400">*</span>{/if}</span>
									</li>
								{/each}
							</ul>
						</div>
					{/if}
				</li>
			{/each}
		</ol>
	</div>
{/if}
