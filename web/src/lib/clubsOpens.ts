// Classificació de CLUBS als opens de 3 bandes, com el campionat de constructors:
// cada club suma els punts d'open (article XVII) de tots els seus jugadors, a
// cada open i a la temporada. L'open en curs hi entra amb la classificació
// provisional i es mou a cada ronda.

import { clubKey } from './search';

// Article XVII del Reglament Opens Tres Bandes (14-6-2025). Mirall de
// src/fcb_opens/reglament/puntuacio.py:points_for_position.
const PUNTS_EXPLICITS = [
	180, 165, 155, 155, 146, 144, 142, 140, 132, 131, 130, 129, 128, 127, 126, 125, 118, 117, 116, 115,
	114, 113, 112, 111, 110, 109, 108, 107, 106, 105, 104, 103, 95, 94, 93, 92, 91, 90, 89, 88, 87, 86,
	85, 84, 83, 82, 81, 80, 72, 71, 70, 69, 68, 67, 66, 65, 64, 63, 62, 61, 60, 59, 58, 57, 49, 48, 47,
	46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34
];

export function puntsOpen(posicio: number): number {
	if (!Number.isFinite(posicio) || posicio < 1) return 0;
	if (posicio <= 80) return PUNTS_EXPLICITS[posicio - 1];
	if (posicio <= 96) return 25;
	if (posicio <= 112) return 18;
	if (posicio <= 128) return 15;
	return 12;
}

/** Un jugador inscrit a un open. `punts` null = encara no té lloc (no suma). */
export interface InscritOpen {
	/** número de la FCB: identifica el jugador encara que el nom s'escrigui diferent */
	id?: string | null;
	nom: string;
	club: string;
	punts: number | null;
	posicio: number | null;
	/** encara en competició: els punts són els del lloc provisional */
	viu?: boolean;
}

export interface OpenClubs {
	open_id: number | string;
	nom: string;
	en_joc: boolean;
	inscrits: InscritOpen[];
}

/** Jugadors de cada club que sumen a cada open (els millors pels punts). */
export const MAX_PER_OPEN = 5;

/** Opens que compta la classificació general: els darrers, com el rànquing de jugadors (art. XVIII). */
export const OPENS_GENERAL = 5;

export interface FilaClub {
	clau: string;
	club: string;
	/** punts que compten: a cada open, els MAX_PER_OPEN millors del club */
	punts: number;
	/** punts de tots els inscrits, també els que no compten */
	punts_tots: number;
	/** part dels punts que encara és provisional (jugadors en joc) */
	punts_provisionals: number;
	inscripcions: number;
	per_inscrit: number;
	/** punts que compten a cada open, en l'ordre dels opens rebuts */
	per_open: (number | null)[];
	/** `punts`: els que compten; `fora`: els que ha fet sense comptar (no era dels millors del club) */
	jugadors: { nom: string; punts: number; fora: number; opens: number; viu: boolean }[];
}

/** Nom a ensenyar: el més repetit de les variants del club. */
function nomMesFrequent(comptador: Map<string, number>): string {
	return [...comptador.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))[0]?.[0] ?? '';
}

export function classificaClubs(opens: OpenClubs[], maxPerOpen = MAX_PER_OPEN): FilaClub[] {
	const acc = new Map<
		string,
		{
			noms: Map<string, number>;
			punts: number;
			tots: number;
			prov: number;
			inscripcions: number;
			per_open: (number | null)[];
			jugadors: Map<string, { nom: string; punts: number; fora: number; opens: number; viu: boolean }>;
		}
	>();
	opens.forEach((o, i) => {
		// Inscrits de cada club en aquest open, dels més punts als menys: només
		// sumen els `maxPerOpen` primers.
		const perClub = new Map<string, InscritOpen[]>();
		for (const ins of o.inscrits) {
			const clau = clubKey(ins.club ?? '');
			if (!clau) continue;
			if (!perClub.has(clau)) perClub.set(clau, []);
			perClub.get(clau)!.push(ins);
		}
		for (const [clau, llista] of perClub) {
			llista.sort((a, b) => (b.punts ?? 0) - (a.punts ?? 0));
			let c = acc.get(clau);
			if (!c) {
				c = { noms: new Map(), punts: 0, tots: 0, prov: 0, inscripcions: 0, per_open: opens.map(() => null), jugadors: new Map() };
				acc.set(clau, c);
			}
			llista.forEach((ins, k) => {
				c.noms.set(ins.club, (c.noms.get(ins.club) ?? 0) + 1);
				c.inscripcions += 1;
				const p = ins.punts ?? 0;
				const compta = k < maxPerOpen;
				c.tots += p;
				if (compta) {
					c.punts += p;
					if (ins.viu) c.prov += p;
				}
				c.per_open[i] = (c.per_open[i] ?? 0) + (compta ? p : 0);
				// Pel número de la FCB: «MARTÍNEZ CORTÉS, JHONY HANS» i «…, JOHNNY HANS»
				// són el mateix jugador escrit de dues maneres en dos opens.
				const clauJ = ins.id || ins.nom;
				const j = c.jugadors.get(clauJ) ?? { nom: ins.nom, punts: 0, fora: 0, opens: 0, viu: false };
				if (compta) j.punts += p;
				else j.fora += p;
				j.opens += 1;
				j.viu = j.viu || (compta && !!ins.viu);
				c.jugadors.set(clauJ, j);
			});
		}
	});
	return [...acc.entries()]
		.map(([clau, c]) => ({
			clau,
			club: nomMesFrequent(c.noms),
			punts: c.punts,
			punts_tots: c.tots,
			punts_provisionals: c.prov,
			inscripcions: c.inscripcions,
			// Per inscrit compta tothom, també els que no sumen: mesura la quantitat.
			per_inscrit: c.inscripcions ? c.tots / c.inscripcions : 0,
			per_open: c.per_open,
			jugadors: [...c.jugadors.values()].sort(
				(a, b) => b.punts - a.punts || b.fora - a.fora || a.nom.localeCompare(b.nom)
			)
		}))
		.sort((a, b) => b.punts - a.punts || b.per_inscrit - a.per_inscrit || a.club.localeCompare(b.club));
}

/** Open del circuit de 3 bandes (no femení), pel nom. Mirall del filtre del
 *  rànquing d'opens (cloud_sync `_no3b`): diu OPEN i no porta cap altra
 *  modalitat; alguns es diuen «OPEN MATARÓ», sense «tres bandes». */
const NO_3B = ['QUADRE', 'LLIURE', 'BANDA', 'QUILLES', 'ARTISTIC', 'BIATHL', '600', '71/2', '47/2'];
/** Zonals, provincials i júniors: diuen OPEN però no són Opens Catalans i no puntuen. */
const NO_CATALA = ['ZONA', 'PROVINCIAL', 'JUNIOR'];
export function esOpen3B(nom: string): boolean {
	const u = nom.normalize('NFD').replace(/\p{Diacritic}/gu, '').toUpperCase().replace(/TRES BANDES/g, '');
	return u.includes('OPEN') && !u.includes('FEMENI') && ![...NO_3B, ...NO_CATALA].some((m) => u.includes(m));
}

/** Nom d'open per comparar: sense accents, sense «- ÚNICA» ni espais de més. */
export function nomOpenComparable(s: string): string {
	return s
		.normalize('NFD')
		.replace(/\p{Diacritic}/gu, '')
		.toLowerCase()
		.replace(/\s*-\s*unica\s*$/, '')
		.replace(/\s+/g, ' ')
		.trim();
}

/** Cert si el nom d'un open de la taula `opens` és el d'una columna del rànquing
 *  (`detall.open`): el del rànquing pot portar encara el sufix redundant que
 *  `clean_torneig_nom` treu («VI OPEN MATARÓ "LES SANTES" - OPEN MATARÓ»). */
export function mateixOpen(nomOpens: string, nomRanquing: string): boolean {
	const a = nomOpenComparable(nomOpens);
	const b = nomOpenComparable(nomRanquing);
	return a === b || b.startsWith(a + ' -') || a.startsWith(b + ' -');
}

/** Inscrits d'un open en directe, a partir del payload d'open_live.
 *  La classificació provisional dona els punts (eliminats pel lloc final, en joc
 *  pel lloc provisional); el rànquing inicial completa els inscrits que encara no
 *  hi surten i el club que la classificació no porta. */
export function inscritsDelDirecte(payload: {
	player_ids?: Record<string, string>;
	classification?: { player_name: string; club: string; position: number; open_points: number; round_label: string }[];
	ranking_inicial?: { player_name: string; club?: string | null }[];
}): InscritOpen[] {
	// La FCB no escriu igual el nom a totes les llistes («GARCÍA ALARCÓN» i «GARCIA
	// ALARCÓN», «HERNÁNDEZ HDEZ» i «HERNÁNDEZ HERNÁNDEZ»): es compara el primer
	// cognom i el primer nom, sense accents (com `_nom_tou` a open_live.py).
	const clau = (n: string) => {
		const [cognoms = '', nom = ''] = n
			.normalize('NFD')
			.replace(/\p{Diacritic}/gu, '')
			.toUpperCase()
			.split(',');
		return `${cognoms.trim().split(/\s+/)[0] ?? ''}|${nom.trim().split(/\s+/)[0] ?? ''}`;
	};
	// Número de la FCB de cada jugador: pel nom exacte i, si no hi és, pel nom tolerant.
	const idTolerant = new Map<string, string>();
	for (const [nom, id] of Object.entries(payload.player_ids ?? {})) if (!idTolerant.has(clau(nom))) idTolerant.set(clau(nom), id);
	const idDe = (nom: string) => payload.player_ids?.[nom] ?? idTolerant.get(clau(nom)) ?? null;
	const clubInicial = new Map<string, string>();
	for (const r of payload.ranking_inicial ?? []) if (r.club) clubInicial.set(clau(r.player_name), r.club);
	const out = new Map<string, InscritOpen>();
	for (const c of payload.classification ?? []) {
		const k = clau(c.player_name);
		if (out.has(k)) continue;
		out.set(k, {
			id: idDe(c.player_name),
			nom: c.player_name,
			club: c.club || clubInicial.get(k) || '',
			punts: c.open_points,
			posicio: c.position,
			viu: c.round_label === 'EN JOC'
		});
	}
	for (const r of payload.ranking_inicial ?? []) {
		const k = clau(r.player_name);
		if (!out.has(k))
			out.set(k, {
				id: idDe(r.player_name),
				nom: r.player_name,
				club: r.club ?? '',
				punts: null,
				posicio: null
			});
	}
	return [...out.values()];
}

/** Nom curt d'un open per a les columnes: «OPEN TRES BANDES LLINARS - ÚNICA» → «Llinars». */
export function nomCurtOpen(nom: string): string {
	let s = nom.replace(/\s*-\s*[^-]*$/, (m) => (/UNICA|ÚNICA|DIVISI/i.test(m) ? '' : m));
	s = s.replace(/^.*?(TRES|3)\s*BANDES\s*/i, '').replace(/^OPEN\s+/i, '').trim() || nom;
	return s
		.toLowerCase()
		.replace(/(^|[\s'’(-])(\p{L})/gu, (_m, a, b) => a + b.toUpperCase())
		.replace(/\b(De|Del|D'|La|El|Les|Els|I)\b/g, (m) => m.toLowerCase());
}
