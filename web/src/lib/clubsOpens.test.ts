import { describe, expect, it } from 'vitest';
import { classificaClubs, esOpen3B, inscritsDelDirecte, mateixOpen, puntsOpen } from './clubsOpens';

describe('puntsOpen', () => {
	it('segueix la taula de l\'article XVII', () => {
		expect(puntsOpen(1)).toBe(180);
		expect(puntsOpen(4)).toBe(155);
		expect(puntsOpen(17)).toBe(118);
		expect(puntsOpen(80)).toBe(34);
		expect(puntsOpen(90)).toBe(25);
		expect(puntsOpen(200)).toBe(12);
	});
});

describe('classificaClubs', () => {
	const opens = [
		{
			open_id: 1,
			nom: 'OPEN A',
			en_joc: false,
			inscrits: [
				{ nom: 'X', club: 'C.B. BANYOLES', punts: 180, posicio: 1 },
				{ nom: 'Y', club: 'Club Billar Banyoles', punts: 95, posicio: 33 },
				{ nom: 'Z', club: 'C.B. MOLLET', punts: 165, posicio: 2 },
				{ nom: 'S', club: '', punts: 155, posicio: 3 }
			]
		},
		{
			open_id: 2,
			nom: 'OPEN B',
			en_joc: true,
			inscrits: [
				{ nom: 'X', club: 'C.B. BANYOLES', punts: 125, posicio: 16, viu: true },
				{ nom: 'Z', club: 'C.B. MOLLET', punts: 118, posicio: 17 },
				{ nom: 'W', club: 'C.B. MOLLET', punts: null, posicio: null }
			]
		}
	];
	const files = classificaClubs(opens);

	it('ajunta les variants del nom del club i suma els punts', () => {
		expect(files.map((f) => f.club)).toEqual(['C.B. BANYOLES', 'C.B. MOLLET']);
		expect(files[0].punts).toBe(400);
		expect(files[0].per_open).toEqual([275, 125]);
	});

	it('punts per inscrit i part provisional', () => {
		expect(files[0].inscripcions).toBe(3);
		expect(files[0].per_inscrit).toBeCloseTo(400 / 3);
		expect(files[0].punts_provisionals).toBe(125);
		expect(files[1].inscripcions).toBe(3);
		expect(files[1].punts).toBe(283);
	});

	it('sense club no compta', () => {
		expect(files.some((f) => f.jugadors.some((j) => j.nom === 'S'))).toBe(false);
	});
});

describe('club de cada open', () => {
	it('un jugador que canvia de club suma per al club amb qui va jugar cada open', () => {
		const files = classificaClubs([
			{ open_id: 1, nom: 'A', en_joc: false, inscrits: [{ nom: 'X', club: 'C.B. MOLLET', punts: 180, posicio: 1 }] },
			{ open_id: 2, nom: 'B', en_joc: false, inscrits: [{ nom: 'X', club: 'C.B. BANYOLES', punts: 165, posicio: 2 }] }
		]);
		const per = Object.fromEntries(files.map((f) => [f.club, f]));
		expect(per['C.B. MOLLET'].punts).toBe(180);
		expect(per['C.B. MOLLET'].per_open).toEqual([180, null]);
		expect(per['C.B. BANYOLES'].punts).toBe(165);
		expect(per['C.B. BANYOLES'].jugadors).toEqual([{ nom: 'X', punts: 165, fora: 0, opens: 1, viu: false }]);
	});
});

describe('només els 5 millors de cada club a cada open', () => {
	it('els altres no sumen però compten com a inscrits', () => {
		const inscrits = [180, 165, 155, 146, 144, 142, 140].map((punts, k) => ({
			nom: `J${k}`,
			club: 'C.B. SANT ADRIA',
			punts,
			posicio: k + 1
		}));
		const [f] = classificaClubs([{ open_id: 1, nom: 'A', en_joc: false, inscrits }]);
		expect(f.punts).toBe(180 + 165 + 155 + 146 + 144);
		expect(f.punts_tots).toBe(1072);
		expect(f.inscripcions).toBe(7);
		expect(f.per_inscrit).toBeCloseTo(1072 / 7);
		expect(f.jugadors.find((j) => j.nom === 'J6')).toEqual({ nom: 'J6', punts: 0, fora: 140, opens: 1, viu: false });
	});

	it('es pot triar quants sumen, o tots', () => {
		const inscrits = [180, 165, 155, 146, 144, 142, 140].map((punts, k) => ({
			nom: `J${k}`,
			club: 'C.B. SANT ADRIA',
			punts,
			posicio: k + 1
		}));
		const o = [{ open_id: 1, nom: 'A', en_joc: false, inscrits }];
		expect(classificaClubs(o, 6)[0].punts).toBe(1072 - 140);
		expect(classificaClubs(o, Infinity)[0].punts).toBe(1072);
	});
});

describe('el mateix jugador amb el nom escrit diferent', () => {
	it('es reconeix pel número de la FCB', () => {
		const [f] = classificaClubs([
			{ open_id: 1, nom: 'A', en_joc: false, inscrits: [{ id: '123', nom: 'MARTÍNEZ CORTÉS, JHONY HANS', club: 'INDEPENDENT', punts: 18, posicio: 100 }] },
			{ open_id: 2, nom: 'B', en_joc: false, inscrits: [{ id: '123', nom: 'MARTÍNEZ CORTÉS, JOHNNY HANS', club: 'INDEPENDENT', punts: 12, posicio: 130 }] }
		]);
		expect(f.jugadors).toHaveLength(1);
		expect(f.jugadors[0]).toMatchObject({ punts: 30, opens: 2 });
	});
});

describe('inscritsDelDirecte: número de la FCB', () => {
	it('també quan el rànquing inicial escriu el nom diferent', () => {
		const ins = inscritsDelDirecte({
			player_ids: { 'MARTÍNEZ CORTÉS, JOHNNY HANS': '123' },
			classification: [],
			ranking_inicial: [{ player_name: 'MARTINEZ CORTES, JOHNNY', club: 'INDEPENDENT' }]
		});
		expect(ins[0].id).toBe('123');
	});
});

describe('inscritsDelDirecte', () => {
	it('club del rànquing inicial i inscrits encara sense lloc', () => {
		const ins = inscritsDelDirecte({
			classification: [
				{ player_name: 'COROMINAS, ESTEVE', club: '', position: 4, open_points: 155, round_label: 'EN JOC' }
			],
			ranking_inicial: [
				{ player_name: 'COROMINAS, ESTEVE', club: 'C.B. BANYOLES' },
				{ player_name: 'CORÓMINAS FRANCH, ESTEVE', club: 'C.B. BANYOLES' },
				{ player_name: 'GÓMEZ, ALBERT', club: 'C.B. BANYOLES' }
			]
		});
		expect(ins).toEqual([
			{ id: null, nom: 'COROMINAS, ESTEVE', club: 'C.B. BANYOLES', punts: 155, posicio: 4, viu: true },
			{ id: null, nom: 'GÓMEZ, ALBERT', club: 'C.B. BANYOLES', punts: null, posicio: null }
		]);
	});
});

describe('esOpen3B', () => {
	it('només opens de 3 bandes no femenins', () => {
		expect(esOpen3B('OPEN TRES BANDES LLINARS - ÚNICA')).toBe(true);
		expect(esOpen3B('VI OPEN MATARÓ "LES SANTES"')).toBe(true);
		expect(esOpen3B('OPEN LLIURE PUNT D\'ATAC')).toBe(false);
		expect(esOpen3B("OPEN QUADRE 71/2 PUNT D'ATAC")).toBe(false);
		expect(esOpen3B('OPEN TRES BANDES FEMENÍ')).toBe(false);
		expect(esOpen3B('OPEN ZONA 2 3 BANDES - DIVISIÓ A')).toBe(false);
		expect(esOpen3B('3 BANDES - OPEN JUNIOR SANTS')).toBe(false);
		expect(esOpen3B('X OPEN PROVINCIAL - OPEN ZONA 1')).toBe(false);
	});
});

describe('mateixOpen', () => {
	it('casa el nom de la taula amb el del rànquing', () => {
		expect(mateixOpen('OPEN TRES BANDES SANT ADRIÀ', 'OPEN TRES BANDES SANT ADRIA')).toBe(true);
		expect(mateixOpen('VI OPEN MATARÓ "LES SANTES"', 'VI OPEN MATARÓ "LES SANTES" - OPEN MATARÓ')).toBe(true);
		expect(mateixOpen('OPEN TRES BANDES SANTS', 'OPEN TRES BANDES SANT ADRIA')).toBe(false);
	});
});
