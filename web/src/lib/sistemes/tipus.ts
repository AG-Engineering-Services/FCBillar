// Forma de les dades que genera scripts/sistemes/exporta_fitxes.py.

export type Prioritat = 'essencial' | 'util' | 'curiositat';

export interface SistemaIndex {
	id: string;
	nom: string;
	alies: string[];
	prioritat: Prioritat;
	resum: string;
	trajectoria: string;
	fonts: string[];
}

export interface Familia {
	id: string;
	nom: string;
	introduccio: string;
	sistemes: SistemaIndex[];
}

export interface Llibre {
	id: string;
	titol: string;
	autor: string;
	sistemes: string[];
}

export interface Diagrama {
	boles: { b1: [number, number]; b2: [number, number]; b3: [number, number] };
	traca?: [number, number][];
	traca2?: [number, number][];
	nota?: string;
}

export interface Fitxa {
	id: string;
	nom: string;
	alies: string[];
	familia: string;
	familia_nom: string;
	prioritat: Prioritat;
	pare: string;
	resum: string;
	quan: string;
	trajectoria: string;
	numeracio: {
		descripcio: string;
		taules: { banda: string; valors: { punt: string; valor: string }[] }[];
	};
	formula: { text: string; variables: { nom: string; significat: string }[] };
	execucio: { efecte: string; cop: string; presa_bola: string };
	passos: string[];
	correccions: { cas: string; ajust: string }[];
	exemples: { enunciat: string; calcul: string; diagrama: Diagrama | null }[];
	errors_habituals: string[];
	consells: string[];
	discrepancies: { tema: string; explicacio: string }[];
	relacionats: string[];
	fonts: { font: string; pagines: string; nom_original: string; aporta: string }[];
}

export const NOM_PRIORITAT: Record<Prioritat, string> = {
	essencial: 'Essencial',
	util: 'Útil',
	curiositat: 'Curiositat'
};
