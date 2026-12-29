import { describe, expect, it } from 'vitest';
import type { OpenLiveGroup, OpenLiveMatch, OpenLivePhase } from './db';
import { guanyadorsDeGrup, jugadorDelLloc, millorPartida, PREMIS_OPEN, tacadaMajor } from './premisOpen';

const partida = (a: string, ca: number, sa: number, b: string, cb: number, sb: number, entrades: number | null): OpenLiveMatch => ({
	player_a: a, player_b: b, punts_a: 0, punts_b: 0, caramboles_a: ca, caramboles_b: cb,
	serie_major_a: sa, serie_major_b: sb, entrades, arbitre: null, is_played: !!entrades
});
const grup = (label: string, primer: string, matches: OpenLiveMatch[], total = matches.length): OpenLiveGroup => ({
	label, url: '', venue: null, matches, n_matches_total: total,
	n_matches_played: matches.filter((m) => m.is_played).length,
	standings: [{ player_name: primer } as OpenLiveGroup['standings'][number]]
});
const fase = (kind: 'group' | 'ko', groups: OpenLiveGroup[], ko: OpenLiveMatch[] = []): OpenLivePhase => ({
	label: kind === 'group' ? 'PRÈVIA' : 'SETZENS', kind, url: '', groups, ko_matches: ko, is_active: false,
	provisional_qualifiers: [], provisional_matches: [], provisional_players: []
} as OpenLivePhase);

// Open 600 de Llinars, 2026: dues tacades de 8 a la prèvia i el 25 en 23 de López Peñarete.
const open = [
	fase('group', [
		grup('Grup AA', 'GRIS', [partida('GRIS', 25, 2, 'ALGÚ MÉS', 12, 2, 50)]),
		grup('Grup M', 'MARTÍNEZ', [partida('MARTÍNEZ', 25, 8, 'PUJOL', 12, 2, 40)]),
		grup('Grup N', 'ALBERICH', [partida('ALBERICH', 25, 8, 'BADIA', 15, 3, 27)]),
		grup('Grup T', 'LÓPEZ', [partida('LÓPEZ', 25, 7, 'CORDÓN', 10, 2, 23)]),
		grup('Grup Z', 'ALGÚ', [partida('ALGÚ', 25, 3, 'ALTRE', 9, 1, 50), partida('ALGÚ', 0, 0, 'TERCER', 0, 0, null)]),
		grup('RESERVATS', 'CAP', [])
	]),
	fase('ko', [], [partida('TORRENTS', 30, 5, 'ARBIOL', 23, 4, 32), partida('X', 0, 0, 'Y', 0, 0, null)])
];

describe('premis d\'un open', () => {
	it('la tacada major la comparteixen els qui empaten', () => {
		expect(tacadaMajor(open)).toEqual({ tacada: 8, jugadors: ['MARTÍNEZ', 'ALBERICH'] });
		expect(tacadaMajor([])).toBeNull();
	});

	it('la millor partida és la de més mitjana, no la de menys entrades de qui perd', () => {
		expect(millorPartida(open)).toMatchObject({ caramboles: 25, entrades: 23, jugadors: ['LÓPEZ'] });
	});

	it('només guanya el grup qui l\'ha acabat, els reservats no són un grup i AA va després de Z', () => {
		expect(guanyadorsDeGrup(open).map((g) => g.grup)).toEqual(['Grup M', 'Grup N', 'Grup T', 'Grup AA']);
	});

	it('un lloc provisional encara no té premiat', () => {
		const files = [
			{ position: 1, player_name: 'A', is_provisional_position: true },
			{ position: 9, player_name: 'B', is_provisional_position: false }
		] as Parameters<typeof jugadorDelLloc>[0];
		expect(jugadorDelLloc(files, 1)).toBeNull();
		expect(jugadorDelLloc(files, 9)).toBe('B');
	});

	it('l\'Open 600 reparteix 1.800 euros', () => {
		const p = PREMIS_OPEN[225];
		const llocs = p.llocs.reduce((s, l) => s + l.euros * (l.a - l.de + 1), 0);
		expect(llocs + p.tacada + p.millorPartida + 30 * p.guanyadorDeGrup).toBe(1800);
	});
});
