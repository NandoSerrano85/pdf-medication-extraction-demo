# Medication extraction demo

A small, runnable example of pulling medications out of medical-style PDFs. It handles typed pages, scanned image-only pages, and handwritten notes (as a PDF page or a photo), cites the page each value came from, validates the result, checks the medications against a set of written rules, and puts a reviewer in front of the page and the table together.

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

Four more packets test layouts the five above do not use. They are scored apart (see [Layouts the parser was not built on](#layouts-the-parser-was-not-built-on)):

| Case | Set | What is different |
| --- | --- | --- |
| `messy-ruiz-table` | messy | The medication list is a five-column table |
| `messy-park-sig` | messy | Brand names with the generic in brackets, pharmacy shorthand, dashes between fields |
| `messy-ito-discharge` | messy | Each order starts with CONTINUE, NEW, CHANGED or STOPPED |
| `holdout-okafor-mixed` | holdout | Mixed phrasing, written after the parser was changed and never used to tune it |

Three handwritten notes are scored as their own set (see [Handwritten notes](#handwritten-notes)):

| Case | Set | What is different |
| --- | --- | --- |
| `hand-reyes-note` | handwritten | A typed cover page, then a clinic note in a neat printed hand |
| `hand-brandt-rx` | handwritten | A phone photo of a prescription pad, saved as a PNG, not a PDF |
| `hand-quinn-cursive` | handwritten | Joined-up cursive, the hardest of the three |

The generator is `scripts/generate_samples.py` for the first five, `scripts/generate_messy.py` for the next four, and `scripts/generate_handwritten.py` for the handwritten notes. All stamp every page SYNTHETIC. Scanned pages are rasterized, skewed, noised, JPEG-compressed, and re-embedded with no text layer.

## Architecture

```mermaid
flowchart TD
  pdf[Synthetic PDF or photo] --> read[Per-page text]
  read --> kind{Enough text on the page?}
  kind -->|yes| text[Use the text layer]
  kind -->|no| ocr[Tesseract OCR, word boxes saved once]
  ocr --> sure{Tesseract sure of what it read?}
  sure -->|no| hand[Handwriting reader, every value sent to a person]
  text --> mode{API key set?}
  sure -->|yes| mode
  hand --> mode
  mode -->|no| rules[Offline rules extractor]
  mode -->|ANTHROPIC_API_KEY| claude[Claude, JSON output]
  mode -->|else OPENAI_API_KEY| openai[OpenAI, JSON output]
  rules --> norm[Normalize dose, frequency, date, name]
  claude --> norm
  openai --> norm
  norm --> schema[Pydantic and JSON Schema]
  schema --> files[extraction.json and medications.csv]
  files --> eval[Eval against hand labels]
  files --> clin[Written medication rules]
  clin --> ui
  files --> ui[Review UI]
```

Offline mode is the default. It is a deterministic rules parser over the page text, not a recording of the answer key. If `ANTHROPIC_API_KEY` is set, `auto` calls Claude. If only `OPENAI_API_KEY` is set, it calls OpenAI. A failed live call stops with an error, and so does a reply that is cut off or refused. It does not quietly switch to the rules parser or save an empty result.

Word boxes for scanned pages are computed during extraction and stored in `outputs/<case>/ocr_boxes.json`, for cases that have a scanned page. The review API reads that file when you click a citation. It does not run Tesseract or the handwriting reader on the request.

## Quickstart

You need Python 3.12 (3.11 or newer can work), [Tesseract](https://github.com/tesseract-ocr/tesseract), and Node 22 if you want the review screen. The handwriting reader installs with the Python package and needs no download or account. The sample files are already in the repo.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# Debian/Ubuntu:
# sudo apt-get install -y tesseract-ocr

make demo
```

`make demo` extracts all twelve committed cases with the offline parser and writes `reports/eval_report.md` and `reports/eval_report.json`.

### Your own PDFs and photos

Drop PDFs, or photos and scans of a note saved as PNG, JPG or TIFF, into `data/inbox/` and run:

```bash
make inbox        # python -m medextract extract --dir data/inbox --provider offline
```

Each file becomes a case named after its file name (`Case File (2).pdf` becomes `case-file-2`) with `outputs/<case>/extraction.json`, `medications.csv`, and `findings.json`. The cases then show in the review screen tagged **Inbox**. `--dir` takes any folder, and files from elsewhere are copied into `data/inbox/` so the screen can render their pages. One unreadable file is reported and the rest still run. The inbox is gitignored.

Inbox cases have no hand labels, so they are not part of the eval. Use synthetic files only.

Review screen (API on port 8000, Vite on port 5173):

```bash
make serve
```

Open http://127.0.0.1:5173 and sign in with a demo account:

| Username | Password | Role | Can |
| --- | --- | --- | --- |
| `nurse` | `nurse-demo` | clinician | read cases, correct values |
| `adjuster` | `adjuster-demo` | adjuster | read cases, route a case |
| `admin` | `admin-demo` | admin | read cases, read the access log |

The packet that needs a person opens first, with its flagged values at the top. Click a medication or a value to jump to its page and highlight the source. As `nurse`, fix the flagged values, then **Confirm all and open the next packet** finishes the packet in one click. The other roles see the same screen without the buttons that change values. The change history records who did what and when. Nothing in the review flow calls an LLM.

### With a real model

```bash
export ANTHROPIC_API_KEY=...   # or OPENAI_API_KEY
python -m medextract extract --all --provider auto
python -m medextract eval
```

Optional model overrides: `ANTHROPIC_MODEL`, `OPENAI_MODEL`. Defaults are in `config/settings.yaml` (`claude-sonnet-5-5`, `gpt-4o-mini`).

The Claude call caps its output at `max_output_tokens` in the same file (16,000). The default Claude model thinks before it answers, and that thinking counts against the cap. If a reply still hits the cap, the run fails and names the setting to raise. No extraction file is written.

### Docker

`docker compose up --build` serves the API and the built frontend on port 8000. The container extracts the sample cases offline on first start. Tesseract and the handwriting reader are installed in the image.

## How the eval works

Hand labels are in `data/ground_truth/`. `python -m medextract eval` scores the files in `outputs/` against those labels.

- A field counts only when at least one side has a value. Both empty is ignored.
- A mismatch is a false positive and a false negative.
- Exact match means every field agrees after normalization and the page agrees.
- Page-citation accuracy is how often an aligned medication cites the labeled page. Field page accuracy is the same check on individual true-positive values.
- Typed and scanned pages are scored separately. A prediction that does not match any gold row is classified by the page it cited.
- The headline numbers cover the five core packets. A case with a `set` in `data/samples/manifest.json` is scored in its own section of the report, so a harder set never moves them.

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

### Layouts the parser was not built on

The five core packets all write an order as one sentence with labeled fields. The offline parser was written against that shape, so its core score says little about a packet from someone else. Two extra sets measure that.

| Set | Medications found | Exact match | Field F1 |
| --- | ---: | ---: | ---: |
| Messy layouts, parser as it was before this change | 1 of 13 | 0.077 (1/13) | 0.147 |
| Messy layouts, after the parser changes | 13 of 13 | 1.000 (13/13) | 1.000 |
| Held-out packet, never tuned on | 2 of 5 | 0.000 (0/5) | 0.452 |

Read the three rows together:

- **Before.** On a table, pharmacy shorthand, and a discharge summary, the unchanged parser found one medication in thirteen.
- **After.** The parser now reads table cells that come out of the PDF one per line, a brand name with the generic in brackets, action prefixes such as `NEW:`, and the verbs "added" and "take". It reaches 13 of 13 on those three packets. That number is fitted: the packets were used to make the changes, so it is a regression check, not a forecast.
- **Held out.** One more packet was written after those changes and has never been used to tune anything. The parser found 2 of its 5 medications and got none fully right. It missed "Take 1 tablet (25 mg) of carvedilol", a name followed by a comma, and a name with a digit in it. It also gave amlodipine the wrong prescriber and accepted it without a flag, because a wrapped line ending in "Prescriber: Dr. Priya Shah." was read as a page header.

The held-out row is the honest estimate of the offline parser on a layout nobody prepared it for, and one packet is a small sample. Each new layout needs a new rule. This is the part of the pipeline the live model path exists for, and that path has not been run in this repository.

### Handwritten notes

![A phone photo of a handwritten prescription with the levothyroxine line highlighted, and every value marked for a person to check](docs/review-handwriting.png)

Tesseract is built for print. On a felt-tip cursive order it read "Metformin 500 mg PO BID" as "Heffrin 500 Hg Po BfD". So an image-only page goes to Tesseract first, and when Tesseract's own confidence is below 90 out of 100 the page is taken to be handwriting and read again with [RapidOCR](https://github.com/RapidAI/RapidOCR), a small open reader whose models come inside the pip package. It runs on the CPU in about half a second a page. No API is called and nothing is downloaded. The printed scans in this repo score 94 or more, so they stay on Tesseract and their numbers do not move.

Three things keep a misread from slipping through:

- **Every value read from a handwritten page goes to a person.** It is never stored as accepted, whatever the reader's score, because the reader is just as confident when it is wrong. The page is labeled **Handwritten page** with a reminder to check against the picture, and the one-click confirm does not cover these values.
- **Repairs are shown, not hidden.** The reader mixes up look-alike characters. A few safe repairs are made (`5OO mg` to `500 mg`, `10 mq` to `10 mg`, `B1D` to `BID`), and a near-miss drug name is corrected against the 79 names in `config/drug_names.txt` (`Motformin` to `Metformin`). Each repair is listed on the case, for example "Page 2, handwriting: read 'Motformin' as 'Metformin'." A name that is not close enough to one listed drug is left as written.
- **A line that cannot be read is reported.** The case says how many lines were unreadable and asks the reviewer to look over the page, since an unread line can be a missing medication.

The offline scores on the three handwritten notes, from `reports/eval_report.md`:

| Note | Medications found | Field F1 | What went wrong |
| --- | ---: | ---: | --- |
| Neat printed hand | 3 of 3 | 0.889 | "Ordering provider" was misread, so no prescriber on any of the three |
| Casual hand, phone photo | 2 of 2 | 0.941 | A start date read as `213/2025` and was left empty |
| Cursive | 2 of 3 | 0.435 | Warfarin read as "Wanfakin", `TID` as `110`, no start dates, no prescriber |
| All three | 7 of 8 | 0.746 | Exact match on 1 of 8 medications |

Read these as an upper bound. The notes are drawn with handwriting-style fonts, jittered word by word, then skewed and speckled. That is far tidier than a real clinician's hand, and three notes is a small sample. On real handwriting expect the cursive row or worse. This is the input where a vision model reading the page image would help most, and that path is not connected here.

The check for handwriting is one number for the whole page. A printed form with a few handwritten words on it will usually score as print and stay on Tesseract, which will garble the handwritten part.

## Medication rules

`config/clinical_rules.yaml` holds five written rules. `python -m medextract rules` (or `make rules`) applies them to every extracted case, and each extraction also writes `outputs/<case>/findings.json`.

| Rule | What it flags |
| --- | --- |
| MED-001 | A total daily dose (dose times doses per day) above the maximum written for that drug. An as-needed order is counted at its ceiling. |
| MED-002 | Two different medications from the same class. |
| MED-003 | A listed pair that needs a clinician's attention, such as an anticoagulant with aspirin. |
| MED-004 | A second-line medication with no first-line medication anywhere in the packet. It reports "met" when one is found, on the list or only mentioned in a note. |
| MED-005 | A medication with no dose, frequency, start date, or prescriber. |

Every finding names the medications it rests on and the page each came from. In the review screen, click a medication under a finding to jump to that page with the source line highlighted.

On the five core packets the rules raise three flags:

| Case | Finding |
| --- | --- |
| `case-vega-copd` | MED-002: budesonide (p.4, scanned) and fluticasone-salmeterol (p.3) are both inhaled corticosteroids |
| `case-singh-scan` | MED-003: spironolactone with potassium chloride (p.3), both raise potassium |
| `case-adler-thyroid` | MED-005: melatonin has no start date or prescriber (p.4) |

The messy-layout packets add four more: losartan with valsartan (MED-002), ibuprofen at 4,800 mg a day against a 3,200 mg maximum (MED-001), ibuprofen with warfarin (MED-003), and an acetaminophen order with no start date or prescriber (MED-005).

The rules run on the reviewer's working copy. Editing a dose re-runs them, and rejecting a medication name takes that medication out. A finding that rests on a value nobody has reviewed yet says so.

**The rules are illustrative.** The limits and pairs are simplified from public drug labeling so the engine has something real to check. No clinician has signed them off, and a finding is evidence for a person, not a decision. A rule can only see what was extracted: the hypertension packet has hydrochlorothiazide and chlorthalidone, two drugs from one class, but the chlorthalidone line is the one the offline parser misses, so MED-002 stays silent there.

![Medication rules panel with a duplicate-class flag and its two source pages](docs/review-rules.png)

## Cost per case

Every extraction records input tokens, output tokens, and an estimated dollar amount. The prices are the on-demand list prices in `config/pricing.yaml` (checked 2026-12-13). They exclude prompt caching, batch discounts, and regional multipliers. **They are estimates, not invoices.** An unknown model is left unpriced rather than guessed.

The table covers the five core packets. Offline runs do not call an API and nothing is billed. Token counts are `characters / 4` of the prompt and the JSON the live call would send. The dollar figure is what that volume would cost at the `claude-sonnet-5-5` list price (`$2` / `$10` per million tokens), flagged `hypothetical: true`.

| Case | Input | Output | Hypothetical USD |
| --- | ---: | ---: | ---: |
| case-hale-htn | 1,112 | 1,174 | 0.0140 |
| case-okonkwo-dm | 1,005 | 1,517 | 0.0172 |
| case-vega-copd | 896 | 1,257 | 0.0144 |
| case-adler-thyroid | 886 | 862 | 0.0104 |
| case-singh-scan | 759 | 1,491 | 0.0164 |
| **Sum** | | | **0.0723** |

A live run replaces the character estimate with the provider's token counts and prices the model that actually ran.

## Two screens

There is one screen for the adjuster and one for the nurse or physician reviewer. The screen follows the role at sign-in, and the tabs in the header switch between them. What a role may change is enforced by the server, so an adjuster who opens the clinical screen still cannot edit a value.

### Adjuster screen

![Adjuster screen: case status, request details, rule findings and the medication table beside a scanned page](docs/review-adjuster.png)

The adjuster screen is the evidence in one column, read-only:

- **Case status**: where the case was routed, and counts of medications, values still waiting for clinical review, and rule flags.
- **Request**: the labeled header lines of the packet (patient, record number, requesting provider, request date), each with the page it was read from. A label the packet does not carry is left out, not guessed.
- **Medication rules**: the same findings the reviewer sees.
- **Medications**: one row each, with a page link.
- **Route this case**: send it to clinical review with a note, or mark the evidence ready. The server refuses "ready" while any value still waits for review. Routing is written to the audit log.

Routing is not a decision. Nothing in this tool approves or denies a request.

### Clinical reviewer screen

The UI is a Vite + React + TypeScript frontend and a FastAPI backend. The page image sits next to the extracted fields. A citation scrolls the page into view and draws a highlight. On a typed page the highlight comes from the PDF text layer. On a scanned page it comes from the word boxes saved at extract time.

Decisions are stored in `data/review/` (gitignored) and appended to an audit log, shown as the change history: reviewer, time, medication, field, old value, new value. The original `extraction.json` is not overwritten. The reviewer name is the signed-in account. A request cannot supply a different one.

Each value carries two separate statuses:

- `validation_status` is the machine's verdict, `accepted` or `needs_review`, with the reason shown under the value ("start date not found"). A reviewer never changes it.
- `review_required` means the value is still waiting for a person. Confirming it, changing it, or marking it wrong clears the flag (`approve`, `edit`, and `reject` in the API). Marking a value wrong counts as a decision: the value stays in the record, marked rejected. Undo brings the flag back.

When the adjuster has sent a case to clinical review, the note they wrote shows at the top of this screen.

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

- **What needs a person comes first.** The packet list puts packets with flagged values or rule flags at the top and finished ones at the bottom, with a check mark. Inside a packet, flagged medications are listed first and open. Clean medications are one line each, with **Show details** for the five values.
- **Roles.** Only an account that may review sees the buttons that change values. Other roles get the same layout, read-only. Bulk confirm and undo go through the decisions endpoint one value at a time, so its role check covers them.
- **A flagged value always gets its own decision.** The one-click confirm buttons skip flagged values, and the packet-level button only appears once none are left.
- **A packet is finished** when every value has been confirmed, changed, or marked wrong. `GET /api/cases` reports the count still waiting as `unconfirmed`.
- **Undo** puts a value back to what the extractor produced, flag included. It is a decision action (`undo`) on the same endpoint as the others, and it is written to the change history.
- **Start over** asks before it erases the corrections on a packet. The history is kept.
- **Plain words.** A medication shows **Needs your attention**, **No issues found**, or **Confirmed**. Dates read as "Aug 14, 2019" and can be typed in any common format. The history reads as sentences in the reviewer's local time.
- **Cost is out of the way.** The estimated processing cost sits in a closed panel under the medications. Open it for the model and token counts.

![Melatonin listed first and flagged for a missing date and prescriber, after a dose correction](docs/review-audit.png)

On a phone or tablet the layout is one column. The packet list becomes a strip you swipe sideways, buttons grow to finger size, and each value's label sits above it. Tapping a value scrolls up to the page, and **Back to the medications** returns you to where you were. Typing a correction keeps the box on screen. Nothing scrolls sideways down to a 320px-wide screen.

The colors come from a six-color palette: rosewood `#A36361`, dusty rose `#D3A29D`, peach `#E8B298`, sand `#EECC8C`, mint `#BDD1C5` and sage `#9EABA2`. Rosewood carries every action, because it is the only one dark enough for white text. Sage is the packet list, sand marks what needs attention, and mint marks what is confirmed. Text uses darker shades of the same hues, each at 4.5:1 contrast or better. A clearer red is kept for errors and "Marked wrong" so they are not mistaken for a normal button.

![Narrow layout with the cited page in view](docs/review-mobile.png)

### Sign-in, roles, and the access log

Every API route except `/api/health` and `/api/login` needs a session.

- **Accounts** are in `config/users.yaml`, each with a scrypt password hash and one role. `python -m medextract hash-password` makes a hash. Point `MEDEXTRACT_USERS` at another file to use your own accounts.
- **Sessions** are a signed cookie that expires after 8 hours. It is HttpOnly and SameSite=Strict. Set `MEDEXTRACT_SECRET` to keep sessions across a restart, and `MEDEXTRACT_COOKIE_SECURE=1` when serving over HTTPS. Removing an account from the file ends its session on the next request.
- **Roles** are checked on the server. An adjuster or admin who posts a correction gets a 403, and the screen hides the edit buttons for them. Only an adjuster can route a case.
- **Failed sign-ins**: five in five minutes locks that username until the window passes. A wrong password and an unknown username return the same answer.
- **Access log**: `data/review/access.jsonl` records every sign-in, failed sign-in, refusal, case opened, and page image served, with the user, role, and time. Page images are sent with `Cache-Control: no-store`, so each look at a page is a request and a log line. The `admin` role reads the log on screen or from `GET /api/access-log`.

This is access control for a demo. The limitations section lists what it leaves out.

### Under load and bad input

- Review, extraction, and OCR files are written to a temp file and renamed, so a read during a save never sees half a file.
- A damaged line in the audit log is skipped. It does not stop a case from loading.
- Edit values and highlight queries are capped at 500 characters. Longer input gets a 422. A page outside the document gets a 404.
- A failed save shows a message in the review column. A save that returns after you switched cases is ignored.

With 48 signed-in clients at once mixing page renders, highlight lookups, saves, and reads, 3,024 requests returned no errors at about 190 requests per second, and each view was written to the access log. That is one run on one development container, not a capacity figure.

## Tests and CI

```bash
make rules     # apply the written medication rules
make test      # pytest
make lint      # ruff
make typecheck # tsc
npm --prefix frontend test
```

`tests/test_clinical_rules.py` covers each rule type, the page evidence on every finding, and the three flags above. `tests/test_inbox_and_layouts.py` covers the folder drop, the new layout rules, and the separately scored sets. `tests/test_handwriting.py` covers the repairs and what they leave alone, that a printed scan is not taken for handwriting, that no handwritten value is accepted unseen, photo files as cases, and the handwritten scores. `tests/test_adjuster.py` covers the request details, routing, and who may route. `tests/test_auth.py` covers sign-in, lockout, session expiry and tampering, what each role is refused, and the access log. `tests/test_hardening.py` covers concurrent saves and reads, oversized and out-of-range input, a damaged audit line, and a cut-off or refused model reply. The live providers are tested with stubbed clients. No test calls a real API.

GitHub Actions (`.github/workflows/ci.yml`) installs Tesseract, runs ruff and pytest, runs the offline extract and eval, then typechecks and tests the frontend.

## Regenerating the packets

```bash
python scripts/generate_samples.py   # the five core packets
python scripts/generate_messy.py     # the messy-layout and held-out packets
python scripts/generate_handwritten.py   # the handwritten notes (needs three fonts, see the script)
make demo
```

Regenerating changes pixels, so OCR of the scans can move. Re-read the eval report after you do it.

## Limitations

- **Synthetic data only.** These are not real patients. Do not upload protected health information.
- **Not a HIPAA product.** It has sign-in, three roles, an edit audit log, and a view log, and that is all. The committed accounts use the passwords printed above. There is no multi-factor sign-in, no password policy, no account management screen, and no business associate agreement. Nothing is encrypted at rest: PDFs, extractions, and both logs are plain files, and the logs are append-only by convention, not tamper-evident. Transport encryption is whatever you put in front of the server.
- **One local server process.** Saves are serialized by a lock inside the process. With more than one worker process, two reviewers' saves can overwrite each other. `docker compose up` publishes port 8000 on every network interface of the host over plain HTTP, with the published demo passwords, so keep it on a network you trust. The failed sign-in lock is also held in one process.
- **The medication rules are a demonstration.** Five rules with simplified limits, not a formulary or a utilization-review policy. They miss anything the extractor missed.
- **Not for clinical use.** A miss or a wrong dose is possible. The chlorthalidone line is missed on purpose by the rules, because the dose is spelled out. A medication that is never extracted does not appear on the review screen. The eval is how you see those misses.
- **The offline parser does not generalize.** It scored 2 of 5 medications, none exact, on the one packet it was never tuned on, and it accepted a wrong prescriber there without flagging it. Expect similar on your own PDFs until a rule is written for their layout.
- **The committed scores are the offline parser plus Tesseract**, not a live Claude or OpenAI run. A live model can do better or worse. This repo does not claim a clinical accuracy number.
- **The scans are clean.** They are slightly skewed and lightly noised so Tesseract can still read them. A phone photo, a stamp across the dose, or a worse resolution would score lower. The perfect scanned F1 is a property of these files, not of OCR in general.
- **Handwriting is read poorly, and the samples are easy.** The handwritten notes are fonts, not real handwriting. The reader lost one medication in eight and most prescribers and start dates on them, and real notes will be worse. Every handwritten value is sent to a person for that reason. A medication the reader never made out is not on the screen at all.
- **Dates are US month/day.** `01/15/2024` becomes `2024-01-15`. A day-first document would be wrong.
- **The abbreviation list is short** (for example HCTZ, ASA, APAP, QD, BID, QHS). Anything outside it is passed through or dropped. Seven brand names map to their generic (for example Tylenol, Lipitor, Coumadin). Any other brand written alone is kept as written.
- **Discontinued lines are skipped** when they say discontinued, "do not restart", "not prescribed", or "not filled", or start with STOP, STOPPED, HOLD or HELD. Other negation phrasing can be kept by mistake.
- **Cost figures are list-price estimates.** Offline token counts are a character approximation. They are not a bill.
- **`gpt-4o-mini` is listed as deprecated** by its vendor. The price in the config is the published standard rate, included so the optional provider has a number.

## Layout

```
src/medextract/     pipeline, providers, rule engine, API
frontend/           review UI
scripts/            sample generators and the dev server script
tests/              pytest suite
data/samples/       committed synthetic PDFs and one photo
data/inbox/         drop your own PDFs and photos here (not committed)
data/ground_truth/  hand labels
config/             model names, the price table, the medication rules, drug names for spelling repair, and demo accounts
schema/             JSON Schema for an extraction
reports/            committed offline eval
docs/               screenshots of the review UI
```

## License

MIT. See `LICENSE`.
