// Reproducció d'un open ja jugat, partida a partida.
//
// La federació no guarda l'hora de cada partida, però l'ordre es pot refer:
// les fases van una darrere l'altra, i dins d'una fase de grups tots els grups
// juguen alhora la primera partida, després la segona i després la tercera
// (2n-3r, 1r-perdedor, 1r-guanyador). Els grups de dies diferents van pel dia.
//
// Dels opens antics al núvol només hi ha les partides amb l'id de la fase: ni
// el nom de la fase, ni si és de grups o eliminatòria, ni el grup de cada
// partida. Tot això es dedueix de qui juga contra qui (vegeu `construeix`).
import type { OpenFase, OpenPartida } from '$lib/db';

/** Una fila de `open_grups`: qui hi ha a cada grup, publicat amb el sorteig. */
export interface OpenGrupFila {
	fase_id: number;
	grup_nom: string;
	data: string | null;
	jugadors: { jugador: string | null; player_fcb_id?: string | null }[] | null;
}

/**
 * Si el nom és el d'un grup de debò. La federació publica «RESERVATS» amb la
 * resta de grups, però són els jugadors de reserva, que no juguen entre ells:
 * no és un grup ni compta a cap rànquing de fase.
 */
export function esGrupReal(nom: string | null | undefined): boolean {
	return !/^\s*reservats?\s*$/i.test(nom ?? '');
}

/**
 * Si algú de la fase ja ha jugat. Un sorteig publicat sense cap partida jugada
 * porta tothom amb 0 punts i sense mitjana: ordenar-los no vol dir res.
 */
export function faseJugada(files: { punts: number | null; mitjana: number | null }[]): boolean {
	return files.some((r) => r.mitjana != null || (r.punts ?? 0) > 0);
}

export interface GrupRep {
	nom: string;
	data: string | null;
	jugadors: string[];
	partides: OpenPartida[];
}

export interface FaseRep {
	fase_id: number;
	nom: string;
	tipus: 'grups' | 'ko';
	grups: GrupRep[];
	/** Totes les partides de la fase, en l'ordre de la reproducció. */
	partides: OpenPartida[];
}

export interface PasRep {
	fase_id: number;
	grup: string | null;
	partida: OpenPartida;
}

export interface Reproduccio {
	fases: FaseRep[];
	/** Una entrada per partida, en l'ordre en què es van jugar. */
	passos: PasRep[];
}

export interface FilaClassificacio {
	jugador: string;
	pj: number;
	punts: number;
	caramboles: number;
	entrades: number;
	mitjana: number;
}

const NOMS_KO: Record<number, string> = {
	1: 'Final',
	2: 'Semifinals',
	4: 'Quarts',
	8: 'Vuitens',
	16: 'Setzens'
};

const clau = (s: string | null | undefined) =>
	(s ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toUpperCase().replace(/\s+/g, ' ').trim();

/** Els jugadors connectats per partides, cada grup en l'ordre en què surt. */
function components(partides: OpenPartida[]): string[][] {
	const pare = new Map<string, string>();
	const arrel = (x: string): string => {
		let r = x;
		while (pare.get(r) !== r) r = pare.get(r)!;
		pare.set(x, r);
		return r;
	};
	const ordre: string[] = [];
	for (const p of partides) {
		for (const j of [p.jugador_local, p.jugador_visitant]) {
			if (j && !pare.has(j)) {
				pare.set(j, j);
				ordre.push(j);
			}
		}
		if (p.jugador_local && p.jugador_visitant) {
			pare.set(arrel(p.jugador_local), arrel(p.jugador_visitant));
		}
	}
	const grups = new Map<string, string[]>();
	for (const j of ordre) {
		const r = arrel(j);
		if (!grups.has(r)) grups.set(r, []);
		grups.get(r)!.push(j);
	}
	return [...grups.values()];
}

/**
 * Les fases, els grups i l'ordre de les partides d'un open.
 *
 * Fa servir el que hi hagi publicat (`open_fases`, `open_grups`, el grup de
 * cada partida) i dedueix la resta:
 * - l'ordre de les fases, de l'id de la fase al portal, que creix amb el temps;
 * - si és eliminatòria: tots els jugadors hi juguen una sola partida;
 * - els grups: els jugadors que han jugat entre ells.
 */
export function construeix(
	fasesPublicades: OpenFase[],
	grupsPublicats: OpenGrupFila[],
	partides: OpenPartida[]
): Reproduccio {
	const perFase = new Map<number, OpenPartida[]>();
	for (const p of partides) {
		if (!perFase.has(p.fase_id)) perFase.set(p.fase_id, []);
		perFase.get(p.fase_id)!.push(p);
	}
	for (const [id, ps] of perFase) {
		// Una fase amb totes les partides a 0–0 es va programar però no hi ha cap
		// resultat: no es reprodueix.
		if (ps.every((p) => !p.caramboles_local && !p.caramboles_visitant)) perFase.delete(id);
		else ps.sort((a, b) => a.ordre - b.ordre);
	}
	const publicada = new Map(fasesPublicades.map((f) => [f.fase_id, f]));
	const totesPublicades = [...perFase.keys()].every((id) => publicada.has(id));
	const pla = totesPublicades ? plaPublicat(perFase, publicada) : plaDeduit(perFase);

	const fases: FaseRep[] = [];
	const passos: PasRep[] = [];
	for (const fp of pla) {
		const id = fp.fase_id;
		const ps = fp.partides;
		if (fp.tipus === 'ko') {
			fases.push({ fase_id: id, nom: fp.nom, tipus: 'ko', grups: [], partides: ps });
			for (const p of ps) passos.push({ fase_id: id, grup: null, partida: p });
			continue;
		}

		const grups = fp.grups ?? grupsDeLaFase(id, ps, components(ps), grupsPublicats);
		// Tots els grups d'un mateix dia juguen alhora: primera partida de cada
		// grup, després la segona, després la tercera.
		const ordenades: PasRep[] = [];
		const clauOrdre: [string, number, number][] = [];
		grups.forEach((g, gi) => {
			g.partides.forEach((p, r) => {
				ordenades.push({ fase_id: id, grup: g.nom, partida: p });
				clauOrdre.push([g.data ?? '', r, gi]);
			});
		});
		const idx = ordenades.map((_, i) => i);
		idx.sort((a, b) => {
			const [da, ra, ga] = clauOrdre[a];
			const [db, rb, gb] = clauOrdre[b];
			return da.localeCompare(db) || ra - rb || ga - gb;
		});
		const passosFase = idx.map((i) => ordenades[i]);
		passos.push(...passosFase);
		fases.push({ fase_id: id, nom: fp.nom, tipus: 'grups', grups, partides: passosFase.map((p) => p.partida) });
	}
	return { fases, passos };
}

interface FasePla {
	fase_id: number;
	nom: string;
	tipus: 'grups' | 'ko';
	partides: OpenPartida[];
	/** Els grups ja fets, quan la fase s'ha refet ajuntant fases d'un sol grup. */
	grups?: GrupRep[];
}

/** Totes les fases publicades: n'hi ha prou de seguir-ne l'ordre. */
function plaPublicat(perFase: Map<number, OpenPartida[]>, publicada: Map<number, OpenFase>): FasePla[] {
	const ids = [...perFase.keys()].sort((a, b) => {
		const oa = publicada.get(a)!.ordre;
		const ob = publicada.get(b)!.ordre;
		if (oa != null && ob != null && oa !== ob) return oa - ob;
		return a - b;
	});
	return ids.map((id) => {
		const f = publicada.get(id)!;
		return { fase_id: id, nom: f.nom, tipus: f.tipus === 'ko' ? 'ko' : 'grups', partides: perFase.get(id)! };
	});
}

/**
 * Sense fases publicades. Als opens antics la federació donava una fase a cada
 * grup, i les eliminatòries tenen ids més baixos que els grups: l'id no diu
 * l'ordre. Es refà així:
 * - l'eliminatòria és la cadena de fases d'una partida per jugador (16, 8, 4,
 *   2, 1) on els que juguen una ronda venen de l'anterior;
 * - la resta són grups, que van abans; un grup és d'una ronda posterior quan hi
 *   juga algú que ja havia jugat un grup anterior.
 */
function plaDeduit(perFase: Map<number, OpenPartida[]>): FasePla[] {
	const ids = [...perFase.keys()].sort((a, b) => a - b);
	const formaKo = (id: number) => {
		const ps = perFase.get(id)!;
		const comps = components(ps);
		return comps.every((c) => c.length === 2) && ps.length === comps.length;
	};
	const candidates = ids.filter(formaKo);
	const jugadorsDe = (id: number) =>
		new Set(perFase.get(id)!.flatMap((p) => [p.jugador_local, p.jugador_visitant]).filter(Boolean).map(clau));

	// La cadena es construeix des de la ronda més gran cap a la final.
	const cadena: number[] = [];
	const perMida = (n: number) => candidates.filter((id) => perFase.get(id)!.length === n);
	const mides = [...new Set(candidates.map((id) => perFase.get(id)!.length))].sort((a, b) => b - a);
	for (const mida of mides) {
		if (cadena.length === 0) {
			// Una ronda d'eliminatòria té una potència de dos de partides.
			if ((mida & (mida - 1)) !== 0) continue;
			const c = perMida(mida);
			if (c.length === 1) cadena.push(c[0]);
			continue;
		}
		const anterior = cadena.at(-1)!;
		if (mida * 2 !== perFase.get(anterior)!.length) continue;
		// Els que juguen aquesta ronda venen de l'anterior. No es demana que n'hagin
		// guanyat la partida: una no presentada hi consta com a 0–0, sense guanyador.
		const venen = jugadorsDe(anterior);
		const encaixa = perMida(mida).find((id) => [...jugadorsDe(id)].every((j) => venen.has(j)));
		if (encaixa != null) cadena.push(encaixa);
	}
	const enCadena = new Set(cadena);

	// Rondes de grups: una fase va després de qualsevol fase anterior amb qui comparteixi jugador.
	const deGrups = ids.filter((id) => !enCadena.has(id));
	const ronda = new Map<number, number>();
	for (const id of deGrups) {
		const meus = jugadorsDe(id);
		let r = 1;
		for (const ant of deGrups) {
			if (ant === id) break;
			if ([...jugadorsDe(ant)].some((j) => meus.has(j))) r = Math.max(r, ronda.get(ant)! + 1);
		}
		ronda.set(id, r);
	}
	const nRondes = Math.max(0, ...ronda.values());
	const pla: FasePla[] = [];
	for (let r = 1; r <= nRondes; r++) {
		const deLaRonda = deGrups.filter((id) => ronda.get(id) === r);
		const grups: GrupRep[] = [];
		for (const id of deLaRonda) {
			for (const g of grupsDeLaFase(id, perFase.get(id)!, components(perFase.get(id)!), [])) {
				// Els grups refets es numeren seguits per tota la ronda.
				grups.push({ ...g, nom: /^Grup \d+$/.test(g.nom) ? `Grup ${grups.length + 1}` : g.nom });
			}
		}
		pla.push({
			fase_id: deLaRonda[0],
			nom: nRondes === 1 ? 'Fase de grups' : `${r}a fase de grups`,
			tipus: 'grups',
			partides: deLaRonda.flatMap((id) => perFase.get(id)!),
			grups
		});
	}
	for (const id of cadena) {
		const ps = perFase.get(id)!;
		pla.push({ fase_id: id, nom: NOMS_KO[ps.length] ?? `Ronda de ${ps.length * 2}`, tipus: 'ko', partides: ps });
	}
	return pla;
}

function grupsDeLaFase(
	faseId: number,
	ps: OpenPartida[],
	comps: string[][],
	grupsPublicats: OpenGrupFila[]
): GrupRep[] {
	const publicats = grupsPublicats.filter((g) => g.fase_id === faseId && esGrupReal(g.grup_nom));
	const perNom = new Map<string, GrupRep>();
	const afegeix = (nom: string, data: string | null) => {
		if (!perNom.has(nom)) perNom.set(nom, { nom, data, jugadors: [], partides: [] });
		return perNom.get(nom)!;
	};
	for (const g of publicats) {
		const gr = afegeix(g.grup_nom, g.data);
		for (const j of g.jugadors ?? []) if (j.jugador) gr.jugadors.push(j.jugador);
	}
	// Grup de cada jugador segons el sorteig publicat, per si la partida no el porta.
	const grupDelJugador = new Map<string, string>();
	for (const g of perNom.values()) for (const j of g.jugadors) grupDelJugador.set(clau(j), g.nom);

	const sobrants: OpenPartida[] = [];
	for (const p of ps) {
		const nom = p.grup_nom ?? grupDelJugador.get(clau(p.jugador_local)) ?? grupDelJugador.get(clau(p.jugador_visitant));
		if (nom) afegeix(nom, null).partides.push(p);
		else sobrants.push(p);
	}
	if (sobrants.length) {
		// Sense grup publicat: un grup per cada colla de jugadors que han jugat entre ells.
		let n = perNom.size;
		for (const c of components(sobrants)) {
			n += 1;
			const gr = afegeix(`Grup ${n}`, null);
			const dins = new Set(c);
			gr.partides.push(...sobrants.filter((p) => p.jugador_local && dins.has(p.jugador_local)));
		}
	}
	for (const g of perNom.values()) {
		const vistos = new Set(g.jugadors.map(clau));
		for (const p of g.partides) {
			for (const j of [p.jugador_local, p.jugador_visitant]) {
				if (j && !vistos.has(clau(j))) {
					vistos.add(clau(j));
					g.jugadors.push(j);
				}
			}
		}
	}
	// Un «grup» del sorteig sense cap partida és la llista dels que entren més
	// tard, no un grup que es jugui.
	// Per nom, com els escriu la federació: A…Z, després AA, AB…; o 1, 2… 10.
	return [...perNom.values()]
		.filter((g) => g.partides.length)
		.sort((a, b) => a.nom.length - b.nom.length || a.nom.localeCompare(b.nom));
}

/** Si la partida té resultat: les no presentades arriben sense caramboles. */
export function jugada(p: OpenPartida): boolean {
	return p.caramboles_local != null && p.caramboles_visitant != null;
}

/**
 * La classificació d'un grup amb les partides jugades fins ara: 2 punts per
 * victòria, 1 per empat; després, la mitjana. És la provisional del moment;
 * la federació hi afegeix desempats que aquí no es poden refer.
 */
export function classificacio(jugadors: string[], jugades: OpenPartida[]): FilaClassificacio[] {
	const files = new Map<string, FilaClassificacio>();
	const fila = (j: string) => {
		const k = clau(j);
		if (!files.has(k)) files.set(k, { jugador: j, pj: 0, punts: 0, caramboles: 0, entrades: 0, mitjana: 0 });
		return files.get(k)!;
	};
	for (const j of jugadors) fila(j);
	for (const p of jugades) {
		if (!jugada(p) || !p.jugador_local || !p.jugador_visitant) continue;
		const a = fila(p.jugador_local);
		const b = fila(p.jugador_visitant);
		const ca = p.caramboles_local!;
		const cb = p.caramboles_visitant!;
		a.pj += 1;
		b.pj += 1;
		a.caramboles += ca;
		b.caramboles += cb;
		a.entrades += p.entrades ?? 0;
		b.entrades += p.entrades ?? 0;
		if (ca > cb) a.punts += 2;
		else if (cb > ca) b.punts += 2;
		else {
			a.punts += 1;
			b.punts += 1;
		}
	}
	for (const f of files.values()) f.mitjana = f.entrades ? f.caramboles / f.entrades : 0;
	return [...files.values()].sort((x, y) => y.punts - x.punts || y.mitjana - x.mitjana);
}

/** Els jugadors que surten en una fase: per dir qui ha passat de l'anterior. */
export function jugadorsDeLaFase(f: FaseRep): Set<string> {
	const s = new Set<string>();
	for (const p of f.partides) {
		if (p.jugador_local) s.add(clau(p.jugador_local));
		if (p.jugador_visitant) s.add(clau(p.jugador_visitant));
	}
	for (const g of f.grups) for (const j of g.jugadors) s.add(clau(j));
	return s;
}

export { clau as clauJugador };
