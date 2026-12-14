# The Fitting Room PIM (Swim USA's Style Master)

A Product Information Management app for Swim USA, built as a **Databricks App** (FastAPI + React) with
**Lakebase** (managed Postgres) as the working store and **Delta** as the analytical and history layer.
It implements the build specification `PIM_App_Build_Spec.md` v1.4. Requirement IDs (for example `DM-04`)
appear in code comments at each feature's entry point, in test names, and in commit messages.

Swim USA designs, manufactures, wholesales, and retails women's fashion swimwear and apparel. The PIM serves
the Vitamin A brand first and is brand-aware through configuration (RBAC-04), so other Swim USA brands join
without code changes.

## What is in this repository

| Path | Purpose |
|---|---|
| `backend/pim/` | FastAPI app, services, adapters, AI service, job entry points |
| `frontend/` | React 18 + TypeScript SPA (Vite), built into `backend/pim/static/` |
| `seeds/` | The starting metadata layer: groups, attributes, option lists, size scales, families, channels, roles, brand scopes, placeholders, shot types, workflows |
| `migrations/` | Alembic migrations for Lakebase |
| `resources/`, `databricks.yml`, `app.yaml` | Declarative Automation Bundle (app + Lakeflow Jobs) and the app runtime config |
| `tests/` | pytest suite against a real Postgres, with anonymized fixtures from the sample-file review (spec 1.4) |
| `docs/` | Setup and deploy guide, API contract, Phase 0 platform findings, open decisions, requirement coverage |
| `scripts/` | Local Postgres, deploy, Lakebase bootstrap |

## Quick start (local)

```bash
# 1. Python backend
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -e ".[dev]"
# 2. Local Postgres (Lakebase is Postgres; the same SQL runs in both)
scripts/dev_postgres.sh                # starts Postgres 16 on :5499 and creates databases pim and pim_test
cp .env.example .env                   # then set PIM_DATABASE_URL=postgresql+psycopg://pim@localhost:5499/pim
# 3. Schema, seed metadata, a sample Style Master load
cd backend && python -m pim.cli init-db && python -m pim.cli seed
python -m pim.cli ingest --csv ../tests/fixtures/style_master_sample.csv && cd ..
# 4. Frontend
cd frontend && npm ci && npm run build && cd ..
# 5. Run
cd backend && python -m pim.serve       # http://localhost:8000  (API docs at /api/docs)
```

Run the tests with `pytest` (needs the local Postgres), lint with `ruff check backend tests`, and build the
frontend with `npm run build` in `frontend/` (`npm run dev` gives hot reload with an API proxy).

## Deploying to Databricks

Follow **[docs/SETUP_AND_DEPLOY.md](docs/SETUP_AND_DEPLOY.md)**. In short: create the Lakebase instance,
secret scope, UC schema and volumes; fill in `databricks.yml`; run `scripts/deploy.sh dev`; run the bootstrap and
ingest jobs; assign roles.

## Phase 2 (imports, collaboration, rules)

Phase 2 adds the five-step import wizard with templates, value mappings, validation, matching, survivorship and
per-batch rollback (IMP-01 to IMP-08), keyed worksheets (IMP-12), bulk actions (DM-04), workflows with an inbox
and manager view (DM-07), comments with mentions and notifications (DM-09), carryover for new colors (DM-12),
product-to-product compare (DM-06), and the rules engine with GOV-06 safety checks (GOV-01).

## Phase 3 (channel exports and images)

Phase 3 adds target schema loaders with diffs (EXP-02), payload building with transforms and validation plus dry
runs (EXP-04), publish history with retailer feedback, internal/external tagging and channel health (EXP-05),
delta detection and scheduled exports (EXP-06), eligibility overrides with admin approval (EXP-12), tier 3 image
candidates behind a flag (IMG-03), image ordering and technical rule checks (IMG-05), Air write-back on confirm
(IMG-06) and per-channel renditions (IMG-07). Direct Shopify writes (EXP-07) stay off; a Shopify publish builds
an EXP-13 package. See `docs/api-contract-phase3.md` and section 8b of the setup guide.

## Phase 4 (AI enrichment and quality)

Phase 4 adds the brand voice and versioned prompt templates as managed configuration (AI-02), the Ask AI panel with
side-by-side review, accept, edit, regenerate and reject (AI-03), bulk AI runs with a five-product sample preview
(AI-04), the seven task types generate, adapt, extract, classify, check, restructure and expand (AI-05), grounding
that fails any invented claim (AI-06), an evaluation set with a regression gate and acceptance metrics (AI-07), and
the A to E data quality score with configurable checks (GOV-03). Every AI output lands as a suggestion; nothing is
written to a product without a person. See `docs/api-contract-phase4.md` and section 8c of the setup guide.

## Phase 5 (marketplaces, feeds, Shopify sandbox)

Phase 5 follows the owner decisions of 2026-10-25: Nordstrom drop-ship and Target+ both go through Rithum as
template-based flat files with one-row-per-SKU feeds, GTIN and NRF codes, and delivery by download, SFTP or email
(EXP-09, EXP-10, EXP-11); Walmart Marketplace is the direct API adapter with MP_ITEM feeds, variant groups, status
polling on Walmart's cadence and Listing Quality in channel health, behind a send flag (EXP-08); every Shopify
package adds a Matrixify workbook (D-13); the Shopify write path runs only against a development store with a
protected-fields report (D-03); and a merchandising lead role sees cost (D-05). See `docs/api-contract-phase5.md`
and section 8d of the setup guide.

## Phase 6 (closing phase)

The spec's build order ends at Phase 5, so Phase 6 closes what was still Partial, Seam or Not started and can be
built without the Swim USA workspace: product relationships with typed, directional, inherited links checked in
readiness and exported as a feed source (DM-13, never written to Shopify per D-09); restore a whole product to a point
in time, roll any change set back as a unit, and keep two years of history hot in Lakebase (GOV-02); the notification
digest now emails through the SMTP settings on each user's daily, weekly or off schedule (DM-07, DM-09); AI mapping
suggestions for import columns behind `PIM_FEATURE_AI_MAPPING_SUGGEST` (IMP-02); adapter error rates on the telemetry
page (GOV-04); and the resolved Mirakl and Target+ stubs point at Rithum (ARC-05). See `docs/api-contract-phase6.md`
and section 8e of the setup guide. What remains needs the workspace: the PLT-00 spikes, UC app telemetry, the group
role mapper, and credentials for Walmart, Rithum, Air and the Shopify development store.

## The simplified workflow: Work a list (2026-12-10)

The nav now leads with one four-stage flow, built from the owner decisions of 2026-12-10 (D-19 in `docs/decisions.md`):

1. **Upload and match.** On **Work a list** (`/work`) the user uploads a CSV or Excel file of style numbers, style-colors,
   SKUs or UPCs the ERP already knows, or pastes them. Every line resolves to style-colors: a style brings every color, a
   SKU or UPC rolls up to its style-color. Lines that match nothing are listed with the reason. Choosing a file opens a
   **mapping step** (`POST /api/worklists/preview`, nothing written): every other column is matched to a PIM field (the
   person's saved pick for that header first, then setup file alias, attribute label or code), and every value is
   checked the way the load will check it. Options match by code or label; Fabric and Print columns match a reference
   record by code or label. A Blue Cherry field loads only where Blue Cherry is blank (the PIM is the source of truth,
   Blue Cherry seeds it; a Blue Cherry value added later replaces the upload's, and a blank never wipes it: D-20).
   Columns the PIM never loads from a file are said so with the reason: the PIM works it out (Category, Size Range),
   it is a size-level field, or it lives on a Fabric or Print record (Sustainability, Secondary Description). The person confirms each match or picks another field or "Don't load"; their picks are sent as
   `column_map` and remembered per person and header (`column_map_choice`). Loaded columns land as approved values with
   provenance `import` and a change set, so they can be rolled back. Before the upload runs, the uploader ticks a
   confirmation that every value in the file is approved; a file with value columns is refused without it, and a file of
   identifiers alone needs no confirmation.
2. **Review every field.** The list opens in the product grid locked to those style-colors, at style-color level, with
   every attribute available in the column chooser and saved views. Grid edits keep the DM-08 approval step: an editor
   without approve rights on the group lands a draft for an approver (`PIM_AUTO_APPROVE_EDITS=true` skips that step
   everywhere, off by default). A product page lists every attribute group the person can view, the family's own
   groups first, whatever family the product has or none, so any field can be edited there. In a work list a
   style-level field shown on a style-color row is edited through to the owning style, so one grid fills the whole file.
3. **Pick a template, see the gaps.** Choosing an export template runs the gap analysis: per row and per column, every
   cell that export would leave blank, highlighted in the grid, with a "show only rows with gaps" switch. Channel
   templates (Shopify, and the retailer feeds once enabled) take their gaps from channel readiness.
4. **Export.** Download the file in the template's layout (xlsx or csv, with the PIM Export Report sheet), export only
   the complete rows, or for a channel build the Shopify package or run the feed from the same screen.

**Export templates** (`/export-templates`) lists the built-in Product Information Setup File, the enabled channels, and
the templates the team saves. A new one starts from the file a channel handed over: its header row becomes the columns,
each is matched to a PIM field where the name is recognizable, the user confirms the rest and ticks which columns count
as gaps, and the template appears in every work list's picker. Blue Cherry and the PIM are the only inputs; Shopify is an
export target only. The other pages (My Work, Approvals, Imports, Worksheets, Setup file, Bulk actions, Exports,
Packages, Images, AI, Reference data, Rules) stay reachable under **Advanced** in the nav. API:
`/api/worklists` and `/api/export-templates` (see `backend/pim/api/worklists.py` and `backend/pim/api/export_templates.py`).

## Product Information Setup File export

The **Setup file** page (`/setup-file`) produces the VA Product Information Setup File from approved PIM data, in the
file's own layout: a merged group row (Style Details, Production, Design & Tech, Merch, SEO, Copy) over 32 field
columns. It works two ways:

- **Fill a setup file.** Upload the file the team started. The export finds the header row, matches each row to a
  style-color by Style # and Color Code, and writes PIM values into the matching columns. The PIM value wins by
  default; tick "Only fill empty cells" to keep everything already typed. Columns the PIM does not hold keep the
  file's value and are never cleared.
- **New setup file.** Paste style numbers (`6000150`, or `6000150-MBU` for one color).

Each workbook gets a **PIM Export Report** sheet: rows matched or not found, every cell filled, every file value the
PIM replaced (old and new), what is still blank, and which setup file columns have no PIM attribute yet. Values follow
the channel export rules: approved only, no drafts, no unconfirmed defaults. Retail $ and Wholesale $ are pricing and
visible to everyone; only cost is restricted (D-05). The same export runs from the command line:

```bash
cd backend && python -m pim.cli setup-file --fill ../VA_Resort_2027_Setup_File.xlsx --out ../VA_Resort_2027_PIM.xlsx
```

The column-to-attribute map is `COLUMNS` in `backend/pim/export/setup_file.py`. Every setup file column has a PIM
attribute behind it: HTS Number (`hts_number`), Fit Scale # (`fit_scale`) and the six measurements (`inseam`,
`front_rise`, `back_rise`, `cfl_length`, `hps_length`, `strap_length`, in inches as `3.25` or `3 1/4`) sit in Design &
Tech, and Wholesale $ (`wholesale_price`) sits in Merch so the team can enter and import it (the Cost group is
ERP-only). On an existing database, run the "[PIM] Bootstrap" job (or `python -m pim.cli seed`) once after deploy to add them. API: `POST /api/setup-file` (JSON `styles`, `entity_ids` or `view_id`) and
`POST /api/setup-file/fill` (multipart `file`, `keep_file_values`); both return the .xlsx with a JSON summary in the
`X-Setup-File-Summary` header.

## Product Information Master File export

The built-in **Product Information Master File** template (`master_file`, `backend/pim/export/master_file.py`)
produces the e-commerce master file: one row per SKU, the file's 88 columns in its own order, a source row above the
headers (Formula, Air, Full Style Master, Product Info Setup File, Layer app), and the PIM Export Report sheet. Pick it
in a work list to see the gaps (SKU rows roll up to the style-color) and download it. The 42 Full Style Master fields
it needs are ERP attributes loaded by the ingest (D-21); run the "[PIM] Bootstrap" job (or `python -m pim.cli seed`)
after deploy to add them, then an ingest to fill them. NEW? is a YES/NO field (`is_new`) the team sets per style-color.
Coverage, stand-ins and open questions are in **[docs/master-file-gaps.md](docs/master-file-gaps.md)**.

## Where things stand

See **[docs/requirements-coverage.md](docs/requirements-coverage.md)** for the requirement-by-requirement status
and **[docs/platform-findings.md](docs/platform-findings.md)** for the Phase 0 spikes that must be run on the
Swim USA workspace before Phase 1 is considered complete. Open owner decisions are tracked in
**[docs/decisions.md](docs/decisions.md)**; code paths that depend on them carry `TODO(decision: D-xx)` markers.

## Principles baked into the code

- ERP (BlueCherry) values are read-only in the PIM, for every role including PIM Admin (P1).
- Every value carries provenance: source, who, when, AI flag, approval state, version (P2).
- Nothing reaches a channel without passing eligibility and readiness (P3, EXP-03, EXP-12).
- AI proposes, humans approve; AI output lands as a suggestion (P4, AI-03).
- Screens render from attribute metadata; the only hard-coded identifiers are style number, color code, size, SKU, UPC (P5).
- Long work runs as Lakeflow Jobs (P6, ARC-04).
- Permissions are enforced on the server; the UI only reflects them (P7).
- In Phase 1 the PIM never writes to Shopify. It produces a reviewable update package (EXP-13).
