<script lang="ts">
	import '../app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/stores';
	import { afterNavigate, beforeNavigate } from '$app/navigation';
	import { updated } from '$app/state';
	import { db } from '$lib/db';
	import { theme, toggleTheme } from '$lib/theme';
	import { esAdminLocal, marcaAdmin } from '$lib/admin';
	import Avisos from '$lib/components/Avisos.svelte';
	import EntradaAdmin from '$lib/components/EntradaAdmin.svelte';
	import ResultatsRecents from '$lib/components/ResultatsRecents.svelte';
	let { children } = $props();

	// La campana només surt als dispositius marcats d'administració: els avisos
	// són per a l'Albert, no per a la resta de qui té la PWA.
	let admin = $state(false);
	let entradaAdmin: EntradaAdmin | undefined = $state();
	onMount(() => {
		// `?admin` a l'adreça deixa la marca desada, no només per a aquella visita.
		if ($page.url.searchParams.has('admin')) marcaAdmin();
		admin = esAdminLocal($page.url);
	});

	// Punt vermell llampegant al costat d'"Opens" NOMÉS quan hi ha competició
	// activa ara mateix. Ho lliguem a la frescor de open_live: el cron només
	// refresca l'estat durant les finestres de competició (dv/ds/dg), així que
	// si el snapshot més recent és d'aquesta darrera hora i mitja, s'està jugant.
	// Fora de la finestra del workflow (ds i dg, de 06 a 21 UTC, més l'hora i
	// mitja de marge) no es pregunta: la resposta seria zero i la consulta
	// despertaria Neon a cada visita.
	let liveCount = $state(0);
	onMount(async () => {
		const ara = new Date();
		const dia = ara.getUTCDay();
		const hora = ara.getUTCHours();
		if ((dia !== 0 && dia !== 6) || hora < 6 || hora > 22) return;
		const since = new Date(Date.now() - 90 * 60 * 1000).toISOString();
		const { count } = await db
			.from('open_live')
			.select('fcb_division_id', { count: 'exact', head: true })
			.gte('captured_at', since);
		liveCount = count ?? 0;
	});

	// Versió nova desplegada: la PWA oberta la carrega sense que calgui tancar-la.
	// En tornar a primer pla es recarrega de seguida; mentre s'usa, al següent canvi de pàgina.
	beforeNavigate((nav) => {
		if (updated.current && !nav.willUnload && nav.to) {
			nav.cancel();
			location.href = nav.to.url.href;
		}
	});
	onMount(() => {
		const enTornar = async () => {
			if (document.visibilityState !== 'visible') return;
			navigator.serviceWorker?.getRegistration().then((r) => r?.update());
			if (await updated.check()) location.reload();
		};
		document.addEventListener('visibilitychange', enTornar);
		return () => document.removeEventListener('visibilitychange', enTornar);
	});

	// En canviar de pàgina, torna a dalt. EXCEPCIÓ: en navegacions enrere/endavant
	// (popstate) deixem que SvelteKit restauri la posició d'scroll on era l'usuari.
	afterNavigate((nav) => {
		// Al mòbil la fila de pestanyes es desplaça: que la secció actual hi sigui visible.
		document
			.querySelector('nav [aria-current="page"]')
			?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
		if (nav.type === 'popstate') return;
		if (typeof window !== 'undefined') window.scrollTo({ top: 0, left: 0 });
	});

	const tabs = [
		{ href: '/', label: 'Rànquings', match: (p: string) => p === '/' || p.startsWith('/jugador') },
		{ href: '/lliga', label: 'Lliga', match: (p: string) => p === '/lliga' || p.startsWith('/lliga/') },
		{ href: '/copa', label: 'Copa', match: (p: string) => p.startsWith('/copa') },
		{ href: '/opens', label: 'Opens', match: (p: string) => p.startsWith('/opens') },
		{ href: '/campionats', label: 'Camp. Cat.', match: (p: string) => p.startsWith('/campionats') },
		{ href: '/calendari', label: 'Calendari', match: (p: string) => p.startsWith('/calendari') },
		{ href: '/clubs', label: 'Clubs', match: (p: string) => p.startsWith('/clubs') },
		{ href: '/cerca', label: 'Cerca', match: (p: string) => p.startsWith('/cerca') },
		{ href: '/comparar', label: 'Comparar', match: (p: string) => p.startsWith('/comparar') },
		{ href: '/records', label: 'Rècords', match: (p: string) => p.startsWith('/records') },
		{ href: '/seguiment', label: '★ Seguits', match: (p: string) => p.startsWith('/seguiment') },
		{
			href: '/sistemes',
			label: 'Sistemes',
			match: (p: string) => p.startsWith('/sistemes') || p.startsWith('/traductor')
		}
	];
	const path = $derived($page.url.pathname);
	// Vista aïllada (/fitxa/[id]): sense capçalera/navbar, perquè no es pugui accedir
	// a cap altra secció de la PWA des d'aquí. El peu (autoria + avís de no distribució)
	// SÍ que s'hi mostra: no conté navegació i l'avís ha de sortir a totes les pàgines.
	const embed = $derived(path.startsWith('/fitxa'));
</script>

<div class="mx-auto flex min-h-full max-w-screen-sm flex-col md:max-w-3xl lg:max-w-6xl">
	<!-- Marca d'autoria. Surt a qualsevol captura de pantalla, que és per al que
	     serveix, però a la cantonada: al mig de la pàgina es barallava amb les
	     xifres, i aquí les files es llegeixen abans que la marca. No captura
	     clics i queda per sota de la capçalera enganxada. -->
	<div
		class="pointer-events-none fixed bottom-3 right-3 z-0 flex select-none items-center gap-2 opacity-[0.16] dark:opacity-[0.2]"
		aria-hidden="true"
	>
		<img src="/logo-ag.png" alt="" class="h-6 w-auto grayscale" />
		<span class="ag-et text-slate-900 dark:text-slate-100">Albert Gómez</span>
	</div>
	{#if !embed}
	<header
		class="ag-marca sticky top-0 z-10 border-b border-slate-200 bg-white/95 backdrop-blur dark:border-slate-700 dark:bg-slate-900/95"
	>
		<div class="flex items-center gap-2 px-4 md:px-6 md:pt-1">
			<svg viewBox="0 0 40 40" class="h-6 w-6 shrink-0 md:h-9 md:w-9" aria-hidden="true">
				<rect width="40" height="40" rx="10" fill="#0b3d2e" />
				<circle cx="20" cy="13.5" r="7" fill="#e0322a" />
				<circle cx="13.5" cy="24.5" r="7" fill="#f7f7f5" />
				<circle cx="26.5" cy="24.5" r="7" fill="#f3c623" />
				<circle cx="17.6" cy="11" r="2" fill="#fff" opacity="0.55" />
				<circle cx="11.2" cy="22" r="1.8" fill="#fff" opacity="0.7" />
				<circle cx="24.2" cy="22" r="1.8" fill="#fff" opacity="0.5" />
			</svg>
			<!-- Cinc tocs seguits obren l'entrada d'administració (vegeu EntradaAdmin).
			     És una drecera amagada a posta: no és cap control per a ningú més. -->
			<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
			<span class="select-none text-base font-bold tracking-tight md:text-lg" onclick={() => entradaAdmin?.toc()}
				>FCBillar</span
			>
			<span class="ag-et hidden sm:inline" title="Font de les dades"
				>Federació Catalana de Billar</span
			>
			<span class="ml-auto"></span>
			{#if admin}<Avisos />{:else}<EntradaAdmin bind:this={entradaAdmin} onAdmin={() => (admin = true)} />{/if}
			<button
				type="button"
				onclick={() => location.reload()}
				class="grid h-11 w-11 shrink-0 place-items-center rounded-sm text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
				aria-label="Recarrega les dades"
				title="Recarrega les dades"
			>
				<!-- fletxa circular: torna a llegir la pàgina i les dades -->
				<svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
					<path d="M21 12a9 9 0 1 1-2.64-6.36" />
					<path d="M21 3v6h-6" />
				</svg>
			</button>
			<button
				type="button"
				onclick={toggleTheme}
				class="-mr-2 grid h-11 w-11 shrink-0 place-items-center rounded-sm text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
				aria-label={$theme === 'dark' ? 'Mode clar' : 'Mode fosc'}
				title={$theme === 'dark' ? 'Mode clar' : 'Mode fosc'}
			>
				{#if $theme === 'dark'}
					<!-- sol: prem per passar a clar -->
					<svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
						<circle cx="12" cy="12" r="4" />
						<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
					</svg>
				{:else}
					<!-- lluna: prem per passar a fosc -->
					<svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
						<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
					</svg>
				{/if}
			</button>
		</div>
		<!-- Al mòbil, una sola fila que llisca: amb flex-wrap les 12 pestanyes feien
		     tres files i la capçalera enganxada es menjava la pantalla. -->
		<nav aria-label="Seccions" class="flex overflow-x-auto px-3 md:flex-wrap md:overflow-visible md:px-5">
			{#each tabs as t}
				<a
					href={t.href}
					aria-current={t.match(path) ? 'page' : undefined}
					class="ag-et -mb-px flex min-h-11 shrink-0 items-center whitespace-nowrap px-2.5 md:px-3 {t.match(path)
						? 'border-b-2 border-sky-600 text-sky-700 dark:border-sky-400 dark:text-sky-300'
						: 'border-b-2 border-transparent text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'}"
					>{t.label}{#if t.href === '/opens' && liveCount > 0}<span
							class="relative ml-1 inline-flex h-2 w-2 align-middle"
							aria-hidden="true"
							><span class="absolute inline-flex h-full w-full rounded-full bg-red-500 opacity-75 motion-safe:animate-ping"
							></span><span class="relative inline-flex h-2 w-2 rounded-full bg-red-500"></span></span
						><span class="sr-only"> (en directe ara)</span>{/if}</a
					>
			{/each}
		</nav>
	</header>
	{/if}
	<main class="flex-1 px-3 py-3 md:px-6 md:py-5">
		{@render children()}
	</main>
	{#if admin}<ResultatsRecents />{/if}
	<footer
		class="flex flex-col items-center gap-2 px-4 py-6 text-center text-[11px] text-slate-500 dark:text-slate-400"
	>
		<div class="flex items-center gap-2">
			<img src="/logo-ag.png" alt="Albert Gómez" class="h-5 w-auto opacity-70" />
			<span class="ag-et text-slate-500 dark:text-slate-400">Albert Gómez</span>
		</div>
		<p>© Albert Gómez. No se'n permet la distribució no autoritzada.</p>
		<p>Dades de la Federació Catalana de Billar · ús personal</p>
	</footer>
</div>

<style>
	@page {
		size: A4 portrait;
		margin: 8mm;
	}
	@media print {
		:global(header),
		:global(footer),
		:global(.pointer-events-none.fixed) {
			display: none !important;
		}
		:global(main) {
			padding: 0 !important;
		}
		:global(html) {
			font-size: 10pt;
		}
	}
</style>
