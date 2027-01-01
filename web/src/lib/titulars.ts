// Quins quatre jugadors d'un club és més probable que formin UN equip concret.
//
// L'ordre del club el fixa la federació a la llista d'inscrits i és fix tota la
// temporada. Aquell ordre diu a quins equips pot jugar cadascú:
//
//   del 1r al 3r    només a l'A
//   del 4t al 8è    a l'A i al B
//   del 9è al 12è   fins al C
//   del 13è al 16è  fins al D
//   del 17è endavant fins a l'E
//
// Repartint de dalt a baix, l'A s'endú el 1r, 2n i 3r —que no poden jugar
// enlloc més— i el millor que li queda, el 4t; al B li toquen del 5è al 8è. Que
// acabin sent blocs de quatre és la conseqüència, no la regla: els trams no són
// tots iguals (1-3 en són tres i 4-8 en són cinc) i amb un club curt de gent el
// repartiment ja no coincideix.
//
// Això val mentre no hi ha joc. A partir del tercer encontre de l'equip manen
// els quatre que MÉS hi han jugat: els clubs mouen gent entre equips i no sempre
// per l'ordre. De quin equip és cada partida ho diu l'encontre (`lliga_partides`
// porta el jugador local i el visitant, i l'encontre, quin equip és cadascú).
// És la mateixa regla que l'aplicació del club (NouProjecte, utils/titulars.ts).
//
// No és cap alineació oficial: la federació no en publica cap.

/** Quants jugadors formen un equip a la lliga de tres bandes. */
export const PER_EQUIP = 4;

/** A partir de quina posició del club es pot jugar a cada equip. */
export const PRIMERA_POSICIO: Readonly<Record<string, number>> = {
  A: 1,
  B: 4,
  C: 9,
  D: 13,
  E: 17,
};

/**
 * La lletra d'un equip: de «C.B. MATARO "B"», la B.
 *
 * Un club amb un sol equip no en porta —«C.B. BORGES»— i llavors és l'A: és
 * l'únic que té i s'enduu els primers.
 */
export function lletraEquip(nom: string): string {
  // El calendari l'escriu entre cometes («C.B. MATARO "B"») i la classificació
  // sense («C.B.MATARÓ B»). Sense cometes ha de ser una lletra sola al final.
  const m = /(?:"([A-Z])"|\s([A-F]))\s*$/.exec((nom ?? "").toUpperCase());
  return m?.[1] ?? m?.[2] ?? "A";
}

/** Si qui ocupa aquesta posició del club pot jugar en aquest equip. */
export function potJugarA(posicio: number, lletra: string): boolean {
  const minim = PRIMERA_POSICIO[lletra];
  // Una lletra que no coneixem no restringeix: val més marcar de més que amagar.
  return minim === undefined || posicio >= minim;
}

/**
 * Els quatre que li toquen a un equip repartint de dalt a baix.
 *
 * `posicions` són les que publica la federació. Es prenen tal com vénen i no es
 * renumeren: si la llista en salta alguna, el que val és el número escrit.
 */
export function repartiment(
  lletra: string,
  posicions: readonly number[],
): number[] {
  const lletres = Object.keys(PRIMERA_POSICIO);
  const fins = lletres.indexOf(lletra);
  if (fins < 0) return [];

  const lliures = new Set(posicions);
  let seves: number[] = [];
  for (const l of lletres.slice(0, fins + 1)) {
    seves = [...lliures]
      .sort((a, b) => a - b)
      .filter((p) => potJugarA(p, l))
      .slice(0, PER_EQUIP);
    for (const p of seves) lliures.delete(p);
  }
  return seves;
}

/** Un inscrit, amb el número que li dona la federació. */
export interface Inscrit {
  jugador: string;
  posicio: number;
}

/** A partir de quants encontres jugats es mira qui juga de debò. */
export const ENCONTRES_PER_FIAR_SE = 3;

/**
 * Els noms dels quatre que s'esperen en aquest equip.
 *
 * `partidesPerJugador` és quantes partides ha jugat cadascú AMB AQUEST EQUIP,
 * per la clau que torna `clau`; `encontresJugats`, quants encontres porta
 * l'equip. Amb menys de tres, o sense dades, mana l'ordre de la federació.
 *
 * `noDisponibles` són les claus de qui no s'espera aquesta jornada: ja l'ha
 * jugada amb un altre equip del club. El seu lloc l'agafa el següent.
 */
export function titulars(
  equip: string,
  plantilla: readonly Inscrit[],
  partidesPerJugador?: ReadonlyMap<string, number>,
  encontresJugats = 0,
  clau: (nom: string) => string = (n) => n,
  noDisponibles: ReadonlySet<string> = new Set(),
): Set<string> {
  const disponible = (j: Inscrit) => !noDisponibles.has(clau(j.jugador));
  if (partidesPerJugador && encontresJugats >= ENCONTRES_PER_FIAR_SE) {
    const jugats = plantilla
      .filter(disponible)
      .map(({ jugador }) => ({
        jugador,
        n: partidesPerJugador.get(clau(jugador)) ?? 0,
      }))
      .filter((x) => x.n > 0)
      // Si empaten, mana l'ordre de la llista: `sort` és estable.
      .sort((a, b) => b.n - a.n);
    if (jugats.length > 0)
      return new Set(jugats.slice(0, PER_EQUIP).map((x) => x.jugador));
  }
  const lletra = lletraEquip(equip);
  const tocades = new Set(
    repartiment(
      lletra,
      plantilla.map((j) => j.posicio),
    ),
  );
  const seus = plantilla.filter((j) => tocades.has(j.posicio));
  const queden = seus.filter(disponible);
  // Els que falten surten dels següents de la llista que hi poden jugar: els
  // de més amunt són d'un equip superior.
  const ultima = Math.max(0, ...seus.map((j) => j.posicio));
  const suplents = plantilla
    .filter((j) => j.posicio > ultima && potJugarA(j.posicio, lletra))
    .filter(disponible)
    .sort((a, b) => a.posicio - b.posicio)
    .slice(0, seus.length - queden.length);
  return new Set([...queden, ...suplents].map((j) => j.jugador));
}

/** Un encontre de lliga, amb el que cal per saber qui ha jugat quina jornada. */
export interface EncontreDeJornada {
  encontre_id: number;
  jornada: number | null;
  equip_local: string;
  equip_visitant: string;
  /** `null` mentre no s'ha jugat. */
  gols_local: number | null;
}

/** Una partida d'un encontre: qui hi jugava de local i qui de visitant. */
export interface PartidaDeJornada {
  encontre_id: number;
  jugador_local: string | null;
  jugador_visitant: string | null;
}

/** La propera jornada d'un equip: la més baixa de les que encara no ha jugat. */
export function properaJornada(
  equip: string,
  encontres: readonly EncontreDeJornada[],
): number | null {
  const pendents = encontres
    .filter(
      (e) =>
        (e.equip_local === equip || e.equip_visitant === equip) &&
        e.gols_local == null &&
        e.jornada != null,
    )
    .map((e) => e.jornada as number);
  return pendents.length ? Math.min(...pendents) : null;
}

/**
 * Els encontres d'una jornada que els equips d'un club ja han jugat.
 *
 * Un equip que avança el seu encontre gasta els jugadors que hi posa: aquella
 * jornada ja no poden jugar amb cap altre equip del club.
 */
export function encontresAvancats(
  jornada: number,
  equipsDelClub: ReadonlySet<string>,
  encontres: readonly EncontreDeJornada[],
): EncontreDeJornada[] {
  return encontres.filter(
    (e) =>
      e.jornada === jornada &&
      e.gols_local != null &&
      (equipsDelClub.has(e.equip_local) || equipsDelClub.has(e.equip_visitant)),
  );
}

/**
 * Amb quin equip del club ha jugat ja cadascú, a partir de les partides dels
 * encontres avançats. La clau és la que torna `clau` sobre el nom del jugador.
 */
export function jaHanJugat(
  avancats: readonly EncontreDeJornada[],
  equipsDelClub: ReadonlySet<string>,
  partides: readonly PartidaDeJornada[],
  clau: (nom: string) => string = (n) => n,
): Map<string, string> {
  const perEncontre = new Map(avancats.map((e) => [e.encontre_id, e]));
  const out = new Map<string, string>();
  for (const p of partides) {
    const e = perEncontre.get(p.encontre_id);
    if (!e) continue;
    if (equipsDelClub.has(e.equip_local) && p.jugador_local)
      out.set(clau(p.jugador_local), e.equip_local);
    if (equipsDelClub.has(e.equip_visitant) && p.jugador_visitant)
      out.set(clau(p.jugador_visitant), e.equip_visitant);
  }
  return out;
}
