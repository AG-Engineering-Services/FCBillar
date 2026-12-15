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

<nav aria-label="Sistemes" class="mb-4 flex overflow-x-auto overflow-y-hidden border-b border-slate-300 dark:border-slate-700">
	{#each seccions as s (s.href)}
		<a
			href={s.href}
			aria-current={s.match(path) ? 'page' : undefined}
			class="-mb-px inline-flex min-h-11 shrink-0 items-center whitespace-nowrap border-b-2 px-2.5 text-sm {s.match(path)
				? 'border-sky-600 font-semibold text-slate-900 dark:border-sky-400 dark:text-slate-100'
				: 'border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100'}"
			>{s.label}</a
		>
	{/each}
</nav>
