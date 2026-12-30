import type { ProvisionalRow } from './db';

/** Quantes partides fan la mitjana del rànquing: 15 a tres bandes, 10 a la resta. */
export const midaFinestra = (modalitat: number) => (modalitat === 1 ? 15 : 10);

/** A partir de quina diferència amb la mitjana es marca: un quart. */
export const LLINDAR = 1 / 4;

export type PartidaDefensada = {
	id: string;
	caramboles1: number | null;
	caramboles2: number | null;
	player1_fcb_id: string | null;
	entrades: number | null;
	data_partida: string | null;
};

export type Defensa = {
	caramboles: number;
	entrades: number;
	mitjana: number;
	data: string | null;
	/** «alta»: molt per sobre de la seva mitjana, costa de mantenir. «baixa»: al revés. */
	marca: 'alta' | 'baixa' | null;
};

/**
 * La partida que «defensa»: la més antiga de les que li compten, que és la que en
 * sortirà quan en jugui una altra. Amb la finestra a mitges no en surt cap.
 */
export function idDefensada(r: ProvisionalRow, modalitat: number): string | null {
	const ids = r.window_game_ids ?? [];
	if (!ids.length || ids.length + (r.partides_post ?? 0) < midaFinestra(modalitat)) return null;
	return ids[ids.length - 1];
}

/** Compara la partida defensada amb la mitjana de les últimes, pendents incloses. */
export function defensa(r: ProvisionalRow, g: PartidaDefensada | undefined): Defensa | null {
	if (!g || !g.entrades) return null;
	const caramboles = g.player1_fcb_id === r.player_fcb_id ? g.caramboles1 : g.caramboles2;
	const ref = (r.partides_post ?? 0) > 0 ? r.mitjana_provisional : r.mitjana_oficial;
	if (caramboles == null || !ref) return null;
	const mitjana = caramboles / g.entrades;
	const marca =
		mitjana >= ref * (1 + LLINDAR) ? 'alta' : mitjana <= ref * (1 - LLINDAR) ? 'baixa' : null;
	return { caramboles, entrades: g.entrades, mitjana, data: g.data_partida, marca };
}
