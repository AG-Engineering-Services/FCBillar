<script lang="ts">
	import { page } from '$app/stores';

	// Les fitxes dels llibres i el catàleg de vídeos coreans van en paral·lel.
	const seccions = [
		{
			href: '/sistemes',
			label: 'Sistemes',
			match: (p: string) =>
				p === '/sistemes' || (p.startsWith('/sistemes/') && !p.startsWith('/sistemes/llibres'))
		},
		{ href: '/sistemes/llibres', label: 'Llibres', match: (p: string) => p.startsWith('/sistemes/llibres') },
		{
			href: '/sistemes-coreans',
			label: 'Vídeos coreans',
			match: (p: string) => p.startsWith('/sistemes-coreans')
		}
	];
	const path = $derived($page.url.pathname);
</script>

<nav aria-label="Sistemes" class="mb-4 flex flex-wrap gap-2">
	{#each seccions as s (s.href)}
		<a
			href={s.href}
			aria-current={s.match(path) ? 'page' : undefined}
			class="inline-flex min-h-11 items-center rounded-sm px-3 py-1 text-sm {s.match(path)
				? 'bg-sky-600 text-white dark:bg-sky-500 dark:text-slate-900'
				: 'bg-slate-100 text-slate-600 hover:text-slate-900 dark:bg-slate-800 dark:text-slate-300 dark:hover:text-white'}"
			>{s.label}</a
		>
	{/each}
</nav>
