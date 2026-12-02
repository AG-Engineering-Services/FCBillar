<script lang="ts">
	import SistemesNav from '$lib/sistemes/SistemesNav.svelte';
	let { children } = $props();
</script>

<SistemesNav />
{@render children()}
