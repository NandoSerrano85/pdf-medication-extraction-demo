# Medication extraction demo

A small, runnable example of pulling medications out of medical-style PDFs. It handles typed pages and scanned image-only pages (as a PDF page or a photo), cites the page each value came from, validates the result, checks the medications against a set of written rules, and puts a reviewer in front of the page and the table together.

Every chart in this repository is **synthetic**. The names, dates, and doses are fictional. This is a demonstration of a pipeline, not a clinical tool and not a place to put real patient files.

![Review screen: a typed medication list with the lisinopril line highlighted beside the extracted fields](docs/review-citation.png)

## Everything it does, at a glance

Each line links to the section that explains it, with its limits.

- **Typed and scanned PDFs and photos.** Typed pages use the PDF text layer, scanned pages go through Tesseract, and a page scanned at an angle is turned first. See [Architecture](#architecture).
- **Five values per medication, each with its page.** Name, dose, frequency, start date and prescriber, with the page and the source line. Anything unsure or uncited is flagged for a person. See [What you get](#what-you-get).
- **Ask about this packet.** A small open model answers from passages looked up in the packet (words and meaning), or from FDA drug labels and open papers, and shows the passage it used. Off until a model address is set. See [Ask about this packet](#ask-about-this-packet-a-small-model-and-a-lookup).
- **Tuning the small models.** Scripts that build practice questions from made-up patients, tune the answering model and the lookup model, and keep a tuned model only if it scores higher. See [Tuning the small models](#tuning-the-small-models).
- **Offline by default**, with Claude or OpenAI when an API key is set and live calls are switched on. See [With a real model](#with-a-real-model).
- **Medication rules, packet check, history and opioid totals**: dose limits, duplicates, risky pairs, repeated or foreign pages, dose changes over time, and daily morphine equivalents. See [Medication rules](#medication-rules).
- **Home, packets and patients.** Cards for patient, doctors, insurance and pharmacy, one record per patient across packets with merge and undo, and search. See [Home, and who a packet connects](#home-and-who-a-packet-connects).
- **Three screens**: the adjuster's evidence and routing, the insurance and pharmacy lists, and the clinical reviewer's page beside the values. See [Three screens](#three-screens).
- **Doctor's sign-off, new orders and prior authorization**, and sending outward in FHIR, off by default. See [Doctor's sign-off](#doctors-sign-off-warnings-and-own-prescriptions).
- **Built for people who are not technical**: one click for each common task, look-alike drug names in tall man letters, what a typed correction will be saved as, and a phone layout. See [Built for people who are not technical](#built-for-people-who-are-not-technical).
- **Sign-in with four roles**, who sees which patient, a signed change log and an access log of every view, download and copy. See [Sign-in, roles, and the access log](#sign-in-roles-and-the-access-log).
- **Many files at once**: a restart-safe queue and a reader in its own process. See [Many files at once](#many-files-at-once).
- **Eval against hand labels, an accuracy scorecard, stress tests and an eval gate** that blocks a pull request that makes the reader worse. See [How the eval works](#how-the-eval-works).
- **Docker**: a hardened stack with encrypted storage, plus a model service and an embedding service. See [Docker: the hardened stack](#docker-the-hardened-stack).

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

One packet follows a single injury over six months, and is scored as its own set (see [Medication history](#medication-history)):

| Case | Set | What is different |
| --- | --- | --- |
| `history-moreno-back` | history | Four visit notes and a list. Doses go up and down, a drug is stopped with no dose beside it, and two providers disagree |

One packet has the problems a claim file has before any medication is read (see [Packet check](#packet-check)):

| Case | Set | What is different |
| --- | --- | --- |
| `dupes-chen-knee` | packet | One clinic note four times (the original, two faxes, a scan), an amended copy, a page for another patient, and a request that points to a record that was never sent |

The generator is `scripts/generate_samples.py` for the first five, `scripts/generate_messy.py` for the next four, `scripts/generate_history.py` for the six-month packet, and `scripts/generate_duplicates.py` for the repeated-pages packet. All stamp every page SYNTHETIC. Scanned pages are rasterized, skewed, noised, JPEG-compressed, and re-embedded with no text layer.

## Architecture

```mermaid
flowchart TD
  pdf[Synthetic PDF or photo] --> read[Per-page text]
  read --> kind{Enough text on the page?}
  kind -->|yes| text[Use the text layer]
  kind -->|no| ocr[Tesseract OCR, word boxes saved once]
  text --> mode{Live calls switched on, and an API key set?}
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

Offline mode is the default. It is a deterministic rules parser over the page text, not a recording of the answer key. An API key alone changes nothing: document text leaves the machine only when `MEDEXTRACT_ALLOW_LIVE=1` is also set. With that switch on, `auto` calls Claude if `ANTHROPIC_API_KEY` is set, and OpenAI if only `OPENAI_API_KEY` is set. A failed live call stops with an error, and so does a reply that is cut off or refused. It does not quietly switch to the rules parser or save an empty result.

Word boxes for scanned pages are computed during extraction and stored in `outputs/<case>/ocr_boxes.json`, for cases that have a scanned page. The review API reads that file when you click a citation. It does not run Tesseract on the request.

Each scanned page goes through Tesseract once, and that one run gives both the page text and the word boxes. The page is handed over on a pipe and the result read from a pipe, so no copy of either is written to disk. Up to four scanned pages are read at the same time. Set `MEDEXTRACT_OCR_WORKERS` to change that number, or to `1` to read one page at a time.

## Quickstart

You need Python 3.14 (3.11 to 3.14 work), [Tesseract](https://github.com/tesseract-ocr/tesseract), and Node 22 if you want the review screen. The sample files are already in the repo.

```bash
python3.14 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# Debian/Ubuntu:
# sudo apt-get install -y tesseract-ocr

make demo
```

`make demo` extracts all eleven committed cases with the offline parser and writes `reports/eval_report.md` and `reports/eval_report.json`.

### Your own PDFs and photos

Drop PDFs, photos and scans of a note saved as PNG, JPG or TIFF into `data/inbox/` and run:

```bash
make inbox        # python -m medextract extract --dir data/inbox --provider offline
```

Each file becomes a case named after its file name (`Case File (2).pdf` becomes `case-file-2`) with `outputs/<case>/extraction.json`, `medications.csv`, `findings.json`, `packet.json`, `history.json`, and `order_details.json`. The cases then show in the review screen tagged **Inbox**. `--dir` takes any folder, and files from elsewhere are copied into `data/inbox/` so the screen can render their pages. One unreadable file is reported and the rest still run. The inbox is gitignored.

Two other ways in, built so a file never waits anywhere in readable form:

- **From the review screen.** **+ New record**, the highlighted button in the top bar of every screen, sends one file (up to 50 MB) over the connection. The server stores it, already encrypted when a data key is set, and extracts it. The screen sends it to be read in the background: the server answers as soon as the file is stored and reads it afterwards (one file at a time, also when many are sent at once). Nobody waits on that. The file shows under the top bar as **Reading 1 file**, the rest of the screen stays in use, another file can be added straight away, and the file joins the list as a case when it is ready. One that could not be read stays under the top bar marked **Not read** with the reason until someone removes it. These rows are kept on the server, so they are still there after a reload and for a colleague who may add files. The screen asks every few seconds for up to 15 minutes, then stops asking and says to reload. The server keeps reading either way. A long scan therefore cannot run into a browser or proxy time limit. A file added this way gets a neutral packet number (`packet-` and twelve random characters). Its file name is not in the packet's address, in the stored file's name or in the access log. The name is kept beside the stored file, encrypted like it, and shown as the packet's title. The screen sends the name in the `X-File-Name` header, so it is not in the address of the upload request either. A second file with a name already in the list is refused. Over the API this is `POST /api/inbox?background=1` with the name in `X-File-Name`, percent-encoded (`?name=...` still works; it answers 202 with the packet's `case_id`), `GET /api/inbox/{case_id}` (`reading`, `ready` or `failed`), `GET /api/inbox` (everything still being read or failed) and `DELETE /api/inbox/{case_id}` (take a failed one off the list). Without `background=1` the request waits for the result, and takes its turn behind any files already waiting. `GET /api/inbox` sends the files that could not be read (up to 25) and the next three still waiting, with `more` (how many are not shown) and `reading` (how many are still waiting); the screen shows each file that could not be read as its own full-width block (the first two, the rest behind **Show all**) and one block for everything still being read, such as "Reading 2,950 files", under the top bar on a laptop and on a phone. The stored files and their notes are the queue, so a server that stops keeps every file it has stored and the next one to start reads them. A file that was being read when the server stopped twice is given up on, removed, and marked to be added again, in case the file itself is what stops the server. `nurse` and `adjuster` can add files. Each one is recorded in the access log.
- **A locked drop folder.** The sender locks each file with the drop folder's public key before it leaves their machine: `python -m medextract drop-lock --to drop.pub Referral.pdf` writes `Referral.pdf.locked`. The public key can lock and cannot unlock. Put the `.locked` file in the inbox and run the extract as above: it is unlocked in memory and written straight into encrypted storage. In the Docker stack, `make stack-drop-key` prints the public key to hand to senders.

Inbox cases have no hand labels, so they are not part of the eval. Use synthetic files only.

Review screen (API on port 8000, Vite on port 5173):

```bash
make serve
```

Open http://127.0.0.1:5173 and sign in with a demo account:

| Username | Password | Role | Can |
| --- | --- | --- | --- |
| `nurse` | `nurse-demo` | clinician | read cases, correct values, add files |
| `doctor` | `doctor-demo` | doctor | everything a clinician can, plus the final sign-off, clearing a history or opioid warning, and answering for their own prescriptions |
| `adjuster` | `adjuster-demo` | adjuster | read cases, route a case, add files |
| `admin` | `admin-demo` | admin | read cases, read the access log, choose who sees which patient |

The packet that needs a person opens first, with its flagged values at the top. Click a medication or a value to jump to its page and highlight the source. As `nurse`, fix the flagged values, then **Confirm all and open the next packet** finishes the packet in one click. The other roles see the same screen without the buttons that change values. The signed change log records who did what, under which role, and when. Nothing in the review flow calls an LLM, unless the question box below is turned on.

### With a real model

```bash
export MEDEXTRACT_ALLOW_LIVE=1  # the deliberate switch: document text will leave this machine
export ANTHROPIC_API_KEY=...   # or OPENAI_API_KEY
python -m medextract extract --all --provider auto
python -m medextract eval
```

Optional model overrides: `ANTHROPIC_MODEL`, `OPENAI_MODEL`. Defaults are in `config/settings.yaml` (`claude-sonnet-5-5`, `gpt-4o-mini`).

The Claude call caps its output at `max_output_tokens` in the same file (16,000). The default Claude model thinks before it answers, and that thinking counts against the cap. If a reply still hits the cap, the run fails and names the setting to raise. No extraction file is written.

### Ask about this packet (a small model and a lookup)

With a model service connected, the packet screen gets one folded line above the page: **Ask about this packet**. A question is answered in a sentence or two by a small open language model, from passages the app looks up in that packet. This is retrieval-augmented generation, kept plain enough to see every step.

```bash
export MEDEXTRACT_ASSISTANT_URL=http://127.0.0.1:8080/v1   # any server with the OpenAI-style chat API
export MEDEXTRACT_ASSISTANT_MODEL=qwen3.5-2b               # the name shown on screen
make serve
```

![Ask about this packet: the answer, and the passage it used](docs/review-ask.png)

- **Lookup.** Pages are cut into short passages that keep their page number. The medication list is added as passages too. The passages are ranked against the question's words (BM25), and a brand name also looks for its generic. A drug class looks for its drugs too: "Which beta blocker?" also looks for metoprolol, atenolol and the rest of `config/drug_classes.yaml` (27 classes, written by hand, not reviewed by a pharmacist), and the model is told which drug on the passages belongs to the class. Only the best four go to the model.
- **Lookup by meaning.** With `MEDEXTRACT_EMBED_URL` set, a small open embedding model (bge-small-en-v1.5, `docker/embed/Dockerfile`) also ranks the passages by meaning, and the two rankings are combined. On the sample packets the right page was among the four for 33 of 46 reworded questions by words alone ("What blood thinner is ordered?" when the page says warfarin; 14 before drug class names were added) and for 43 of 46 combined. If the embedding service does not answer, the lookup falls back to words and the screen says so.
- **Answer.** The model is told to use only those passages and to name the one it used. When nothing in the packet matches the question, the model is not asked.
- **Checks.** A passage number that was not sent is dropped. A number in the answer that is on none of the passages is called out on screen.
- **On screen.** The answer, which model wrote it and how long it took, and the passage it used with a button that turns to that page and marks the line.
- **Published sources.** The person can choose to ask published sources instead of the packet: 859 FDA drug labels for 808 of the drugs the app knows (public domain, `data/library/`, built by `scripts/build_library.py`), and six papers from PubMed Central, among them the CDC's 2022 opioid prescribing guideline (`config/library_papers.yaml`; an article is only kept when its own license allows reuse in a commercial product). The two are never mixed. A published answer says it is what the source says and not what the patient's packet says, and every passage shows its label, section, date and a link to the same label on DailyMed. The question has to name a medication, or a topic a paper is about such as opioids. The sources and their licenses are listed in `config/library_papers.yaml` and `scripts/build_library.py`.

  ![An answer from published sources, with its source and link](docs/review-ask-published.png)

- **Kept out.** The question is never logged; the access log records only that someone asked. The answer is not saved and never changes the medication list, the record or anything sent on.

`docker/llm/Dockerfile` builds the model service: the llama.cpp server with Qwen3.5 2B (Apache 2.0, a 1.3 GB file checked against its hash at build time). It runs on two processors with no graphics card and answered in about 10 seconds in testing. Without `MEDEXTRACT_ASSISTANT_URL` the box is not shown and nothing is sent anywhere. Synthetic packets only.

### Tuning the small models

Both models behind the question box can be tuned on made-up examples: the answering model with LoRA on a Mac with Apple silicon (`scripts/tune_model.sh`), the lookup's embedding model on a processor (`scripts/tune_lookup.py`). The examples are built from made-up patients, made-up notes and made-up visit histories (`medextract.tuning`, `medextract.lookup_tuning`, `medextract.challenge`), never from real records, and are not committed. Each run scores the model before and after on held-back questions and on the sample packets, and a tuned model counts as better only if it does no worse on any set. In runs so far, the tuned answering model (4-bit) got 1,000 of 1,013 held-back questions right against 818 for the original, and the tuned lookup found the right passage for 2,897 of 3,006 against 2,687. The demo still serves the original models: a tuned one replaces it only when a person agrees. The model service can pick up a new file from a private bucket without a rebuild (`docker/llm/serve.sh`, `scripts/publish_model.sh`). Steps, scoring rules and what is not proven: [docs/tuning.md](docs/tuning.md).

### Docker: the hardened stack

```bash
make stack-up          # build four images and start them
make stack-passwords   # per account: username, first password, authenticator secret
make stack-ca          # the certificate to trust in your browser
```

Then open `https://localhost:8443`. Until you trust the certificate from `make stack-ca`, the browser warns that it does not know who issued it.

The stack is an HTTPS proxy, the review app, PostgreSQL, and a virus scanner with its signature updater. It is built for the technical safeguards HIPAA and SOC 2 ask of a system that holds patient data:

- **Encrypted in transit, every hop.** Browser to proxy is TLS 1.2 or newer, proxy to app is TLS, and app to database is TLS 1.3 with the database's certificate checked. The database refuses any connection that is not encrypted.
- **Encrypted before it is stored.** Review edits, routing notes, the edit log and the view log go to the database as AES-256-GCM ciphertext. The database, its backups and its own logs never hold a medication, a name or a note in the clear, and cases are found by a keyed hash of the case id. Dropped documents and every extraction file are encrypted on disk with the same key, and decrypted only in memory when a page or a value is asked for.
- **Logs that show tampering.** Log rows can only be added. The database blocks changes and deletions, and each row is chained to the one before it, so `python -m medextract verify-log` reports a removed or altered entry.
- **No secrets in images or files.** Keys, passwords and certificates are made on first start into volumes that each hold only what one container needs. The published demo passwords do not work here.
- **Nothing readable touches the disk.** Tesseract gets each scanned page on a pipe and answers on a pipe, with no temporary files. The containers get no swap, so nothing held in memory is written to disk by the operating system.
- **A production image with no samples.** `MEDEXTRACT_WITH_SAMPLES=0 make stack-up` builds the app image without the synthetic packets, labels and fixtures. The demo accounts are in no image at all.
- **Scanned before it is stored.** Every file added from the review screen, and every file opened from the locked drop folder, is streamed from memory to ClamAV before anything of it is written. A file the scanner stops is refused, never stored, and recorded in the view log with the signature name. If the scanner is not answering, files are refused, not let through unscanned. The scanner has no network at all. A second container fetches new signatures 12 times a day and never sees a file. `docker compose exec app python -m medextract scan-status` shows whether the scanner answers and its signature version.
- **Locked-down containers.** Each runs as an unprivileged user on a read-only file system with every Linux capability dropped. Base images are pinned by digest and Python packages by hash.
- **Closed network.** One port is published, on this computer only. The app, the database and the scanner have no route to the internet. The only container that connects out is the signature updater, and it holds nothing but virus signatures.

`scripts/stack_smoke.sh` builds the stack and checks each of these on the running containers, and CI runs it on every push.

Two more pieces are built without assuming any host:

- **Key service.** The data key can be stored locked, and unlocked at start by whatever `MEDEXTRACT_KEY_UNLOCK` names: a master key kept on another disk, or any host's key service through a command. `python -m medextract key lock` locks the keys and `key new` changes the key.
- **Backups.** `make stack-backup` writes one file with the database and every stored file, locked with a public key so the machine that makes backups cannot read them. `make stack-backup-key` prints the private key to save elsewhere. `scripts/restore.sh` puts a backup back. `BACKUP_UPLOAD_COMMAND` copies each backup off the machine with any tool you name. `make stack-backup-schedule` runs one every day at 02:30 and removes local copies after 30 days (`BACKUP_KEEP_DAYS`), always keeping the newest three. Each run, good or failed, is written to `backups/backup-record.tsv` with the file's checksum, and `make stack-backup-status` says how old the newest good backup is. `scripts/restore_test.sh` opens a backup without touching the running stack and records the test. `scripts/backup_copy.sh` copies each backup to a second volume with its own 30 day delete rule. The admin's home screen shows a warning when a backup failed, is late or was not copied, and when the quarterly restore test is due.

The scanner needs about 1 GB of memory and is given 2 GB (`MEDEXTRACT_SCANNER_MEMORY`). Outside the stack, scanning is off unless `MEDEXTRACT_SCAN_SOCKET` names a running clamd socket, so `make serve` and the hosted demo below do not scan. A scan finds known malware by signature. A clean result does not prove a file is harmless, which is why the app also takes only the listed file types, reads them with no network, and runs unprivileged on a read-only file system.

What a container setup cannot do: HIPAA and SOC 2 Type II are not things an image can be certified to. The disk under the volumes still needs encryption from the host, the keys belong in the host's key service and not on the same disk as the data, and the agreements, policies and audited operating period sit outside the code.

The local demo (`make serve`) is unchanged: plain files, demo accounts, this computer only. The server now refuses to listen on any other address unless it has HTTPS, a session key, an HTTPS-only cookie and accounts that are not the published demo ones.

### A hosted demo (Railway)

To show the screens to someone over a public link, the app image also runs as one service on a host that ends HTTPS itself, such as Railway. The start command is `python -m medextract.hosted`, with a volume at `/data` and `RAILWAY_RUN_UID=0` so the volume can be handed to the app's own account (the server itself never runs as root).

- Set `MEDEXTRACT_PASSWORD_ADJUSTER`, `MEDEXTRACT_PASSWORD_NURSE` and `MEDEXTRACT_PASSWORD_ADMIN` in the host's variables. The service refuses to start without them, with a password under 12 characters, or with a published demo password. Change a variable and restart to change a password. Set `MEDEXTRACT_PASSWORD_DOCTOR` as well to add the `doctor` sign-in (Dr. Luis Ortega). Without it the service starts with the other three.
- To fill the demo with made-up patients, set `MEDEXTRACT_PASSWORD_LOADER` for a short-lived `loader` sign-in, run `scripts/load_demo.py` with a folder of PDFs, then remove the variable. The account is gone at the next start. The script keeps a few files waiting ahead of the reader (`--ahead`, 10 by default), so it goes at the server's pace.
- The hosted demo reads uploads in a separate process at a lower priority (`MEDEXTRACT_READER=process`, set by `medextract.hosted`), so a batch of uploads does not slow the screens. See "Many files at once" below. Send files slowly (`--pause 3`): the demo has one processor. `MEDEXTRACT_REMOVE_UPLOADS=loader,<time with zone>` removes what that account added before that moment at the next start, and `scripts/print_insured_patients.py` prints Synthea patients with made-up insurer, member ID and claim number lines.
- The session key and the data key are made on the volume on first start. Files and logs are encrypted on disk as in the stack, but there is no database, no proxy container and no closed network, and the key sits on the same volume as the data.

There is no virus scanner on the hosted demo: it needs about 1 GB more memory, and the demo takes synthetic files only.

This is for synthetic packets only. It is not the hardened stack and must not hold patient records.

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

## Medication rules

`config/clinical_rules.yaml` holds eight written rules. `python -m medextract rules` (or `make rules`) applies them to every extracted case, and each extraction also writes `outputs/<case>/findings.json`.

| Rule | What it flags |
| --- | --- |
| MED-001 | A total daily dose (dose times doses per day) above the maximum written for that drug. An as-needed order is counted at its ceiling. |
| MED-002 | Two different medications from the same class. |
| MED-003 | A listed pair that needs a clinician's attention, such as an anticoagulant with aspirin. |
| MED-004 | A second-line medication with no first-line medication anywhere in the packet. It reports "met" when one is found, on the list or only mentioned in a note. |
| MED-005 | A medication with no dose, frequency, start date, or prescriber. |
| MED-006 | Opioids that add up to 50 or more morphine milligram equivalents a day. High above 90. |
| MED-007 | An opioid on the same case as a sedative. |
| MED-008 | Opioid use that runs 90 days or more. |

MED-006 to MED-008 are explained under [Opioid and sedative safety](#opioid-and-sedative-safety).

Every finding names the medications it rests on and the page each came from. In the review screen, click a medication under a finding to jump to that page with the source line highlighted.

On the five core packets the rules raise three flags:

| Case | Finding |
| --- | --- |
| `case-vega-copd` | MED-002: budesonide (p.4, scanned) and fluticasone-salmeterol (p.3) are both inhaled corticosteroids |
| `case-singh-scan` | MED-003: spironolactone with potassium chloride (p.3), both raise potassium |
| `case-adler-thyroid` | MED-005: melatonin has no start date or prescriber (p.4) |

The messy-layout packets add four more: losartan with valsartan (MED-002), ibuprofen at 4,800 mg a day against a 3,200 mg maximum (MED-001), ibuprofen with warfarin (MED-003), and an acetaminophen order with no start date or prescriber (MED-005). The six-month packet adds oxycodone with lorazepam (MED-007) and 189 days of opioid use (MED-008). The repeated-pages packet adds tramadol at 80 morphine equivalents a day (MED-006).

The rules run on the reviewer's working copy. Editing a dose re-runs them, and rejecting a medication name takes that medication out. A finding that rests on a value nobody has reviewed yet says so.

**The rules are illustrative.** The limits and pairs are simplified from public drug labeling so the engine has something real to check. No clinician has signed them off, and a finding is evidence for a person, not a decision. A rule can only see what was extracted: the hypertension packet has hydrochlorothiazide and chlorthalidone, two drugs from one class, but the chlorthalidone line is the one the offline parser misses, so MED-002 stays silent there.

![Medication rules panel with a duplicate-class flag and its two source pages](docs/review-rules.png)

## Packet check

Before any medication is read, the pages themselves are checked. `src/medextract/packet.py` runs during extraction, writes `outputs/<case>/packet.json`, and shows as the first section on the adjuster and clinical reviewer screens whenever it finds something.

![Packet check: a page for another patient, a record that may be missing, an amended copy, and three copies read once](docs/review-packet.png)

| It finds | How | What happens |
| --- | --- | --- |
| The same page sent again | A page is a copy when its content lines match an earlier page once fax headers, received stamps and page counters are set aside. Small scanning errors are allowed for | The copy is read once, not again. It stays in the packet, and its page shows a "Copy of page N" tag that jumps to the original |
| A copy with a change | A page that matches an earlier one except for a line with a number in it (a dose, a date) is not a copy | It is read in full and reported as "almost the same", with the lines that differ |
| A page for another patient | The patient name or record number on a page differs from the rest of the packet | The page is flagged, and so is every medication read from it |
| A record that was never sent | A page points to an attached record (a medication administration record, a pharmacy printout, a medication list, a discharge summary, an operative report) and no page in the packet is one. Also printed "Page 3 of 5" numbers with a gap | Reported as "may be missing", with the sentence that refers to it |

Each finding that needs a person (another patient's page, a record that may be missing, an almost-copy) has the same **I checked this against the page** button as a medication history check, for a clinical reviewer. A checked finding stays on the list with the reviewer's name and the date, stops counting as "to check", and can be undone. Copies need no decision and have no button.

On `dupes-chen-knee`, seven pages become four different ones. Pages 3, 4 and 5 repeat the clinic note on page 2 with a fax header, a received stamp, and as a scan. None is a byte-for-byte copy, which is why simple matching misses them. Page 6 is the same note with tramadol changed from 50 mg to 100 mg and an amendment line, so it is kept and its two differing lines are shown. Page 7 is for Leon Chenoweth, not Lena Chen, and its warfarin row is flagged. That row also explains why the anticoagulant-with-NSAID rule fires on this packet: the flag says it rests on an unreviewed value and goes away once a reviewer marks the row wrong. Page 1 says a medication administration record is attached, and none is.

Reading a copy once also means not paying to read it again. This packet's estimated model cost is for four pages, not seven.

Limits. Nothing is deleted or hidden, and nothing here is decided for the reviewer. A copy is found by comparing text, so two photos of one page that the reader read differently will not match. The patient check needs a labeled line such as `Patient:` or `Re:`. A missing record is only noticed when a page in the packet points to it: a record nobody mentions cannot be missed. The list of record types is short and written by hand.

## Medication history

The extraction answers "what is this patient on". A reviewer judging medical necessity also asks what changed, when, and who changed it. The medication history reads every page of a case again and lines each drug up by date: one line per drug, with started, raised, lowered, on hold and stopped, and the page behind every step. `python -m medextract history` (or `make history`) prints it, each extraction writes `outputs/<case>/history.json`, and both the adjuster and the clinical reviewer screens show it under the medication rules.

![Medication history for a back injury: gabapentin raised by one provider while another still lists the old dose](docs/review-history.png)

On `history-moreno-back` it gives five lines from six pages:

| Drug | History |
| --- | --- |
| oxycodone | Started 5 mg every 6 hours (p.2), raised to 10 mg (p.3), lowered to 5 mg every 8 hours (p.4), then every 12 hours on the last list (p.6), which no page states |
| gabapentin | Started 300 mg (p.3), raised to 600 mg by the pain clinic (p.4). The first provider still lists 300 mg two weeks later (p.5) |
| lorazepam | Started 0.5 mg (p.4). The list gives a start date ten days later (p.6) |
| cyclobenzaprine | Started (p.2), "discontinued" with no dose on the line (p.4) |
| ibuprofen | Started (p.2), stopped for stomach upset (p.3) |

How it decides, and what it will not decide:

- **Stated or worked out.** A step the page puts in words ("Increased oxycodone to 10 mg") is marked as stated. A step that exists only because two pages give different doses is marked "worked out" and carries a check. Research systems get a whole medication change right about 6 times in 10, so nothing here is presented as certain.
- **The page's own word is kept.** "Held" shows as on hold and "discontinued" shows as stopped, each with the word the page used. One is never reworded as the other. When a file uses both for the same drug, that is reported as a conflict.
- **Drafts do not outrank final notes.** A page marked draft, preliminary, unsigned or AI-generated gets a check on everything read from it, and on the same date the final note has the last word.
- **Two sources that disagree are not resolved.** Two providers giving different doses with no change written down is shown as a disagreement with both pages. So are two pages that give different start dates. The history does not pick one.
- **An instruction is not an event.** "Hold metformin if vomiting" is shown as a mention, not as a hold.
- **The same order on a later page is not a new event.** It is listed as "Also page N" on the step it repeats.

The history also sends two kinds of extracted row to a person. A drug that a later page stops is flagged with that page, because the parser reads one order at a time and still lists it. A dose that a later page replaced is flagged as possibly an earlier one. The row is never removed.

Limits. This is the simple version: it works from dates, doses and a short list of plain words, and it does not understand sentences. It knows the drugs in `config/drug_dictionary.txt` and `config/drug_names.txt`, the written rules, and whatever the extraction found. A page with no date is placed last and says so. A regimen with two doses of one drug at different times of day reads as a change. The history is evidence for a reviewer. Each thing to check, including two providers who disagree, has an **I checked this against the page** button for a clinical reviewer. A checked item stays on the drug with the reviewer's name and the date, and can be undone. The drug keeps its Check mark until its last item is settled. Confirming changes no value: it is written to the audit log, and that log is the only place it is kept. If a correction changes what a check says, the check comes back, and starting the review over reopens them all.

Because the extraction lists every dosed order, the six-month packet scores 0.50 precision on medications as its own set: three of six rows are an earlier dose or a stopped drug. All three are the rows the history flags.

## Opioid and sedative safety

When a case has an opioid, the adjuster and clinical reviewer screens show one more section. `src/medextract/opioids.py` does the arithmetic on values already extracted and writes `outputs/<case>/opioids.json`. Every number shows the sum that gave it and the page it came from.

![Opioid and sedative safety: 15 a day now, lorazepam with oxycodone, 189 days of use, and a total that was 60 in April](docs/review-opioids.png)

| It shows | How it is worked out |
| --- | --- |
| Total per day | Each opioid's dose, times doses per day, times the conversion factor for that drug, added up as morphine milligram equivalents. Flagged at 50 or more (MED-006), high above 90. |
| With a sedative | Any opioid on the same case as a benzodiazepine, a sleep medicine, a barbiturate, meprobamate or carisoprodol (MED-007). |
| Days of use | From the earliest opioid start in the packet to the latest dated page, or to the last stop. Flagged at 90 days or more (MED-008). |
| The total over time | From the [medication history](#medication-history): the total at each change, and the highest it reached. |

A reviewer can settle each finding here too: the total when it is at or above a mark, each order left out of the total, each sedative beside an opioid, and use of 90 days or more. Settling records who looked and when. It never moves the total, and the medication rule (MED-006 to MED-008) stays a finding. If a corrected dose changes the total, a settled total comes back for another look. The checks are saved with `POST /api/cases/{case_id}/checks` (`key`, and `action` of `confirm` or `reopen`), which only writes to the audit log.

What keeps the total honest:

- **An as-needed order is counted at the most it allows**, and the section says so. A range (`every 4 to 6 hours`) is counted the same way, at six a day.
- **A combination product counts only its opioid.** `Norco 10/325 mg` is 10 mg of hydrocodone. The acetaminophen adds nothing to the total.
- **Tablets per dose are multiplied in.** `Take 2 tablets` doubles the strength, `1-2 tablets` is counted at two, `1/2 tablet` at a half, and the working beside the total shows it (`2 tablets of 5 mg = 10 mg x 4 a day x 1.5`). A bottle count (`#30 tablets`), a day's cap (`not to exceed 8 tablets per day`) and a dose that is already whole (`2 tablets (10 mg)`) are left alone. A line with two different counts (`1 in the morning, 2 at bedtime`) is counted as one and the working says so, so a reviewer must check it. Two patches count twice. Written from public prescription wordings; no pharmacist has reviewed it.
- **An order that cannot be counted is listed, never guessed.** No frequency, no numeric dose, or a unit the factor does not cover puts the order under "Not counted" with the reason, and a note that the true total may be higher.
- **A liquid is counted from the volume taken, not from its strength.** "Morphine 10 mg/5 mL, take 2.5 mL every 4 hours" is 5 mg a dose, and the line shows that sum (`2.5 mL at 10 mg in 5 mL = 5 mg x 6 a day x 1`). The dose field of such an order may hold the strength (10 mg), so extraction flags that dose for a person. A liquid whose line gives a strength but no single volume, or a volume but no strength, is listed under "Not counted".
- **Buprenorphine is shown, and never added to the total.** The CDC table gives no conversion factor for it, so it is listed under "Not counted" with that reason. It still counts as an opioid for the sedative check and for days of use. The list of such drugs is `no_factor` under MED-006 in `config/clinical_rules.yaml`.
- **An old dose is not counted beside the new one.** The six-month packet has oxycodone on four pages at three doses. Only the current one is in the total. The earlier, higher total still shows under the total over time.
- **A stopped opioid, a row a reviewer marked wrong, and a row read from another patient's page are left out.**
- **It runs on the reviewer's working copy**, so correcting a dose changes the total at once.

The factors are the CDC's (Clinical Practice Guideline for Prescribing Opioids for Pain, 2022): codeine 0.15, hydrocodone 1, hydromorphone 5, methadone 4.7, morphine 1, oxycodone 1.5, oxymorphone 3, tapentadol 0.4, tramadol 0.2, and 2.4 per microgram an hour for a fentanyl patch. The 50 mark is where that guideline says to reassess. The 90 mark, the sedative list and the 90 days follow the three measures Washington State's workers' compensation agency reports on. They are in `config/clinical_rules.yaml` and can be changed there.

**This is reference arithmetic, not a dosing tool.** The factors are for adding up what a record says, not for switching a patient from one opioid to another. No clinician has signed the marks off, they are not any payer's policy, and a finding is evidence for a person, not a decision. Not covered: buprenorphine (it has no CDC factor), liquids and other doses not written in milligrams, and methadone's factor rising at higher doses.

## Accuracy scorecard

`python -m medextract scorecard` (or `make scorecard`) writes `reports/scorecard.md` and `reports/scorecard.json`: every measured number in one place. It keeps two kinds of evidence apart, because they are not worth the same.

**Open data we did not write.** Two sets. The first, the [Glaucoma medication dataset](https://github.com/jche253/Glaucoma_Med_Dataset) is 480 real, de-identified eye-clinic notes (5,520 sentences) that outside annotators labeled for drug name and frequency. It is BSD licensed and needs no data agreement. The product was not built on it. The first fifth is open for studying mistakes. The rest is only ever scored, so a fix cannot be fitted to it. On the part held back (4,416 sentences):

| Measure | Result |
| --- | --- |
| Drug names found | 79.7% (was 1.7% before the drug dictionary) |
| Drug names reported that were right | 94.5% |
| Drug names found, when the drug is in our dictionary | 1,161 of 1,162 |
| Sentences with no drug where one was reported | 0.7% (was 0.2%) |
| Frequency wordings read right | 99.7% of 1,165 checked against our answer key |
| Frequency wordings read wrong | 0 |

**The drug name number was the real finding, and the drug dictionary is the fix.** The first scorecard found 1.7% of drug names, because the reader only knew the 79 names in `config/drug_names.txt` plus the ones in the written rules, and none was an eye drop. `config/drug_dictionary.txt` now holds 904 generic names and 650 brand names with the generic each one is (570 and 404 before the specialty drugs the stress tests added). With it the reader finds 79.7% of the held-back names. What it still misses is mostly clinic shorthand, not drugs (`ATs`, `PFATs`, `pred`, "artificial tears", "ointment"). The price is a few more false alarms: 0.7% of sentences with no drug, up from 0.2%.

Three things to know about the dictionary:

- **It was written by hand, with the study part of this dataset open.** The eye-drop names in it came from reading that part, which is what the study part is for. The held-back part was only scored. A fairer test is a second open dataset from another specialty, and none was found that needs no agreement.
- **No pharmacist has reviewed it and it is not RxNorm.** RxNorm, the National Library of Medicine's list, is the fuller source. Loading it is not built.
- **It recognizes names. It does not correct toward them.** A misread word is still corrected only toward the short list in `config/drug_names.txt`, because a thousand names give almost any scrawl a near neighbour. A word that is already in the dictionary is never corrected to another drug.

A brand written alone now becomes its generic when it has one ingredient (`Norvasc` to amlodipine). A combination brand such as Percocet is recognized and kept as written.

Frequency reading was 86% before this scorecard existed. The part open for study showed clinic shorthand the reader did not know (`2x/day`, `hs`, `at night`, `q am`), and one wording it read wrongly: `6x daily` came out as "once daily". Those are fixed, and a count with no standard wording is now left for a person. The answer key is `data/scorecard/frequency_wordings.json`, written by hand from the study part. 89 held-back wordings are not in the key and are not counted either way.

**One more open set, from another kind of record.** It came from looking for sets that need no agreement, and each shows gaps the eye-clinic notes could not. Scores are for the parts held back.

| Set | What it is | What the reader did |
| --- | --- | --- |
| [Synthea patient summaries](https://github.com/synthetichealth/synthea-sample-data) (made-up patients) | 555 made-up patients, each a C-CDA summary of the kind an electronic record exports, printed as a PDF and read like any document. 429 held back, 2,158 medications over 2,674 pages | Found 98.6% of drug names (was 87.2%), reported 84.6% as a medication row (was 73.7%), got the dose right for 93.8% of 1,921 and wrong for 23 (was 80.7% and 39), the start date for 77.5% (was 0%), and the page for 99.3% of rows. No row was reported that is not in the patient's list |

The first run of the summaries showed three gaps. Each was then fixed with only the study part open, and the "was" figures above are the held-back scores before the fix:

- **A date in its own table column was not read.** Under a table with a Start column, the date cells above a drug are now its dates, and a drug that was refilled gets its first start date. A date above a drug with no Start column is still not taken.
- **Names with a count in front were not reported.** `24 HR Metformin hydrochloride 500 MG`, `1 ML Epinephrine 1 MG/ML` and `NDA020503 200 ACTUAT Albuterol` are now read without the count. A dose broken across two lines by a narrow cell is joined, and `Penicillin V Potassium` keeps its one-letter word. Eight birth-control brands sold as packs were added to the dictionary.
- **A salt was taken for the drug.** A wrapped line that opens with a salt ("Bitartrate 5 MG") now carries on the drug from the line above ("Hydrocodone Bitartrate"), and the second drug of a combination is reported. Potassium chloride and its like stay drugs in their own right.

**Our own synthetic packets.** The eval scores for every set, the medication history against hand labels (12 of 12 changes on the six-month packet) and the packet check against hand labels (all six findings on the repeated-pages packet). We wrote both the packets and the parser, so these show that nothing has broken, not how the product does on a stranger's records.

What keeps it honest:

- **No open set is committed.** `python -m medextract scorecard --fetch` downloads both at pinned versions into `data/benchmarks/`, which git ignores. Only the scores are kept. Without a set on the machine, its last scores are carried forward with their date. The eye-clinic notes are real, de-identified patient text. The Synthea patients are made up, so only they may be shown on a hosted demo.
- **Not measured:** prescriber and frequency on open data (no set labels them in a way that can be scored), any hosted model, and the benchmarks most papers use (MIMIC, n2c2), which need a signed data agreement.
- **Neither is a case file.** Eye-clinic notes and made-up summaries say little about a workers' compensation file.

## Stress tests

`python -m medextract stress` (or `make stress`) writes `reports/stress.md` and `reports/stress.json`. The scorecard asks how right the reader is on small labeled sets. This asks the other question, on volume: across large public sets nobody made for us, what does it fail to read, read differently, or choke on? Seven sets, none of which needs an account. Where a set can be split, a fifth is open for studying mistakes and the numbers below are from the rest.

| Set | Size | What happened |
| --- | --- | --- |
| [FDA adverse event reports](https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html), July to September 2026 | 1.58 million drug rows, 354,221 dose wordings and 185,631 frequency wordings held back | Dose read the same as the FDA's own field 89.5% (was 89.0%), not read 5.7% (was 6.5%), read differently 1.7%; in another 3.1% the FDA recorded a daily total and we read the single dose. Frequency the same 66.0% (was 59.2%), not read 14.8% (was 21.9%), read differently 0.5%; in 18.7% the FDA coded once a day beside wording that says otherwise. The drug list knows the drug in 88.3% of rows (was 60.5%) |
| [Medicare Part D spending by drug](https://data.cms.gov/summary-statistics-on-use-and-payments/medicare-medicaid-spending-by-drug/medicare-part-d-spending-by-drug), 2024 | 3,625 drugs, 1.7 billion claims | The drug list knows 71.3% of the drugs (was 59.7%), which carry 98.7% of the claims (was 96.5%) |
| [FDA drug directory](https://open.fda.gov/apis/drug/ndc/download/) | 10,693 single-drug prescription products written as "name strength form", 7,615 held back in a unit we use | Reported as a row with the right dose 94.8% (was 91.7%). No wrong dose in the study part: the rest got no row at all |
| [MTSamples](https://huggingface.co/datasets/harishnair04/mtsamples) typed reports | 4,966 reports, 15 million characters | No crash, 7 seconds for all of them (was 2). Of 3,070 places where a known drug has a dose written straight after it, 94.5% became a row with that dose (was 51.7%) |
| [ClinOCR-Bench](https://github.com/ClinOCR-Bench/ClinOCR-Bench) made-up scanned documents | 384 scans, 328 held back | True words found: clean print 98.9%, rotated 99.1% (was 50.5%), tables 96.3%, poor quality 80.9%, mixed 32.8% (was 22.2%). No crash. Six held-back scans came back empty |
| [Opioid prescription instructions](https://zenodo.org/records/5004798) (Goud and others, 2019) | 101,782 real, de-identified opioid prescriptions, 80,563 held back with the authors' doses a day | Our doses a day the same as theirs 98.1% (was 94.5%). A range ("every 4 to 6 hours") is now counted at the most it allows, as the authors did. Read but with no single count 0.7% (was 4.0%), mostly a bare "as needed" and weekly patches. Different 1.0%, mostly patches where their own figure is odd and instructions that give two frequencies. Not read 0.2% (was 0.7%). Of 168 distinct product lines, 94.1% become a row (was 71.9%), now that "HYDROCODONE-ACETAMINOPHEN 5-325 MG" is read as two strengths |
| Fresh [Synthea](https://github.com/synthetichealth/synthea) patients, made with the generator | 2,271 made-up patients, 14,617 pages, 15,612 medications, nothing tuned on them | Drug name found 98.5%, reported as a row 91.2%, dose right 91.2% (9 wrong), start date right 78.7% (367 wrong), page right 99.1%, no row for a drug outside the patient's list. About 10 minutes |

The first run found six gaps. What was done about each, tuned only on the parts open for study and on our own packets:

- **Medication written in a sentence was half lost.** The reader was built for medication lists, one drug to a line. Now, on a typed page, every drug the dictionary knows with a dose written straight after it becomes a row, wherever it stands in the sentence ("Crestor 20 mg daily, hydrochlorothiazide 20 mg daily and ibuprofen"). It starts from a known name only, skips a drug the sentence says was stopped, held, or caused an allergy, and does not borrow the frequency of the next item in the list. A dose spelled out in words on a written page is still left alone.
- **Frequency wordings** now read: `QW`, `1/week`, `every 2 weeks`, `every 14 days`, `every other day`, `biw`, `monthly`, `every 1 day`, `q.4-6h.`, and the European `1-0-0` (one in the morning, none at noon, none at night). A range such as `2-3 times a day` used to be read as three times a day. It is now kept as a range (`2 to 3 times daily`). `mg/day` is still not read as once a day, because it gives a daily total, not how often.
- **Dose wordings** now read: a microgram sign that arrives damaged (`20?g` is 20 mcg), a strength written straight after its volume (`0.64ml 6mg` is 6 mg), and two-drug strengths (`250 per 50 microgram` is 250/50 mcg).
- **A page scanned at an angle is turned before it is read.** Only a page the print reader is unsure of is tried: its lines are found, it is read level and level upside down, and the turn is kept only if it reads much surer. The highlight boxes are placed back on the page as it was scanned. An ordinary scan is read once, as before. A crumpled photo in poor light (the mixed set) is still mostly lost.
- **The drug list** gained 334 specialty drugs and 246 brand names: biologics, cancer drugs, rare-disease drugs, a few vaccines. The names and the brand-to-generic pairs are the FDA's own, taken from the study part of its file, not written from memory. No pharmacist has reviewed them.
- **Names ending in how the tablet releases** (`Metformin ER 500 mg`, `Bupropion (XL) 150 mg`) got no row. They do now. The row keeps the name as written, and the dose, class and opioid rules treat it as the plain drug. Product lines that still get no row have a digit or a percent sign in the name.

Two sets were added after those fixes. The opioid set showed three gaps, which are now closed, tuned on its study part only:

- **Combination opioid lines.** `HYDROCODONE-ACETAMINOPHEN 5-325 MG` and `NORCO 10-325 MG` give a row with the dose `5/325 mg`. The hyphen is read as two strengths only when the name has as many ingredients as there are numbers, so `Lorazepam 1-2 mg` is still a range and still gets no row. The opioid total uses the opioid's own strength wherever it stands: 60 mg for `ACETAMINOPHEN-CODEINE 300-60 MG`. Before, it took the first number. Brands such as Norco, Percocet and Suboxone are now known by what is in them.
- **`5 times daily` and `6 times daily`** are read, and so are hours written as a word (`every six hours`).
- **A range is counted at the most it allows** for the opioid total: `every 4 to 6 hours` is six doses a day and `2 to 3 times daily` is three. The working shown beside the total says so. This is how the CDC's own decision-support rules and the authors of the opioid set count.

- **Tablets per dose** (`take 2 tablets`, `1-2 tablets`, `one and a half tablets`) are read by `src/medextract/perdose.py` and multiplied into the opioid total. Against the authors' own count on the held-back part of the opioid set (54,391 instructions with a count), ours is the same on 99.3%, unclear because the words give two counts on 0.4%, different on under 0.1% and not read on 0.2%.

Still open: an instruction that gives two frequencies is counted at the higher one, and one that gives two tablet counts is counted as one tablet a dose with a note.

What keeps it honest:

- These are not accuracy numbers for a case file. The FDA and Medicare files were not made to test a reader, so a disagreement is a lead to look at, not always our mistake. The two commonest disagreements with the FDA are its own coding habits and are counted apart.
- "Was" is the first run, on the reader before any of these fixes. The fixes were tuned on the study parts and the numbers are from the parts held back. Two sets have no held-back part: the typed reports, whose measure is close to the very rule that was added, so its 94.5% says the rule works as written and little more, and Medicare's list, whose commonest missing names went straight into the drug list.
- Our own packets did not move: the eval gate showed the same checks right before and after, none broken.
- No set is committed. `python -m medextract stress --fetch` downloads them (about 255 MB; the Synthea patients are made with the generator and placed by hand) into `data/benchmarks/stress/`, which git ignores. The two sets that come as Parquet files need `pip install -e ".[stress]"`. Without a set on the machine its last result is carried forward with its date. `--only faers,scans` runs some again and keeps the rest.
- The FDA reports are real events with identities removed. Only counts and wordings seen more than once are kept. The opioid prescriptions are real and de-identified, kept the same way. Only the ClinOCR-Bench documents and the Synthea patients are made up, so only they may be shown on a hosted demo.
- The scan measure is plain: the share of the true words that appear in what was read, in any order.

## Eval gate

The scorecard says how good the reader is. The eval gate stops a pull request that makes it worse. It is a medical version of the owner's `eval-gate` harness: the same paired comparison and statistics, with graders for a medication list and one rule that harness does not have.

On every pull request, `.github/workflows/eval-gate.yml` reads the sample packets twice, once with the change and once with the code on the base branch, grades both on the same labels, posts the difference as a comment, and fails the check when the gate blocks. `make gate` does the same on your machine against `origin/main` (about 30 seconds).

Every labeled medication becomes six yes/no checks: was it found, and are the dose, frequency, start date, prescriber and page right. Each packet adds one more: were any medications reported that are not in the labels. That is 406 checks on the 16 packets. A check that is not right is one of two things, and the gate keeps them apart:

- **Left blank.** The reader found nothing and a person is asked.
- **Wrong.** The reader reported a value that is not the labeled one, a value where the label has none, or a medication that is not there.

The gate blocks when any of these holds. The thresholds are in `config/evalgate.toml`.

| Rule | Setting | Why |
| --- | --- | --- |
| Share of checks right is below the floor | 85% | A fixed bar that does not depend on history |
| The share fell by more than the allowed drop | 2 points | About six checks. A real loss this small rarely reaches significance |
| It fell by less, and the exact McNemar test gives p below alpha | 0.05 | Six checks broken with none fixed is the first count that trips it |
| A dose, a frequency or a made-up medication is newly wrong | none allowed | Fixing ten rows does not pay for one new wrong dose |

The last rule is the medical one. A dose that goes from right to blank costs a reviewer a minute and only counts toward the drop. A dose that goes from right, or blank, to a different number blocks on its own. A newly wrong start date, prescriber or page is listed as a note and counts toward the drop.

Today the offline reader gets 292 of the 317 checks right (92.1%, 95% interval 88.6% to 94.6%): 22 left blank, 3 wrong (one prescriber, and made-up medications in two packets). A trial change that read every "twice daily" as "once daily" was blocked with six frequencies newly wrong, and `tests/test_evalgate.py` repeats that trial through the same script the workflow runs.

What keeps the gate honest:

- **The policy is read from the base branch**, so a pull request cannot loosen the threshold it is judged by. Changing a threshold is its own pull request.
- **Both runs read the same packets and are graded on the same labels**, the pull request's. A new packet or a corrected label never looks like a change in the reader.
- **The labels must already be in the reader's standard wording.** The grader normalizes labels with the same code as the reader, so a normalizer bug would bend both sides alike. A label that changes when normalized stops the gate with an error.

Limits. The grading code itself comes from the pull request, so a change to `evalgate.py` or `evalscore.py` needs a person's eye. The gate covers our own synthetic packets only: the open data in the scorecard is not on the CI machine, so a loss that shows only there is not caught yet. 317 checks support "it got worse", not "it got one point better".

## Review record

Every case has one document that can be handed to someone who was not in the room. **Download the record (PDF)** is on the adjuster and clinical reviewer screens, with a spreadsheet version beside it.

![Review record: what still needed a person, then every value with what the software read, the final value, who decided and the page](docs/review-record.png)

It holds:

- **What still needed a person** when the record was made: open rule flags, medication history checks, packet check findings, and opioid orders left out of the daily total, each with its pages. A packet or opioid finding a reviewer checked leaves this list and appears in the decision log with their name.
- **Every value** with the page and source line it was read from, what the software first read beside the final value, and how it stands: confirmed, corrected, marked wrong, flagged and not yet reviewed, or as read with no flag. A decision carries the person's name and the time.
- **The full decision log**, oldest first. A decision that was later undone no longer stands, but it stays in the log. So does a review that was started over.
- **Two fingerprints** (SHA-256): one of the software's own reading, which a person's decisions never change, and one of the record. If either document is altered afterwards, its fingerprint no longer matches.

`src/medextract/record.py` builds it from the machine extraction, the reviewer's working copy and the append-only audit log. Nothing is rewritten. The endpoints are `/api/cases/<case>/record.pdf`, `.csv` and `.json`. Each download needs a sign-in, is written to the access log with the person's name, and is never cached. A value that starts like a spreadsheet formula is neutralized in the CSV.

What it is not: a signature or a legal certification. The fingerprints show that a file changed, not who changed it, and the names come from the demo sign-in. A medication history check that a reviewer confirmed leaves the list of open items and appears in the decision log with their name. An unsettled one stays listed as open.

## Order details

The five extracted fields say what the drug is and how it is taken. `src/medextract/orderdetails.py` reads what else the order's own line says, and the clinical reviewer screen shows it on the medication under **Also on the line**, with the page to open.

| It reads | Examples it recognises |
| --- | --- |
| Route | by mouth, PO, subcutaneous, IM, IV, inhaled, puffs, SL, topical, patch, eye and ear wording, PR, PV |
| Form | tablet, capsule, solution, suspension, patch, inhaler, cream, ointment, drops, injection |
| Quantity | `#30`, `Qty 90`, `Disp: 90 tablets` |
| Refills | `Refills: 3`, `RF 2`, `2 refills`, `no refills` |
| Days supply | `30 day supply`, `Days supply: 90` |
| NDC | `NDC 0093-7146-56`, or a number laid out like one |

What keeps it honest:

- **Nothing is guessed.** A line that does not state a route has no route. Most tablets are taken by mouth, and the tool still does not assume it.
- **A detail on its own line goes to the order directly above it**, and the screen says "(line below)". On a prescription with two drugs and one "Refills: 3" line, only the drug right above gets it. That may not be what the writer meant, which is why it is labelled.
- **Abbreviations count only as written.** `PR` is a route, `Pr` at the start of a name is not. A page counter such as `#2 of 3` is not a quantity, and a phone number is not an NDC.
- **They are not reviewed values.** There is no confirm step, a missing one is never flagged, they are not scored by the eval, and neither hand-off list sends them. They are worked out from the saved extraction when a case is opened, so nothing stored and no schema changed. Extraction also writes them to `outputs/<case>/order_details.json`.

Limits. This is pattern matching on one line. An NDC is recognised by its layout only and is not looked up. Quantity units are kept as written. A route written in a sentence elsewhere on the page is not carried to the order.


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

## Home, and who a packet connects

After sign-in the first screen is Home. Its top half is that person's own work, and it differs by what the person may do:

| Signed in as | First tile | Then |
| --- | --- | --- |
| Adjuster | Requests waiting for a decision | Rule flags, sent to clinical review, evidence ready |
| Clinical reviewer | Packets an adjuster sent for review | Values the checks flagged, ready to confirm, finished |
| Admin | Packets still being worked on | Values flagged, not read yet, finished, and the access log |

![Home for a clinical reviewer](docs/review-home.png)

Home leads with numbers. Each tile is a count, a label of a few words and a thin bar showing its share of all packets, with the longer explanation on hover. Under the tiles, the chosen tile's packets are shown twice side by side: a bar chart of the packets with the most waiting (flagged values in sand, values nobody has decided in gray, the total at the end of each bar; an adjuster's chart counts rule flags), and a table with the patient, doctor, insurer and what the packet waits on. A click on a bar or on a patient's name opens the packet. The table holds everything the chart does, so nobody depends on the chart or on color. The chart is drawn with Recharts. Screens use neutral gray surfaces with rosewood as the one accent, sand, mint and red are kept for status, and numbers line up in columns (`tabular-nums`). Warnings, reasons, failure messages and button names keep their full wording on purpose.

The bottom half lists every packet three ways: by **patient** (date of birth, record number, their doctors, their insurer, their packets), by **doctor** (their patients and orders) and by **insurance** (claim numbers, patients, how much of each hand-off is ready). A packet opens only when someone chooses it, so the access log records what a person asked to see.

Inside a packet, four cards run across the top, above all three columns: the **patient** (name, date of birth, record number, **Change name** and **Copy link to this packet**), the **doctors** who wrote the orders, the **insurance** with the claim number, and what is ready **to send** (one sentence when the insurance and the pharmacy wait on the same medications, one each when they differ). The cards stay put while the columns scroll, and each written name opens the page it was read from. They take about 160 px on a laptop, so the document page starts at about 265 px on a 1280x720 screen. While the patient's name needs a person, its choices open inside the patient card, which then takes the whole row. The packet's own title is a small label beside the page count, and the tabs that switch between the adjuster, clinical and insurance screens sit at the top of the column they switch.

**The top bar** is the same on every screen: Home, **All packets**, the search box, **+ New record** and the account menu. Opening a packet from anywhere opens its patient's view: **the left panel** lists all of that patient's packets, by title, with one line on what each waits for, the chosen one is marked **Open now** and fills the main area, and the others are one click away. A packet that names nobody stands alone and says so.

**Every packet has its own address**, for example `https://…/#/packet/packet-0a1b2c3d4e5f`, so a nurse can send a doctor straight to it. **Copy link to this packet** copies it, and the browser's Back button returns to the screen before. The address holds the packet's neutral number and nothing else: no patient name, no search words, no text from a document. It sits after the `#`, which browsers do not send to the server, so it is in no server log. Opening a link still needs a sign-in, the server still decides whether that role may see the packet, and a link that cannot be opened says so in plain words. After a sign-out the address goes back to Home, so the next person at that screen does not start on someone else's packet. The sample packets keep their old ids, which carry a made-up surname. Packets added through the screen get neutral numbers.

![The four cards above a packet, the top bar and the patient's own packets on the left](docs/review-connections.png)

`src/medextract/people.py` reads these connections from the packet. Nothing is inferred: a packet that names no patient or no insurer says so on the screen. A doctor is matched across packets by written name. A patient has a record in the patient index (see "One record per patient" below), and packets are grouped by that record, not by the name each one wrote.

### The patient's name

`src/medextract/patientname.py` finds the patient's name on every page:

| Where the name is | Example | Read as |
| --- | --- | --- |
| A labeled line | `Patient: Dana Moreno`, `Pt: Reyes, Marisol`, `Claimant: ...`, `Member: ...` | Dana Moreno, Marisol Reyes |
| A form in capitals, with more on the line | `PATIENT: REYES, MARISOL A.   DOB: 3/4/1961` | Marisol A Reyes |
| A label in the middle of a line or in a table | `DOB: 03/04/1961    Patient Name: Marisol Reyes    MRN: 4411` | Marisol Reyes |
| A label with the name on the line below | `Patient Name` then `REYES, MARISOL` | Marisol Reyes |
| A letter | `RE: Mr. Colin O'Bara` | Colin O'Bara |
| The title of a record summary | `Patient Record: Abbie917 Adams676` | Abbie Adams |
| A scan that misread the label | `Pat1ent: Marisol Reyes`, `Pt: Colin Abara 2/3/2025` | Marisol Reyes, Colin Abara |

Words after a label that are not a name are left alone ("Patient: tolerating well", "Name: Lisinopril", "RE: Prior authorization request"). When a packet names its patient on several pages, the name on the most pages wins, and a typed page counts for more than a scan.

A name is marked **unclear** when it was read with characters that are not letters, is one word only, is spelled a second way in the same packet, or is close to (but not the same as) a patient on another packet. Close means it looks or sounds alike with the spaces taken out, so "Colinobara" meets "Colin Abara" and "Marisol Ray" meets "Marisol Reyes". Two packets with different dates of birth or record numbers are never offered as the same person, and a packet with the same record number under another name always is.

For an unclear name, a clinical reviewer or doctor sees the reasons and the choices directly under the patient's name at the top of the packet: the name as read, other spellings in the packet, and close patients from other packets, each one click, plus a box to type the name. Nothing is chosen for them. The chosen name is used everywhere the patient appears: the packet list and Home (the packet moves to that patient's group), the patient bar, the adjuster's request details, the pharmacy hand-off and the review record. The choice is signed in the change log with what the software had read, and **Undo name choice** returns to the name as read. A clear name can be corrected the same way with **Change name**, and a packet that names nobody can be given a name. When other packets were read with the same unclear name, one tick box gives them the same name, each with its own log entry. Adjusters and admins see the name and its state but cannot change it.

### One record per patient

Every patient has one record in a patient index, with its own id, and every packet points at a record. Home, the packet list, the side panel of a packet ("All packets for this patient"), search and "Who sees which patient" all group by that record. `src/medextract/patientindex.py` holds it.

A packet finds its record the first time it is listed, and again when a person corrects its name:

- The same name joins the record unless something rules it out. A different date of birth rules it out. So does a different record number, unless both give the same date of birth.
- The same record number with a name that looks or sounds close joins the record, so a misread name follows its number. The record remembers that spelling for the next packet.
- If two records fit equally well, or none does, the packet gets a record of its own. Nothing is guessed.
- A packet with no readable name has no record until a person puts it in one.

On a packet, the **Patient record** box in the side panel shows what a person can do. A nurse, a doctor or an admin can do these; an adjuster cannot.

- **Same person, merge**: when another record may be the same person (a close name, the same record number, or the same name with a different number), it is listed first with what is known about it. The box says what the merge will do before it is done: how many packets become one patient, and that anyone assigned to either record will see all of them.
- **Different people**: the two records are noted as different and are not offered again.
- **This packet is another patient**: the packet moves out to a record of its own, with the same people assigned.
- **Find a record to merge**: search by name, date of birth or record number. A packet with no name is put in a record the same way.
- **Undo** on each of these. An undo is refused, with the reason, when a newer change would be lost.

A packet a person placed stays where they put it: a later name correction does not move it. Each merge, move, answer and undo is a signed entry in the change log of every packet it touched (up to 25 for one merge). A person only sees, searches and merges records assigned to them (`POST /api/cases/{id}/patient-record`, `POST /api/patient-records/find`; the search is in the body).

Packets from before the index need no step: the server gives each its record the first time the list is asked for, in one write. `python -m medextract patients` says beforehand how the packets on file fall into records, and changes nothing. With 2,250 packets the first pass took 0.04 seconds and the index is about 500 kB. `tests/test_patient_index.py` covers the matching, each change with its undo, the signed entries, and the carry-over of assignments.


The round button with the person's initials, beside the product name, is the account menu on every screen. It shows who is signed in and has four items: **My profile**, **Change password**, **Recovery codes** and **Sign out**. The profile page shows the person's name, role and sign-in name, their work counts, what their role can and cannot do in plain words, and how long the session may sit idle.

On a desktop the three columns (packets, page, values) each scroll on their own. On a tablet or phone they stack into one page.

## Three screens

There is one screen for the adjuster, one for the nurse or physician reviewer (a doctor also gets "My prescriptions" on Home, described below), and one that splits a case into what goes to the insurance and what goes to the pharmacy. The screen follows the role at sign-in, and the tabs at the top of the right-hand column switch between them. What a role may change is enforced by the server, so an adjuster who opens the clinical screen still cannot edit a value. A packet always opens on its first page with nothing highlighted. Clicking a value turns to the page it was read from and highlights it there, and a packet opened from one prescription in "My prescriptions" turns to that prescription.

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

![Insurance and pharmacy screen: two lists for one case, each with what is ready to send and what is held back](docs/review-handoff.png)

A case usually goes to two places that need different things. The **Insurance and pharmacy** tab shows both lists side by side for the open case, so nobody has to pick the right fields out by hand.

| | Insurance | Pharmacy |
|---|---|---|
| Used for | A claim or prior authorization | Filling the order |
| Request details | Patient, record number, date of birth, diagnosis, requesting provider, request date | Patient and date of birth |
| For each medication | Name, dose, frequency, start date, prescriber, and the source page | Name, dose, frequency, prescriber |
| Rule flags | All of them | Dose limits, duplicates and interactions. Coverage rules such as step therapy are left out |

- **Nothing half-checked goes out.** A medication is ready for a recipient only when every value that recipient needs is settled. Otherwise it is listed under **Held back until checked** with the reason, and one click shows it on the page. A missing start date holds a medication back from the insurance but not from the pharmacy, which does not get start dates.
- **It follows the review.** The lists are built from the working copy of the case, so a reviewer's correction moves a medication from held back to ready at once. A start date a reviewer marked as not in the document goes to the insurance blank. A name, dose, frequency or prescriber that is missing keeps the medication held back. A medication marked wrong is sent to nobody.
- **Download or copy.** Each list has a CSV download with only that recipient's columns (`GET /api/cases/{case_id}/handoff/insurance.csv` or `pharmacy.csv`) and a **Copy as text** button. Both contain only the ready medications. A download or a copy is written to the access log with the user and the recipient, and the copy is only made once its log entry is saved. The screen then says what was taken and when. Cells that start like a spreadsheet formula are defused.
- **Nothing is transmitted unless the owner turns sending on.** Out of the box the tool connects to nobody, and the screen says so. See [Sending outward](#sending-outward) below. The same data is in `handoff` on `GET /api/cases/{case_id}`.

Which field goes to whom is set in one table, `RECIPIENTS` in `src/medextract/handoff.py`. It is this demo's reading of the two workflows, not a payer's or a pharmacy's specification.

### Sending outward

![Sending outward: the pharmacy list marked sent with who sent it and when, and the records system below it](docs/review-sending.png)

The step after the hand-off lists: sending a list to a records system, a pharmacy or an insurer in a format other systems accept. **It is off by default.** A recipient can be sent to only after its address is set in the server's settings:

| Recipient | Setting | What goes | Who may send |
|---|---|---|---|
| Records system | `MEDEXTRACT_SEND_RECORDS_URL` | The patient and every settled medication with its start date and source page (FHIR `MedicationStatement`) | Clinical reviewer, doctor |
| Pharmacy | `MEDEXTRACT_SEND_PHARMACY_URL` | The pharmacy list above (FHIR `MedicationRequest`) | Doctor |
| Insurance | `MEDEXTRACT_SEND_INSURANCE_URL` | The insurance list above, plus each prepared prior authorization request (FHIR `Claim`, `use: preauthorization`) | Adjuster, clinical reviewer, doctor |

Each has an optional `..._TOKEN` (sent as a bearer token). An address must start with `https://`; `http://` is accepted only for this machine.

- **Only what is ready goes.** The same rule as the lists: a medication held back on the screen is not in the message, and the question before sending says how many stay behind. An order a doctor wrote in the app goes like any other medication, marked as an original order. A prior authorization request goes only while it is current.
- **It asks first.** Send opens one question naming the patient, the count and the destination ("Send 5 medications for Morgan Hale to the pharmacy at …?") with **Send now** and **Do not send**. Sending cannot be taken back.
- **A send log with retry.** Each recipient shows where it stands: nothing sent yet, sent (by whom, when), changed since it was sent, or **Not sent** with the other side's answer and a **Try sending again** button. A press tries twice. The **Send log** at the foot of the screen lists every message.
- **Signed.** Every try, delivered or not, is a signed entry in the case's change log (`send`, `send_failed`) and a line in the access log. The message and the token are stored nowhere else.
- **No second copy.** Every resource carries an identifier made from the packet and the medication and is written with a conditional update. Sending twice changes nothing at the other end, and a corrected value replaces the old one.
- **Test data only.** Every resource is tagged `HTEST`. The hosted demo has no address set and sends nothing.

The format is a FHIR R4 transaction bundle. `scripts/test_receiver.py` is a stand-in receiver for trying it on one machine: `python scripts/test_receiver.py --port 8765 --fail-first 2`, then start the app with `MEDEXTRACT_SEND_RECORDS_URL=http://127.0.0.1:8765/fhir`. Over the API: `POST /api/cases/{case_id}/send/{records|pharmacy|insurance}` and `POST /api/cases/{case_id}/sends/{send_id}/retry`; the state is in `outbound` on `GET /api/cases/{case_id}`.

**This proves the path, not a partnership.** No real records system, pharmacy or insurer is connected. Real pharmacies take prescriptions as NCPDP SCRIPT through a certified network, not as FHIR; medications go as written text without drug codes; a failed message waits for a person; and nothing sent is withdrawn if a medication is removed later. `tests/test_outbound.py` covers off by default, the address rules, a delivered send with its signed entry, no second copy, the retry, a wrong token and a dead address, who may send to whom, held-back medications, every sample packet's message, and a prior authorization request going with the insurance list.

### Clinical reviewer screen

The UI is a Vite + React + TypeScript frontend and a FastAPI backend. The page image sits next to the extracted fields. A citation scrolls the page into view and draws a highlight. On a typed page the highlight comes from the PDF text layer. On a scanned page it comes from the word boxes saved at extract time.

Decisions are stored in `data/review/` (gitignored) and appended to an audit log, shown as the change history: reviewer, time, medication, field, old value, new value. The original `extraction.json` is not overwritten. The reviewer name is the signed-in account. A request cannot supply a different one.

#### Signed change log

Every entry of that log is signed when it is written: each confirmation, change, "marked wrong", undo, settled check, routing step and "start over". The signature covers who did it (the account, the printed name and the role they were signed in under), when, what they did, and the value before and after. It is also tied to the entry before it on the same case.

- **Quick view.** A **Change log** button near the top of the clinical and adjuster screens opens the whole signed log over the page: what was done, by whom, under which role, when, and a short signature code with a check mark. It can be narrowed to one person. The button turns red if any signature fails.
- **Under each value.** A value someone has decided on shows one line, for example "Changed by Noor Nurse, Clinical reviewer, Dec 17, 4:02 PM · ✓ Signed 18BE-1BA0-6CBB". Opening the line lists every entry for that value, including undone ones.
- **In the review record.** The PDF and JSON record list each entry with the signer, role and signature code, and say how many signatures checked out when the record was made.
- **Checking.** `python -m medextract verify-signatures` (optionally `--case <id>`) checks every entry and exits with an error if one fails. An entry that was edited after signing fails its own signature. An entry removed from, or inserted into, the middle of a case's log shows on the entry after it.

What the signature is and is not. It is a keyed hash (HMAC-SHA256) made by the server, with a key derived from the data key file (`MEDEXTRACT_DATA_KEY_FILE`, as in the Docker stack) or, without one, from `MEDEXTRACT_SECRET` or `MEDEXTRACT_SECRET_FILE`. It shows that the server recorded the entry for the signed-in account and that nobody edited it since. It is not a key held by the person and the person is not asked for their password again at each change, so it is not by itself an electronic signature in the 21 CFR Part 11 sense. Someone holding both the server's key and write access to the log could forge an entry. Removing the newest entries of a case leaves no trace in the file log (the database log in the Docker stack has its own chain, checked by `verify-log`). With neither, the local demo keeps the key in `data/review/signing.key`, beside the log it protects. Adding a new data key keeps old signatures checkable, because old keys stay in the key file. If the secret is changed, or the oldest data key is removed, older entries are reported as "signed with a different key", not as altered. Entries written before this feature have no signature and are shown as "Not signed". The code is in `src/medextract/signing.py`, with tests in `tests/test_signatures.py` and `frontend/src/lib/changelog.test.ts`.

Each value carries two separate statuses:

- `validation_status` is the machine's verdict, `accepted` or `needs_review`, with the reason shown under the value ("start date not found"). A reviewer never changes it.
- `review_required` means the value is still waiting for a person. Confirming it, changing it, or marking it wrong clears the flag (`approve`, `edit`, and `reject` in the API). Marking a value wrong counts as a decision: the value stays in the record, marked rejected. Undo brings the flag back.

When the adjuster has sent a case to clinical review, the note they wrote shows at the top of this screen.

### Built for people who are not technical

The screen is written for claims adjusters and nurse or physician reviewers. Each common task takes one click.

| Task | Clicks |
|---|---|
| See where a value came from | 1, on the value or the medication |
| Correct a value | 1 on **Change**, type, press Enter (Esc cancels). While typing, the screen says what the value will be saved as ("Will be saved as Mar 4, 2024"), from the same code the save uses (`POST /api/normalize`) |
| Fill in a value the extractor could not find | 1 on **Type it in**, type, press Enter |
| Say a missing value really is not in the document | 1 on **Not in the document** |
| Confirm one medication | 1 on **Confirm** |
| Confirm a whole packet and move to the next one | 1 on **Confirm all and open the next packet** |
| Take back a decision | 1 on **Undo** |

How it is laid out:

- **What needs a person comes first.** The packet list puts packets with flagged values or rule flags at the top and finished ones at the bottom, with a check mark. Inside a packet, the flagged medications sit directly under the headline, open, with their flagged values first. Clean medications are one line each, with **Show details** for the five values. The background sections (packet check, medication rules, opioid safety, medication history) come after the medications. Each one folds to its heading, starts open only when something in it is waiting for a person, and has a button under the headline that jumps to it. The doctor's sign-off follows them, after the values and warnings it covers, with its own jump button.
- **One way of counting.** The headline and the packet list both give the number of medications with a flagged value and the number of flagged values: "1 medication needs attention, 2 values to check" in the packet and "1 to review (2 values)" in the list. `GET /api/cases` reports them as `needs_review` and `flagged_values`.
- **Nothing listed twice.** The panel at the side of a packet lists only that patient's packets: the title and one short line on what it waits for ("1 to review (2 values)", "Ready to confirm", "✓ Finished"). Every other packet is on Home and under **All packets**. The medication and rule counts are on Home and on the packet. A Home row names the insurer only when the packet does, so the packets that name one stand out. Labels that only say how a practice packet was made (messy layout, held out, several visits, repeated pages) are not shown. **Handwritten**, **Voice note** and **Inbox** stay, because they tell the reviewer how the packet arrived.
- **Values that need nobody share one line.** Inside an open medication, a flagged value keeps its own row with its reason, its page and its buttons, and so does a value someone has already decided on or one that was not found. The values with no issue fold into one line ("Dose 10 mg, Frequency at bedtime, Start date Mar 10, 2025, Prescriber Dr. Priya Nair"), each still one click from its place on the page, with the page they were read from shown once. **Change a value** opens them into rows with Change and Mark wrong, and **Fold values back** closes them. On the sample back-injury packet the first flagged card went from 792 px and 25 buttons to 492 px and 15. Nothing more is confirmed in one click than before: the card's confirm button still names the values it covers.
- **A settled medication folds.** When a packet is opened, only a medication with a flagged value still waiting starts open. One whose flagged value a person has already settled is one line, where it used to reopen with a row for every confirmed value.
- **A warning shows where the medication is.** The clinical screen used to be organized by which check found something: medications, then medication rules, then opioid and sedative safety, then medication history. One fact about one drug landed in several of them. Now a warning about one medication sits on that medication's card: a rule flag that names only it, an opioid order the total left out, and the drug's dated steps across the packet (started, raised, lowered, stopped) with whatever needs checking on them. A drug with two orders on file gets one history, on its first card. A warning about two or more medications, or about the packet as a whole (an opioid with a sedative, opioid use past the mark, the daily total), shows once on a card headed **About more than one medication**, after the medications with a flagged value. Where a written rule and an opioid check say the same thing, only the check is shown, because it is the one a person can answer. The buttons are the same ones as before and save through the same keys, so a warning checked or cleared on a card is checked or cleared in the full sections too. Those sections (written rules, opioid arithmetic, whole history) stay below as the full detail, folded, and open by themselves only for a check that has no card to sit on. A medication whose values are fine but which has a warning waiting is marked **Warning to check**, not "No issues found", and the headline counts the warnings still waiting. The code is in `frontend/src/lib/warnings.ts` and `frontend/src/components/Warnings.tsx`.
- **Buttons say what they cover.** On a flagged medication the confirm button names the values it confirms, for example **Confirm medication, dose and frequency**. The strip under the patient's name says "3 of 4 medications ready · 1 held for review", and when the doctors' orders add up to fewer medications than the packet lists, it says how many have no prescriber written.
- **Finding a packet.** The search box in the top bar matches the patient's name, the packet's title and the record number. Typing in it opens **All packets** in the main area with the matches. Four buttons there show all packets, the ones that need attention, the ones ready to confirm, or the finished ones, each with its count. **All** lists every packet. A line says how many of the whole are showing and offers **Show all packets** in one click. Long lists are drawn fifty rows at a time with **Show 50 more packets**, on Home too, so the screens open at once with thousands of packets.
- **Home does not change under you.** A doctor's Home opens on **Your orders** from the first moment and keeps the chart of the packets with the most waiting below them. It used to open on the chart and swap to the orders when they arrived, so the bars appeared and then went away. A packet that fails to open no longer blanks the counts on Home.
- **Moving around the pages.** The page viewer has a button for each page (a long packet shows the first, the last and the pages around the current one), and zoom in, zoom out and **Fit** for small text.
- **Keyboard.** `[` and `]` or the arrow keys turn pages, `J` and `K` move to the next and previous medication, and `?` lists the shortcuts. They are ignored while typing in a box. No shortcut confirms or changes a value.
- **Explanations where a word is short.** The status on a medication, the level on a rule flag, "Not reviewed" on an order detail and the initials button each explain themselves on hover or keyboard focus.
- **One practice-data notice.** A slim bar across the top of every screen says the data is made up and the tool is not a medical device. The pages themselves keep their SYNTHETIC stamp.
- **Roles.** Only an account that may review sees the buttons that change values. Other roles get the same layout, read-only. Bulk confirm and undo go through the decisions endpoint one value at a time, so its role check covers them.
- **A flagged value always gets its own decision.** The one-click confirm buttons skip flagged values, and the packet-level button only appears once none are left.
- **A packet is finished** when every value has been confirmed, changed, or marked wrong. `GET /api/cases` reports the count still waiting as `unconfirmed`.
- **Undo** puts a value back to what the extractor produced, flag included. It is a decision action (`undo`) on the same endpoint as the others, and it is written to the change history.
- **Start over** asks before it erases the corrections on a packet. The history is kept. The button is outlined in red and sits with the change log, away from the downloads.
- **Look-alike drug names in tall man letters.** predniSONE and prednisoLONE, hydrALAZINE and hydrOXYzine are written with the differing letters in capitals, wherever a drug name is shown and in the copied hand-off text. The names come only from the FDA Name Differentiation Project list and the ISMP list (`frontend/src/lib/tallMan.ts`), never from memory.
- **Text rules that a test checks.** No text below 14px, no letter case changed by the stylesheet, no text cut off with an ellipsis, and white text only on a color with at least 6:1 contrast (`frontend/src/styles.test.ts`, from `docs/DESIGN_GUIDELINES.md`).
- **Plain words.** A medication shows **Needs your attention**, **No issues found**, or **Confirmed**. Dates read as "Aug 14, 2019" and can be typed in any common format. The history reads as sentences in the reviewer's local time.
- **Cost is out of the way.** The estimated processing cost sits in a closed panel at the very end of the column. Open it for the model and token counts.

![Melatonin listed first and flagged for a missing date and prescriber, after a dose correction](docs/review-audit.png)

On a phone or tablet the layout is one column, in the order patient, values, page. The top bar wraps to two rows: Home, All packets and the account menu, then the search box and **+ New record**. Inside a packet all of the patient's packets are listed under the cards, with the open one marked **Open now**. Only a list of more than five folds behind one **This patient's packets** button. The patient's name and date of birth stay pinned at the top and are not repeated under it, the doctors, insurer and what is ready to send follow, then the screen tabs and the medications, and the page comes after them. On a 390 px wide phone the first medication card starts at about 670 px, where it started at about 2,200 px before, so it is on the first screen. Tapping a value scrolls down to the page and **Back to the medications** returns to the card. The buttons that jump to the detail sections sit with those sections, below the medications. Buttons grow to finger size, and each value's label sits above it. Tapping a value scrolls up to the page, and **Back to the medications** returns you to where you were. Typing a correction keeps the box on screen. Nothing scrolls sideways down to a 320px-wide screen.

The colors come from a six-color palette: rosewood `#A36361`, dusty rose `#D3A29D`, peach `#E8B298`, sand `#EECC8C`, mint `#BDD1C5` and sage `#9EABA2`. Rosewood carries every action, because it is the only one dark enough for white text. Sage is the packet list, sand marks what needs attention, and mint marks what is confirmed. Text uses darker shades of the same hues, each at 4.5:1 contrast or better. A clearer red is kept for errors and "Marked wrong" so they are not mistaken for a normal button.

![Narrow layout with the cited page in view](docs/review-mobile.png)

### Doctor's sign-off, warnings and own prescriptions

A nurse or other reviewer checks each value against the page. Three calls are kept for the physician, signed in with the `doctor` role (the demo account is Dr. Luis Ortega, who is the prescriber on two of the sample packets):

- **Sign-off.** The doctor gives the final approval of the medication list, with an optional note. It is refused while a flagged value still waits for review. It is recorded in the change history and the review record with the doctor's name, the number of medications, and anything left open (warnings not cleared, values no reviewer confirmed). If a value is changed afterwards, the screen says the list needs signing again. Any doctor can withdraw a sign-off.
- **Clearing a warning.** A reviewer can record "I checked this against the page" on a medication history or opioid warning. Only a doctor can clear one, and must type a reason, which is kept in the change history. A reviewer cannot undo or overwrite a doctor's clearance. Only a doctor can put the warning back. Packet check findings stay with the reviewer.
- **My prescriptions.** On a doctor's Home, the first tile ("Your orders") lists every medication on any packet that names them as prescriber, grouped under the patient each order is for, with the packet's title beneath the name. The list is not shown inside a packet, so one patient's bar never sits beside another patient's orders. Clicking an order opens that patient's packet on the order's page. The doctor answers "Yes, I wrote this" or disputes it with a reason. A dispute shows on the medication for everyone and is listed in the review record under what still needed a person. The answer is tied to the order as it reads: if the name, dose, frequency, start date or prescriber is corrected later, the order is open again. A doctor cannot answer for another doctor's order.

![The doctor's own prescriptions, one confirmed and one disputed](docs/review-doctor.png)

An account matches a prescriber by name. `prescriber_names` in the users file lists how the doctor is written on an order, and without it the account's own name is used. The family name must match, and the given name or its initial when the page has one. A page that gives only a family name still matches and says so, because it could be another doctor with that name.

Each of these entries is signed like every other change log entry, with the doctor's name, role and time, and the typed reason is part of what is signed.

This is the workflow only. It is not an electronic signature under any regulation, nothing verifies that the person behind the account holds a licence, and the case list does not yet show which packets are signed off. `src/medextract/physician.py` has the logic and `tests/test_doctor.py` covers it.

### Writing a new order and asking the insurer first

Two things start in the app instead of on a page. Both are on the Clinical reviewer screen.

![An order a doctor wrote in the app, marked as written and not read from a page](docs/review-written-order.png)

**A doctor writes a new medication order.** "Write a new order" asks for the medication, the dose with its unit, how often, and the start date (today unless changed). The doctor who is signed in is the prescriber.

- **Checked before it is saved.** The name is compared with the drug list and its near twins, the dose with the usual range for that name, the packet is searched for the same drug, and every written rule is run on the list as it would read with the new order (dose limits, duplicates, interactions, the opioid rules). Any warning is shown and the order is **not saved yet**. The doctor writes it anyway or changes it. Writing it anyway records the warnings shown in the signed change log.
- **It joins the packet like any other medication.** The rules, opioid arithmetic, medication history, the insurance and pharmacy lists and the review record all include it. A doctor's sign-off given before it was written is out of date.
- **It is marked as written, everywhere.** The card says "Written order" with who wrote it and when, under its own heading after the medications that were read. It cites no page, because there is none.
- **Only a doctor changes or removes it.** A nurse cannot confirm, change or mark wrong a value nobody read. A doctor can change the medication, dose, frequency or start date (the prescriber stays the doctor who wrote it) and can remove the order, which asks first. "Start over" on a packet erases decisions on what was read and keeps written orders.
- `POST /api/cases/{case_id}/orders` (send `confirm: true` to write despite warnings) and `POST /api/cases/{case_id}/orders/cancel`. Logic in `src/medextract/orders.py`.

![A prepared prior authorization request under its medication, with download, copy and take back](docs/review-prior-auth.png)

**A nurse or doctor prepares a prior authorization request.** Open a medication, choose "Prepare prior authorization", and type what the packet cannot say: how urgent it is, why the patient needs the medication, what was tried before, and optionally the diagnosis and quantity (both start from what the packet gives). The patient, date of birth, record number, insurer, claim number, prescriber, requesting provider and the order itself are filled in from the packet, along with the written-rule findings that name the medication and whether a doctor has signed off the list.

- **Nothing is sent unless the owner turns sending on.** With an insurer's address set (see [Sending outward](#sending-outward)), a current request goes with the insurance list when someone presses **Send to the insurance**, and the words on the request say so. Otherwise the request is a one-page PDF to download (`GET /api/cases/{case_id}/prior-auth/{medication_id}.pdf`), text to copy, and a preview on the screen. There is no connection to any insurer. The Insurance and pharmacy screen lists the prepared requests with their downloads.
- **Nothing half-checked.** A request cannot be prepared while a value the insurer needs is waiting for review or missing, the same rule as the insurance list.
- **Tied to the order as it read.** If the medication, dose, frequency, start date or prescriber changes afterwards, the request is out of date: it can no longer be downloaded and the screen asks for it to be prepared again, with what was typed kept.
- **Signed.** Preparing and taking back a request are change log entries with the person's name, role and time. A download is in the access log.
- Anything the packet does not give (often the insurer's name) is said to be missing before the request is prepared and reads "Not on the packet" on it.

This is the workflow on made-up records. It is not e-prescribing and not electronic prior authorization: nothing reaches a pharmacy or an insurer, the request's layout is not any insurer's form, and whether a medication needs prior authorization at all is not looked up. `src/medextract/priorauth.py` has the logic and `tests/test_orders_and_prior_auth.py` covers both.

### Sign-in, roles, and the access log

Every API route except `/api/health` and `/api/login` needs a session.

- **Accounts** are in `config/users.yaml`, each with a scrypt password hash and one role. `python -m medextract hash-password` makes a hash. Point `MEDEXTRACT_USERS` at another file to use your own accounts.
- **A second sign-in step.** An account with a `totp_secret` line also needs the six-digit code from an authenticator app (any app that follows the usual standard, RFC 6238: Google Authenticator, Microsoft Authenticator, 1Password, Authy). The screen asks for the code only after the password is right, and a wrong password never shows whether a code exists. `python -m medextract totp new --user NAME` makes a secret and prints the line for the accounts file and the address to add to the app. A code works once: the same code, or an older one, is refused even inside its half minute. A wrong code is logged and counts toward the five-failure lock. `MEDEXTRACT_REQUIRE_TOTP=1` refuses any account that has no secret. The Docker stack sets it, and gives each first account its own secret, shown once beside the first password by `make stack-passwords`. The committed demo accounts have no code, so the local demo signs in as before.
- **Password rules** apply where a password is made: `hash-password` (add `--user NAME`) refuses fewer than 12 characters, a few repeated characters, the username, and the most common passwords. The stack's first passwords are random. The server cannot check a hash it is handed.
- **Account screen.** The admin's screen lists who can sign in, their role, whether a code is set up, whether the account is turned off, and whether a username is locked right now (`GET /api/accounts`, logged). From it the admin can add an account, make a new password or a new code secret for one, and turn one off or on. A new account always gets a random password and a code secret. Each is shown once on the screen for the admin to pass on, is never written to the log, and the password is kept only as a hash. Resetting or turning off an account ends its open sessions. An admin cannot turn off their own account, and the last admin cannot be turned off. Every change is in the access log with who made it and for whom. Changes are kept with the review data (the encrypted database in the Docker stack, a file under `data/review/` locally) and win over the accounts file, which is never rewritten.
- **Changing your own password.** **Change password** in the header asks for the current password and a new one, which must pass the password rules above and differ from the current one. Each change and each refusal is logged.
- **Managing accounts.** From the same screen the admin can also change an account's role and remove an account for good, and each person can make their own recovery codes.
  - *Changing a role* (`POST /api/accounts/NAME` with `set_role`) takes effect at once and signs the person out. What they already signed keeps the name and role of the moment, because each change log entry carries both inside its signature. A nurse, doctor or adjuster who moves to another of those roles keeps the patients assigned to them. Someone who becomes an admin sees every patient, so their assignments are taken off, and an admin who becomes anything else sees no patient until one is assigned. The screen says which of these will happen before the admin agrees.
  - *Removing an account* (`remove`) deletes its password, its code secret and its recovery codes, signs the person out and takes them off every patient, so the admin can assign those patients to someone else. The username, printed name and role stay on record under "removed accounts", with who removed it and when, and the username is never given to anyone else: the change log names people by it, so every signed entry still points at one person. It cannot be undone. An account from the accounts file can be removed too, and stays removed while the file still lists it. Turning an account off is the choice that can be reversed.
  - *The last admin* cannot be turned off, removed or given another role, and an admin cannot do any of the three to the account they are signed in with. The check and the change are one step, so two admins cannot remove each other at the same moment.
  - *Recovery codes.* A person whose account has a sign-in code opens **Recovery codes** in the account menu, types their password and gets eight codes, shown once (`POST /api/me/recovery-codes`). At sign-in, **No phone? Use a recovery code** takes one in place of the authenticator code. Each works once, a wrong one counts toward the five-failure lock, and the person is told how many are left. They are kept only as slow hashes (scrypt, like passwords). Making a new set, or the admin making a new code secret for a replaced phone, ends the old set. The admin sees how many unused codes each person has, never the codes. Sign-ins with a recovery code are marked in the access log.
  - `tests/test_accounts.py` covers all of this, including a signed change that still checks after its author changed role and was removed.
- **Sessions** are a signed cookie that ends after 15 minutes without activity and after 8 hours whatever happens. `MEDEXTRACT_IDLE_MINUTES` changes the 15. The screen clears and returns to the sign-in form by itself, so a case is not left showing on an unattended computer. Signing out ends the session on the server, so a copy of the cookie stops working. `python -m medextract sessions end --user NAME` (or `--all`) ends open sessions from the server, and a running server notices within five seconds. The cookie is HttpOnly and SameSite=Strict. Point `MEDEXTRACT_SECRET_FILE` at a file holding the signing key (or set `MEDEXTRACT_SECRET`) to keep sessions across a restart, and set `MEDEXTRACT_COOKIE_SECURE=1` when serving over HTTPS. The Docker stack does both. Removing an account from the file ends its session on the next request.
- **Who sees which patient.** A nurse, a doctor or an adjuster sees only the patients an admin assigned to them, and a packet they added themselves. An admin sees every patient, to follow up on anyone's work, and so does an account the admin marked "See all patients" on the account screen (a charge nurse, a medical director). The rule is checked on the server for every request that names a packet: the list of packets is cut down before it is sent, and a packet that is not yours answers 403 for its values, pages, downloads, sign-off and routing, with a "not assigned" line in the access log. A doctor's own prescriptions list only orders on patients assigned to them: a name on an order does not grant access. A close name on someone else's patient is never shown. The admin assigns from "Who sees which patient" on their home screen: search by name, record number or birth date, filter to patients nobody is assigned to, assign one patient or everyone a search finds, and take a person off again (`POST /api/assignments/find`, `POST /api/assignments`; the search is in the body, so a name is in no address). A patient is assigned by their record in the patient index, so packets added later follow, packets a person merges in follow too, and two people who share a name but not a date of birth are assigned separately. Assignments made before the index, by written name, are carried over the first time they are needed: each name becomes the record or records that carry it, so nobody loses a patient. A packet with no readable name is assigned by itself. Each change is in the access log by packet id, never by name. The committed demo sign-ins and the hosted demo's sign-ins are marked as seeing all patients, so the sample packets show; an account made on the account screen sees only what is assigned. `tests/test_assignments.py` covers all of this.
- **Roles** are checked on the server. An adjuster or admin who posts a correction gets a 403, and the screen hides the edit buttons for them. Only an adjuster can route a case. Only a doctor can sign off a medication list, clear a history or opioid warning, or answer for a prescription, and a nurse who tries gets a 403.
- **Failed sign-ins**: five in five minutes locks that username until the window passes. The count is read from the access log, so it holds across server processes and across a restart, and a good sign-in clears it. A wrong password and an unknown username return the same answer.
- **Access log**: `data/review/access.jsonl` (the encrypted database in the Docker stack) records every sign-in and failed sign-in with the network address it came from, every sign-out (and whether it was for no activity), refusal, case opened, page image served, highlight lookup, insurance or pharmacy download, and each time the log itself is read, with the user, role, and time. The text of a highlight lookup is not kept. Behind a proxy, set `MEDEXTRACT_TRUST_FORWARDED=1` so the address is the caller's and not the proxy's. The Docker stack does. Page images are sent with `Cache-Control: no-store`, so each look at a page is a request and a log line. The `admin` role reads the log on screen or from `GET /api/access-log`.

This is access control for a demo. The limitations section lists what it leaves out.

### Under load and bad input

- Review, extraction, and OCR files are written to a temp file and renamed, so a read during a save never sees half a file.
- A damaged line in the audit log is skipped. It does not stop a case from loading.
- Edit values and highlight queries are capped at 500 characters. Longer input gets a 422. A page outside the document gets a 404.
- A failed save shows a message in the review column. A save that returns after you switched cases is ignored.

- The audit log and the access log are read from the end, so opening a case or the access log costs about the same however long the logs get.

With 48 signed-in clients at once mixing page renders, highlight lookups, saves, and reads, 3,024 requests returned no errors at about 190 requests per second, and each view was written to the access log. That is one run on one development container, not a capacity figure.

### Where the time goes

Measured on a 4-core development container with Tesseract 5.3, offline extractor, on the committed packets:

| Step | Time |
| --- | --- |
| Typed packet, 2 to 4 pages | 5 to 25 ms |
| Scanned page | about 0.7 s for one page, about 0.25 s a page when several are read together |
| The nine typed and scanned packets (4 scanned pages) | about 1.6 s |
| A review API request (case, highlight, save) | 3 to 7 ms |
| The case list, 16 packets at the time | about 4 ms. It was about 135 ms, because every request read and re-checked every packet. Each packet's line is now kept until its reading or its review copy changes |
| The case list after a restart, 166 packets | under 0.1 seconds. It was 81 seconds, because nothing was kept across a restart and each packet's page check ran six times. The counts are now also saved beside each reading (`summary.json`, encrypted like it) and worked out again only when the reading, the review copy or the code changes. A new upload's line is worked out as it is added. After a new version of the code the list shows the saved line at once and a background pass refreshes one packet at a time, so the counts in the list can lag the packet's own page by some minutes after an upgrade. The page check runs once per packet. With `MEDEXTRACT_WARM_LIST=1` (set by the hosted demo) the list is made ready in the background at start |
| First render of a page image, then cached | about 90 ms, then 3 ms |

Reading scanned pages is nearly all of the extraction time, and that work happens inside Tesseract and MuPDF, which are compiled C and C++. The Python around them is a few milliseconds a packet. These are single runs on one machine, not a capacity figure.

### Many files at once

Reading a file is the heavy work, and it used to run inside the server that answers the screens. Eight uploads at once on a one-core server made the case list take 3 to 9 seconds and stalled even the smallest request. Now:

- **One reader, one file at a time.** Every upload is stored, then read by a single reader in the order it came. Files sent together wait their turn. They are not all read at once.
- **A separate process for the reader** with `MEDEXTRACT_READER=process` (the hosted demo sets it; the default is a thread in the server). It runs at a lower priority (`MEDEXTRACT_READER_NICE`, 10 by default), so on one core the screens get the processor first. It also works out each new case's line for the case list, so the server does not run the rules for it. If the reader dies on a file, that file is marked not read and a new reader starts. The server stays up. A reader is replaced after 500 files, and it leaves with its server.
- **Nothing is lost on a restart.** The stored files are the queue. See "From the review screen" above.
- **The list never does the reader's work.** A case shows in the list as not read yet until the reader has saved its line. Before, a request for the list in the moment between the reading and the saved line ran every rule on the case too, and with long patient files that held the list for seconds (15 to 30 seconds on the hosted demo at about 1,300 cases).
- **Long records read in seconds.** The check for copied pages compares a line only with lines whose numbers agree. An 86 page made-up patient record took 49 seconds to read and takes 2. With 1,170 made-up insured patients added at about 2 a second on one core, the slowest answer for the case list was 0.24 seconds (it was 13 seconds before).
- **The case list is sent packed** (gzip) to browsers that take it, about a tenth of the size.
- **Memory is given back after each file.** MuPDF's page cache and freed memory used to build up to about 700 MB over a few dozen scans. The reader now holds about 130 MB.

`scripts/load_test.py` (or `make loadtest`) proves it. It starts a server the way the hosted demo runs, held to a number of cores, sends files several at a time, and meanwhile opens the case list, a case, the account and the waiting files every half second. It fails unless every file became a case, no request failed, and 95 in 100 case list loads took under a second. The result goes to `reports/load_test.md`.

One run, 3,000 files (150 of them scans of 7 to 22 MB) sent 8 at a time to a server held to one core, on a development container:

| | Result |
| --- | --- |
| Files that became cases | 3,000 of 3,000, no failed request |
| Storing a file and answering | median 0.3 s, slowest 1.9 s. All 3,000 stored in 139 s |
| Reading them all | 14 minutes, about 215 files a minute |
| Case list while files were being read | median 0.27 s, 95 in 100 under 0.44 s, slowest 0.98 s |
| Opening a case meanwhile | median 0.11 s, slowest 1.1 s |
| Case list afterwards, 3,000 packets | 0.32 s, 63 KB sent |
| Most memory in use, server and reader | about 1,000 MB |

Before these changes, 300 files sent 8 at a time made the case list take a median of 3 s and up to 9 s, and the smallest request up to 2.8 s.

The memory figure is the worst case: a server that had just read the sample packets itself, with 22 MB scans arriving. A server restarted on kept data starts at about 110 MB. On a 1 GB machine a bulk load that includes many large scans is at the edge, and 2 GB gives it room.

What one small server can and cannot do: with one core the screens stay quick however many files are waiting, and the files are read at the pace of one core, roughly 215 of these packets a minute here. Longer documents, and scans (about 0.7 s a page) take proportionally longer. More cores do not read typed files faster with one reader. Reading in several processes at once is the next step if the pace matters, and each reader needs its own core and about 130 to 250 MB. The case list is still one answer with every packet in it: about 0.3 s to build at 3,000 packets. Past roughly 10,000 packets it needs paging on the server, which also means moving the grouping by patient, doctor and insurer from the browser to the server.

## Tests and CI

```bash
make gate      # eval gate: this checkout against origin/main
make rules     # apply the written medication rules
make history   # each drug's history across a case
make test      # pytest
make lint      # ruff
make typecheck # tsc
npm --prefix frontend test
```

`tests/test_clinical_rules.py` covers each rule type, the page evidence on every finding, and the three flags above. `tests/test_inbox_and_layouts.py` covers the folder drop, the new layout rules, and the separately scored sets. `tests/test_patient_name.py` covers the patient's name: each kind of input in the table above, words that are not a name, why a name is unclear, close names on other packets and what rules them out, a correction reaching the list, the hand-off and the review record with a signed log entry, undo, who may choose, and one correction given to packets read the same way. `tests/test_adjuster.py` covers the request details, routing, and who may route. `tests/test_handoff.py` covers which fields each recipient gets, what is held back and why, the two downloads, and the access log line for a download. `tests/test_doctor.py` covers the doctor role: who may sign off and when it is refused, a later change putting the sign-off out of date, a nurse checking a warning that only a doctor clears, and a doctor confirming or disputing only their own orders. `tests/test_orders_and_prior_auth.py` covers a doctor writing an order (who may, what is asked for, warnings shown before saving and kept in the log, the order reaching the rules, hand-off and record, who may change or remove it, surviving a start over) and prior authorization requests (who may prepare one, when it is refused, the request's contents, the PDF, going out of date when the order changes, taking it back, and patients not assigned). `tests/test_auth.py` covers sign-in, lockout, session expiry and tampering, what each role is refused, and the access log. `tests/test_upload.py` also covers files sent together being read one after another, the separate reader process surviving a bad file, a stored file being read by the next server after a stop, and the few rows and a count sent when many files wait. `tests/test_performance.py` covers one Tesseract run per scanned page, parallel page reading giving the same result as one page at a time, and reading only the newest log entries. `tests/test_container_setup.py` covers the compose file's promises (one local port, no internet for the app and database, no root, no secrets in files, pinned images), the secret maker, and the refusal to listen publicly with demo settings. `tests/test_crypto.py` covers sealing: a changed byte, a wrong key or a value moved to another row will not open, and old values still open after a key change. `tests/test_sealed_files.py` covers encrypted storage on disk: every extraction file and dropped document unreadable on disk, the review screen, page images and highlights still working, a file copied onto another case refused, and the `seal` command. `tests/test_upload.py` covers adding a file from the screen (stored encrypted, ready to review, logged, a neutral packet number with the file name kept as the title only, the name sent in a header, and what is refused: wrong type, too large, a name already used, a path in the name, an unreadable file) and the locked drop folder (unreadable while it waits, files locked for another folder or cut short left alone). `tests/test_scan.py` covers the virus scan against a stand-in scanner: off until a socket is named, a clean file scanned whole and stored, a stopped file refused, never stored and logged, nothing let through when the scanner does not answer or gives an unclear answer, a stopped locked drop staying locked, and the compose file giving the scanner no network. `tests/test_key_service.py` covers keys locked by a key service: stored data unchanged by locking, a copied key file useless without the service, key change with old data still opening, and a failing service stopping the app without leaking. `tests/test_backup.py` covers backup locking: any size comes back whole, the public key and other keys cannot open one, and a cut, reordered or altered backup is refused. `tests/test_backup_status.py` covers what the admin is told: nothing claimed where backups are not reported, a failed run first, a backup that never ran caught by the clock, a backup left on the server's own disk, the quarterly restore test, a damaged record line skipped, and the admin being the only role told. `tests/test_backup_schedule.py` runs the backup scripts with a stand-in for Docker: backups past the retention period removed and newer ones kept, age read from the file name, the newest backups never removed, a run recorded with its checksum, a failed run recorded with someone told and nothing removed, the daily timer, and the status check warning on an old backup. `tests/test_database_store.py` runs against the real database image from `scripts/test_db.sh`: unencrypted connections refused, what the app's account cannot do, values stored as ciphertext, many writers on one log chain, and a removed or altered log entry being found. `tests/test_evalgate.py` covers the eval gate: blank against wrong, each blocking rule, a second made-up medication in one packet, a label the normalizer would change, and a simulated pull request that breaks the reader and loosens the policy in the same change. `tests/test_hardening.py` covers concurrent saves and reads, oversized and out-of-range input, a damaged audit line, and a cut-off or refused model reply. The live providers are tested with stubbed clients. No test calls a real API.

GitHub Actions (`.github/workflows/ci.yml`) installs Tesseract, runs ruff and pytest, runs the offline extract and eval, then typechecks and tests the frontend. A separate workflow (`.github/workflows/eval-gate.yml`) runs the eval gate on every pull request. A second job builds the three images, runs the database tests against the database image, then starts the whole stack and runs `scripts/stack_smoke.sh`.

### Field names, lookups and the review skills

- **Every field keeps its name in view.** The packet search, the reason for clearing a warning, the reason for a dispute, the sign-off note and the adjuster's routing note each have a visible label above the box. Before, the name was hint text inside the box that vanished on typing.
- **Document text stays out of addresses.** Clicking a value asks the server where that text sits on the page. The text now travels in the request body (`POST /api/cases/{id}/locate`), not in the address, because server and proxy logs keep addresses. The access log still records the lookup without the text.
- **The sign-in page has a main landmark**, so a screen reader can jump to the form. An accessibility scan of the page found this.
- **Scanned behind sign-in.** The accessibility scan was run on the home and packet screens as nurse, doctor, adjuster and admin (1280x720) and as nurse at phone width. It found the small set tags in the packet list at 3.96 to 1 contrast, below the 4.5 to 1 needed; they now measure above it. It also reports the badges that explain themselves on keyboard focus, because they can be focused without being buttons. That is on purpose, so keyboard users can read the explanation, and each explanation is now also given to screen readers.
- **Worst-case data.** The screens were loaded with very long patient, doctor and insurer names, a long medication name with no spaces, a long claim number, an empty list and 1,000 packets, at 1280x720, at 320px and at 200% zoom. A long medication name used to run under its status badge and push the phone screen sideways, and a long claim number did the same on the adjuster's home. Both now wrap. The patient column in the connection bar is wider, so a long name breaks between words.
- **No blank page.** If a screen cannot be drawn, for example on a packet whose data is not in the expected shape, the reviewer sees "This screen could not be shown" with a Reload button (`components/CrashGuard.tsx`). Before, the whole page went blank.
- **Button sizes.** Every control is at least 32px tall on a laptop and 44px on a phone. A later style rule had been undoing the phone size (38px), and the list filters, page chips and the patient's name and date of birth in the connection bar were under 32px.
- **The patient's name stays in view on a phone.** On a phone or tablet the page scrolls as one column, so the connection bar scrolled away. A slim strip with the patient's name and date of birth now stays at the top.
- **A typed dose needs its unit.** Typing only a number as a dose ("25") is refused with "A dose needs its unit, for example 25 mg." Words such as "1 tablet" are accepted.
- **Reduced motion.** The only movement is smooth scrolling to a medication, a page or a section. It becomes an instant jump when the device asks for reduced motion (`lib/motion.ts`).
- **Failures in plain words.** A lost connection reads "The connection dropped. Check your connection and try again." instead of the browser's "Failed to fetch", and a service fault reads "The service had a problem. Try again in a moment." The banner no longer tells a reviewer to run `make serve`. Typed reasons and notes stay in their boxes after a failed save.
- **Unknown is not zero.** While the packet list is loading, or when it could not be loaded, the home tiles show a dash, not 0, and the list says "The packets could not be loaded."
- **The keyboard keeps its place.** After Save, Cancel or Esc in an edit box, focus returns to that value's Change button. Before, it jumped to the top of the page.
- **Keyboard and screen reader fixes from the first run of `accessibility-inspect`.** The first keyboard stop on every screen is a link that skips the packet list (10 presses of Tab to the first action on a packet, where it took 28 with sixteen packets in the list and grew with it). After Confirm or Undo on a medication, and after choosing, undoing or opening the patient name choices, focus stays in that box. Before, it fell back to the top of the page. Every failure message is announced to a screen reader (`role="alert"`), including a wrong password at sign-in. The browser tab names the screen (Sign in, Home, Packet, My profile) and never the patient. Still not checked: what a real screen reader says, which a person has to test with `.claude/skills/screen-reader-testing`.
- **The confirm button always names its values.** With four values it used to read "Confirm the other 4 values".

## Regenerating the packets

```bash
python scripts/generate_samples.py   # the five core packets
python scripts/generate_messy.py     # the messy-layout and held-out packets
python scripts/generate_history.py       # the six-month medication history packet
python scripts/generate_duplicates.py    # the repeated-pages packet
make demo
```

Regenerating changes pixels, so OCR of the scans can move. Re-read the eval report after you do it.

## Limitations

- **A file dropped into the inbox folder by hand is still named after its file.** A file added from the review screen gets a neutral packet number, and its name stays out of addresses and logs. A file copied into `data/inbox/` and read with `make inbox` still becomes a case named after the file, and that name is part of every request address for it. Until that path gets neutral numbers too, add real files from the screen, or rename them before dropping them. The practice files have made-up names.
- **Synthetic data only.** These are not real patients. Do not upload protected health information.
- **Not a HIPAA product.** It has sign-in, four roles, an edit audit log, and a view log, and that is all. The committed accounts use the passwords printed above. A second sign-in step (authenticator app codes) exists and the Docker stack requires it, but the committed demo accounts do not use it. There is no single sign-on, no password expiry, no forced password change at first sign-in, no way for a person to set up their own sign-in code (the admin makes the code secret), and no business associate agreement. Recovery codes, removing an account and changing its role exist (see "Managing accounts" above), but a removal cannot be undone and a recovery code is checked by this server alone. In the local demo nothing is encrypted at rest and the logs are plain files. The Docker stack encrypts review edits and both logs and every connection, but that is the technical part only, and it has gaps of its own (next item).
- **What the Docker stack leaves open.** A file added from the review screen or dropped locked is never readable on disk. Those two ways in are virus scanned. A plain file copied into the inbox by hand is not scanned, and is readable until it is extracted (`python -m medextract seal` encrypts anything left over). Until a key service is connected, the data key is a file in a Docker volume on the same machine, which stops someone who copies the database but not someone who takes the whole disk. Backups run daily once `make stack-backup-schedule` has been run on the host, and stay on the machine unless an upload command is set. A failed or late backup shows as a warning on the admin's home screen. Nothing is sent to anyone unless an alert command is set. The certificates come from the stack's own authority, not a public one.
- **More than one server process is new and lightly tested.** `python -m medextract serve --workers N` runs several. Saves are ordered by a lock every process honours (a lock file locally, a database lock in the Docker stack), and the failed sign-in lock is counted from the shared access log. Both are tested with several processes on one machine against files. The database lock is only exercised by the stack's single process in CI. The Docker stack still runs one process, and nothing here has been tried across more than one machine.
- **The medication rules are a demonstration.** Five rules with simplified limits, not a formulary or a utilization-review policy. They miss anything the extractor missed.
- **The insurance and pharmacy split is a demonstration.** The field lists are a reasonable reading of a prior authorization and a prescription fill, not any payer's form or an e-prescribing standard such as NCPDP SCRIPT. Route, form, quantity, refills, days supply and NDC are read from the order's line when it states them (see [Order details](#order-details)), but they are not reviewed values and neither list sends them, so the pharmacy list is still not a complete prescription. Nothing is sent anywhere unless the owner sets a destination (see [Sending outward](#sending-outward)), and what is sent then is FHIR to a test receiver, not a prescription a pharmacy would fill.
- **A written order and a prior authorization request reach no real pharmacy or insurer.** Out of the box an order a doctor writes in the app is not sent to a pharmacy, and a prepared request is not sent to an insurer. With a destination set they can be sent as FHIR to that address, which no real pharmacy or insurer is connected to (see [Sending outward](#sending-outward)). The request's layout is illustrative, and the app does not know which medications an insurer requires prior authorization for. Tracking an insurer's answer is not built.
- **Not for clinical use.** A miss or a wrong dose is possible. The chlorthalidone line is missed on purpose by the rules, because the dose is spelled out. A medication that is never extracted does not appear on the review screen. The eval is how you see those misses.
- **The offline parser does not generalize.** It scored 2 of 5 medications, none exact, on the one packet it was never tuned on, and it accepted a wrong prescriber there without flagging it. Expect similar on your own PDFs until a rule is written for their layout.
- **The committed scores are the offline parser plus Tesseract**, not a live Claude or OpenAI run. A live model can do better or worse. This repo does not claim a clinical accuracy number.
- **The scans are clean.** They are slightly skewed and lightly noised so Tesseract can still read them. A phone photo, a stamp across the dose, or a worse resolution would score lower. The perfect scanned F1 is a property of these files, not of OCR in general.
- **The patient index matches on what the packet writes.** Name, date of birth and record number, nothing else: no address, phone or sex, and no link to an outside master patient index. Two different people with the same name and no date of birth or record number on their packets are still one record until a person moves a packet out. The index is one document in the review store, fine for tens of thousands of packets and not for millions. A merge keeps the record of the packet the person was on, so its name can be the less clear spelling of the two. A name written in small letters only is not read. An unclear name does not hold back the pharmacy hand-off or a doctor's sign-off.
- **Numeric dates follow the document, and are US month/day when it gives no sign.** `01/15/2024` and `15/01/2024` both become `2024-01-15`, because each can be read only one way. `03/04/2025` could be 4 March or 3 April. It is read month first, unless another date in the same document can only be day first (`21/03/2025`, or dotted `21.03.2025`), in which case it is read day first and the start date is flagged for a person. A document that mixes both habits is read month first and flagged the same way. A day-first document in which every date happens to have a day of 12 or less still reads month first with no flag: nothing on the page shows the habit. Two-digit years are not read.
- **The abbreviation list is short** (for example HCTZ, ASA, APAP, QD, BID, QHS). Anything outside it is passed through or dropped. About 360 single-ingredient brand names map to their generic through `config/drug_dictionary.txt` (for example Tylenol, Lipitor, Coumadin). A combination brand, or a brand that is not in the dictionary, is kept as written.
- **Discontinued lines are skipped** when they say discontinued, "do not restart", "not prescribed", or "not filled", or start with STOP, STOPPED, HOLD or HELD. Other negation phrasing can be kept by mistake.
- **Cost figures are list-price estimates.** Offline token counts are a character approximation. They are not a bill.
- **`gpt-4o-mini` is listed as deprecated** by its vendor. The price in the config is the published standard rate, included so the optional provider has a number.

## Layout

```
src/medextract/     pipeline, providers, rule engine, API
frontend/           review UI
docker/             the database, HTTPS proxy, model service and embedding service images (the app's Dockerfile is at the top)
scripts/            sample generators, the dev server script, the stack and database checks, and the tuning scripts
tests/              pytest suite
data/samples/       committed synthetic PDFs
data/inbox/         drop your own PDFs and photos here (not committed)
data/ground_truth/  hand labels
config/             model names, the price table, the medication rules, the drug dictionary, drug names for spelling repair, the prescriber list, and demo accounts
schema/             JSON Schema for an extraction
reports/            committed offline eval
docs/               screenshots of the review UI, and the tuning notes
```

## License

MIT. See `LICENSE`.
