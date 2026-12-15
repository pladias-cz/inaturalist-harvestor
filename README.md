# iNaturalist harvestor

Cronjob to harvest iNaturalist observations of a specific project
and store them in PostgreSQL, resolving the referenced taxa against
ChecklistBank (Catalogue of Life).

## Usage

```shell
docker build . -t harvest
docker run --env-file .env harvest
```

The image is based on `gcr.io/distroless/python3-debian13`, i.e. Debian 13's
CPython 3.13: it carries the interpreter, the wheels and this package only -
no shell, no apt, no `pip`, and it runs as `nobody`. Debug it with
`docker run --rm -it --entrypoint /usr/bin/python3 <image>`.

Or run directly from a checkout:

```shell
python3.14 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt


set -a
source .env
set +a
python -m inaturalist_harvestor
```

Apply `structure.sql` to the target database once before the first run.

## Configuration

All settings come from environment variables (see `sample.env`):

| Variable                      | Required | Default                            | Description                                          |
|-------------------------------|----------|------------------------------------|------------------------------------------------------|
| `INAT_USERNAME`               | yes      |                                    | iNaturalist account used for the OAuth grant         |
| `INAT_PASSWORD`               | yes      |                                    | Password of that account                             |
| `INAT_CLIENT_ID`              | yes      |                                    | OAuth client ID                                      |
| `INAT_CLIENT_SECRET`          | yes      |                                    | OAuth client secret                                  |
| `DATABASE_URL`                | yes      |                                    | PostgreSQL connection string                         |
| `IMPORT_MODE`                 | no       | `daily`                            | `daily` (incremental) or `full`                      |
| `INAT_PROJECT_ID`             | no       | `183334`                           | Harvested iNaturalist project                        |
| `INAT_PER_PAGE`               | no       | `200`                              | Page size of the observation API (v2 caps it at 200) |
| `REQUEST_DELAY`               | no       | `1`                                | Seconds between paginated API requests               |
| `MAX_REMOVAL_RATIO`           | no       | `0.2`                              | Largest share of stored observations one removal pass may flag as removed |
| `CHECKLISTBANK_REQUEST_DELAY` | no       | `0.2`                              | Seconds between ChecklistBank resolution requests    |
| `CHECKLISTBANK_API_URL`       | no       | `https://api.checklistbank.org`    | ChecklistBank API base URL                           |
| `CHECKLISTBANK_DATASET_ID`    | no       | `139831`                           | ChecklistBank dataset id of iNaturalist              |
| `CHECKLISTBANK_DATASET_KEY`   | no       | `3LR`                              | ChecklistBank key of the target checklist (CoL)      |
| `INAT_SITE_URL`               | no       | `https://www.inaturalist.org`      | iNaturalist site URL                                 |
| `INAT_API_URL`                | no       | `https://api.inaturalist.org/v2`   | iNaturalist API base URL                             |
| `USER_AGENT`                  | no       | `pladias-inaturalist-importer/1.0` | User-Agent header for outgoing requests              |
| `LOG_LEVEL`                   | no       | `INFO`                             | Logging level                                        |

### Import modes

* `daily` — imports observations created since the last stored
  `created_at`, overlapped by 3 days for robustness. Falls back to
  a full import when the database is empty.
* `full` — re-synchronizes all project observations and marks
  records no longer present in the project (`in_project = false`).
  Every observation returned by the feed refreshes
  `last_seen_in_project`, so a record which is still in the project
  always survives that removal pass. The pass is skipped with a
  warning when the harvest returned nothing at all, or when it would
  flag more than `MAX_REMOVAL_RATIO` of the stored observations while
  the run enumerated fewer observations than that, which means the
  harvest looks incomplete.

### Harvest filter

Both modes ask the API for the observations of the configured
project whose `captive` flag is `false`: captive and cultivated
records (a garden plant, a zoo animal, a herbarium sheet) are not
occurrences of a wild organism at that place and stay out of the
dataset. The first full import after the flag was introduced flags
the captive records it used to import as `in_project = false`.

### Location visibility

Two geoprivacies hide the coordinates of an observation, and each of
them replaces the real point in the response with a randomised one
(`obscured`, displaced by up to ~10 km) or with nothing at all
(`private`):

* `geoprivacy` is what the observer chose for the observation.
* `taxon_geoprivacy` is what iNaturalist enforces for the taxon: a
  threatened species is hidden whatever its observer chose, so an
  observation can publish a randomised point while its own
  `geoprivacy` reads `open`.

Trusted project curators see the real coordinates of all of them in
the `private_location` field of the API response, but only for
observers who granted them that access.

The harvestor stores the coordinates it is allowed to see: the public
`location` when neither geoprivacy hides anything, the curator-only
`private_location` otherwise (`models.effective_location`). It never
stores the randomised point.

`location_visibility` answers a separate question: whether a location
may be shown freely. It is `true` only when neither geoprivacy hides
the point, i.e. when the coordinates the row stores are the ones the
observation publishes itself:

| observer | taxon | `private_location` | stored location | `location_visibility` |
|---|---|---|---|---|
| `open` / absent | `open` / absent | any | `location` | `true` |
| `open` / absent | `obscured` / `private` | present | `private_location` | `false` |
| `open` / absent | `obscured` / `private` | missing | none | `false` |
| `obscured` / `private` | any | present | `private_location` | `false` |
| `obscured` / `private` | any | missing | none | `false` |

Whatever hides the point - the observer or a threatened taxon - the
real coordinates reach us in the curator-only `private_location`,
which entrusts the harvestor with the record but does not release the
point: such rows are usable internally and hidden publicly. (An
observation which hides nothing but carries no coordinates at all is
`true` as well - there is simply no location to render.)

Public renderings must use the coordinates of rows with
`location_visibility = true` only and present the remaining ones as
records without a location; internal renderings may use all of them.

Observers may change their mind and the import follows: every record
is rewritten from the current payload whenever the import sees it, so
a withdrawn permission clears `latitude`, `longitude` and `geom` back
to `NULL` and a granted one fills them in again. Note that the daily
import enumerates newly created observations only, so a change made
on an older one is picked up by the next full synchronization.

A hidden observation whose coordinates we are not granted is stored
without a location, never with the randomised public point, and every
run reports how many records that affected. Note that the API reports
the accuracy the observer entered even when it withholds the point
itself, so `positional_accuracy` describes a location the row does not
have whenever `latitude` is `NULL`.

The flag is refreshed with every upsert, so a full import backfills
rows harvested before the column existed (they keep its `false`
default until then) and corrects the rows harvested before
`taxon_geoprivacy` was requested - those know nothing about the taxon
geoprivacy and so hold the randomised point of an obscured taxon as if
it were a real, visible location.

After the import, every taxon in state `pending` is resolved against
ChecklistBank: the iNaturalist taxon is looked up in the iNaturalist
dataset (139831) and the related usage with status `accepted` in the
target dataset (`3LR`, Catalogue of Life) is stored in `col_id`.

## Architecture

```
inaturalist_harvestor/
├── cli.py                     composition root: wiring + logging
├── config.py                  validated settings from environment
├── models.py                  domain models (Observation, Taxon, ColResolution)
├── http.py                    HTTP client with 429 rate-limit back-off
├── clients/
│   ├── inaturalist.py         OAuth → JWT auth + paginated harvesting
│   └── checklistbank.py       ChecklistBank name-usage resolution
├── db/
│   ├── schema.py              physical table names (single source of truth)
│   ├── connection.py          connection / transaction management
│   ├── observations.py        observation repository (upsert, prune)
│   └── taxa.py                taxon repository (upsert, resolution)
└── services/
    ├── import_service.py      daily / full import orchestration
    └── taxon_resolution.py    pending-taxon resolution pipeline
```

The layers depend only inwards: `cli` → `services` → (`clients`, `db`) →
(`models`, `config`). All SQL lives in the `db` package, all external
API access in `clients`, and each service is injected with its
dependencies, so components can be replaced or tested in isolation.

## Development

```shell
python -m unittest discover -s tests -v
```

The persistence layer is additionally covered by integration tests
which need a scratch PostgreSQL with PostGIS. They recreate the `gbif`
schema of the target database from `structure.sql`, so never point them
at a real database:

```shell
docker run -d --name harvest-test-db -e POSTGRES_PASSWORD=postgres \
    -p 127.0.0.1:7788:5432 postgis/postgis:17-3.5

TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:7788/postgres \
    python -m unittest discover -s tests -v
```

Without `TEST_DATABASE_URL` those tests are skipped.

