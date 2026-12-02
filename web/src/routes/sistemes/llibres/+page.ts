import families from '$lib/sistemes/dades/index.json';
import llibres from '$lib/sistemes/dades/llibres.json';
import type { Familia, Llibre } from '$lib/sistemes/tipus';

export const prerender = true;

export function load() {
	const noms = Object.fromEntries(
		(families as Familia[]).flatMap((f) => f.sistemes.map((s) => [s.id, s.nom]))
	);
	const ordenats = [...(llibres as Llibre[])].sort((a, b) => b.sistemes.length - a.sistemes.length);
	return { llibres: ordenats, noms };
}
