import families from '$lib/sistemes/dades/index.json';
import llibres from '$lib/sistemes/dades/llibres.json';
import type { Familia, Llibre } from '$lib/sistemes/tipus';

export const prerender = true;

export function load() {
	return { families: families as Familia[], llibres: llibres as Llibre[] };
}
