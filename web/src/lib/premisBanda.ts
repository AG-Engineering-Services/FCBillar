export type FilaPremi = { player_name: string; position?: number | null };
export type PremiFila = { rank3b?: number; prize?: string };

/**
 * rank3b + premis «Millor 61-180» i «Millor 181+» per jugador. Mateixa lògica que
 * cloud_sync._assigna_premis_per_banda.
 *
 * Art. XIX.10 del reglament d'Opens: qui té caràcter de rànquing provisional
 * (`definitiva === false`) no té dret a cap dels dos premis. Si `definitiva` no
 * diu res del jugador (columna encara no publicada o sense entrada) no
 * s'exclou. Un definitiu sense posició continua a la banda 181+.
 */
export function premisPerBanda(
	classificacio: FilaPremi[],
	playerIds: Record<string, string | number | null | undefined>,
	posByFcbId: Map<string, number>,
	definitivaByFcbId: Map<string, boolean>
): Map<string, PremiFila> {
	const out = new Map<string, PremiFila>();
	let bestA: { pos: number; name: string } | null = null;
	let bestB: { pos: number; name: string } | null = null;
	for (const r of classificacio) {
		const fid = playerIds[r.player_name];
		const pos3b = fid != null ? posByFcbId.get(String(fid)) : undefined;
		const entry: PremiFila = {};
		if (pos3b != null) entry.rank3b = pos3b;
		out.set(r.player_name, entry);
		if (typeof r.position !== 'number') continue;
		if (fid != null && definitivaByFcbId.get(String(fid)) === false) continue;
		if (pos3b != null && pos3b >= 61 && pos3b <= 180) {
			if (bestA === null || r.position < bestA.pos) bestA = { pos: r.position, name: r.player_name };
		} else if (pos3b == null || pos3b >= 181) {
			if (bestB === null || r.position < bestB.pos) bestB = { pos: r.position, name: r.player_name };
		}
	}
	if (bestA) out.get(bestA.name)!.prize = 'Millor 61-180';
	if (bestB) out.get(bestB.name)!.prize = 'Millor 181+';
	return out;
}
