import { describe, expect, it } from 'vitest';
import type { ProvisionalRow } from './db';
import { defensa, idDefensada, type PartidaDefensada } from './defensa';

const fila = (n: number, post = 0): ProvisionalRow => ({
	player_fcb_id: '1',
	posicio_oficial: 10,
	mitjana_oficial: 0.6,
	posicio_provisional: 12,
	mitjana_provisional: post ? 0.3 : null,
	partides_post: post,
	window_game_ids: Array.from({ length: n }, (_, i) => `g${i + 1}`)
});
const partida = (caramboles1: number, caramboles2 = 5, player1_fcb_id = '1'): PartidaDefensada => ({
	id: 'g',
	caramboles1,
	caramboles2,
	player1_fcb_id,
	entrades: 50,
	data_partida: '2026-09-26'
});

describe('partida defensada', () => {
	it('és la més antiga, i només si la finestra és plena', () => {
		expect(idDefensada(fila(15), 1)).toBe('g15');
		expect(idDefensada(fila(12, 3), 1)).toBe('g12');
		expect(idDefensada(fila(14), 1)).toBeNull();
		expect(idDefensada(fila(10), 2)).toBe('g10');
		expect(idDefensada(fila(0, 15), 1)).toBeNull();
	});

	it('es marca quan se separa un quart de la mitjana', () => {
		expect(defensa(fila(15), partida(38))?.marca).toBe('alta');
		expect(defensa(fila(15), partida(37))?.marca).toBeNull();
		expect(defensa(fila(15), partida(23))?.marca).toBeNull();
		expect(defensa(fila(15), partida(22))?.marca).toBe('baixa');
	});

	it('compara amb la mitjana prevista si té partides noves', () => {
		expect(defensa(fila(12, 3), partida(28))?.marca).toBe('alta');
	});

	it('agafa les caramboles del seu costat', () => {
		expect(defensa(fila(15), partida(5, 30, '2'))?.mitjana).toBe(0.6);
		expect(defensa(fila(15), undefined)).toBeNull();
	});
});
