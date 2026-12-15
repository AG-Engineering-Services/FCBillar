import { describe, expect, it } from 'vitest';
import { premisPerBanda } from './premisBanda';

const ids = { A: '1', B: '2', C: '3', E: '5' };
const pos = new Map([
	['1', 100],
	['2', 120],
	['3', 200]
]);
const files = (...n: [string, number][]) => n.map(([player_name, position]) => ({ player_name, position }));
const premis = (m: Map<string, { prize?: string }>) =>
	Object.fromEntries([...m].filter(([, v]) => v.prize).map(([k, v]) => [k, v.prize]));

describe('premisPerBanda', () => {
	it('un provisional ben classificat no guanya cap banda', () => {
		const m = premisPerBanda(files(['A', 1], ['B', 2], ['C', 3]), ids, pos, new Map([['1', false], ['3', false]]));
		expect(premis(m)).toEqual({ B: 'Millor 61-180' });
	});
	it('sense definitiva es comporta com abans', () => {
		const m = premisPerBanda(files(['A', 1], ['C', 2]), ids, pos, new Map());
		expect(premis(m)).toEqual({ A: 'Millor 61-180', C: 'Millor 181+' });
	});
	it('un definitiu sense posició continua a 181+', () => {
		const m = premisPerBanda(files(['E', 1], ['C', 2]), ids, pos, new Map([['5', true]]));
		expect(premis(m)).toEqual({ E: 'Millor 181+' });
	});
	it('un provisional sense posició no guanya', () => {
		const m = premisPerBanda(files(['E', 1], ['C', 2]), ids, pos, new Map([['5', false]]));
		expect(premis(m)).toEqual({ C: 'Millor 181+' });
	});
});
