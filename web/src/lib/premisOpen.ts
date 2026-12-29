import type { OpenLiveClassRow, OpenLiveMatch, OpenLivePhase } from './db';

/** Els premis en metàl·lic d'un open, tal com els anuncia l'organització. */
export type PremisOpen = {
	/** Per lloc a la classificació final: del `de` a l'`a`, tots dos inclosos. */
	llocs: { de: number; a: number; euros: number }[];
	tacada: number;
	millorPartida: number;
	/** A cada guanyador de grup de la prèvia. */
	guanyadorDeGrup: number;
};

/**
 * Per divisió de la federació. 225 és el II Open 600 de Llinars (desembre de
 * 2026): l'import ve del recordatori de premis del club.
 */
export const PREMIS_OPEN: Record<number, PremisOpen> = {
	225: {
		llocs: [
			{ de: 1, a: 1, euros: 375 },
			{ de: 2, a: 2, euros: 225 },
			{ de: 3, a: 3, euros: 150 },
			{ de: 4, a: 4, euros: 150 },
			{ de: 5, a: 8, euros: 75 }
		],
		tacada: 75,
		millorPartida: 75,
		guanyadorDeGrup: 15
	}
};

function* partidesJugades(phases: OpenLivePhase[]): Generator<OpenLiveMatch> {
	for (const ph of phases) {
		for (const g of ph.groups) for (const m of g.matches) if (m.is_played) yield m;
		for (const m of ph.ko_matches) if (m.is_played) yield m;
	}
}

/** La tacada més llarga de l'open i qui l'ha fet. Si empaten, tots. */
export function tacadaMajor(phases: OpenLivePhase[]): { tacada: number; jugadors: string[] } | null {
	let tacada = 0;
	let jugadors: string[] = [];
	for (const m of partidesJugades(phases)) {
		for (const [nom, sm] of [[m.player_a, m.serie_major_a], [m.player_b, m.serie_major_b]] as const) {
			if (!nom || !sm || sm < tacada) continue;
			if (sm > tacada) { tacada = sm; jugadors = []; }
			if (!jugadors.includes(nom)) jugadors.push(nom);
		}
	}
	return tacada ? { tacada, jugadors } : null;
}

/** La partida amb la mitjana més alta: caramboles entre entrades d'un jugador. */
export function millorPartida(
	phases: OpenLivePhase[]
): { mitjana: number; caramboles: number; entrades: number; jugadors: string[] } | null {
	let millor: { mitjana: number; caramboles: number; entrades: number; jugadors: string[] } | null = null;
	for (const m of partidesJugades(phases)) {
		if (!m.entrades) continue;
		for (const [nom, car] of [[m.player_a, m.caramboles_a], [m.player_b, m.caramboles_b]] as const) {
			if (!nom) continue;
			const mitjana = car / m.entrades;
			if (millor && mitjana < millor.mitjana) continue;
			if (!millor || mitjana > millor.mitjana) millor = { mitjana, caramboles: car, entrades: m.entrades, jugadors: [] };
			if (!millor.jugadors.includes(nom)) millor.jugadors.push(nom);
		}
	}
	return millor;
}

/** El primer de cada grup acabat de la darrera fase de grups: A, B… Z, AA, AB… */
export function guanyadorsDeGrup(phases: OpenLivePhase[]): { grup: string; jugador: string }[] {
	const previa = [...phases].reverse().find((ph) => ph.kind === 'group');
	if (!previa) return [];
	return previa.groups
		.filter((g) => !/^reservat/i.test(g.label.trim()))
		.filter((g) => g.n_matches_total > 0 && g.n_matches_played >= g.n_matches_total && g.standings.length)
		.map((g) => ({ grup: g.label, jugador: g.standings[0].player_name }))
		.sort((a, b) => a.grup.length - b.grup.length || a.grup.localeCompare(b.grup));
}

/** Qui ocupa un lloc amb premi, quan el lloc ja és ferm. */
export function jugadorDelLloc(classificacio: OpenLiveClassRow[], lloc: number): string | null {
	const fila = classificacio.find((r) => r.position === lloc);
	return fila && !fila.is_provisional_position ? fila.player_name : null;
}
