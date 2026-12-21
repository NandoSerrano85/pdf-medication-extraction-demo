# Tuning the small models

Two small models sit behind "Ask about this packet": the answering model
(Qwen3.5 2B, served by llama.cpp from `docker/llm`) and the lookup's
embedding model (bge-small-en-v1.5, from `docker/embed`). Both can be tuned
on examples so they handle this app's kind of question better. Tuning is
done by hand, away from the running app. The app's models never change by
themselves: a tuned model replaces the current one only when it scores
higher and a person agrees.

Made-up patients and made-up notes only. No real patient record may be used
for tuning, and nothing here sends data anywhere except the model downloads.
The example files are not in this repository; the commands below build them.

## Build the examples

`medextract.tuning` writes the examples for the answering model. Each one is
a question exactly as the app sends it: the same instruction, the passages
the lookup would pick, and the answer the model should write, with the
passage number in brackets.

| Set | Where the facts come from | Used for |
| --- | --- | --- |
| Made-up patients | Synthea patient summaries. The structured medication list gives the drug, strength and start date. | Learning and test |
| Made-up clinic notes | Notes the builder writes around names from the drug dictionary, in four layouts, with a prescriber, how often and a start date. | Learning and test |
| Made-up visit histories | Packets of visits in date order where a dose or schedule changes or a drug is stopped. The question asks for the drug as it stands now. | Learning and test |
| Sample packets | The hand-made packets in `data/samples`, with their answer keys. | Test only |

About one in five questions has no answer in its passages, and the right
reply is "Not found in this packet." A packet is in learning or in test,
never both, decided by its name, so rebuilding never moves a packet across.
The notes pair drugs and doses at random: they teach reading, not medicine,
and no dose in them is a recommendation.

Put Synthea summaries in `data/benchmarks/summaries/` (the scorecard's
`--fetch` gets them), install tesseract, and run:

```
python -c "from pathlib import Path; from medextract import tuning; from medextract.openbench import load_summaries; print(tuning.write(tuning.build(load_summaries() or [], Path('data/benchmarks/printed'), histories=1500), Path('data/tuning/examples-v2')))"
```

`medextract.challenge` builds a harder test (simple, standard, complex and
vague questions, such as "her pill for sugar" or "what changed at the last
visit") and practice questions in the same styles:

```
python -m medextract.challenge --embed-model BAAI/bge-small-en-v1.5 --printed data/benchmarks/printed
```

## Tune the answering model

On a Mac with Apple silicon, from the repository folder:

```
bash scripts/tune_model.sh --plans a,b,c,d --until 08:30
```

It makes its own Python folder (`.venv-tune`), installs Apple's MLX
(`mlx-lm` 0.32.2), downloads the model once (4.4 GB from huggingface.co) and
then:

1. tries a short run on the longest examples at falling memory sizes and
   keeps the first that fits;
2. scores the model as it is on the held-back test questions and on separate
   choosing questions;
3. tunes it (LoRA) with each set of settings in `PLANS` in
   `scripts/tune_model.py`, as long as one more would end before `--until`,
   and scores each;
4. keeps the settings that did best on the choosing questions (the test
   questions are never used to pick), writes `tuning-run/report.md` and
   joins the kept add-on into a full model in `tuning-run/fused/`.

The tuning saves its progress every 200 steps and every scored answer, so if
it stops, the same command carries on. It keeps the Mac awake while it runs.

### How an answer is scored

By matching words, with nobody reading:

- **Right**: "Not found in this packet." when the passages do not answer;
  otherwise the fact in a wording the page may use (dates and schedules may
  be written several ways).
- **Named the right passage**: the bracketed number is the passage the fact
  is on.
- **Number not on the page**: the answer has a number none of its passages
  has.

The tuned model counts as better only if it gets more right over all, no
fewer on each set, and has no more numbers that are not on the page. The
sample packets guard against a model that got good at the made-up sets and
worse at everything else.

### From a tuned model to the service's file

The service runs a 4-bit GGUF file, so the tuned model is converted and
scored again in that form.

1. Put the joined model back in Qwen's own layout. When `mlx_lm` loads
   Qwen3.5 it adds 1 to some norm weights, turns the short convolution around
   and renames weights; llama.cpp's converter adds the 1 again, and a file
   converted straight from `tuning-run/fused` writes nonsense. This undoes it
   (`config.json` comes from `Qwen/Qwen3.5-2B`):

   ```
   .venv-tune/bin/python scripts/mlx_to_hf.py tuning-run/fused tuning-run/fused-hf --qwen-config <folder with Qwen's config.json>
   ```

2. Convert and shrink with llama.cpp (its converter needs transformers 5 or
   newer for Qwen3.5):

   ```
   python llama.cpp/convert_hf_to_gguf.py tuning-run/fused-hf --outtype f16 --outfile tuned-f16.gguf
   llama.cpp/build/bin/llama-quantize tuned-f16.gguf tuned-Q4_K_M.gguf Q4_K_M
   ```

3. Serve each file in turn and score it the way the app asks:

   ```
   llama.cpp/build/bin/llama-server -m tuned-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -c 4096 --jinja -np 1
   python scripts/tune_model.py --score-url http://127.0.0.1:8080/v1 --name tuned-4bit
   ```

## Tune the lookup (embedding model)

The answering model only sees the four passages the lookup sends. When a
question does not name the drug ("What is she taking for her blood
pressure?"), the lookup by meaning has to find them. `medextract.lookup_tuning`
builds questions by condition, by drug class and by name on the same made-up
packets. What a drug is for comes from the "Indications and usage" section of
its FDA label in `data/library` (public domain), read by a pattern. Some
conditions are never trained on (`HELD_BACK`), so the test shows how the
model does on wording it has not seen.

```
python scripts/tune_lookup.py --work lookup-run --epochs 1 --batch 32
```

It needs `sentence-transformers` and runs on a processor (about 80 minutes a
pass on four cores). It scores the lookup by words, by meaning and both
joined, before and after, and writes `lookup-run/report.md` and the tuned
model in `lookup-run/tuned/`, ready for llama.cpp's
`convert_hf_to_gguf.py --outtype q8_0`. `--score-url` scores a converted file
through llama-server, the way the service runs it.

## Results so far

From runs on made-up data. Not deployed: the demo still serves the original
models.

Answering model, held-back test questions, both as 4-bit files served by
llama.cpp:

| Set | Original | Tuned |
| --- | --- | --- |
| Made-up patients | 264 of 400 | 393 of 400 |
| Made-up clinic notes | 351 of 400 | 399 of 400 |
| Sample packets (never tuned on) | 203 of 213 | 208 of 213 |

Answers with a number not on the page: 1 against 0. Four of the tuned
model's five misses on the sample packets are packets with an older and a
newer entry for the same drug, where it picks the other one; the visit
histories were added to teach that.

Lookup, 3,006 held-back questions, scored through llama-server with the
service's 8-bit file:

| | Original | Tuned |
| --- | --- | --- |
| Joined lookup (what the app does) | 2,687 | 2,897 |
| By condition, conditions it learned | 1,288 of 1,578 | 1,486 |
| By condition, conditions never trained on | 152 of 179 | 162 |
| Sample packets (never trained on) | 321 of 347 | 332 |

On the stricter check (is the right drug's medication-list row ranked
first?) the tuned lookup went from 53% to 87% on conditions it learned but
from 49% to 41% on conditions it never saw. A lookup for use should be tuned
on every condition in `CONDITIONS`.

## A new model without a rebuild

The model service image starts `docker/llm/serve.sh` (the embedding image
does the same). Without the settings below it serves its built-in model.
With them:

1. A private S3-style bucket holds model files and a note, `current.txt`,
   naming the one to serve: its key, its sha256 and a name.
   `scripts/publish_model.sh FILE NAME` uploads the file, checks its size,
   and writes the note last, so a half-finished upload is never named. The
   note it replaces is kept as `previous.txt`; `--rollback` swaps them back.
2. The service reads the note when it starts and every five minutes. A new
   file is downloaded beside the running one and checked against the sha256
   before the server is restarted on it.
3. A failed read, a failed download or a wrong hash changes nothing.
4. Files are kept in `/data/models` (a mounted disk) so a restart does not
   download again; without one it uses `/tmp/models`.

| Variable | What it is |
| --- | --- |
| `MODEL_STORE_URL` | The bucket, path style |
| `MODEL_STORE_KEY_ID`, `MODEL_STORE_SECRET` | An access key limited to that bucket (read for the service, write for publishing) |
| `MODEL_STORE_REGION` | `auto` by default |
| `MODEL_CHECK_SECONDS` | How often the note is read, 300 by default |
| `MODEL_DIR` | Where files are kept, `/data/models` by default |

Tested with a local stand-in for the bucket and for llama-server
(`tests/test_model_store.py`, needs `MOTO_SERVER`).

## What is not proven

- Scoring matches words. An answer right in other words counts as wrong, and
  the reverse can happen.
- The packets come from one patient generator and a few note layouts. A
  higher score here does not show a model is better on real documents.
- A question is only built when the lookup brought the fact, so the
  answering model's scores say how well it reads what it is given, not how
  often the lookup misses.
- No person checked the condition links used for the lookup questions.
