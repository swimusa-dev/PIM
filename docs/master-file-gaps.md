# Product Information Master File: template and gaps (2026-12-14)

Source: `Product_Information_Master_File.xlsx` (one sheet, 88 columns, a source note row, a header row, a color legend).
Template: built-in **Product Information Master File** (`master_file`), defined in `backend/pim/export/master_file.py`.
It appears in every work list's template picker under **Built in** and on **Export templates**.

## What the template does

- **One row per SKU**, not per style-color. Every other PIM export is per style-color, so this template has its own row
  loop. SKUs come out in size scale order. Prepacks are left out (they are wholesale assortments). A style-color with
  no SKUs in the PIM still gets one row, so it is not lost.
- **Headers and order match the file exactly.** The file's blank column B header (noted "Ghost flat Image") is named
  `Ghost Flat Image`; `CFL    Length` is written `CFL Length`; the long Secondary Description note is dropped.
- **Row 1 names the source** for each column, following the file's legend: Formula, Air (ghost flat), Full Style Master,
  Product Info Setup File, Layer app.
- **SKU follows the file's formula**: `Style Number-Color Code-Size`.
- Same rules as every PIM export: approved values only, no drafts or unconfirmed defaults, field rights apply
  (Standard Cost is blank for anyone without cost rights, D-05), and a PIM Export Report sheet lists per row what
  was filled and what is blank, plus every column with no PIM attribute yet.
- **Gap analysis** in a work list rolls the SKU rows up to the style-color: a style-color has a gap in a column when
  any of its SKUs would leave it blank. The Layer columns and Standard Cost are not counted as gaps.

## Column coverage

| Status | Columns | Count |
|---|---|---|
| PIM has a home for it | SKU, Ghost Flat Image, Style Master UPC, WHSL Delivery Date, Ecomm Launch Date, Care Instructions, Division Name, Sub Division Name, Style Description, Style Number, Color Code, Color Name, Style Master Size, Country of Origin, Weight in grams, Standard Cost USD, Retail MSRP USD, Brand Name, Material Claim, Style Content Desc, Inseam, Front Rise, Back Rise, CFL Length, HPS Length, Strap Length, Fit Details, Product Description, Secondary Description, Sustainability, Goes Great With, You May Also Like | 32 |
| Filled by a stand-in until the Style Master field is loaded | see the table below | 13 |
| Full Style Master fields added on 2026-12-14 (D-21): filled once the Style Master carries them | listed below | 42 |
| NEW?: a YES/NO field the team sets (added 2026-12-14) | NEW? | 1 |

"Has a home" means the PIM can export it, not that every product has the value. Product Description, the six
measurements, Fit Details, Secondary Description and Sustainability are filled by the team; run the gap analysis on
a work list to see which products are missing them.

### Stand-ins (the template reads the Style Master field first, then this)

| Column | Stand-in today | Why it may differ |
|---|---|---|
| Season Cd | Season (`erp_season`) | The ingest takes the first of season, season_code, season_cd; the sample holds a name ("RESORT 2027"), not a code |
| Color Fabric | Fabric record name | PIM fabric reference, not the Style Master value |
| Size Range | First to last size of the style-color's SKUs | Computed, not the ERP size range name |
| HTS NUM | HTS number entered in the PIM (`hts_number`) | Entered in the PIM, not read from Blue Cherry |
| Weight Value | Weight entered in the PIM (`weight`, lb, per style-color) | Not the ERP weight; one value for all sizes |
| Weight Unit of Measure | `LB`, the Weight attribute's unit, when a weight exists | Same |
| Silhouette | PIM Silhouette list | PIM option labels, not the ERP's wording |
| Group Name | PIM Collection | Same concept, possibly different wording |
| Prod Type | Raw ERP product type kept on the product record | Probably the same field; confirm against Prod Type Cd |
| Strap Type | PIM Strap type list | PIM option labels |
| Parent Color | PIM Color family | PIM option labels |
| Print Category | Print record's category | Belongs to the Print reference record (D-17) |
| Bottom Coverage | PIM Coverage list | PIM option labels |

### Full Style Master fields added (D-21)

Division Cd, Sub Division Cd, Style Ref Desc, Color NRF, Size Class, Size Range Cd, Brand Code, Product Category Code,
Product Category, Body Type Code, Body Type, Construction Code, Construction, Silhouette Cd, Fabric Type Cd,
Fabric Type, Group Name Cd, Prod Type Cd, Sub Silhouette Cd, Sub Silhouette, Frame Cd, Frame, Strap Construction,
Bra Construction, Body Construction, Sleeve Length, Garment Back Type, Hardware, Sheerness Level, UPF Rating,
Liability Cd, Sub Brand, Sub Brand Sum, Foil Category, Origin Season, Print Placement, Segment Cd, Style Content Code,
YPLMContent1 to YPLMContent4.

Each is an ERP attribute (`erp_` plus the header in snake case, `_cd` written `_code`, for example `erp_body_type`,
`erp_silhouette_code`, `erp_yplm_content_1`) in the ERP group: read-only, text, loaded by the Style Master ingest.
The ingest accepts the Master File header (`Division Cd`), the `_code` spelling and the attribute's own column name
(`bluecherry_source.STYLE_MASTER_ALIASES`). Color NRF, Foil Category, Print Placement, Style Content Code and the YPLM
content fields are per style-color; the rest are per style. Where Blue Cherry is blank, a confirmed upload can fill
them (D-20).

**They fill only if the Style Master view the PIM reads has these columns.** The names were taken from the Master File;
they could not be checked against Databricks from this session. After the first ingest, any field still blank for
every product means the view has no column by that name: add the view's name to `STYLE_MASTER_ALIASES`, or point the
ingest at the table that holds them.

### NEW?

`is_new` ("New?", Merch group, per style-color, YES/NO). The team sets it in the grid or by upload (YES, Y, NO, N,
true, false); the Master File writes YES or NO, and blank where nobody set it. It is not derived from Style status.

## Open questions for the owner

1. **Which Style Master is "Full Style Master"?** The PIM ingests `vw_image_relay_export_style_master`. D-17 found it
   holds no Vitamin A attribute data for several fields. The 42 fields are now attributes, but they fill only if that
   view has the columns. Databricks could not be queried from this session to check.
2. **YPLMContent1 to 4 and D-08.** D-21 keeps these four PLM columns as export-only ERP fields; every other `yplm*`
   column is still dropped, and ERP Style Content Desc still wins for fiber content.
3. **NEW?** is a YES/NO field the team sets. Say if it should instead be derived from Style status.
4. **Ghost flat images.** The PIM has no ghost flat shot type. The template takes the first confirmed Flat lay image,
   then the first Front image. Confirm that, or add a `ghost_flat` shot type and an Air filename or tag rule for it.
5. **SKU formula vs the ERP SKU.** The formula gives `200810-ECB-XS/S`; Blue Cherry's SKU for that row is
   `200810-ECB-XSS`. Anything that joins on SKU (Shopify, Rithum) will not match on two-size labels. The template
   follows the formula as written in the file; say if the ERP SKU should win.
6. **Standard Cost in this file.** Cost is restricted (D-05): only finance and merch leads see it, so an export by
   anyone else has it blank. If this file goes outside that group, consider dropping the column.
7. **Goes Great With and You May Also Like.** Layer owns these on Shopify (D-09) and the file says the Layers app fills
   them, so the template exports PIM relationships only where someone added them and never counts them as gaps.
8. **"WE SHOULD LEVERAGE THIS FIELD"** is noted on Ecomm Launch Date, Weight Unit of Measure, Silhouette Cd, Sub
   Silhouette Cd, Bottom Coverage and Material Claim. Ecomm Launch Date and Material Claim are already in the PIM;
   Weight UOM and Bottom Coverage have stand-ins; the two silhouette codes have no home yet. Say how each should be
   used (a filter, a channel field, a readiness rule) so it can be built.
9. **The legend's red category** ("field will likely be blank but include in file anyways") is not applied to any
   column in the file. Which columns did you mean?
10. **Retail MSRP in the ingest.** The attribute reads the Style Master column `msrp`; the sample Style Master calls
    it `Retail MSRP`. Confirm the production view's column name, or MSRP stays blank after a load.
