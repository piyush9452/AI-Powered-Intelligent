# SyncIQ — AI-Powered Product & Inventory Synchronization

An intelligent, verifiable Excel automation system that applies a **Farmer Extract** (deliveries, Sale Price, MRP) to a **Product Catalogue**. It matches products even when names differ, and never forces a match. Every exception gets an explanation, and the updated workbook is verified cell by cell before release.

**🚀 Live app:** https://ai-powered-intelligent-jp7ocbdaiq6rfhg2ek2nqk.streamlit.app/

**▶️ Live demo with the sample files pre-loaded:** https://ai-powered-intelligent-jp7ocbdaiq6rfhg2ek2nqk.streamlit.app/?demo=1

> Hosted on Streamlit Community Cloud. The app may sleep after a few days without traffic; click **"Yes, get this app back up!"** and wait ~30 s. The hosted version uses the built-in TF-IDF semantic backend (PyTorch is too large for the free tier) and makes the same match decisions as the full sentence-transformers setup.

![Overview](docs/screenshots/01_overview.png)

---

## 1. Business problem

Each delivery batch from farmers arrives as a spreadsheet whose product names rarely match the catalogue exactly:

| Farmer Extract | Product Catalogue |
|---|---|
| `Palak` | `Palak / Spinach - Natural` |
| `Raw Banana` | `Raw Banana (For Curry) - Natural` › `एक` |
| `Yellow Capsicum` (0.25 kg packs) | `Yellow Capsicum - Natural` › 250 gm **and** › 450-550 gm |
| `Beetroot Ooty` | *(only)* `Kanji Traditional Drink (Beetroot)` — a drink, in ml |

Updating prices and stock by hand is slow and error-prone. A VLOOKUP either finds nothing or, with wildcards, finds the *wrong* thing. For example, it can push a 250 g delivery onto the 500 g SKU, or add beetroot stock to a beetroot drink. Stock errors also compound: applying the same extract twice silently doubles inventory.

## 2. Solution at a glance

* **Five-layer matching engine** (exact → normalised → fuzzy → semantic → contextual validation) with calibrated confidence scores and configurable thresholds.
* **Product-family / variant awareness.** The engine matches the *parent product* by name, then selects the *child variant* by pack size. It understands `0.25 kg = 250 gm`, `1 ltr ≠ 500 ml`, and ranges such as `950 - 1050 gm`.
* **Never forces a match.** Ambiguous, conflicting or wrong-pack-size matches go to a **Manual Review Center**. Unmatched products are reported, never guessed.
* **Data-integrity first.** The original sheet is edited *in place* in a copy, so only `price`, `mrp_price` and `stock` cells of matched rows change. A post-write verifier re-opens the file and proves that every other cell is identical to the source.
* **Duplicate-processing guard.** A content fingerprint (batch ID) is stamped into the output workbook and recorded in a ledger, so the same extract cannot be applied twice.
* **Premium Streamlit dashboard** and a **CLI** share the same business logic.

## 3. Results on the supplied files

Input: `Product Details XL.xls` (814 rows, 14 columns) and `Farmer Extract XL.xls` (9 rows). Both are XLSX files with an `.xls` extension, which the reader detects from their content.

| Farmer product | Outcome | Catalogue row | Why |
|---|---|---|---|
| Palak | ✅ Auto 100% | Palak / Spinach - Natural (1 Bundle) | exact alias match, category & pack ✓ |
| Yellow Capsicum | ✅ Auto 100% | Yellow Capsicum › 250 gm | 0.25 kg pack → 250 gm variant (**not** 500 gm) |
| Raw Banana | ✅ Auto 100% | Raw Banana (For Curry) › 1 Piece | alias match, pack ✓ |
| Papaya | ✅ Auto 100% | Papaya › 950 - 1050 gm (1 Piece) | 1 kg validated against the range in the child name |
| Rose Apple | ⚠️ Needs review 84% | Rose Apple/Panneer (500 gm / 1 kg) | product exists, but no **250 g** variant → `VARIANT_MISMATCH` |
| Beetroot Ooty | ❌ Unmatched | — | only candidate is a drink sold in ml → rejected |
| Cauliflower, 1 pc | ❌ Unmatched | — | not in catalogue |
| Lettuce Green | ❌ Unmatched | — | not in catalogue (sharing "green" is not enough) |
| Mint Leaves | ❌ Unmatched | — | not in catalogue |

Cells changed (verified):

| Product | price | mrp_price | stock |
|---|---|---|---|
| Palak / Spinach | 29 → 29 (same) | 30 → 30 (same) | **990 → 1035** |
| Yellow Capsicum › 250 gm | **69 → 55** | **70 → 55** | **0 → 2** |
| Papaya | 55 (same) | 55 (same) | **3 → 8** |
| Raw Banana | **25 → 21** | 25 (same) | **1 → 5** |

The output passes all 8 verification checks: 7 cells updated, 11,389 cells identical to the source, row count, order and IDs preserved.

> **Stock-unit note (flagged in the report).** For Yellow Capsicum, `Delivered Qnty` is 2 **kg**, while the matched variant is a 250 g pack (`Count of Pack` = 8). As specified, the default rule is `New Stock = Existing Stock + Delivered Qnty`, giving 0 → 2. A `STOCK_UNIT_BASIS` warning explains this. If catalogue stock counts packs, select **Stock policy → Existing + Count of Pack** (or `--stock-source count_of_pack`) to get 0 → 8.

Data-quality findings in the catalogue: 20 rows sharing 10 duplicate `product_id`s, 1 duplicate `item_code` pair, 6 duplicate name+variant pairs, 2 rows with price > MRP, the invalid unit `250gm`, and 1 missing Brand. Updates are applied **by row**, never by ID, so the duplicate IDs cannot cause a wrong update.

## 4. Architecture

```
            ┌──────────────┐   ┌──────────────────┐
 Upload ──▶ │ excel_reader │──▶│  data_validator  │──┐  structure + record checks → Issues
            └──────────────┘   └──────────────────┘  │
   magic-byte format sniffing,                        ▼
   header-row & column-alias detection     ┌──────────────────────┐   ┌──────────────────┐
                                           │   matching_engine    │◀──│ semantic_matcher │
                                           │  L1 exact  L2 norm   │   └──────────────────┘
                     normalizer ──────────▶│  L3 fuzzy  L4 sem    │
            (synonyms, plurals, sizes)     │  L5 context+conflict │
                                           └──────────┬───────────┘
                                   Manual Review ─────┤ (validated, logged decisions)
                                                      ▼
                                           ┌──────────────────────┐
                                           │  inventory_updater   │ plan → apply (copy)
                                           │  batch ID + ledger   │ duplicate guard
                                           └──────────┬───────────┘
                                                      ▼
                                           ┌──────────────────────┐
                                           │  report_generator    │ workbook + reports
                                           │  verify_workbook()   │ release gate
                                           └──────────────────────┘
            pipeline.py orchestrates ▲ ── used by app.py (Streamlit) and run_sync.py (CLI)
```

```
├── app.py                    Streamlit entry point (navigation, settings, workflow stepper)
├── run_sync.py               Headless CLI
├── config.py                 Thresholds, column aliases, synonyms, units, category families
├── core/
│   ├── excel_reader.py       Format sniffing, sheet/header detection, column mapping
│   ├── data_validator.py     Structural + record validation → typed Issues
│   ├── normalizer.py         Text normalisation, aliases, pack-size parsing
│   ├── semantic_matcher.py   sentence-transformers or TF-IDF fallback
│   ├── matching_engine.py    5-layer matching, classification, conflicts, manual decisions
│   ├── inventory_updater.py  Update plan, application, batch ID & ledger
│   ├── report_generator.py   Reports, formatted workbook, verification
│   └── pipeline.py           analyze → review → preview → finalize
├── dashboard/                overview · upload · matching · manual_review · preview · reports · theme · state
├── tests/                    pytest suite (51 tests incl. real-file regression)
├── data/input/               The supplied assignment files
├── docs/screenshots/         Dashboard screenshots
└── output/                   Updated_Product_Catalogue.xlsx, reports/, ledger, logs
```

Business logic lives entirely in `core/`; the dashboard only calls it.

## 5. Matching methodology

| Layer | Technique | Example |
|---|---|---|
| **1 Exact** | case, whitespace & punctuation-insensitive equality against every *alias* of a catalogue product | `"  PAPAYA!! "` = `Papaya` |
| **2 Normalised** | synonyms (`palak→spinach`, `kela→banana`), phrase synonyms (`bottle gourd`), singularisation (`leaves→leaf`, `tomatoes→tomato`), abbreviations, descriptor removal (`Natural`, `Organic`, `Fresh`…), word-order-insensitive comparison | `Capsicum Yellow` = `Yellow Capsicum - Natural` |
| **3 Fuzzy** | RapidFuzz `token_sort_ratio` (0.4) + `token_set_ratio` (0.3) + `WRatio` (0.3), **gated by core-word coverage**: at least one identifying (non-colour, non-size) word must match | `Yelow Capsicum` ≈ `Yellow Capsicum` |
| **4 Semantic** | `all-MiniLM-L6-v2` sentence embeddings, or a built-in char n-gram TF-IDF model when PyTorch is unavailable. Blended 30% with lexical evidence; **semantic-only evidence is capped at 80%**, so it can never auto-apply | supporting evidence only |
| **5 Context** | category family (`Vegetables` ≈ `Veggies & Fruits`), unit dimension (weight / volume / count / bundle), pack size with tolerance and ranges, colour-variant conflict (`Red` ≠ `Yellow`), inactive categories (`Not Used`), parent/child variant selection | 500 ml ≠ 1 ltr; kg ≠ ml |

Aliases are derived from each catalogue name: `Rose Apple/Panneer - Natural` → `rose apple`, `panneer`; `Raw Banana (For Curry) - Natural` → `raw banana`. Pack sizes come from `quantity` + `unit`, plus ranges parsed from the child name (`450-550 gm`).

**Conflict handling**
* *One-to-many*: several catalogue rows within the ambiguity margin (default 5 points) → review, never update both.
* *Many-to-one*: two extract lines auto-assigned to one catalogue row → both demoted to review.
* *Duplicate extract lines*: always routed to review, so a delivery is never added twice.
* *Variant mismatch*: the product is found but not in this pack size → review with the available variants listed.
* The update planner refuses a second update to the same catalogue row as a last line of defence.

### Confidence thresholds (configurable in the sidebar, `config.py` or CLI flags)

| Score | Status | Behaviour |
|---|---|---|
| **95–100** | Auto-Matched (high) | applied, provided pack size is not contradicted |
| **85–94** | Auto-Matched (strong) | applied **only if** category *and* pack size validate; otherwise review |
| **70–84** | Needs Review | never applied until a reviewer confirms |
| **< 70** | Unmatched | reported with closest suggestion and reason |

### Why this beats VLOOKUP / exact matching

* VLOOKUP needs identical keys. Only 1 of the 9 farmer names (`Papaya`) is identical to a catalogue `parent_product_name`; the engine correctly matches 4 and safely routes the rest.
* Wildcard or "contains" lookups produce **false positives**: `*Beetroot*` hits the Kanji drink, `*Capsicum*` hits Red Capsicum, and `*Rose Apple*` hits the 500 g pack for a 250 g delivery.
* VLOOKUP returns the *first* hit, so duplicate names and variants are silently resolved arbitrarily.
* It has no notion of confidence, explanation, review, or "this is the same product in a different unit".
* This engine reasons about **identity** (aliases, synonyms, fuzzy and semantic layers) *and* **compatibility** (category, unit, size, colour) separately. It explains every decision and escalates uncertainty to a human instead of guessing.

## 6. Data integrity & safety

* Uploaded files are held as immutable in-memory bytes and are never written back. Output goes to a separate file, written atomically.
* Only three fields can change. Every other column, the row order, the column order, cell types and the original formatting are preserved, because the source sheet itself is edited. Changed cells are highlighted green with an audit comment.
* Blank, NaN, non-numeric, negative and zero values are detected. **Invalid values are flagged and skipped, never invented.** Price problems do not block a valid stock update, and vice versa. A Sale Price above MRP blocks both price updates.
* **Duplicate-processing guard**: a batch ID is derived from the *content* of the extract, so renaming or re-saving the file does not change it.
  * The output workbook carries `SyncAppliedBatches` in its document properties. Feeding the output back in → **blocked**.
  * `output/processing_ledger.json` records each batch with catalogue and output hashes. The same batch on a different catalogue → **blocked**.
  * The same batch on the *same untouched original* → allowed as an idempotent regeneration with no double counting.
  * An explicit, logged override exists for exceptional cases.
* **Release gate**: `verify_workbook()` checks required sheets, the batch stamp, column order, row count and order, the exact value of every updated cell, that every other cell is unchanged, that product IDs are preserved, and that no stock is negative. Download and save happen only if all checks pass.
* Logging goes to `output/sync.log` (rotating), including every cell change. Manual decisions go to `output/manual_review_log.jsonl`.

## 7. Installation

Requires Python 3.11+ (tested on 3.12).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt               # core (TF-IDF semantic fallback)
pip install -r requirements-semantic.txt      # optional: sentence-transformers (~1 GB with PyTorch)
```

## 8. Running

**Online (no installation):** open https://ai-powered-intelligent-jp7ocbdaiq6rfhg2ek2nqk.streamlit.app/?demo=1

**Dashboard (local)**
```bash
streamlit run app.py
# or open with the sample files pre-loaded:
#   http://localhost:8501/?demo=1
```

**CLI**
```bash
python run_sync.py --catalogue "data/input/Product Details XL.xls" \
                   --farmer   "data/input/Farmer Extract XL.xls"
# options: --stock-source count_of_pack | --backend tfidf | --no-semantic
#          --auto-threshold 95 --strong-threshold 85 --review-threshold 70
#          --decisions decisions.json   (manual review decisions)
#          --allow-reprocessing         (override the duplicate guard — dangerous)
```

`decisions.json` example:
```json
[{"extract_row": 10, "action": "confirm", "catalogue_row": 68, "override_size": true, "note": "re-packed"},
 {"extract_row": 2,  "action": "reject"}]
```

## 9. Sample workflow (dashboard)

1. **Upload & Validate**: upload both files, or click *Load the assignment sample files*. Review column mapping, previews and data issues.
2. Click **Run intelligent matching** (steps 3–6).
3. **Matching Analysis**: colour-coded table of score, method and category, plus an evidence explorer for every line.
4. **Manual Review**: pick a candidate, search the full catalogue, reject or skip. Pack-size conflicts need an explicit override. Decisions are validated (no double assignment) and logged, and can be reopened.
5. **Update Preview**: existing vs. updated Sale Price, MRP and stock, delivered quantity, final stock, and warnings. Tick the confirmation box and **Apply**.
6. **Reports & Downloads**: verification results, the main workbook, a ZIP of everything, and each report as XLSX or CSV.

| | |
|---|---|
| ![Upload](docs/screenshots/02_upload_validate.png) | ![Matching](docs/screenshots/03_matching_analysis.png) |
| ![Review](docs/screenshots/04_manual_review.png) | ![Preview](docs/screenshots/05_update_preview.png) |
| ![Reports](docs/screenshots/06_reports_downloads.png) | ![After](docs/screenshots/07_overview_after_commit.png) |

## 10. Output files

`output/Updated_Product_Catalogue.xlsx` contains bold green headers, filters, frozen header rows, number formats, conditional formatting for statuses and confidence data bars:

| Sheet | Contents |
|---|---|
| **Updated Products** | the original catalogue, same columns and order, with updated cells highlighted and annotated |
| **Matched Products** | extract line → catalogue row, score, method, status, evidence |
| **Unmatched Products** | unmatched / rejected extract lines, with suggestion, reason and action |
| **Manual Review** | pending ambiguous items with all candidates, plus the decision log |
| **Processing Summary** | batch ID, file hashes, counts, thresholds, policy, verification verdict |
| **Validation Errors** | every exception (severity, source, row, product, suggestion, confidence, reason, action) |
| Matching Analysis | outcome for every extract line |
| Not In Farmer Extract | catalogue rows with no delivery (unchanged) |
| Change Log | cell-level audit trail (old → new) |

`output/reports/` holds 12 stand-alone reports: matched, updated, unmatched, missing from extract, ambiguous, duplicates, invalid prices, invalid quantities, invalid units / variants, all errors, change log and processing summary.

## 11. Testing

```bash
pytest -q
```

51 tests cover exact, case-insensitive, synonym, spelling-variant, reordered and plural matching; colour variants; pack-size variant selection; 500 ml vs 1 ltr; unit-dimension rejection; ambiguity, many-to-one and duplicate-line conflicts; the semantic-only cap; configurable thresholds; manual-review validation; missing and invalid prices and quantities; stock addition; price and MRP replacement; preservation of unrelated fields; source immutability; header offsets and blank rows; workbook verification; and duplicate-processing prevention (stamp, ledger, idempotent regeneration, override). A regression test pins all 9 real-file decisions and the exact 7 cell changes. It also confirms the sentence-transformers backend reaches the same decisions.

## 12. Future improvements

* Learn from reviewer decisions: persist confirmed mappings as aliases so a repeated mismatch becomes a Layer-1 hit next time.
* Per-supplier synonym dictionaries and a UI to edit the lexicon.
* Fine-tune embeddings on grocery catalogues, and add a multilingual model so Devanagari child names (`आधा किलो`) are understood natively.
* Database or API sync (e.g. the e-commerce backend) instead of Excel round-trips, with role-based approval for review decisions.
* Price-change guard-rails, e.g. flag changes over ±30% for a second approval.
* Scheduled ingestion of extracts from email or cloud storage.
