# Open decisions (spec section 11)

Code paths that depend on an open decision are stubbed behind an interface and carry a `TODO(decision: D-xx)`
marker (`grep -rn "TODO(decision" backend seeds`).

| ID | Decision | Status | Where it lands in code | Default built |
|---|---|---|---|---|
| D-01 | Nordstrom path: Mirakl marketplace, Rithum drop-ship, wholesale, or several | **Resolved (2026-10-25): Rithum drop-ship** | `adapters/rithum.py` (Phase 5), channel `nordstrom` in `seeds/channels.yml`; `adapters/mirakl_seller.py` stays a stub | Phase 5 builds a Rithum product feed adapter; the Mirakl path is not built |
| D-02 | Target+ integrator and item spec | **Resolved (2026-10-25): Rithum, the same connection as Nordstrom** | `adapters/rithum.py` (Phase 5), channel `targetplus`; `adapters/target_plus.py` becomes the Target+ item rules on top of the Rithum feed | One Rithum adapter serves both retailers; the title limit of 150 is still to be confirmed against Rithum's Target+ template |
| D-03 | Shopify field ownership and direct writes | Field ownership settled (v1.4); **direct writes: decide after a sandbox test (2026-10-25)** | `seeds/channels.yml` `attribute_mapping` and `protected_fields`; `adapters/shopify_admin.py` write path; `PIM_FEATURE_SHOPIFY_DIRECT_WRITE` | Packages remain the Shopify output; the write path is built and run against a development store and the results shown before the flag is considered |
| D-04 | Which manual fields move into the Style Master | **Resolved (2026-10-25): none; the PIM keeps them** | `seeds/attributes.yml` `source_of_truth` per attribute | Launch date, care instructions and customer-facing color name stay PIM-owned; the ERP flip stays available per attribute if this changes |
| D-05 | Who sees cost and margin | **Resolved (2026-10-25): finance plus merchandising leads** | `cost` group, `view_cost` permission, `finance` role, new `merch_lead` role in `seeds/roles.yml` (Phase 5) | Add a merch lead role with view rights on the cost group; product merchandisers, ecommerce and viewers stay hidden; UC column mask on gold tables still to be added by IT. Clarified 2026-11-11: pricing is not cost. Retail MSRP moved from the cost group to the ERP group (visible to everyone, still read-only); wholesale price is in Merch. Only Standard Cost stays restricted |
| D-06 | Enable Lakebase CDF (Preview) and the Shopify Lakeflow connector (Beta) | **Resolved (2026-10-25): neither for now** | `PIM_FEATURE_LAKEBASE_CDF`, `IMP-08` Shopify import preset | Both stay off until general availability on the Swim USA workspace; history via snapshot job; Shopify read via Admin API or CSV |
| D-07 | Image Relay lessons beyond the export | Partly answered (F1 to F10) | n/a | Attribute usage audit, placeholders, defaults, aliases built |
| D-08 | ERP vs PLM precedence | **Resolved: ERP wins** | `adapters/plm_source.py` stub; `bluecherry_source.canonicalize` drops `yplm*` columns | PLM not ingested |
| D-09 | What Layer is | **Resolved: Layer owns Shopify cross-sell data** | protected metafields in `seeds/channels.yml`; DM-13 relationships not seeded | Never written; EXP-13 excludes them from every diff |
| D-10 | `ir_matched` false everywhere | **Resolved: Image Relay was never mapped to Air** | `services/images.py` matching from scratch; PLT-00 step 10 | Backfill sized by the Air poll job report |
| D-11 | Vitamin A scope includes `TARGET VITAMIN A` and other exclusives | **Resolved (2026-10-25): keep as built. Superseded 2026-11-01: the users set the Vitamin A scope to division `VITAMIN A` only, in Admin > Brand scopes (2,058 style-colors).** The seed keeps its old Mainstream rule as the starting value; it matches nothing in the real data (no division is exactly MAINSTREAM) and the test fixtures still use it | `seeds/roles.yml` brand scope rules; `eligibility` in `seeds/channels.yml` | Included in the Vitamin A scope for editing; eligible only for their own retailer (Target exclusives: Target+ only) |
| D-12 | "Ralph Lauren" in OmniChannel Brand | **Resolved: a real Swim USA brand, not Vitamin A** | brand scope `ralph_lauren_swim` disabled in `seeds/roles.yml` | Not seeded from Image Relay; scope ready to enable |
| D-13 | Shopify import tool | **Resolved (2026-10-25): Matrixify** | `export/shopify_package.py` `build_import_csvs` plus a Matrixify workbook builder (Phase 5) | The package adds a Matrixify-format workbook (sheet per object, ID columns, metafield columns) beside the native CSVs, which stay as a fallback |
| D-14 | Which Image Relay view column is the wholesale delivery date | **Open (2026-10-31): to settle with the users** | `erp_delivery_date` in `seeds/attributes.yml` reads `delivery_date`, `wholesale_delivery_date` or `delivery` (`bluecherry_source.KEY_ALIASES`); the view has none of them, so the date is not loaded. `Set Date` is the candidate | Not loaded. Nothing else depends on it yet: the Ecomm launch date is PIM-owned (D-04) |
| D-15 | Which brands and divisions are eligible for which channels | **Resolved (2026-10-31): the users set it in the app** | Admin > Brand scopes and Admin > Channels > Eligibility (`api/eligibility.py`, `services/eligibility.py`); seeds in `seeds/channels.yml` and `seeds/roles.yml` are only the starting point | The seeds still admit only the Vitamin A scope on every channel, so about 2,058 of 36,036 style-colors are eligible until the users change it. A change applies to loaded products through the `[PIM] Apply eligibility changes (D-15)` job |

## Phase 5 scope that follows from the 2026-10-25 answers

1. One Rithum adapter (`adapters/rithum.py`): product feed in Rithum's format for the Nordstrom drop-ship and
   Target+ channels, with the Target+ item rules layered on top; feedback from Rithum's error reports into the EXP-05 loop.
2. Walmart Marketplace (EXP-08) as the one direct API adapter, behind `PIM_FEATURE_CHANNEL_SEND` until credentials exist.
3. Matrixify workbook output for the Shopify update package (D-13), beside the native CSVs.
4. Shopify direct write path exercised against a development store with a report, flag still off (D-03).
5. `merch_lead` role with cost visibility (D-05).

## Phase 6 scope (the closing phase, 2026-10-25)

The spec's build order ends at Phase 5. Phase 6 closes every requirement still marked Partial, Seam or Not started
that can be finished without the Swim USA workspace: DM-13 relationships (for retailer feeds only; Shopify cross-sell
stays with Layer per D-09), GOV-02 whole-product restore, change-set rollback for any set and hot history retention,
the DM-07 and DM-09 digest actually emailed, the IMP-02 AI suggester behind a flag, GOV-04 adapter error rates, and the
Mirakl and Target+ stubs rewritten for the resolved D-01 and D-02. Items that need the workspace (PLT-00 spikes, the
group role mapper, UC app telemetry, credentials) stay open and are listed in `docs/requirements-coverage.md`.

## Decisions made during the build (not in the spec)

| Topic | Choice | Why |
|---|---|---|
| Readiness storage | `readiness_snapshot` table refreshed on every value write for the affected style-colors, and recomputable by job | EXP-03 asks for readiness in grids with filters; computing it per request over 100,000 SKUs would not meet the 1 s target |
| Shopify product grain | One Shopify product per style-color, variants per SKU | Matches the sample export; `product_level` is a channel config seam if a store uses one product per style |
| Empty PIM value in a mapped Shopify field | No change proposed (never an implicit clear); only an explicit Not applicable clears | Shopify overwrites blank cells [C39]; an absent PIM value must not delete live data |
| Role of `PIM_DEV_USER_ROLES` | Applies only when no identity header is present | A header-identified user must never inherit the local developer's roles |
| Reference entity values | Stored in `product_value` with `entity_level = ref:<type>` | Reuses the EAV, provenance, history, and rights machinery (DM-11 asks for the same attribute-definition machinery) |

## D-16 Shopify product export backfill (Active only)
The Vitamin A Shopify export (Matrixify, 2026-11-01) is loaded through the Import screen with the seeded template
"Shopify product export (Matrixify), Active products only" (`seeds/import_templates.yml`). It matches on style and color
taken from the variant SKU (STYLE-COLOR-SIZE), updates only (never creates products), and leaves Draft rows out through
`only_values` on the Status column. Shopify is the lowest trust source (rank 4), so existing PIM values are never
overwritten without review. Not mapped, on purpose: Collections (a list of handles, over the 80 character limit), the
combined fiber and care text (the Care instructions attribute is a three-value list), and filter_style, filter_type and
filter_fabric (no matching attribute or option list yet). Status: resolved. Style Master attribute seeding is open (D-17).

## D-17 Style Master attribute seeding dropped; Underwire seeded from the Image Relay merge view
Measured against Databricks on 2026-11-02: the view the PIM ingests (`vw_image_relay_export_style_master`) holds no
Vitamin A attribute data (NECKLINE, Care Instructions, CUSTOMER FACING DESCRIPTION and the others are empty), so no
Style Master columns are mapped to PIM-owned attributes. The merge view (`vw_ir_stylemaster_merge`) fills several
columns for every Vitamin A row with one default (Sport/Activity swimming, Impact Level Medium, Fit Slim, Hand Wash Cold,
Line Dry, Lined N), which are not facts about each product and are not loaded. Underwire is real (every YES row names an
underwire in its description) and is seeded by `seeds/attribute_seeds.yml`: only where empty, one reversible change set,
styles whose colors disagree skipped. Print Category is not seeded (undefined for two thirds, values do not fit the list,
and the list belongs to Print reference entities). Status: resolved.

## D-18 SEO meta description limit raised to 300 characters
The Shopify export carries SEO descriptions up to about 780 characters, and 504 of the 546 filled Active rows were over
the old 160 character limit. The limit is now 300 on the attribute and on the Shopify channel readiness rule. The AI
drafting prompt (`vita_seo_description`) still asks for at most 160, so new copy stays short. Status: resolved.

## D-19 The simplified workflow (2026-12-10)

Decided by the owner on a call on 2026-12-10, to get the team using the PIM. Built on branch `claude/great-carson-akqzoq`.

| # | Question | Decision | Where it lands |
|---|---|---|---|
| 1 | Approvals | A value from an uploaded spreadsheet counts as approved, once the uploader confirms on the upload that every value in the file is approved (revised 2026-12-10 after the merge: grid edits keep the DM-08 approval step; `PIM_AUTO_APPROVE_EDITS=true` is an optional override that skips it everywhere) | `config.auto_approve_edits`, `services/values.set_value` `confirmed` path, `services/worklists.create_work_list` `approve_all`, the confirmation on `/work` |
| 2 | Grid level | Style-color level, with UPCs and SKUs rolled up to their style-color (style, color, size is the UPC's unique combination) | `services/worklists.resolve_rows`; the work list grid is locked to style-color and edits style-level fields through to the style |
| 3 | Export templates | Keep the three started (setup file, Shopify, the Rithum feeds). No Amazon file yet. Users can upload the file a channel gives them, map its columns and save it as a template | `services/export_templates`, `models.ExportTemplate`, `/export-templates` |
| 4 | Inputs | Blue Cherry is the core and the user's upload seeds the rest. Shopify is an output, not an input. Air stays out of the match step | `services/worklists.create_work_list`; no Shopify or Air pull in the flow |
| 5 | Gaps | One product screen shows every field; the gap analysis runs when a template is picked and highlights every field that export would leave blank | `services/export_templates.gap_analysis`, `pages/WorkList.tsx`, `ProductGridPage` `gapCells` |

Nav: Home, Work a list, All products, Export templates, Admin; everything else under Advanced (hidden, not deleted) until the team asks for it.

## D-20 The PIM is the source of truth; Blue Cherry seeds it (2026-12-10)

Decided by the owner on 2026-12-10, after the VA Resort 2027 setup file showed gaps for columns that had data.

| # | Question | Decision | Where it lands |
|---|---|---|---|
| 1 | A Blue Cherry field that is blank | A blank in Blue Cherry is a problem, not the answer. A confirmed upload fills a Blue Cherry field where Blue Cherry has no value; where Blue Cherry has one, the PIM keeps it. A value added in Blue Cherry later replaces the upload's, and a Blue Cherry load with the field still blank never wipes it. Cost stays restricted; the uploader needs the `import` permission. Grid edits to Blue Cherry fields stay read-only | `services/values.erp_fillable` and `set_value(fill_erp_blank=True)`, `services/ingest._filled_in_pim`, the mapping step on `/work` |
| 2 | Care instructions | Free text, because care differs by brand and style. Stored option codes became their wording (migration `b3d8f1a2c6e4`). The Fabric record's care instructions stay a pick list | `seeds/attributes.yml` |
| 3 | Mapping a file's columns | The upload shows every column with its matched PIM field and a value-by-value check before anything loads; the person confirms or picks another field, and their picks are remembered per header | `services/worklists.plan_columns`, `preview_upload`, `components/ColumnMapping.tsx` |

## D-21 Full Style Master fields for the Product Information Master File (2026-12-14)

The owner asked for the 42 Full Style Master fields the Master File needs to be added to the PIM. They are ERP
attributes (read-only, text, group ERP) in `seeds/attributes.yml`, loaded by the Style Master ingest through
`erp_column`, with the Master File header and `_code` spellings accepted (`bluecherry_source.STYLE_MASTER_ALIASES`).
YPLMContent1 to 4 are an exception to D-08: kept as export-only fields; every other PLM column is still dropped and ERP
Style Content Desc still wins. The column names come from the Master File and are not yet confirmed against the Style
Master view; a field still blank for every product after the first ingest means the view lacks that column.
Status: resolved, column names to confirm.
