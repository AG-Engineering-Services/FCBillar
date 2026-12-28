// Client del Data API de Neon, fixat al schema `fcbillar` (només lectura via
// RLS). Les variables surten de l'entorn: del .env.local en dev i de les env
// vars de Vercel en desplegament.
//
// El Data API de Neon exigeix un JWT a cada petició: no té equivalent de l'anon
// key de Supabase. `PUBLIC_NEON_ANON_TOKEN` fa el mateix paper —és una credencial
// pública que viatja al navegador— amb el claim `role: anon`, i qui la tingui
// només pot llegir el que les polítiques RLS li permetin. Es verifica contra el
// JWKS de static/.well-known/, i es revoca canviant-hi la clau.
//
// Sota el capó és el mateix postgrest-js que hi havia amb supabase-js, així que
// la sintaxi de les consultes no canvia.
//
// `$env/dynamic/public` i no `$env/static/public`: la versió estàtica les inlina
// en compilar i fa PETAR EL BUILD si una no hi és, amb un error que no parla
// d'entorn sinó de rollup («"PUBLIC_NEON_DATA_API_URL" is not exported by
// virtual:env/static/public»). Com que aquestes variables no estan posades a
// l'entorn de Preview de Vercel, tots els desplegaments que no són de `master`
// fallaven a compilar, i feia l'efecte que ho hagués trencat el canvi que
// s'estava provant.
//
// Amb la dinàmica es llegeixen en executar-se i el build no hi depèn. La garantia
// no es perd: la comprovació de sota continua plantant-se si falten, ara on toca
// —quan s'intenta fer servir el client— i amb un missatge que diu el nom de la
// variable. És, a més, el que ja fa NouProjecte per llegir aquesta mateixa API.
import { NeonPostgrestClient } from "@neondatabase/postgrest-js";
import { env } from "$env/dynamic/public";
import {
  ordenaIndividuals,
  ordenaNacional,
  type NacionalPartidaRow,
  type RfebIndividualRow,
  type RfebPartidaRow,
} from "./nacional";
import type { UmbClassificacioRow, UmbPartidaRow } from "./internacional";

const PUBLIC_NEON_DATA_API_URL = env.PUBLIC_NEON_DATA_API_URL;
const PUBLIC_NEON_ANON_TOKEN = env.PUBLIC_NEON_ANON_TOKEN;

if (!PUBLIC_NEON_DATA_API_URL)
  throw new Error("Falta PUBLIC_NEON_DATA_API_URL");
if (!PUBLIC_NEON_ANON_TOKEN) throw new Error("Falta PUBLIC_NEON_ANON_TOKEN");

// Taules que s'han de llegir fresques: el directe dels opens i el que escriuen
// els usuaris. La resta només canvia amb la reingesta i es llegeix a través de
// la memòria cau de Vercel (routes/api/fcb), perquè cada visita no desperti Neon.
const FRESQUES = new Set([
  "open_live",
  "open_live_scores",
  "video_traduccio",
  "sistema_marca",
  "sistema_peticio",
  "reingest_requests",
  "open_projection_requests",
]);

/** Les lectures de taules que no han de ser fresques, cap a la ruta amb memòria cau. */
export function viaCau(url: string, init?: RequestInit): string | null {
  const metode = (init?.method ?? "GET").toUpperCase();
  const base = `${PUBLIC_NEON_DATA_API_URL}/`;
  if (metode !== "GET" || !url.startsWith(base)) return null;
  const [taula, consulta = ""] = url.slice(base.length).split("?", 2);
  if (!/^[a-z0-9_]+$/.test(taula) || FRESQUES.has(taula)) return null;
  const params = new URLSearchParams(consulta);
  const capçaleres = new Headers(init?.headers);
  const accept = capçaleres.get("Accept");
  const prefer = capçaleres.get("Prefer");
  if (accept && accept !== "application/json") params.set("__accept", accept);
  if (prefer) params.set("__prefer", prefer);
  return `/api/fcb/${taula}?${params}`;
}

const fetchAmbCau: typeof fetch = (input, init) => {
  const desviada =
    typeof window !== "undefined" && typeof input === "string"
      ? viaCau(input, init)
      : null;
  return desviada ? fetch(desviada, { signal: init?.signal }) : fetch(input, init);
};

export const db = new NeonPostgrestClient({
  dataApiUrl: PUBLIC_NEON_DATA_API_URL,
  options: {
    db: { schema: "fcbillar" },
    global: {
      fetch: fetchAmbCau,
      headers: { Authorization: `Bearer ${PUBLIC_NEON_ANON_TOKEN}` },
    },
  },
});

export interface Modalitat {
  codi_fcb: number;
  nom: string;
}
export interface Snapshot {
  num_seq: number;
  any_pub: number | null;
  mes_pub: number | null;
}
export interface RankingRow {
  posicio: number | null;
  player_fcb_id: string;
  jugador: string;
  club: string | null;
  mitjana_general: number | null;
  partides: number | null;
}

// Projecció del proper rànquing (taula fcbillar.ranking_provisional). Es publica
// quan hi ha partides de competicions en curs encara no al rànquing oficial.
export interface ProvisionalRow {
  player_fcb_id: string;
  posicio_oficial: number | null;
  mitjana_oficial: number | null;
  posicio_provisional: number | null;
  mitjana_provisional: number | null;
  partides_post: number;
  // Desglossament de la finestra projectada (només per als qui s'han mogut).
  proj_won?: number | null;
  proj_lost?: number | null;
  proj_tie?: number | null;
  window_game_ids?: string[] | null; // IDs de `games` de la finestra PROJECTADA, de la més recent a la més antiga
  current_game_ids?: string[] | null; // IDs de `games` del rànquing OFICIAL vigent
}

// Partides jugades en competicions en curs encara NO al rànquing oficial
// (taula fcbillar.pending_games). Una fila per jugador i partida.
export interface PendingGameRow {
  modalitat_codi: number;
  competicio: string | null;
  font: string;
  opponent_nom: string | null;
  caramboles: number | null;
  caramboles_opp: number | null;
  entrades: number | null;
  serie: number | null;
  data: string | null;
}

export interface GameRow {
  id: string;
  data_partida: string | null;
  modalitat_codi: number | null;
  competicio: string | null;
  player1_fcb_id: string | null;
  player1_nom: string | null;
  caramboles1: number | null;
  serie_max1: number | null;
  player2_fcb_id: string | null;
  player2_nom: string | null;
  caramboles2: number | null;
  serie_max2: number | null;
  entrades: number | null;
  guanyador_fcb_id: string | null;
  /** Mitjana de rànquing de cada jugador quan es va jugar (NULL si no en tenia). */
  mitjana_rank1?: number | null;
  mitjana_rank2?: number | null;
}

export interface LligaGroup {
  lliga_id: number;
  divisio_id: number;
  grup_id: number;
  divisio_nom: string | null;
  grup_nom: string | null;
}
export interface StandingRow {
  /** Quina edició de la lliga: identifica la temporada, que les dades no diuen. */
  lliga_id: number;
  divisio_id: number;
  grup_id: number;
  posicio: number | null;
  equip: string;
  club_fcb_id: string | null;
  pj: number | null;
  g: number | null;
  e: number | null;
  p: number | null;
  punts: number | null;
  pf: number | null;
  pc: number | null;
  /** Punts restats per sanció federativa (> 0). null = sense sanció. */
  penalitzacio?: number | null;
  /** Punts parcials a favor i en contra (2 per partida guanyada, 1 per empatada). */
  ppf?: number | null;
  ppc?: number | null;
  /** Caramboles fetes i rebudes, i entrades jugades, sumant totes les partides. */
  car_f?: number | null;
  car_c?: number | null;
  entrades?: number | null;
}

export interface CopaGroup {
  edicio_id: number;
  jornada: number;
  grup_id: number;
  grup_nom: string | null;
  jornada_nom: string | null;
  ordre: number | null;
}
export interface CopaStanding {
  edicio_id: number;
  jornada: number;
  grup_id: number;
  posicio: number | null;
  equip: string;
  punts: number | null;
  parcials: number | null;
  mitjana: number | null;
}

export interface PlayerRankRow {
  divisio_id?: number;
  jornada?: number;
  grup_id: number;
  posicio: number | null;
  player_fcb_id: string;
  jugador: string | null;
  club: string | null;
  /**
   * El mateix identificador que porta la classificació, que és el que hi lliga.
   * `club` és el NOM i no serveix per creuar-les: no sempre coincideixen, i a
   * més el nom pot canviar quan s'unifiquen dues fitxes del mateix club.
   */
  club_fcb_id?: string | null;
  partides: number | null;
  punts: number | null;
  mitjana: number | null;
}

/**
 * Un encontre del calendari de lliga, tal com el publica la federació en PDF.
 *
 * És el que se'n sap abans que la competició existeixi: la federació no dona
 * d'alta els encontres al web fins que es juguen. Va marcat com a provisional
 * perquè els seus PDF porten errors i tant les dates com els emparellaments
 * poden canviar.
 */
export interface EncontreCalendari {
  temporada: string;
  /** '1a', '2a', '4a'. No és el `divisio_id` de la competició. */
  divisio: string;
  /** 'A', 'B', 'D'. */
  grup: string;
  jornada: number;
  data: string | null;
  local: string;
  visitant: string;
}

/**
 * Un jugador inscrit per un club a una lliga, tal com ho publica la federació.
 *
 * És la font OFICIAL de qui juga la lliga amb qui, i l'ordre (`posicio`) és el
 * que la federació fixa per a tota la temporada: és el mateix que decideix a
 * quins equips del club pot jugar cadascú.
 */
export interface LligaInscrit {
  temporada: string;
  lliga_id: number;
  modalitat: string;
  club: string;
  /** El que lliga amb la classificació. El nom no serveix per creuar-les. */
  club_fcb_id: string | null;
  jugador: string;
  mitjana: number | null;
  /** Ve d'un altre club: la federació el llista als dos mentre no ho corregeixi. */
  fitxatge: boolean;
  posicio: number;
}

export interface Open {
  open_id: number;
  nom: string;
  tipus: "open" | "campionat" | null;
  temporada_id: number | null;
  temporada?: string | null;
}

// Classificació de tipus de torneig coherent entre temporades (mirall de
// fcbillar.torneig_naming.torneig_tipus). Trofeu amb nom propi → 'open'; només
// modalitat+divisió o CAMPIONAT/CATALUNYA → 'campionat'. Independent de si el nom
// porta literalment 'OPEN' (arregla Memorial Jaume Arnau, etc.). S'usa com a
// fallback quan el camp `tipus` publicat encara és null.
const OPEN_MARKERS = [
  "OPEN",
  "MEMORIAL",
  "TROFEU",
  "CIUTAT",
  "GRAN PREMI",
  "CRITERIUM",
];
export function torneigTipus(nom: string): "open" | "campionat" {
  const u = nom
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toUpperCase();
  if (u.includes("CAMPIONAT") || u.includes("CATALUNYA")) return "campionat";
  if (OPEN_MARKERS.some((m) => u.includes(m))) return "open";
  return "campionat";
}
// Quatre campionats de 2012-2014 (opens 386-389) que la federació va publicar sense
// categoria: 1.209 files sense posició, club ni mitjana. Es amaguen de les llistes
// (la pàgina de detall continua existint); no s'esborren de la base de dades.
export const esCategoriaNoPublicada = (o: { nom: string }): boolean =>
  o.nom.toUpperCase().includes("CATEGORIA NO PUBLICADA");
export const visibles = <T extends { nom: string }>(os: T[]): T[] =>
  os.filter((o) => !esCategoriaNoPublicada(o));
export const tipusOf = (o: Open): "open" | "campionat" =>
  o.tipus ?? torneigTipus(o.nom);
// ---------------------------------------------------------------------------
// Opens EN DIRECTE (taula fcbillar.open_live, una fila per Open en curs).
// `payload_json` és l'estat complet raspat de la federació (mateixa forma que
// LiveOpenResponse del backend). El publisher és `fcbillar publish-live-opens`.
// ---------------------------------------------------------------------------
export interface OpenLiveStanding {
  player_name: string;
  club: string;
  punts: number;
  mitjana: number;
  pj?: number;
  caramboles?: number;
  entrades?: number;
  // Jugador que ENTRA al grup com a classificat segur d'una ronda inferior que la
  // FCB encara no hi ha col·locat oficialment. `seed_rank` = la seva posició al
  // rànquing de classificats (1 = millor, per punts→mitjana→SM); `from_group` = el
  // grup d'on ve. Vegeu cloud_sync._enrich_real_groups_with_projection.
  incoming?: boolean;
  seed_rank?: number;
  from_group?: string;
}
export interface OpenLiveMatch {
  player_a: string;
  player_b: string;
  punts_a: number;
  punts_b: number;
  caramboles_a: number;
  caramboles_b: number;
  serie_major_a: number;
  serie_major_b: number;
  entrades: number | null;
  arbitre: string | null;
  observations?: string | null;
  is_played: boolean;
  /** Eliminatòries: dia, hora i billar, del PDF d'horaris. */
  schedule?: OpenLiveKoSchedule | null;
}

/** L'Open 600 de Llinars és de tres bandes i compta per al rànquing, però no és del
 *  circuit d'opens: ni punts ni premis per banda. */
export function esForaDelCircuit(nom: string | null | undefined): boolean {
  return /\bOPEN\s+600\b/i.test(nom ?? "");
}

/** Incompareixença (W.O.): la FCB la publica amb els punts del guanyador (2-0)
 *  i tota la resta a zero. `is_played` és false —no hi ha entrades— però el
 *  resultat és ferm i el guanyador passa de ronda. */
export function isWalkover(m: OpenLiveMatch): boolean {
  return (
    !m.is_played &&
    m.punts_a !== m.punts_b &&
    m.caramboles_a === 0 &&
    m.caramboles_b === 0
  );
}

/** Partida amb resultat ferm: jugada o guanyada per incompareixença. Comptar
 *  només `is_played` deixava una ronda amb W.O. eternament "en joc" i l'open
 *  encallat a aquella fase encara que ja s'hagués acabat. */
export function isDecided(m: OpenLiveMatch): boolean {
  return m.is_played || isWalkover(m);
}
// Horari projectat d'un grup (del PDF oficial d'HORARIS): dia, billar (taula) i
// l'hora de cada partida en ordre de joc (2-3 = 2n vs 3r, 1-P = 1r vs perdedor,
// 1-G = 1r vs guanyador). Present només als opens projectats amb horaris.
export interface OpenLiveGroupSchedule {
  date: string | null; // ISO YYYY-MM-DD
  billar: number | null;
  matches: { type: "2-3" | "1-P" | "1-G" | string; time: string }[];
}
export interface OpenLiveKoSchedule {
  date: string | null; // ISO YYYY-MM-DD
  time: string | null; // HH:MM
  billar: number | null;
}
export interface OpenLiveGroup {
  label: string;
  url: string;
  venue: string | null;
  schedule?: OpenLiveGroupSchedule | null;
  standings: OpenLiveStanding[];
  matches: OpenLiveMatch[];
  n_matches_played: number;
  n_matches_total: number;
  /** La taula del portal no quadrava amb els marcadors i s'ha refet amb ells. */
  taula_corregida?: boolean;
}
export interface OpenLiveProvQual {
  group_label: string;
  position_in_group: number;
  player_name: string;
  club: string;
  punts: number;
  mitjana: number;
  serie_major: number;
  /** SM de cada partida jugada, de més gran a més petita (desempat: 2a, 3a...). */
  series?: number[];
  pj?: number;
  caramboles?: number;
  entrades?: number;
}
export interface OpenLivePhase {
  label: string;
  kind: "group" | "ko";
  url: string;
  groups: OpenLiveGroup[];
  ko_matches: OpenLiveMatch[];
  is_active: boolean;
  provisional_qualifiers: OpenLiveProvQual[];
  provisional_matches: OpenLiveMatch[];
  provisional_players: {
    name: string;
    club: string;
    mitjana: number;
    serie_major: number;
    source: string;
  }[];
  /** Rondes K.O.: quan es juga cada creuament de caps de sèrie, del PDF d'horaris. */
  horari?: (OpenLiveKoSchedule & { seeds: [number, number] })[];
  // Fase PROJECTADA dins un open real: la federació té el sorteig fet (grups del
  // PDF oficial) però encara no l'ha publicat al web en directe. Les altres fases
  // del mateix open són reals. Vegeu cloud_sync._merge_projected_phases.
  projected?: boolean;
}
export interface OpenLiveClassRow {
  position: number;
  player_name: string;
  club: string;
  round_label: string;
  mitjana: number; // mitjana de TOT l'open (caramboles/entrades de totes les partides)
  serie_major: number; // millor sèrie de tot l'open
  // Mitjana i tacada de la RONDA on ha caigut (o de l'última que ha guanyat, si
  // encara hi és): són les que ordenen el tram. Només a la classificació calculada.
  mitjana_ronda?: number | null;
  serie_ronda?: number | null;
  partides?: number; // PJ · absents als snapshots anteriors al 2026-07-27
  caramboles?: number;
  entrades?: number;
  open_points: number;
  is_provisional_position: boolean;
  rank3b?: number; // posició al rànquing de 3 bandes (per mostrar entre parèntesi)
  prize?: string; // premi especial per banda de rànquing ("Millor 61-180" / "Millor 181+")
}
export interface OpenLivePayload {
  division_id: number;
  name: string;
  phase_id: number | null;
  phases: OpenLivePhase[];
  classification: OpenLiveClassRow[];
  classification_is_provisional: boolean;
  fetched_at: string;
  player_ids?: Record<string, string>;
  // num_seq del rànquing 3B amb què s'han calculat rank3b/prize (el de la
  // convocatòria si està fixat; si no, el darrer). El selector hi ancora el valor per defecte.
  prize_num_seq?: number;
  // Open PROJECTAT (generat des del rànquing inicial abans del sorteig oficial
  // FCB, via `fcbillar project-open-ranking`). El web el mostra com un open en
  // curs però amb badge 'projecció · no oficial'. num_inscriptions/structure
  // són context (p.ex. {P:16, PP:16, PPP:1}).
  projected?: boolean;
  num_inscriptions?: number;
  structure?: Record<string, number>;
  // RÀNQUING INICIAL de la federació (ordre de sembra de l'open), tal com ve al PDF.
  ranking_inicial?: RankingInicialRow[];
}
export interface RankingInicialRow {
  posicio: number;
  player_name: string;
  club: string;
  ranking_position: number | null; // posició al rànquing català d'opens
  ranquing_estat: string; // OPENS | Definitiva | Provisional
  punts: number | null; // punts del rànquing d'opens
  mitjana: number;
  entry_phase: string; // fase on comença: Fase Final, Prèvies, Pre-prèvies…
}
export interface OpenLiveRow {
  fcb_division_id: number;
  name: string;
  modality: string | null;
  payload_json: OpenLivePayload;
  captured_at: string;
  updated_at: string;
}

// Marcador EN VIU d'una partida (OCR de la retransmissió de YouTube).
// Taula fcbillar.open_live_scores; el publica el worker de Multiview.
export interface OpenLiveScore {
  video_id: string;
  fcb_division_id: number;
  club: string | null;
  title: string | null;
  phase: string | null;
  group_label: string | null;
  player_a: string | null;
  player_b: string | null;
  car_a: number | null;
  car_b: number | null;
  entrades: number | null;
  finished: boolean | null;
  captured_at: string;
}

export interface OpenClassification {
  open_id: number;
  posicio: number | null;
  player_fcb_id: string | null;
  jugador: string | null;
  club: string | null;
  partides: number | null;
  punts: number | null;
  caramboles: number | null;
  entrades: number | null;
  mitjana_general: number | null;
  mitjana_particular: number | null;
  serie_max: number | null;
}

// Les fases d'un torneig individual i el rànquing de cada fase de grups.
//
// Fa falta per als campionats de Catalunya, que es juguen per rondes:
// pre-prèvia, prèvia, vuitens, i després el quadre. La federació publica la
// classificació de cada grup però cap ordre ENTRE grups, i sense aquell ordre no
// es pot dir qui s'ha classificat: quan passen «els dos primers de cada grup»
// n'hi ha prou amb la posició, però quan passen «els set millors segons» cal
// comparar els segons dels onze grups.
//
// L'ordre és el que aplica la federació: posició dins del grup, després punts de
// la ronda, i a igualtat de tots dos la mitjana. El calcula FCBillar.
//
// NO és la classificació final del torneig (`open_classifications`): és la foto
// d'una ronda mentre el campionat es juga.
export interface OpenFase {
  open_id: number;
  fase_id: number;
  nom: string;
  tipus: string;
  ordre: number | null;
  data: string | null;
}

/**
 * La ronda següent d'un campionat, projectada mentre la federació no la publiqui.
 *
 * Quan s'acaba una pre-prèvia ja se sap qui passa —la regla és al PDF del sorteig
 * i l'ordre entre grups es calcula— però la federació tarda dies a publicar com
 * queden repartits. Això és el que s'ensenya mentrestant, i la publicació oficial
 * el substitueix (la taula es buida sola).
 *
 * QUÈ ÉS EXACTE I QUÈ NO, que la pantalla ho ha de dir:
 *
 *   jugador, posicio   la regla del PDF + la classificació publicada   exacte
 *   bombo              de les places i la mida de grup                 exacte
 *   grup_projectat     el repartiment que fa FCBillar                  PROJECCIÓ
 *
 * El sorteig de la federació és geogràfic —la seu de cada grup té jugadors de
 * casa i els clubs no se separen— i les seus no es publiquen fins que surt. O
 * sigui que el bombo no canviarà i el grup sí.
 */
export interface OpenRondaProjectada {
  open_id: number;
  ronda: string;
  jugador: string;
  player_fcb_id: string | null;
  /** L'ordre al rànquing de la ronda que s'acaba de jugar. */
  posicio: number;
  bombo: number;
  grup_projectat: string;
  mida_grup: number;
  club: string | null;
}

export interface OpenPartida {
  open_id: number;
  fase_id: number;
  ordre: number;
  /** De quin grup de la fase és. `null` a les eliminatòries, que no en tenen. */
  grup_nom: string | null;
  jugador_local: string | null;
  caramboles_local: number | null;
  jugador_visitant: string | null;
  caramboles_visitant: number | null;
  entrades: number | null;
}

export interface OpenFaseRanquing {
  open_id: number;
  fase_id: number;
  /** L'ordre entre TOTS els grups de la fase. */
  posicio: number;
  jugador: string;
  player_fcb_id: string | null;
  grup_nom: string | null;
  /** Com ha quedat dins del seu grup. */
  posicio_grup: number | null;
  /** Punts de la ronda: 2 per victòria, 1 per empat. */
  punts: number | null;
  /** `null` = no ha jugat cap partida. Hi surt igualment: hi era. */
  mitjana: number | null;
  /**
   * La sèrie major de la ronda: el QUART criteri de desempat, després de la
   * posició al grup, els punts i la mitjana. Els altres tres empaten més sovint
   * del que sembla —dotze dels catorze primers de grup de la pre-prèvia de 2a
   * van fer els mateixos 4 punts.
   */
  serie_major: number | null;
  /**
   * El club amb què juga AQUEST campionat, que no és necessàriament el de la
   * lliga: hi ha qui va fitxat a la lliga per un club i juga l'individual pel
   * seu. No entra a l'ordre del rànquing —la federació ordena per posició al
   * grup, punts i mitjana— i hi és per poder llegir la llista.
   */
  club: string | null;
}

// Calendari esportiu federatiu (taules fcbillar.calendari_*). Dues fonts, totes
// dues parsejades per `fcbillar.calendari_fed`: el PDF de la RFEB (competicions
// estatals i internacionals) i el de la FCB, del qual només se n'agafa la meitat
// catalana perquè la resta és una còpia del de la RFEB. Cap dels dos no concreta
// el dia: `setmana` és el dilluns i data_inici/data_fi el rang que la cel·la ocupa.
export interface CalendariEvent {
  font: string; // 'RFEB' | 'FCB'
  temporada: string; // '2026/2027'
  setmana: string; // ISO, dilluns
  disciplina: string; // carambola | pool | snooker
  ambit: string; // catala | nacional | internacional | mixt | tot
  grup: string; // 'Tres bandes' | 'Campionats de Catalunya' | …
  tipus: string; // equips | individual | ''
  data_inici: string;
  data_fi: string;
  titol: string;
  seu: string | null;
  dissabte: string | null; // què es juga el ds (patró LIGA NACIONAL)
  diumenge: string | null;
  col_span: number; // >1 = cel·la fusionada al PDF (Nadal, Setmana Santa)
}

export interface CalendariRevisio {
  font: string;
  temporada: string;
  sha256: string;
  versio: string | null;
  data_versio: string | null;
  url: string | null;
  n_events: number;
  n_canvis: number;
  ingested_at: string | null;
  last_checked_at: string | null;
}

export interface CalendariCanvi {
  font: string;
  temporada: string;
  sha256: string;
  ord: number;
  tipus_canvi: string; // alta | baixa | modificacio
  setmana: string;
  disciplina: string;
  ambit: string;
  grup: string | null;
  tipus: string | null;
  abans: string | null;
  despres: string | null;
}

// Lliga Nacional de tres bandes de la RFEB: no compta per a cap rànquing ni
// mitjana catalana. La vista `nacional_partides_fitxa` ja ve des del jugador amb fitxa.
export async function nacionalPartidesDelJugador(fcbId: string): Promise<NacionalPartidaRow[]> {
  const rows: NacionalPartidaRow[] = [];
  const TRAM = 1000;
  for (let des = 0; ; des += TRAM) {
    const { data, error } = await db
      .from("nacional_partides_fitxa")
      .select("*")
      .eq("fcb_id", fcbId)
      .order("temporada", { ascending: false })
      .order("jornada", { ascending: false })
      .order("ordre_encontre")
      .order("ordre")
      .range(des, des + TRAM - 1);
    if (error) throw error;
    rows.push(...((data ?? []) as NacionalPartidaRow[]));
    if ((data ?? []).length < TRAM) break;
  }
  return ordenaNacional(rows);
}

/** Les classificacions del jugador als campionats individuals de la RFEB (CE, GPE…). */
export async function rfebIndividualsDelJugador(fcbId: string): Promise<RfebIndividualRow[]> {
  const { data, error } = await db
    .from("rfeb_individuals_fitxa")
    .select(
      "fcb_id,prova_id,posicio,posicio_empat,ronda,jugades,guanyades,empatades,perdudes,caramboles,entrades,mitjana,serie_major,temporada,modalitat,categoria,tipus,titol,lloc,data_inici,participants",
    )
    .eq("fcb_id", fcbId)
    .limit(1000);
  if (error) throw error;
  return ordenaIndividuals((data ?? []) as RfebIndividualRow[]);
}

/** Les partides del jugador a les proves de la RFEB que en publiquen el detall. */
export async function rfebPartidesDelJugador(fcbId: string): Promise<RfebPartidaRow[]> {
  const { data, error } = await db
    .from("rfeb_partides_fitxa")
    .select(
      "fcb_id,prova_id,fase,grup,ordre,data,jugador,equip,caramboles,serie,punts,rival,equip_rival,rival_caramboles,rival_serie,rival_punts,entrades,modalitat,temporada,categoria,tipus,titol,lloc,data_inici,rival_fcb_id",
    )
    .eq("fcb_id", fcbId)
    .limit(1000);
  if (error) throw error;
  return (data ?? []) as RfebPartidaRow[];
}

/** Una medalla del palmarès: campionats d'Espanya (RFEB) i d'Europa (CEB). */
export interface PalmaresRow {
  fcb_id: string;
  /** «fcb»: el Quadre d'Honor de la Federació Catalana (el club és a `lloc`). */
  font: "rfeb" | "ceb" | "fcb";
  competicio: string;
  categoria: string;
  edicio: string;
  any_edicio: number | null;
  lloc: string | null;
  posicio: 1 | 2 | 3;
  jugador: string;
  pais: string | null;
  mitjana: number | null;
}

/** Les medalles del jugador: Quadre d'Honor de la FCB i campionats d'Espanya i d'Europa. */
export async function palmaresDelJugador(fcbId: string): Promise<PalmaresRow[]> {
  const { data, error } = await db
    .from("palmares_fitxa")
    .select("fcb_id,font,competicio,categoria,edicio,any_edicio,lloc,posicio,jugador,pais,mitjana")
    .eq("fcb_id", fcbId)
    .limit(1000);
  if (error) throw error;
  return (data ?? []) as PalmaresRow[];
}

/** Les partides i les posicions finals del jugador a les proves de la UMB i la CEB. */
export async function umbDelJugador(
  fcbId: string,
): Promise<{ partides: UmbPartidaRow[]; classificacions: UmbClassificacioRow[] }> {
  const partides: UmbPartidaRow[] = [];
  const TRAM = 1000;
  const BASE =
    "fcb_id,esdeveniment_id,esdeveniment,disciplina,lloc,data_inici,fase,grup,ordre,caramboles,entrades,punts,serie,rival,rival_caramboles,rival_punts,rival_fcb_id";
  // Les columnes de sets són noves a la vista: si encara no hi són, es llegeix sense.
  let columnes = `${BASE},sets,rival_sets`;
  for (let des = 0; ; des += TRAM) {
    let r = await db
      .from("umb_partides_fitxa")
      .select(columnes)
      .eq("fcb_id", fcbId)
      .order("esdeveniment_id")
      .order("ordre")
      .range(des, des + TRAM - 1);
    if (r.error && columnes !== BASE) {
      columnes = BASE;
      r = await db
        .from("umb_partides_fitxa")
        .select(columnes)
        .eq("fcb_id", fcbId)
        .order("esdeveniment_id")
        .order("ordre")
        .range(des, des + TRAM - 1);
    }
    if (r.error) throw r.error;
    partides.push(...((r.data ?? []) as unknown as UmbPartidaRow[]));
    if ((r.data ?? []).length < TRAM) break;
  }
  const { data, error } = await db
    .from("umb_classificacions_fitxa")
    .select("fcb_id,esdeveniment_id,esdeveniment,lloc,data_inici,posicio,ronda,mitjana,participants")
    .eq("fcb_id", fcbId)
    .limit(1000);
  if (error) throw error;
  return { partides, classificacions: (data ?? []) as UmbClassificacioRow[] };
}
