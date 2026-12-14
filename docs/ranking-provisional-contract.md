# Contracte de lectura — Rànquing provisional (`fcbillar`)

Informació mínima perquè una **altra aplicació** llegeixi la projecció del proper
rànquing i les partides pendents des del Data API de Neon. Tot és **només lectura** (RLS,
JWT públic `anon`); l'escriptura la fa el desktop via `fcbillar publish-cloud`.

## Connexió

| | |
|---|---|
| Project URL | `https://ep-silent-resonance-b10v6qta.apirest.c-5.eu-central-1.aws.neon.tech/neondb` (Neon, des del 16/08/2026) |
| Schema | `fcbillar` |
| Credencial (anon, pública) | un JWT amb `role: anon`: és el valor de `PUBLIC_NEON_ANON_TOKEN`, que viatja al navegador de la web. No s'escriu aquí; demana'l o llegeix-lo de `/_app/env.js` de la web desplegada |

```ts
import { NeonPostgrestClient } from '@neondatabase/postgrest-js';
// PUBLIC_NEON_DATA_API_URL = la «Project URL» de dalt; PUBLIC_NEON_ANON_TOKEN = el JWT anon.
const sb = new NeonPostgrestClient({
  dataApiUrl: PUBLIC_NEON_DATA_API_URL,
  options: {
    db: { schema: 'fcbillar' },
    global: { headers: { Authorization: `Bearer ${PUBLIC_NEON_ANON_TOKEN}` } }
  }
});
```

## Taula `ranking_provisional` — projecció del proper rànquing

Una fila per jugador del rànquing vigent, de **totes** les modalitats amb rànquing
publicat. Es publica sempre, encara que ningú tingui partides pendents: llavors els
camps de projecció van a `null` i la fila només serveix per saber **quines partides
computen ara mateix** (`current_game_ids`).

| Columna | Tipus | Notes |
|---|---|---|
| `modalitat_codi` | int | 1=Tres Bandes, 2=Lliure, 3=Quadre 47/2, 4=Banda, 6=Quadre 71/2 |
| `num_seq` | int | Núm. seqüencial del rànquing oficial vigent que es projecta |
| `player_fcb_id` | text | ID intern del jugador (= `players.fcb_id`) |
| `posicio_oficial` | int | Posició al rànquing oficial |
| `mitjana_oficial` | real | Mitjana general oficial |
| `posicio_provisional` | int \| null | Posició projectada (definitius abans que provisionals); **null** si a la modalitat no hi ha res a projectar |
| `mitjana_provisional` | real \| null | Mitjana projectada; **null** si el jugador no té partides noves |
| `partides_post` | int | Nº de partides pendents que mou aquest jugador (0 = no s'ha mogut) |
| `proj_won` / `proj_lost` / `proj_tie` | int \| null | G/P/E de la finestra projectada (només per als qui s'han mogut) |
| `window_game_ids` | jsonb \| null | IDs (de `games`) que entren a la finestra projectada — per ressaltar-los; les partides pendents NO hi són (venen de `pending_games`) |
| `current_game_ids` | jsonb \| null | IDs (de `games`) que **computen a la mitjana oficial vigent**, tal com els llista la federació (`ranking_game_links`) |

PK: `(modalitat_codi, num_seq, player_fcb_id)`.

Moviment d'un jugador = `posicio_oficial − posicio_provisional` (positiu = puja).
Mostra el provisional d'un jugador només si `partides_post > 0`. Els camps de
desglossament (`proj_*`, `window_game_ids`) només estan plens per a aquests.
`current_game_ids`, en canvi, hi és sempre: ΣC/ΣE sobre aquestes partides reprodueix
`mitjana_oficial` exactament.

La **mida de la finestra** no és la mateixa a totes les modalitats: **15** partides a
tres bandes i **10** a lliure, banda i quadres (els no definitius en tenen menys). No
la donis per fixa: `current_game_ids.length` és la font.

```ts
const { data } = await sb
  .from('ranking_provisional')
  .select('player_fcb_id, posicio_oficial, posicio_provisional, mitjana_oficial, mitjana_provisional, partides_post')
  .eq('modalitat_codi', 1)
  .eq('num_seq', NUM_SEQ_VIGENT)
  .order('posicio_provisional');
```

## Taula `pending_games` — partides pendents (detall)

Partides jugades en competicions en curs (copa, opens, campionats individuals,
lliga) **encara no** al rànquing oficial. Una fila **per jugador i partida**
(perspectiva del jugador). Ja venen deduplicades contra les partides oficials.

Hi ha files de **totes les modalitats amb rànquing** (1, 2, 3, 4 i 6). Fins a
l'octubre de 2026 només n'hi havia de tres bandes; la forma de la taula no ha
canviat, i qui ja filtrava per `modalitat_codi` no ha de tocar res.

Només hi surt qui té **llicència** (`player_fcb_id` numèric). Les partides d'algú
que encara no té fitxa —acabat de federar, o amb fitxa de pedaç `name:…`— no
tenen fila pròpia; el rival sí que la té, amb `opponent_nom` i sense
`opponent_fcb_id`.

| Columna | Tipus | Notes |
|---|---|---|
| `player_fcb_id` | text | Jugador (= `players.fcb_id`) |
| `modalitat_codi` | int | Modalitat |
| `signatura` | text | Clau de dedup (parella + caramboles + entrades) |
| `competicio` | text | Nom de la competició (p. ex. `Copa`, `LLIGA`, `COSTA DAURADA`, `OPEN LLIURE PUNT D'ATAC`, `QUADRE 47/2 - HONOR`) |
| `font` | text | `open_live` \| `open` (torneig individual ja ingerit) \| `copa` \| `lliga` |
| `opponent_nom` | text | Nom del rival |
| `opponent_fcb_id` | text \| null | ID del rival si està identificat |
| `caramboles` / `caramboles_opp` | int | Caramboles del jugador / del rival |
| `entrades` | int | Entrades |
| `serie` | int \| null | Sèrie major del jugador |
| `data` | date \| null | El dia que es va jugar (a la lliga, el de la jornada) |

PK: `(player_fcb_id, modalitat_codi, signatura)`.

```ts
const { data } = await sb
  .from('pending_games')
  .select('competicio, font, opponent_nom, caramboles, caramboles_opp, entrades, serie')
  .eq('player_fcb_id', FCB_ID)
  .eq('modalitat_codi', 1);
```

## Notes de semàntica

- Les dues taules es **reconstrueixen senceres** a cada `publish-cloud` (esborrat +
  reinserció per modalitat). Quan es publica el rànquing oficial nou, les partides
  passen a `games` i deixen d'aparèixer aquí (dedup per signatura).
- `mitjana_provisional` = Σcaramboles / Σentrades sobre les 15 partides més recents
  (partides pendents + les de `games` dins els darrers 24 mesos), igual que el
  càlcul federatiu. Els **definitius** (≥15 partides computables) van sempre abans
  que els **provisionals** (<15).
- Cap dada és sensible: JWT `anon` + RLS de només lectura.
