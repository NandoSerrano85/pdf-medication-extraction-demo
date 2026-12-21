# Medication extraction demo

A small, runnable example of pulling medications out of medical-style PDFs. It handles typed pages and scanned image-only pages, cites the page each value came from, validates the result, checks the medications against a set of written rules, and puts a reviewer in front of the page and the table together.

Every chart in this repository is **synthetic**. The names, dates, and doses are fictional. This is a demonstration of a pipeline, not a clinical tool and not a place to put real patient files.

![Review screen: a typed medication list with the lisinopril line highlighted beside the extracted fields](docs/review-citation.png)

## Everything it does, at a glance

Each line links to the section that explains it, with its limits.

- **Typed and scanned PDFs.** Typed pages use the PDF text layer and scanned pages go through Tesseract. See [Architecture](#architecture).
- **Five values per medication, each with its page.** Name, dose, frequency, start date and prescriber, with the page and the source line. Anything unsure or uncited is flagged for a person, never stored as accepted. See [What you get](#what-you-get).
- **Your own PDFs** from a drop folder, shown in the review screen tagged Inbox. See [Your own PDFs](#your-own-pdfs).
- **Offline by default**, with Claude or OpenAI when an API key is set. See [With a real model](#with-a-real-model).
- **Five written medication rules**: daily dose over the maximum, two drugs from one class, risky pairs, step therapy, and missing values, each linked to its pages. See [Medication rules](#medication-rules).
- **Three screens**: the adjuster's evidence and routing, the insurance and pharmacy lists with CSV download and copy, and the clinical reviewer's page beside the values. See [Three screens](#three-screens).
- **One click for each common task**: see the source, change, type it in, not in the document, confirm, confirm the whole packet, undo. Look-alike drug names in tall man letters, plain dates, and a phone layout. See [Built for people who are not technical](#built-for-people-who-are-not-technical).
- **Sign-in with three roles** (nurse, adjuster, admin), lockout after failed sign-ins, a change history and an access log of every view. See [Sign-in, roles, and the access log](#sign-in-roles-and-the-access-log).
- **Safe under load and bad input**: atomic saves, capped input, document text kept out of addresses and logs. See [Under load and bad input](#under-load-and-bad-input).
- **Eval against hand labels**, with layouts the parser was never tuned on scored apart. See [How the eval works](#how-the-eval-works).
- **Eval gate**: a pull request that makes the reader worse is blocked. See [Eval gate](#eval-gate).
- **Cost per case**: tokens and an estimated dollar amount for every extraction. See [Cost per case](#cost-per-case).
- **Docker**: one command serves the API and the screens. See [Docker](#docker).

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

The generator is `scripts/generate_samples.py` for the first five and `scripts/generate_messy.py` for these four. Both stamp every page SYNTHETIC. Scanned pages are rasterized, skewed, noised, JPEG-compressed, and re-embedded with no text layer.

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
  files --> clin[Written medication rules]
  clin --> ui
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

`make demo` extracts all nine committed cases with the offline parser and writes `reports/eval_report.md` and `reports/eval_report.json`.

### Your own PDFs

Drop PDFs into `data/inbox/` and run:

```bash
make inbox        # python -m medextract extract --dir data/inbox --provider offline
```

Each file becomes a case named after its file name (`Case File (2).pdf` becomes `case-file-2`) with `outputs/<case>/extraction.json`, `medications.csv`, and `findings.json`. The cases then show in the review screen tagged **Inbox**. `--dir` takes any folder, and PDFs from elsewhere are copied into `data/inbox/` so the screen can render their pages. One unreadable file is reported and the rest still run. The inbox is gitignored.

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

`docker compose up --build` serves the API and the built frontend on port 8000. The container extracts the sample cases offline on first start. Tesseract is installed in the image.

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

## Eval gate

The eval says how good the reader is. The eval gate stops a pull request that makes it worse. It is a medical version of the author's `eval-gate` harness: the same paired comparison and statistics, with graders for a medication list and one rule that harness does not have.

On every pull request, `.github/workflows/eval-gate.yml` reads the sample packets twice, once with the change and once with the code on the base branch, grades both on the same labels, posts the difference as a comment, and fails the check when the gate blocks. `make gate` does the same on your machine against `origin/main`.

Every labeled medication becomes six yes/no checks: was it found, and are the dose, frequency, start date, prescriber and page right. Each packet adds one more: were any medications reported that are not in the labels. That is 279 checks on the nine packets. A check that is not right is one of two things, and the gate keeps them apart:

- **Left blank.** The reader found nothing and a person is asked.
- **Wrong.** The reader reported a value that is not the labeled one, a value where the label has none, or a medication that is not there.

The gate blocks when any of these holds. The thresholds are in `config/evalgate.toml`.

| Rule | Setting | Why |
| --- | --- | --- |
| Share of checks right is below the floor | 85% | A fixed bar that does not depend on history |
| The share fell by more than the allowed drop | 2 points | About five checks. A real loss this small rarely reaches significance |
| It fell by less, and the exact McNemar test gives p below alpha | 0.05 | Catches a small, one-sided loss on a larger set |
| A dose, a frequency or a made-up medication is newly wrong | none allowed | Fixing ten rows does not pay for one new wrong dose |

The last rule is the medical one. A dose that goes from right to blank costs a reviewer a minute and only counts toward the drop. A dose that goes from right, or blank, to a different number blocks on its own. A newly wrong start date, prescriber or page is listed as a note and counts toward the drop.

Today the offline reader gets 256 of the 279 checks right (91.8%, 95% interval 87.9% to 94.4%): 22 left blank and 1 wrong (a prescriber in the holdout packet). `tests/test_evalgate.py` runs a trial change that reads every "twice daily" as "once daily" through the same script the workflow runs, and the gate blocks it.

What keeps the gate honest:

- **The policy is read from the base branch**, so a pull request cannot loosen the threshold it is judged by. Changing a threshold is its own pull request.
- **Both runs read the same packets and are graded on the same labels**, the pull request's. A new packet or a corrected label never looks like a change in the reader.
- **The labels must already be in the reader's standard wording.** The grader normalizes labels with the same code as the reader, so a normalizer bug would bend both sides alike. A label that changes when normalized stops the gate with an error.

Limits. The grading code itself comes from the pull request, so a change to `evalgate.py` or `evalscore.py` needs a person's eye. The gate covers the synthetic packets in this repository only, which were written by the same people as the parser. 279 checks support "it got worse", not "it got one point better".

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

## Three screens

There is one screen for the adjuster, one for the nurse or physician reviewer, and one that splits a case into what goes to the insurance and what goes to the pharmacy. The screen follows the role at sign-in, and the tabs in the header switch between them. What a role may change is enforced by the server, so an adjuster who opens the clinical screen still cannot edit a value.

### Adjuster screen

![Adjuster screen: case status, request details, rule findings and the medication table beside a scanned page](docs/review-adjuster.png)

The adjuster screen is the evidence in one column, read-only:

- **Case status**: where the case was routed, and counts of medications, values still waiting for clinical review, and rule flags.
- **Request**: the labeled header lines of the packet (patient, record number, requesting provider, request date), each with the page it was read from. A label the packet does not carry is left out, not guessed.
- **Medication rules**: the same findings the reviewer sees.
- **Medications**: one row each, with a page link.
- **Route this case**: send it to clinical review with a note, or mark the evidence ready. The server refuses "ready" while any value still waits for review. Routing is written to the audit log.

Routing is not a decision. Nothing in this tool approves or denies a request.

### Insurance and pharmacy screen

![Insurance and pharmacy screen: the insurance list after a copy, with the note saying what was copied and when, and the pharmacy list with a held-back medication and its Check it now button](docs/review-handoff.png)

A case usually goes to two places that need different things. The **Insurance and pharmacy** tab shows both lists side by side for the open case, so nobody has to pick the right fields out by hand.

| | Insurance | Pharmacy |
|---|---|---|
| Used for | A claim or prior authorization | Filling the order |
| Request details | Patient, record number, date of birth, diagnosis, requesting provider, request date | Patient and date of birth |
| For each medication | Name, dose, frequency, start date, prescriber, and the source page | Name, dose, frequency, prescriber |
| Rule flags | All of them | Dose limits, duplicates and interactions. Coverage rules such as step therapy are left out |

- **Nothing half-checked goes out.** A medication is ready for a recipient only when every value that recipient needs is settled. Otherwise it is listed under **Held back until checked** with the reason. One click shows it on the page, and **Check it now** opens the Clinical reviewer screen on the exact value that is holding it back. A missing start date holds a medication back from the insurance but not from the pharmacy, which does not get start dates.
- **It follows the review.** The lists are built from the working copy of the case, so a reviewer's correction moves a medication from held back to ready at once. A start date a reviewer marked as not in the document goes to the insurance blank. A name, dose, frequency or prescriber that is missing keeps the medication held back. A medication marked wrong is sent to nobody.
- **Download or copy.** Each list has a CSV download with only that recipient's columns (`GET /api/cases/{case_id}/handoff/insurance.csv` or `pharmacy.csv`) and a **Copy as text** button. Both contain only the ready medications. A download and a copy are each written to the access log with the user and the recipient. The copy is logged first: if the log entry cannot be saved, nothing reaches the clipboard and the screen says so. A line under the buttons keeps saying what was taken and when ("Copied 3 medications for the pharmacy at 2:14 PM. 1 held back, not included."). Cells that start like a spreadsheet formula are defused.
- **Nothing is transmitted.** The tool does not connect to a payer or a pharmacy. The same data is in `handoff` on `GET /api/cases/{case_id}`.

Which field goes to whom is set in one table, `RECIPIENTS` in `src/medextract/handoff.py`. It is this demo's reading of the two workflows, not a payer's or a pharmacy's specification.

### Clinical reviewer screen

The UI is a Vite + React + TypeScript frontend and a FastAPI backend. The page image sits next to the extracted fields. A citation draws a highlight and scrolls the highlighted words themselves into the middle of the window. **Zoom in**, **Zoom out** and **Fit width** enlarge the page for small print on a scan, and the highlight stays on the words. On a typed page the highlight comes from the PDF text layer. On a scanned page it comes from the word boxes saved at extract time.

![A scanned medication list zoomed in, with the warfarin line still highlighted word by word](docs/review-zoom.png)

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
- **Plain words.** A medication shows **Needs your attention**, **No issues found**, or **Confirmed**. Dates read as "Aug 14, 2019" and can be typed in any common format. While you type a correction, the line under the box says what it will be saved as ("Will be saved as Mar 4, 2024"), so a date typed as 3/4/2024 cannot be read the other way round by surprise. The preview comes from the same function the save uses (`POST /api/normalize`, with the typed text in the request body so it never appears in a URL or a server log). Each keystroke cancels the request before it, so an answer for older text is never shown. The history reads as sentences in the reviewer's local time.
- **Look-alike drug names.** Names on the FDA and ISMP tall man lists are shown in mixed case on every screen and in copied text, for example predniSONE and prednisoLONE, or hydrALAZINE and hydrOXYzine. The list is in `frontend/src/lib/tallMan.ts`, copied from the two published lists. Stored values and the CSV keep the plain lowercase name.
- **Cost is out of the way.** The estimated processing cost sits in a closed panel under the medications. Open it for the model and token counts.

![Typing a start date as 3/4/2024, with the line under the box saying it will be saved as Mar 4, 2024](docs/review-preview.png)

![Melatonin listed first and flagged for a missing date and prescriber, after a dose correction](docs/review-audit.png)

On a phone or tablet the layout is one column. The packet list becomes a strip you swipe sideways, buttons grow to finger size, and each value's label sits above it. Tapping a value scrolls up to the page, and **Back to the medications** returns you to where you were. Typing a correction keeps the box on screen. Nothing scrolls sideways down to a 320px-wide screen.

The colors come from a six-color palette: rosewood `#A36361`, dusty rose `#D3A29D`, peach `#E8B298`, sand `#EECC8C`, mint `#BDD1C5` and sage `#9EABA2`. Rosewood carries every action, because it is the only one dark enough for white text. Buttons with white text use a darker shade of it, `#874C4A`, which gives the label 6.6:1 contrast. Sage is the packet list, sand marks what needs attention, and mint marks what is confirmed. Text uses darker shades of the same hues, each at 4.5:1 contrast or better. A clearer red is kept for errors and "Marked wrong" so they are not mistaken for a normal button. Each color has one job: sand, mint and the clear red only ever mean a status, and no text is smaller than 14px. The rules, the sources behind them, and what was checked are in [docs/DESIGN_GUIDELINES.md](docs/DESIGN_GUIDELINES.md).

![Narrow layout with the cited page in view](docs/review-mobile.png)

### Sign-in, roles, and the access log

Every API route except `/api/health` and `/api/login` needs a session.

- **Accounts** are in `config/users.yaml`, each with a scrypt password hash and one role. `python -m medextract hash-password` makes a hash. Point `MEDEXTRACT_USERS` at another file to use your own accounts.
- **Sessions** are a signed cookie that expires after 8 hours. It is HttpOnly and SameSite=Strict. Set `MEDEXTRACT_SECRET` to keep sessions across a restart, and `MEDEXTRACT_COOKIE_SECURE=1` when serving over HTTPS. Removing an account from the file ends its session on the next request.
- **Roles** are checked on the server. An adjuster or admin who posts a correction gets a 403, and the screen hides the edit buttons for them. Only an adjuster can route a case.
- **Failed sign-ins**: five in five minutes locks that username until the window passes. A wrong password and an unknown username return the same answer.
- **Access log**: `data/review/access.jsonl` records every sign-in, failed sign-in, refusal, case opened, page image served, and insurance or pharmacy download or copy, with the user, role, and time. Page images are sent with `Cache-Control: no-store`, so each look at a page is a request and a log line. The `admin` role reads the log on screen or from `GET /api/access-log`.

This is access control for a demo. The limitations section lists what it leaves out.

### Under load and bad input

- Review, extraction, and OCR files are written to a temp file and renamed, so a read during a save never sees half a file.
- A damaged line in the audit log is skipped. It does not stop a case from loading.
- Edit values and highlight lookups are capped at 500 characters. Longer input gets a 422. A page outside the document gets a 404.
- A highlight lookup is `POST /api/cases/{case_id}/locate` with the page and the source text in the request body, so text from the document never appears in a URL or a server log. A `GET` is refused.
- A failed save shows a message in the review column. A save that returns after you switched cases is ignored.

With 48 signed-in clients at once mixing page renders, highlight lookups, saves, and reads, 3,024 requests returned no errors at about 190 requests per second, and each view was written to the access log. That is one run on one development container, not a capacity figure.

## Tests and CI

```bash
make gate      # eval gate: this checkout against origin/main
make rules     # apply the written medication rules
make test      # pytest
make lint      # ruff
make typecheck # tsc
npm --prefix frontend test
```

`tests/test_clinical_rules.py` covers each rule type, the page evidence on every finding, and the three flags above. `tests/test_inbox_and_layouts.py` covers the folder drop, the new layout rules, and the separately scored sets. `tests/test_adjuster.py` covers the request details, routing, and who may route. `tests/test_handoff.py` covers which fields each recipient gets, what is held back and why, the two downloads, the access log line for a download or a copy, and that the saved-as preview matches what a save stores. `tests/test_auth.py` covers sign-in, lockout, session expiry and tampering, what each role is refused, and the access log. `tests/test_hardening.py` covers concurrent saves and reads, oversized and out-of-range input, a damaged audit line, and a cut-off or refused model reply. The live providers are tested with stubbed clients. No test calls a real API.

`tests/test_evalgate.py` covers the eval gate: blank against wrong, each blocking rule, a second made-up medication in one packet, a label the normalizer would change, and a simulated pull request that breaks the reader and loosens the policy in the same change.

A separate workflow (`.github/workflows/eval-gate.yml`) runs the eval gate on every pull request. GitHub Actions (`.github/workflows/ci.yml`) installs Tesseract, runs ruff and pytest, runs the offline extract and eval, then typechecks and tests the frontend.

## Regenerating the packets

```bash
python scripts/generate_samples.py   # the five core packets
python scripts/generate_messy.py     # the messy-layout and held-out packets
make demo
```

Regenerating changes pixels, so OCR of the scans can move. Re-read the eval report after you do it.

## Limitations

- **Synthetic data only.** These are not real patients. Do not upload protected health information.
- **Not a HIPAA product.** It has sign-in, three roles, an edit audit log, and a view log, and that is all. The committed accounts use the passwords printed above. There is no multi-factor sign-in, no password policy, no account management screen, and no business associate agreement. Nothing is encrypted at rest: PDFs, extractions, and both logs are plain files, and the logs are append-only by convention, not tamper-evident. Transport encryption is whatever you put in front of the server.
- **One local server process.** Saves are serialized by a lock inside the process. With more than one worker process, two reviewers' saves can overwrite each other. `docker compose up` publishes port 8000 on every network interface of the host over plain HTTP, with the published demo passwords, so keep it on a network you trust. The failed sign-in lock is also held in one process.
- **The medication rules are a demonstration.** Five rules with simplified limits, not a formulary or a utilization-review policy. They miss anything the extractor missed.
- **The insurance and pharmacy split is a demonstration.** The field lists are a reasonable reading of a prior authorization and a prescription fill, not any payer's form or an e-prescribing standard such as NCPDP SCRIPT. The extractor does not read quantity, refills, route or NDC, so the pharmacy list is not a complete prescription. Nothing is sent anywhere.
- **Not for clinical use.** A miss or a wrong dose is possible. The chlorthalidone line is missed on purpose by the rules, because the dose is spelled out. A medication that is never extracted does not appear on the review screen. The eval is how you see those misses.
- **The offline parser does not generalize.** It scored 2 of 5 medications, none exact, on the one packet it was never tuned on, and it accepted a wrong prescriber there without flagging it. Expect similar on your own PDFs until a rule is written for their layout.
- **The committed scores are the offline parser plus Tesseract**, not a live Claude or OpenAI run. A live model can do better or worse. This repo does not claim a clinical accuracy number.
- **The scans are clean.** They are slightly skewed and lightly noised so Tesseract can still read them. A phone photo, a stamp across the dose, or a worse resolution would score lower. The perfect scanned F1 is a property of these files, not of OCR in general.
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
data/samples/       committed synthetic PDFs
data/inbox/         drop your own PDFs here (not committed)
data/ground_truth/  hand labels
config/             model names, the price table, the medication rules, and demo accounts
schema/             JSON Schema for an extraction
reports/            committed offline eval
docs/               screenshots of the review UI
```

## License

MIT. See `LICENSE`.
