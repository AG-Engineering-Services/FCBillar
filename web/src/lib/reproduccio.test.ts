import { describe, expect, it } from 'vitest';
import type { OpenFase, OpenPartida } from './db';
import { classificacio, construeix, esGrupReal, faseJugada, jugadorsDeLaFase, type OpenGrupFila } from './reproduccio';

let n = 0;
const p = (fase_id: number, a: string, ca: number | null, b: string, cb: number | null, extra: Partial<OpenPartida> = {}): OpenPartida => ({
	open_id: 1,
	fase_id,
	ordre: ++n,
	grup_nom: null,
	jugador_local: a,
	caramboles_local: ca,
	jugador_visitant: b,
	caramboles_visitant: cb,
	entrades: 20,
	...extra
});

describe('construeix sense res publicat', () => {
	// Dos grups de tres (fase 10) i una final (fase 20): com un open antic.
	const partides = [
		p(10, 'B', 20, 'C', 15),
		p(10, 'A', 20, 'C', 10),
		p(10, 'A', 18, 'B', 20),
		p(10, 'E', 20, 'F', 12),
		p(10, 'D', 20, 'F', 5),
		p(10, 'D', 20, 'E', 19),
		p(20, 'B', 20, 'D', 17)
	];
	const r = construeix([], [], partides);

	it('ordena les fases per id i en dedueix el tipus', () => {
		expect(r.fases.map((f) => [f.nom, f.tipus])).toEqual([
			['Fase de grups', 'grups'],
			['Final', 'ko']
		]);
	});
	it('refà els grups de qui ha jugat contra qui', () => {
		expect(r.fases[0].grups.map((g) => g.jugadors.sort().join(''))).toEqual(['ABC', 'DEF']);
	});
	it('juga la primera partida de cada grup, després la segona…', () => {
		const ordre = r.passos.map((s) => `${s.partida.jugador_local}${s.partida.jugador_visitant}`);
		expect(ordre).toEqual(['BC', 'EF', 'AC', 'DF', 'AB', 'DE', 'BD']);
	});
	it('qui passa és qui juga la fase següent', () => {
		const seg = jugadorsDeLaFase(r.fases[1]);
		expect([...seg].sort()).toEqual(['B', 'D']);
	});
});

describe('construeix un open antic: una fase per grup i la final amb id baix', () => {
	const partides = [
		p(5, 'B', 30, 'E', 20),
		p(9, 'B', 20, 'C', 15),
		p(9, 'A', 20, 'C', 10),
		p(9, 'A', 18, 'B', 20),
		p(11, 'E', 20, 'F', 12),
		p(11, 'D', 20, 'F', 5),
		p(11, 'D', 20, 'E', 19),
		// Segona ronda de grups: hi torna B, que ja havia jugat el grup 9.
		p(14, 'B', 20, 'G', 10),
		p(14, 'H', 20, 'G', 10),
		p(14, 'B', 20, 'H', 10)
	];
	const r = construeix([], [], partides);

	it('posa els grups davant i la final al final', () => {
		expect(r.fases.map((f) => [f.nom, f.tipus, f.partides.length])).toEqual([
			['1a fase de grups', 'grups', 6],
			['2a fase de grups', 'grups', 3],
			['Final', 'ko', 1]
		]);
	});
	it('numera seguits els grups de la ronda', () => {
		expect(r.fases[0].grups.map((g) => g.nom)).toEqual(['Grup 1', 'Grup 2']);
	});
});

describe('construeix amb fases i grups publicats', () => {
	const fases: OpenFase[] = [
		{ open_id: 1, fase_id: 7, nom: 'PRÈVIA', tipus: 'grups', ordre: 1, data: null },
		{ open_id: 1, fase_id: 3, nom: 'QUARTS', tipus: 'ko', ordre: 2, data: null }
	];
	const partides = [
		p(3, 'A', 30, 'Z', 10),
		p(7, 'A', 20, 'B', 10, { grup_nom: 'Grup A' }),
		p(7, 'Á', 20, 'C', 10)
	];
	const grups = [{ fase_id: 7, grup_nom: 'Grup A', data: '2026-01-10', jugadors: [{ jugador: 'A' }, { jugador: 'B' }, { jugador: 'C' }] }];
	const r = construeix(fases, grups, partides);

	it("respecta l'ordre i el nom publicats", () => {
		expect(r.fases.map((f) => f.nom)).toEqual(['PRÈVIA', 'QUARTS']);
	});
	it('posa al grup del sorteig la partida que no el porta, encara que el nom tingui accent', () => {
		expect(r.fases[0].grups).toHaveLength(1);
		expect(r.fases[0].grups[0].partides).toHaveLength(2);
	});
});

describe('fases sense resultats', () => {
	it('deixa fora una fase amb totes les partides a 0–0', () => {
		const r = construeix([], [], [p(1, 'A', 20, 'B', 10), p(2, 'A', 0, 'B', 0), p(2, 'B', 0, 'C', 0)]);
		expect(r.fases.map((f) => f.fase_id)).toEqual([1]);
	});
});

describe('classificacio', () => {
	it('2 punts per victòria, 1 per empat, i després la mitjana', () => {
		const files = classificacio(
			['A', 'B', 'C'],
			[p(1, 'A', 20, 'B', 20, { entrades: 10 }), p(1, 'C', 20, 'A', 10, { entrades: 20 })]
		);
		expect(files.map((f) => [f.jugador, f.punts, f.pj])).toEqual([
			['C', 2, 1],
			['B', 1, 1],
			['A', 1, 2]
		]);
		expect(files[0].mitjana).toBe(1);
	});
	it('una partida sense resultat no compta', () => {
		const files = classificacio(['A', 'B'], [p(1, 'A', null, 'B', null)]);
		expect(files.every((f) => f.pj === 0)).toBe(true);
	});
});

describe('RESERVATS no és un grup', () => {
	it('esGrupReal descarta els reservats i deixa els grups', () => {
		expect(esGrupReal('RESERVATS')).toBe(false);
		expect(esGrupReal(' Reservats ')).toBe(false);
		expect(esGrupReal('Grup A')).toBe(true);
		expect(esGrupReal('GRUP G')).toBe(true);
		expect(esGrupReal(null)).toBe(true);
	});
	it('construeix no en fa cap grup', () => {
		const grups: OpenGrupFila[] = [
			{ fase_id: 10, grup_nom: 'Grup A', data: null, jugadors: [{ jugador: 'A' }, { jugador: 'B' }, { jugador: 'C' }] },
			{ fase_id: 10, grup_nom: 'RESERVATS', data: null, jugadors: [{ jugador: 'Z' }] }
		];
		const r = construeix([], grups, [p(10, 'A', 20, 'B', 10), p(10, 'A', 20, 'C', 12), p(10, 'B', 20, 'C', 15)]);
		expect(r.fases[0].grups.map((g) => g.nom)).not.toContain('RESERVATS');
	});
});

describe('faseJugada', () => {
	it('un sorteig sense partides no és jugat', () => {
		expect(faseJugada([{ punts: 0, mitjana: null }, { punts: null, mitjana: null }])).toBe(false);
	});
	it('amb una mitjana o un punt ja ho és', () => {
		expect(faseJugada([{ punts: 0, mitjana: null }, { punts: 0, mitjana: 0.4 }])).toBe(true);
		expect(faseJugada([{ punts: 2, mitjana: null }])).toBe(true);
	});
});
