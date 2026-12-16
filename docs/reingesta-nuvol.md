# Reingesta al núvol (GitHub Actions + Release `fcb-state`)

La reingesta de FCBillar **no depèn del PC**. Corre a GitHub Actions
([reingest-nologin.yml](../.github/workflows/reingest-nologin.yml)), baixa les dues
bases SQLite dels assets del Release `fcb-state`, incorpora les novetats de la
federació, publica a Neon i torna a pujar les bases al Release.

Des del canvi de web de la federació (agost de 2026) tot el que s'ingereix és
públic: no hi ha login, ni captcha, ni navegador. Vegeu
[`canvi-web-fcb-2026.md`](canvi-web-fcb-2026.md). Aquest workflow és **l'únic amo**
de la reingesta. La tasca del PC (`weekly_reingest.ps1`), els seus watchers i les
comandes `fcbillar state` (R2) es van retirar el 16/12/2026: tornar-los a engegar pujaria al
Release una BD més vella que la del núvol i la trepitjaria.

## Arquitectura

```
   Release `fcb-state` (GitHub)                GitHub Actions                 Neon
 ┌────────────────────────────┐   download   ┌──────────────────┐  publish  ┌──────────┐
 │ fcbillar.db                │ ───────────▶ │ reingest-nologin │ ────────▶ │ fcbillar │ → Vercel (web)
 │ fcb_opens.db               │ ◀─────────── │ (passos + publish│           │ fcb_opens│
 │ fcbillar-anterior.db       │    upload    │  -cloud)         │           └──────────┘
 └────────────────────────────┘              └──────────────────┘
```

- El **Release `fcb-state`** guarda la còpia canònica de les dues BD. Abans de
  substituir `fcbillar.db` s'hi puja l'anterior com a `fcbillar-anterior.db`: el
  24/10/2026 un 502 de GitHub va deixar el Release sense la principal, i el pas de
  baixada recorre a l'anterior si falta. Cada pujada es reintenta cinc cops.
- **Quan corre** (cal mantenir-ho igual al workflow):
  - cada dia a les **21:17 UTC** (`17 21 * * *`), passada sencera;
  - caps de setmana, cada hora de 07 a 20 UTC al minut 26 (`26 7-20 * * 6,0`), però la
    porta només deixa seguir si hi ha un open en directe o, a partir de les 15 UTC,
    encontres de lliga d'avui sense resultat. Aquests trets publiquen amb `--lleuger`
    (no tornen a pujar les taules grosses; el 2026-10 la transferència va esgotar els
    5 GB de Neon);
  - manualment (`workflow_dispatch`, amb `force` i `copa_edicio`).
- **Aturada d'estiu**: de l'1 al 24 d'agost (UTC) el job s'omet, tret de `force=true`.
- Els passos van **aïllats**: si un falla, la resta continua i es publica el que s'ha
  pogut ingerir. L'últim pas fa vermell el job si algun pas ha fallat o si
  `fcbillar comprova-frescor` troba una família de dades endarrerida respecte de la
  federació; la taula va al resum del job.
- El **botó «↻ Reingesta»** de la fitxa de l'Albert (278) encua una fila a
  `fcbillar.reingest_requests` i crida `/reingesta/avisa` (Vercel), que engega el
  workflow amb el `GITHUB_DISPATCH_TOKEN`. En acabar, el workflow tanca les peticions
  pendents (`done`/`error`, amb l'enllaç a l'execució). El `reingest-dispatch.yml`
  que les recollia cada 15 minuts es va retirar el 29/06/2026.
- **Rècords**: el pas `publish-records` (`scripts/publish_records.py`) només corre a la
  passada sencera del **diumenge** (21:17 UTC), després de `publish-cloud`. Llegeix tota la
  taula `games` (uns 57.000 files, ~16 MB), massa per fer-ho cada nit amb el límit de
  transferència de Neon, i els rècords canvien poc. Es pot llançar a mà amb
  `uv run python scripts/publish_records.py` (cal `NEON_DATA_API_URL` i `NEON_SERVICE_ROLE_TOKEN`).
- L'estat de la darrera passada és al resum del job i a `fcbillar.reingest_requests`
  (`done`/`error`). La taula `fcbillar.cloud_status` ja no té cap productor ni lector al codi
  (es va retirar el 16/12/2026) i es pot esborrar del núvol.

## Secrets i variables

Secrets del repositori (Settings → Secrets and variables → Actions), els que fa
servir `reingest-nologin.yml`:

| Secret | Per a què |
|---|---|
| `NEON_DATA_API_URL` | base del Data API de Neon (sense `/rest/v1`) |
| `NEON_SERVICE_ROLE_TOKEN` | JWT `service_role`, per escriure |
| `NEON_C3B_DATA_API_URL` | Data API del projecte c3b (`cloud_sync.get_public_client()`) |
| `VAPID_PRIVATE_KEY` | clau privada dels avisos push (`avisa-reingesta`) |

`GITHUB_TOKEN` el posa Actions (el job té `contents: write` per escriure al Release).

El `GITHUB_DISPATCH_TOKEN` **no és un secret del repo**: és una variable privada de
Vercel (la fa servir `/reingesta/avisa` i `/traductor/avisa`), un PAT fine-grained
només per a aquest repo amb permís *Actions: Read and write*.

Altres workflows tenen els seus: `NVIDIA_API_KEY` (`traductor.yml`), `DATABASE_URL`
(`neon-backup.yml`), `R2_*` (`nacional-puja.yml`). Vegeu
[`MIGRACIO-NEON.md`](../MIGRACIO-NEON.md).

## Posada en marxa (un sol cop)

1. Crea el Release amb les dues BD, des del PC:
   ```powershell
   gh release create fcb-state --prerelease --title "Estat canònic (reingest)" `
     --notes "BD del workflow reingest-nologin. No editar a mà."
   gh release upload fcb-state data/fcbillar.db data/fcb_opens.db --clobber
   ```
2. Posa els secrets de la taula de dalt.
3. Llança el workflow a mà (Actions → Reingesta no-logada (núvol) → Run workflow) amb
   `force=true` i mira el resum: passos, frescor i, al final, les BD repujades.

## Operativa habitual

| Situació | Acció |
|----------|-------|
| Reingesta | Automàtica (cada dia i caps de setmana). Res a fer. |
| Vull refrescar ara | Botó «↻ Reingesta» al PWA, o Run workflow manual. |
| Job en vermell | Mira el resum: quins passos han fallat i la taula de `comprova-frescor`. |
| Forçar una edició de la Copa | Run workflow amb `copa_edicio`. |

## Detalls

- El job queda serialitzat per `concurrency: { group: reingest, cancel-in-progress: false }`:
  mai es mata una escriptura del Release a mig fer.
- Les comandes `fcbillar state pull/push/status/report`, `state_sync.py` (R2) i els scripts
  `weekly_reingest.ps1`, `reingest_watcher.ps1` i els seus `register_*_task.ps1` eren el camí
  antic, d'abans del Release, i s'han retirat. El Release `fcb-state` només el toca aquest
  workflow.
- **`session-check` ja no existeix**: era la comanda que comprovava si la sessió
  federativa seguia viva. Codis que retornava, per si els trobeu a scripts antics:
  0 = vàlida · 2 = sense sessió · 3 = caducada · 1 = error transitori.
