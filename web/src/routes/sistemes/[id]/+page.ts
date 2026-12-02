import { error } from '@sveltejs/kit';
import families from '$lib/sistemes/dades/index.json';
import llibres from '$lib/sistemes/dades/llibres.json';
import type { Familia, Fitxa, Llibre } from '$lib/sistemes/tipus';

export const prerender = true;

// Cada fitxa és un JSON a part i es carrega només la que es mira.
// Ruta relativa: amb l'àlies $lib, a Windows el build barreja «d:» i «D:» i no resol.
const fitxes = import.meta.glob<Fitxa>('../../../lib/sistemes/dades/fitxes/*.json', {
	import: 'default'
});
const cami = (id: string) => `../../../lib/sistemes/dades/fitxes/${id}.json`;

export function entries() {
	return (families as Familia[]).flatMap((f) => f.sistemes.map((s) => ({ id: s.id })));
}

export async function load({ params }) {
	const carrega = fitxes[cami(params.id)];
	if (!carrega) error(404, 'Aquest sistema no existeix o encara no està revisat.');
	const fitxa = await carrega();

	const noms = Object.fromEntries(
		(families as Familia[]).flatMap((f) => f.sistemes.map((s) => [s.id, s.nom]))
	);
	const titols = Object.fromEntries((llibres as Llibre[]).map((l) => [l.id, l]));
	return { fitxa, noms, titols };
}
