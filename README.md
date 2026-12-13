# Medication extraction demo

A small, runnable example of pulling medications out of medical-style PDFs. It handles typed pages and scanned image-only pages, cites the page each value came from, validates the result, and puts a reviewer in front of the page and the table together.

Every chart in this repository is **synthetic**. The names, dates, and doses are fictional. This is a demonstration of a pipeline, not a clinical tool and not a place to put real patient files.

![Review screen: a typed medication list with the lisinopril line highlighted beside the extracted fields](docs/review-citation.png)

## What you get

Each medication has a name, dose, frequency, start date, prescriber, source page, and a short snippet of the source text. A case is written as JSON and CSV. Values that fail validation, or that have no page citation, are marked for review. They are not stored as accepted.

Five fictional packets live in `data/samples/`:

| Case | Pages | What is in it |
| --- | --- | --- |
| `case-hale-htn` | 4 typed | Treatment request, progress note, medication list, messy fax |
| `case-okonkwo-dm` | 4 typed | Diabetes follow-up, including a drug mentioned only in the note |
| `case-vega-copd` | 3 typed + 1 scan | COPD packet; the last page is an image with no text layer |
| `case-adler-thyroid` | 4 typed | Thyroid and mood follow-up; one drug has no date or prescriber |
| `case-singh-scan` | 3 scans | Heart-failure referral rendered as a noisy, slightly skewed scan |

The generator is `scripts/generate_samples.py`. It stamps every page SYNTHETIC. Scanned pages are rasterized, skewed, noised, JPEG-compressed, and re-embedded with no text layer.

## Architecture

```mermaid
flowchart TD
  pdf[Synthetic PDF] --> read[Per-page text]
  read --> kind{Enough text on the page?}
  kind -->|yes| text[Use the text layer]
  kind -->|no| ocr[Tesseract OCR, word boxes saved once]
  text --> mode{API key set?}
  ocr --> mode
  mode -->|no| rules[Offline rules extractor]
  mode -->|ANTHROPIC_API_KEY| claude[Claude, JSON output]
  mode -->|else OPENAI_API_KEY| openai[OpenAI, JSON output]
  rules --> norm[Normalize dose, frequency, date, name]
  claude --> norm
  openai --> norm
  norm --> schema[Pydantic and JSON Schema]
  schema --> files[extraction.json and medications.csv]
  files --> eval[Eval against hand labels]
  files --> ui[Review UI]
```

Offline mode is the default. It is a deterministic rules parser over the page text, not a recording of the answer key. If `ANTHROPIC_API_KEY` is set, `auto` calls Claude. If only `OPENAI_API_KEY` is set, it calls OpenAI. A failed live call stops with an error, and so does a reply that is cut off or refused. It does not quietly switch to the rules parser or save an empty result.

Word boxes for scanned pages are computed during extraction and stored in `outputs/<case>/ocr_boxes.json`, for cases that have a scanned page. The review API reads that file when you click a citation. It does not run Tesseract on the request.

## Quickstart

You need Python 3.12 (3.11 or newer can work), [Tesseract](https://github.com/tesseract-ocr/tesseract), and Node 22 if you want the review screen. The sample PDFs are already in the repo.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# Debian/Ubuntu:
# sudo apt-get install -y tesseract-ocr

make demo
```

`make demo` extracts all five cases with the offline parser and writes `reports/eval_report.md` and `reports/eval_report.json`.

Review screen (API on port 8000, Vite on port 5173):

```bash
make serve
```

Open http://127.0.0.1:5173. The packet that needs a person opens first, with its flagged values at the top. Click a medication or a value to jump to its page and highlight the source. Fix the flagged values, then **Confirm all and open the next packet** finishes the packet in one click. The change history records who did what and when. Nothing in the review flow calls an LLM.

### With a real model

```bash
export ANTHROPIC_API_KEY=...   # or OPENAI_API_KEY
python -m medextract extract --all --provider auto
python -m medextract eval
```

Optional model overrides: `ANTHROPIC_MODEL`, `OPENAI_MODEL`. Defaults are in `config/settings.yaml` (`claude-sonnet-5-5`, `gpt-4o-mini`).

The Claude call caps its output at `max_output_tokens` in the same file (16,000). The default Claude model thinks before it answers, and that thinking counts against the cap. If a reply still hits the cap, the run fails and names the setting to raise. No extraction file is written.

### Docker

`docker compose up --build` serves the API and the built frontend on port 8000. The container extracts the sample cases offline on first start. Tesseract is installed in the image.

## How the eval works

Hand labels are in `data/ground_truth/`. `python -m medextract eval` scores the files in `outputs/` against those labels.

- A field counts only when at least one side has a value. Both empty is ignored.
- A mismatch is a false positive and a false negative.
- Exact match means every field agrees after normalization and the page agrees.
- Page-citation accuracy is how often an aligned medication cites the labeled page. Field page accuracy is the same check on individual true-positive values.
- Typed and scanned pages are scored separately. A prediction that does not match any gold row is classified by the page it cited.

The committed report is from the **offline** extractor on the committed PDFs (Tesseract 5.x). A different Tesseract build can change a scanned line. CI writes its own report under `reports/ci/` and checks thresholds in pytest rather than requiring a byte-identical report.

From `reports/eval_report.md`:

| | Field F1 | Medication F1 | Exact match | Page citation |
| --- | ---: | ---: | ---: | ---: |
| Overall | 0.988 | 0.981 | 0.963 (26/27) | 1.000 |
| Typed pages | 0.984 | 0.974 | 0.950 (19/20) | 1.000 |
| Scanned pages | 1.000 | 1.000 | 1.000 (7/7) | 1.000 |

Field micro counts: 128 true positives, 0 false positives, 3 false negatives. Precision 1.000, recall 0.977.

The only miss is chlorthalidone on the typed hypertension request. The chart says "twenty five mg" with no digits. The rules extractor requires a numeric dose next to the name, so the row is absent. That is a real miss, not a hidden answer.

![Scanned medication list with the warfarin line highlighted from OCR word boxes](docs/review-scan.png)

## Cost per case

Every extraction records input tokens, output tokens, and an estimated dollar amount. The prices are the on-demand list prices in `config/pricing.yaml` (checked 2026-12-13). They exclude prompt caching, batch discounts, and regional multipliers. **They are estimates, not invoices.** An unknown model is left unpriced rather than guessed.

Offline runs do not call an API and nothing is billed. Token counts are `characters / 4` of the prompt and the JSON the live call would send. The dollar figure is what that volume would cost at the `claude-sonnet-5-5` list price (`$2` / `$10` per million tokens), flagged `hypothetical: true`.

| Case | Input | Output | Hypothetical USD |
| --- | ---: | ---: | ---: |
| case-hale-htn | 1,112 | 1,174 | 0.0140 |
| case-okonkwo-dm | 1,005 | 1,517 | 0.0172 |
| case-vega-copd | 896 | 1,257 | 0.0144 |
| case-adler-thyroid | 886 | 862 | 0.0104 |
| case-singh-scan | 759 | 1,491 | 0.0164 |
| **Sum** | | | **0.0723** |

A live run replaces the character estimate with the provider's token counts and prices the model that actually ran.

## Review screen

The UI is a Vite + React + TypeScript frontend and a FastAPI backend. The page image sits next to the extracted fields. A citation scrolls the page into view and draws a highlight. On a typed page the highlight comes from the PDF text layer. On a scanned page it comes from the word boxes saved at extract time.

Decisions are stored in `data/review/` (gitignored) and appended to an audit log, shown as the change history: reviewer, time, medication, field, old value, new value. The original `extraction.json` is not overwritten. There is no login. The reviewer name is a header you set in the page.

Each value carries two separate statuses:

- `validation_status` is the machine's verdict, `accepted` or `needs_review`, with the reason shown under the value ("start date not found"). A reviewer never changes it.
- `review_required` means the value is still waiting for a person. Confirming it, changing it, or marking it wrong clears the flag (`approve`, `edit`, and `reject` in the API). Marking a value wrong counts as a decision: the value stays in the record, marked rejected. Undo brings the flag back.

### Built for people who are not technical

The screen is written for claims adjusters and nurse or physician reviewers. Each common task takes one click.

| Task | Clicks |
|---|---|
| See where a value came from | 1, on the value or the medication |
| Correct a value | 1 on **Change**, type, press Enter (Esc cancels) |
| Fill in a value the extractor could not find | 1 on **Type it in**, type, press Enter |
| Say a missing value really is not in the document | 1 on **Not in the document** |
| Confirm one medication | 1 on **Confirm** |
| Confirm a whole packet and move to the next one | 1 on **Confirm all and open the next packet** |
| Take back a decision | 1 on **Undo** |

How it is laid out:

- **What needs a person comes first.** The packet list puts packets with flagged values at the top and finished ones at the bottom, with a check mark. Inside a packet, flagged medications are listed first and open. Clean medications are one line each, with **Show details** for the five values.
- **A flagged value always gets its own decision.** The one-click confirm buttons skip flagged values, and the packet-level button only appears once none are left.
- **A packet is finished** when every value has been confirmed, changed, or marked wrong. `GET /api/cases` reports the count still waiting as `unconfirmed`.
- **Undo** puts a value back to what the extractor produced, flag included. It is a decision action (`undo`) on the same endpoint as the others, and it is written to the change history.
- **Start over** asks before it erases the corrections on a packet. The history is kept.
- **Plain words.** A medication shows **Needs your attention**, **No issues found**, or **Confirmed**. Dates read as "Aug 14, 2019" and can be typed in any common format. The history reads as sentences in the reviewer's local time.
- **Cost is out of the way.** The estimated processing cost sits in a closed panel under the medications. Open it for the model and token counts.

![Melatonin listed first and flagged for a missing date and prescriber, after a dose correction](docs/review-audit.png)

On a phone or tablet the layout is one column. The packet list becomes a strip you swipe sideways, buttons grow to finger size, and each value's label sits above it. Tapping a value scrolls up to the page, and **Back to the medications** returns you to where you were. Typing a correction keeps the box on screen. Nothing scrolls sideways down to a 320px-wide screen.

The colors are a cool, calm set: a soft blue-gray page, white cards, a navy packet list, and one blue for every action. Amber, green and red are used only for status.

![Narrow layout with the cited page in view](docs/review-mobile.png)

### Under load and bad input

- Review, extraction, and OCR files are written to a temp file and renamed, so a read during a save never sees half a file.
- A damaged line in the audit log is skipped. It does not stop a case from loading.
- Edit values and highlight queries are capped at 500 characters. Longer input gets a 422. A page outside the document gets a 404.
- A failed save shows a message in the review column. A save that returns after you switched cases is ignored.

With 48 clients at once mixing page renders, highlight lookups, saves, and reads, 3,000 requests returned no errors at about 160 requests per second. That is one run on one development container, not a capacity figure.

## Tests and CI

```bash
make test      # pytest
make lint      # ruff
make typecheck # tsc
npm --prefix frontend test
```

`tests/test_hardening.py` covers concurrent saves and reads, oversized and out-of-range input, a damaged audit line, and a cut-off or refused model reply. The live providers are tested with stubbed clients. No test calls a real API.

GitHub Actions (`.github/workflows/ci.yml`) installs Tesseract, runs ruff and pytest, runs the offline extract and eval, then typechecks and tests the frontend.

## Regenerating the packets

```bash
python scripts/generate_samples.py
make demo
```

Regenerating changes pixels, so OCR of the scans can move. Re-read the eval report after you do it.

## Limitations

- **Synthetic data only.** These are not real patients. Do not upload protected health information.
- **Not a HIPAA product.** There is no access control, no encryption story, no audit of who viewed a file, and no business associate agreement. The review API trusts the `X-Reviewer` header.
- **One local server process.** Saves are serialized by a lock inside the process. With more than one worker process, two reviewers' saves can overwrite each other. `docker compose up` publishes port 8000 on every network interface of the host, with no login, so keep it on a network you trust.
- **Not for clinical use.** A miss or a wrong dose is possible. The chlorthalidone line is missed on purpose by the rules, because the dose is spelled out. A medication that is never extracted does not appear on the review screen. The eval is how you see those misses.
- **The committed scores are the offline parser plus Tesseract**, not a live Claude or OpenAI run. A live model can do better or worse. This repo does not claim a clinical accuracy number.
- **The scans are clean.** They are slightly skewed and lightly noised so Tesseract can still read them. A phone photo, a stamp across the dose, or a worse resolution would score lower. The perfect scanned F1 is a property of these files, not of OCR in general.
- **Dates are US month/day.** `01/15/2024` becomes `2024-01-15`. A day-first document would be wrong.
- **The abbreviation list is short** (for example HCTZ, ASA, APAP, QD, BID, QHS). Anything outside it is passed through or dropped.
- **Discontinued lines are skipped** when they say discontinued, "do not restart", "not prescribed", or start with STOP. Other negation phrasing can be kept by mistake.
- **Cost figures are list-price estimates.** Offline token counts are a character approximation. They are not a bill.
- **`gpt-4o-mini` is listed as deprecated** by its vendor. The price in the config is the published standard rate, included so the optional provider has a number.

## Layout

```
src/medextract/     pipeline, providers, API
frontend/           review UI
scripts/            sample generator and the dev server script
tests/              pytest suite
data/samples/       committed synthetic PDFs
data/ground_truth/  hand labels
config/             model names and the price table
schema/             JSON Schema for an extraction
reports/            committed offline eval
docs/               screenshots of the review UI
```

## License

MIT. See `LICENSE`.
