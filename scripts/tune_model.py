"""Tune the small model behind "Ask about this packet" on a Mac, and say
whether the tuned one is better.

It runs on Apple silicon with Apple's MLX and needs only ``mlx-lm``; nothing
else from this repository is imported. ``scripts/tune_model.sh`` sets that up
and starts it. One run does, in order:

1. a five-step trial of the tuning, so a setup fault shows in the first
   minute and not after an hour;
2. scores the model as it is on the held-back test questions;
3. tunes it (a small add-on layer, LoRA) on the training questions;
4. scores the tuned model on the same test questions;
5. writes ``report.md`` with both scores and a plain verdict, and joins the
   add-on into a full model in ``fused/`` for the conversion that comes next.

It is safe to leave and safe to stop. Every answer is written as it is
scored and the tuning saves its progress every 200 steps, so starting the
same command again carries on from where it was. On a Mac it keeps the
machine awake while it runs (the lid still has to stay open).

Nothing here replaces the model the app uses. That is a separate step, taken
only when the verdict says better and a person agrees.

The examples are made-up patients and made-up notes only. See
``medextract.tuning`` for how they are built and ``docs/tuning.md``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
EXAMPLES = HERE / "data" / "tuning" / "examples-v2"
# The full-precision copy of the model the service runs. Tuning starts from
# full precision so the result can be turned into the service's file format.
BASE = "mlx-community/Qwen3.5-2B-bf16"
NOT_FOUND = "not found in this packet"
ANSWER_TOKENS = 160
SETS = ("patients", "notes", "samples")

_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CITED = re.compile(r"\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]")
_NUMBER = re.compile(r"\d+(?:[.,/-]\d+)*")


# --- scoring one answer -----------------------------------------------------


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


# How often a drug is taken, in the words a chart uses for the same schedule.
# Each group is one schedule. The longer phrases are listed before the
# shorter ones inside them, so "twice daily" is never read as "daily".
# Written 2026-12-20 after the first night: the tuned model answered "daily"
# and "BID" where the answer key says "once daily" and "twice daily".
_SAME_SCHEDULE = [
    ("every 6 hours as needed", "q6h prn", "q6h as needed", "every 6 hours prn"),
    ("every 4 hours as needed", "q4h prn", "q4h as needed", "every 4 hours prn"),
    ("three times daily", "three times a day", "tid", "t.i.d."),
    ("twice daily", "twice a day", "two times a day", "bid", "b.i.d."),
    ("four times daily", "four times a day", "qid", "q.i.d."),
    ("at bedtime", "nightly at bedtime", "qhs", "q.h.s.", "every night at bedtime"),
    ("every morning", "each morning", "qam", "q.a.m."),
    ("every evening", "each evening", "qpm", "q.p.m."),
    ("every 12 hours", "q12h"),
    ("every 8 hours", "q8h"),
    ("every 6 hours", "q6h"),
    ("every 4 hours", "q4h"),
    ("once weekly", "once a week", "every week", "weekly"),
    ("once daily", "once a day", "every day", "qd", "q.d.", "daily"),
]
_SCHEDULE_WORDS = sorted(
    ((word, number) for number, group in enumerate(_SAME_SCHEDULE) for word in group),
    key=lambda pair: -len(pair[0]),
)


def same_schedule(text: str) -> str:
    """Every way of writing a schedule replaced by one mark for it, so two
    wordings of the same schedule compare equal."""

    flat = f" {_flat(text)} "
    for word, number in _SCHEDULE_WORDS:
        flat = re.sub(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", f" <schedule{number}> ", flat)
    return " ".join(flat.split())


def grade(answer: str, example: dict) -> dict:
    """What can be checked about one answer without a person reading it.

    ``right``: it says not found when the passages do not answer, and
    otherwise carries every expected fact in one of the wordings the page may
    use. ``cited``: it names the passage the fact is on. ``made_up``: it has
    a number that is on none of the passages it was given.
    """

    text = _THINKING.sub("", answer).strip()
    flat = _flat(text)
    expect = example["expect"]
    said_nothing = NOT_FOUND in flat
    cited = {int(part) for found in _CITED.findall(text) for part in found.split(",")}
    sent = _flat(example["messages"][1]["content"])
    numbers = _NUMBER.findall(_CITED.sub(" ", text))
    made_up = any(number.lower() not in sent for number in numbers)
    if expect["not_found"]:
        return {"right": said_nothing, "cited": None, "made_up": made_up and not said_nothing}
    if example.get("kind") in ("frequency", "changed_frequency"):
        # The same schedule in other chart words counts: "daily" for "once
        # daily", "QHS" for "at bedtime".
        flat = same_schedule(flat)
        expect = {**expect, "all": [[same_schedule(f) for f in forms] for forms in expect["all"]]}
    right = (
        bool(flat)
        and not said_nothing
        and all(any(_flat(form) in flat for form in forms) for forms in expect["all"])
    )
    return {"right": right, "cited": expect["cite"] in cited, "made_up": made_up}


def summarize(rows: list[dict]) -> dict:
    """Counts for each set and for all of them."""

    out = {}
    groups = {
        name: [row for row in rows if name == "all" or row["set"] == name]
        for name in (*SETS, "all")
    }
    for level in sorted({row["level"] for row in rows if row.get("level")}):
        groups[f"level {level}"] = [row for row in rows if row.get("level") == level]
    if any("lookup_sent" in row for row in rows):
        groups["answer was sent"] = [row for row in rows if row.get("lookup_sent")]
        groups["answer was not sent"] = [row for row in rows if row.get("lookup_sent") is False]
    for name, mine in groups.items():
        facts = [row for row in mine if row["cited"] is not None]
        out[name] = {
            "questions": len(mine),
            "right": sum(row["right"] for row in mine),
            "cited": sum(bool(row["cited"]) for row in facts),
            "with_a_fact": len(facts),
            "made_up": sum(row["made_up"] for row in mine),
        }
    return out


def verdict(before: dict, after: dict) -> tuple[bool, str]:
    """Better only if more answers are right over all, no set got worse and
    no more answers carry a number that is not on the page."""

    reasons = []
    if after["all"]["right"] <= before["all"]["right"]:
        reasons.append("it did not get more answers right over all")
    for name in SETS:
        if before[name]["questions"] and after[name]["right"] < before[name]["right"]:
            reasons.append(f"it got fewer right on the {name} set")
    if after["all"]["made_up"] > before["all"]["made_up"]:
        reasons.append("more of its answers have a number that is not on the page")
    if reasons:
        return False, "Not better: " + "; ".join(reasons) + ". Keep the model as it is."
    return True, (
        "Better on the test questions. It still has to be converted to the model "
        "service's file format and scored once more there before it replaces anything."
    )


# --- files ------------------------------------------------------------------


def read_examples(name: str, folder: Path | None = None) -> list[dict]:
    with gzip.open((folder or EXAMPLES) / f"{name}.jsonl.gz", "rt", encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


class Log:
    def __init__(self, path: Path):
        self.path = path

    def __call__(self, text: str = "") -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {text}" if text else ""
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as out:
            out.write(line + "\n")


# --- answering --------------------------------------------------------------


def _mlx_answerer(model_name: str, adapter: Path | None):
    from mlx_lm import generate, load

    model, tokenizer = load(model_name, adapter_path=str(adapter) if adapter else None)

    def answer(messages: list[dict]) -> str:
        # The app asks for a straight answer with no reasoning written out
        # first, so the test does too.
        prompt = tokenizer.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=False, enable_thinking=False
        )
        return generate(model, tokenizer, prompt=prompt, max_tokens=ANSWER_TOKENS, verbose=False)

    return answer


def _url_answerer(url: str, model_name: str):
    """Any server that speaks the OpenAI-style chat API, asked exactly as the
    app asks it. For scoring the converted file in the model service."""

    def answer(messages: list[dict]) -> str:
        body = {
            "model": model_name,
            "temperature": 0,
            "max_tokens": ANSWER_TOKENS,
            "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        request = urllib.request.Request(  # noqa: S310 - an address the person typed
            url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=600) as reply:  # noqa: S310
            return json.loads(reply.read())["choices"][0]["message"]["content"] or ""

    return answer


def score(name: str, make_answerer, tests: list[dict], work: Path, log: Log) -> dict:
    """Answer every test question not answered yet and grade them all. The
    answers file is written as it goes, so a stopped run carries on."""

    path = work / f"answers-{name}.jsonl"
    done: dict[str, dict] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a line cut short when the run was stopped
            done[row["id"]] = row
    todo = [example for example in tests if example["id"] not in done]
    if todo:
        log(f"Scoring '{name}': {len(todo)} questions to answer, {len(done)} already done.")
        answer = make_answerer()
        started = time.monotonic()
        with path.open("a", encoding="utf-8") as out:
            for count, example in enumerate(todo, start=1):
                text = answer(example["messages"][:2])
                row = {
                    "id": example["id"],
                    "set": example["set"],
                    "kind": example["kind"],
                    "answer": text,
                    **grade(text, example),
                }
                # The harder test set (challenge-v1) also says how hard the
                # question is and whether the lookup sent its answer.
                for extra in ("level", "lookup_sent"):
                    if extra in example:
                        row[extra] = example[extra]
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                done[row["id"]] = row
                if count % 25 == 0 or count == len(todo):
                    each = (time.monotonic() - started) / count
                    left = each * (len(todo) - count) / 60
                    log(f"  {count} of {len(todo)} answered, about {left:.0f} min left.")
    rows = [done[example["id"]] for example in tests]
    result = summarize(rows)
    whole = result["all"]
    log(f"'{name}': {whole['right']} of {whole['questions']} right.")
    return result


# --- tuning -----------------------------------------------------------------


def _write_training_files(work: Path) -> Path:
    folder = work / "data"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("train", "valid"):
        target = folder / f"{name}.jsonl"
        if not target.is_file():
            rows = read_examples(name)
            target.write_text(
                "".join(json.dumps({"messages": row["messages"]}) + "\n" for row in rows),
                encoding="utf-8",
            )
    return folder


# The settings tried, in this order. The first is the ordinary starting
# point. The others move one thing each: a gentler pace, a smaller add-on
# learned faster, and a larger add-on on every layer.
PLANS = {
    "a": {"learning_rate": 0.0001, "rank": 16, "num_layers": 16, "share": 1.0},
    "b": {"learning_rate": 0.00005, "rank": 16, "num_layers": 16, "share": 1.0},
    "c": {"learning_rate": 0.0002, "rank": 8, "num_layers": 16, "share": 0.5},
    "d": {"learning_rate": 0.0001, "rank": 32, "num_layers": 24, "share": 0.75},
}


# Memory sizes for one tuning step, largest first. The trial takes the first
# that fits this machine's graphics memory. Each learns from four examples
# before it changes the model, so the result is the same kind of run; the
# smaller ones are only slower.
FITS = [
    {"batch_size": 4, "grad_checkpoint": False, "max_seq_length": 2048},
    {"batch_size": 2, "grad_checkpoint": True, "max_seq_length": 2048},
    {"batch_size": 1, "grad_checkpoint": True, "max_seq_length": 2048},
    {"batch_size": 1, "grad_checkpoint": True, "max_seq_length": 1024},
]


def _fit(work: Path) -> dict:
    return json.loads((work / "fit.json").read_text())


def _settings(
    fit: dict, model: str, plan: dict, data: Path, adapters: Path, iters: int, resume: Path | None
) -> dict:
    return {
        "model": model,
        "train": True,
        "data": str(data),
        "fine_tune_type": "lora",
        "optimizer": "adamw",
        "seed": 0,
        # How many of the model's 24 layers, counted from the last, get the add-on.
        "num_layers": plan["num_layers"],
        "batch_size": fit["batch_size"],
        # Four examples are learned from before each change to the model.
        "grad_accumulation_steps": 4 // fit["batch_size"],
        "grad_checkpoint": fit["grad_checkpoint"],
        "iters": iters,
        "learning_rate": plan["learning_rate"],
        "lora_parameters": {"rank": plan["rank"], "dropout": 0.05, "scale": 2.0},
        # Only the answer is learned, not the passages and the question.
        "mask_prompt": True,
        "max_seq_length": fit["max_seq_length"],
        "steps_per_report": 20,
        "steps_per_eval": 200,
        "val_batches": 25,
        "save_every": 200,
        "adapter_path": str(adapters),
        "resume_adapter_file": str(resume) if resume else None,
    }


def _run_lora(settings: dict, folder: Path, log: Log, stop_at: float | None = None) -> bool:
    """Run the tuner. True when it finished, False when it was stopped
    because the time given with --until had come."""

    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "settings.yaml"
    # JSON is also YAML.
    config.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    command = [sys.executable, "-m", "mlx_lm", "lora", "--config", str(config)]
    process = subprocess.Popen(  # noqa: S603 - this interpreter, a file written above
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        # Plain lines in the log, no colour codes.
        env={**os.environ, "NO_COLOR": "1", "TERM": "dumb", "PYTHONUNBUFFERED": "1"},
    )
    stopped = threading.Event()

    def stop() -> None:
        stopped.set()
        process.terminate()

    timer = None
    if stop_at is not None:
        timer = threading.Timer(max(0.0, stop_at - time.time()), stop)
        timer.daemon = True
        timer.start()
    assert process.stdout is not None
    tail: list[str] = []
    for line in process.stdout:
        if line.strip():
            log("  " + line.rstrip())
            tail = [*tail[-20:], line]
    code = process.wait()
    if timer is not None:
        timer.cancel()
    if stopped.is_set():
        return False
    if code != 0:
        error = RuntimeError(f"The tuning stopped with an error (exit {code}).")
        error.out_of_memory = any("Insufficient Memory" in line for line in tail)  # type: ignore[attr-defined]
        raise error
    return True


def _saved_steps(folder: Path) -> tuple[int, Path | None]:
    """The last progress file a tuning run left in a folder."""

    best, where = 0, None
    for path in folder.glob("*_adapters.safetensors"):
        try:
            number = int(path.name.split("_", 1)[0])
        except ValueError:
            continue
        if number > best:
            best, where = number, path
    return best, where


def steps_done(work: Path, name: str) -> int:
    """Changes made to the model so far under one plan (four examples each)."""

    path = work / f"adapters-{name}" / "steps"
    return int(path.read_text()) if path.is_file() else 0


def tune(args, name: str, work: Path, log: Log, stop_at: float | None = None) -> Path:
    """Tune one plan to its number of steps, carrying on from saved
    progress. Each start writes into a new folder, because the tuner numbers
    its progress files from one every time it starts. When ``stop_at`` comes
    first, the tuning is stopped and the last saved progress is what counts."""

    plan = PLANS[name]
    fit = _fit(work)
    each = 4 // fit["batch_size"]  # tuner steps for one change to the model
    total = max(10, int(args.iters * plan["share"])) * each
    data = _write_training_files(work)
    runs = work / f"adapters-{name}"
    runs.mkdir(exist_ok=True)
    done, resume, last = 0, None, None
    for folder in sorted(runs.glob("run-*")):
        if (folder / "complete").is_file():
            done += int((folder / "complete").read_text())
            resume, last = folder / "adapters.safetensors", folder
            continue
        steps, saved = _saved_steps(folder)
        if saved is not None:
            done += steps
            resume, last = saved, folder
    ended = last is not None and (last / "complete").is_file()
    if ended and (done >= total or (runs / "cut-short").is_file()):
        log(f"Tuning '{name}' already ended ({done // each} steps).")
        return last
    left = total - done
    folder = runs / f"run-{len(list(runs.glob('run-*'))) + 1:02d}"
    if resume is not None:
        log(f"Carrying on tuning '{name}' from step {done // each}: {left // each} steps left.")
    else:
        log(f"Tuning '{name}' ({plan}): {left // each} steps. Progress is saved as it goes.")
    settings = _settings(fit, args.model, plan, data, folder, left, resume)
    if _run_lora(settings, folder, log, stop_at):
        (folder / "complete").write_text(str(left))
        done += left
    else:
        steps, saved = _saved_steps(folder)
        keep = saved or resume
        if keep is None:
            raise RuntimeError(f"Time ran out before tuning '{name}' saved any progress.")
        shutil.copyfile(keep, folder / "adapters.safetensors")
        (folder / "complete").write_text(str(steps))
        (runs / "cut-short").write_text("stopped at the time given with --until")
        done += steps
        log(f"Tuning '{name}' stopped for the time, at step {done // each} of {total // each}.")
    (runs / "steps").write_text(str(done // each))
    return folder


def trial(args, work: Path, log: Log) -> None:
    """A few steps of tuning on the longest examples, at each memory size in
    turn until one fits. A setup fault shows here in the first minutes, and
    so does a machine whose graphics memory cannot hold the largest size."""

    if (work / "fit.json").is_file():
        return
    rows = sorted(read_examples("train"), key=lambda row: -len(row["messages"][1]["content"]))
    data = work / "trial-data"
    data.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps({"messages": row["messages"]}) + "\n" for row in rows[:8])
    for name in ("train", "valid"):
        (data / f"{name}.jsonl").write_text(text, encoding="utf-8")
    folder = work / "trial"
    for number, fit in enumerate(FITS, start=1):
        log(f"Trial {number} of {len(FITS)}: a few tuning steps on the longest examples, {fit}.")
        shutil.rmtree(folder, ignore_errors=True)
        steps = 2 * (4 // fit["batch_size"])
        settings = _settings(fit, args.model, PLANS["a"], data, folder, steps, None)
        settings.update(steps_per_report=1, steps_per_eval=steps, val_batches=1, save_every=steps)
        started = time.monotonic()
        try:
            _run_lora(settings, folder, log)
        except RuntimeError as error:
            if getattr(error, "out_of_memory", False) and number < len(FITS):
                log("That did not fit in graphics memory. Trying a smaller size.")
                continue
            raise
        shutil.rmtree(folder, ignore_errors=True)
        (work / "fit.json").write_text(json.dumps(fit))
        log(f"Trial passed in {time.monotonic() - started:.0f} s. Using {fit}.")
        return


def fuse(args, adapters: Path, work: Path, log: Log) -> None:
    """Join the add-on into a full model, the input of the conversion to the
    model service's file format. A fault here does not undo the scores."""

    target = work / "fused"
    made_from = work / "fused-from"
    if made_from.is_file() and made_from.read_text() == str(adapters):
        return
    shutil.rmtree(target, ignore_errors=True)
    command = [
        sys.executable, "-m", "mlx_lm", "fuse",
        "--model", args.model,
        "--adapter-path", str(adapters),
        "--save-path", str(target),
    ]  # fmt: skip
    try:
        subprocess.run(command, check=True)  # noqa: S603
        made_from.write_text(str(adapters))
        log(f"Joined model written to {target}.")
    except (subprocess.CalledProcessError, OSError) as error:
        log(f"Could not join the add-on into a full model ({error}). The scores stand.")


# --- report -----------------------------------------------------------------


def _pct(part: int, whole: int) -> str:
    return f"{part} of {whole} ({100 * part / whole:.0f}%)" if whole else "none"


def report(before: dict, runs: dict, best: str | None, args, tests: int) -> str:
    """``runs`` maps each finished plan to its counts on the test questions
    and on the choosing questions."""

    lines = ["# Tuning the small model: before and after", ""]
    if best is None:
        lines += ["**No tuning has finished yet.**", ""]
    else:
        better, words = verdict(before["test"], runs[best]["test"])
        lines += [f"**{words}**", ""]
    lines += [
        f"Model: `{args.model}`. Test questions: {tests}, none of them from a packet "
        "the tuning saw. Made-up patients and made-up notes only.",
        "",
    ]
    if runs:
        lines += [
            "## The settings tried",
            "",
            "The one kept is the one that got the most right on a separate set of "
            f"{before['pick']['all']['questions']} choosing questions, so the test "
            "questions stay unseen by the choice.",
            "",
            "| Settings | Steps | Right on the choosing questions | Right on the test | Kept |",
            "| --- | --- | --- | --- | --- |",
        ]
        pick, test = before["pick"]["all"], before["test"]["all"]
        lines.append(
            f"| Not tuned | 0 | {_pct(pick['right'], pick['questions'])} "
            f"| {_pct(test['right'], test['questions'])} | |"
        )
        for name, counts in runs.items():
            plan = PLANS.get(name)
            pick, test = counts["pick"]["all"], counts["test"]["all"]
            label = (
                f"{name}: pace {plan['learning_rate']}, size {plan['rank']}, "
                f"{plan['num_layers']} layers"
                if plan
                else f"{name}: an earlier tuning, scored again here"
            )
            lines.append(
                f"| {label} | {counts.get('steps') or 'not recorded'} | "
                f"{_pct(pick['right'], pick['questions'])} | "
                f"{_pct(test['right'], test['questions'])} | {'yes' if name == best else ''} |"
            )
        lines.append("")
    if best is not None:
        lines += [
            f"## Not tuned against the one kept ({best}), on the test questions",
            "",
            "| Set | Questions | Right before | Right after | Named the right passage before | "
            "after | Number not on the page before | after |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        names = {
            "patients": "Made-up patients (Synthea)",
            "notes": "Made-up clinic notes",
            "samples": "Sample packets (never tuned on)",
            "all": "All",
        }
        for key, label in names.items():
            old, new = before["test"][key], runs[best]["test"][key]
            lines.append(
                f"| {label} | {old['questions']} | {_pct(old['right'], old['questions'])} | "
                f"{_pct(new['right'], new['questions'])} | "
                f"{_pct(old['cited'], old['with_a_fact'])} | "
                f"{_pct(new['cited'], new['with_a_fact'])} | {old['made_up']} | {new['made_up']} |"
            )
        lines.append("")
    lines += [
        'Right means: it said "Not found in this packet." when the passages do not '
        "answer, and otherwise its answer carries the fact as the page writes it. "
        "This is checked by matching words, not by a person reading.",
        "",
        "All were scored in full precision on this Mac. The model service runs a "
        "smaller 4-bit file, so the tuned model is converted and scored again in that "
        "form before it replaces anything.",
    ]
    return "\n".join(lines) + "\n"


def regrade(work: Path, args, tests: list[dict], log: Log) -> int:
    """Grade the saved answers again with the grading as it is now, and
    write the report again. No model is loaded. The first report is kept."""

    by_id = {row["id"]: row for name in ("test", "valid") for row in read_examples(name)}
    picks = read_examples("valid")[: args.limit or 300]

    def counts(name: str, questions: list[dict]) -> dict | None:
        path = work / f"answers-{name}.jsonl"
        if not path.is_file():
            return None
        saved = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            saved[row["id"]] = {**row, **grade(row["answer"], by_id[row["id"]])}
        if any(example["id"] not in saved for example in questions):
            return None
        return summarize([saved[example["id"]] for example in questions])

    before = {"test": counts("before", tests), "pick": counts("before-pick", picks)}
    if before["test"] is None or before["pick"] is None:
        log("Nothing to grade again: the untuned model's answers are not all here.")
        return 1
    runs = {}
    names = sorted(path.name[len("result-") : -len(".json")] for path in work.glob("result-*.json"))
    for name in names:
        old = work / f"result-{name}.json"
        test, pick = counts(name, tests), counts(f"{name}-pick", picks)
        if not old.is_file() or test is None or pick is None:
            continue
        runs[name] = {"steps": json.loads(old.read_text()).get("steps"), "pick": pick, "test": test}
        old.write_text(json.dumps(runs[name], indent=2) + "\n")
    if not runs:
        log("Nothing to grade again: no tuned model's answers are all here.")
        return 1
    best = max(runs, key=lambda key: runs[key]["pick"]["all"]["right"])
    first = work / "report-first-grading.md"
    if (work / "report.md").is_file() and not first.is_file():
        shutil.copyfile(work / "report.md", first)
    (work / "report.md").write_text(report(before, runs, best, args, len(tests)), encoding="utf-8")
    better, words = verdict(before["test"], runs[best]["test"])
    (work / "result.json").write_text(
        json.dumps(
            {"before": before, "runs": runs, "kept": best, "better": better, "graded_again": True},
            indent=2,
        )
        + "\n"
    )
    log(f"Graded again. Kept: '{best}'. {words}")
    log(f"Report: {work / 'report.md'} (the first one is in {first.name})")
    return 0


def _deadline(text: str | None) -> float | None:
    """The next time the clock shows HH:MM, as seconds since the epoch."""

    if not text:
        return None
    hour, minute = (int(part) for part in text.split(":"))
    now = time.localtime()
    at = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hour, minute, 0, 0, 0, -1))
    return at if at > time.time() else at + 86400


# --- the run ----------------------------------------------------------------


def _stay_awake() -> None:
    """On a Mac, start again under caffeinate so the machine does not sleep
    while this runs. It stops keeping it awake when the run ends."""

    if platform.system() != "Darwin" or os.environ.get("MEDEXTRACT_TUNE_AWAKE"):
        return
    tool = shutil.which("caffeinate")
    if not tool:
        return
    os.environ["MEDEXTRACT_TUNE_AWAKE"] = "1"
    os.execv(tool, [tool, "-i", "-m", "-s", sys.executable, *sys.argv])  # noqa: S606


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=BASE)
    parser.add_argument("--work", type=Path, default=HERE / "tuning-run")
    parser.add_argument("--iters", type=int, default=4000, help="tuning steps for a full plan")
    parser.add_argument(
        "--plans", default="a", help="settings to try in order, of " + ",".join(PLANS)
    )
    parser.add_argument(
        "--until",
        help="HH:MM on this machine's clock: start no new plan that would end later, "
        "and stop one under way in time to score it",
    )
    parser.add_argument("--limit", type=int, default=0, help="score only this many questions")
    parser.add_argument(
        "--score-url",
        help="only score a running model server (address ending in /v1) and stop",
    )
    parser.add_argument("--name", default="server", help="a name for --score-url's answers file")
    parser.add_argument(
        "--also-score",
        action="append",
        default=[],
        metavar="NAME=FOLDER",
        help="also score an add-on tuned earlier (its folder with adapters.safetensors)",
    )
    parser.add_argument(
        "--examples",
        type=Path,
        help="the folder of example files; examples-v2 by default",
    )
    parser.add_argument(
        "--regrade",
        action="store_true",
        help="grade the saved answers again and rewrite the report; loads no model",
    )
    args = parser.parse_args(argv)
    if args.examples:
        global EXAMPLES
        EXAMPLES = args.examples.resolve()
    if not args.regrade:
        _stay_awake()
    args.work.mkdir(parents=True, exist_ok=True)
    log = Log(args.work / "run.log")
    tests = read_examples("test")
    if args.limit:
        # Every set stays in a short run.
        ordered = [row for name in SETS for row in tests if row["set"] == name]
        tests = ordered[:: max(1, len(ordered) // args.limit)]
    if args.regrade:
        return regrade(args.work, args, tests, log)
    if args.score_url:
        result = score(
            args.name, lambda: _url_answerer(args.score_url, args.model), tests, args.work, log
        )
        (args.work / f"result-{args.name}.json").write_text(json.dumps(result, indent=2) + "\n")
        return 0
    log(f"Start. Work folder: {args.work}")
    work = args.work
    picks = read_examples("valid")[: args.limit or 300]
    stop_at = _deadline(args.until)
    trial(args, work, log)
    clock = time.time()
    before = {
        "test": score("before", lambda: _mlx_answerer(args.model, None), tests, work, log),
        "pick": score("before-pick", lambda: _mlx_answerer(args.model, None), picks, work, log),
    }
    # How long scoring one model takes here, kept for a later start, so a
    # tuning under way can be stopped in time to be scored before --until.
    took = work / "scoring-seconds"
    if time.time() - clock > 30:
        took.write_text(str(int(time.time() - clock)))
    reserve = 1.2 * (int(took.read_text()) if took.is_file() else 3600) + 300
    runs: dict[str, dict] = {}
    folders: dict[str, Path] = {}
    best: str | None = None
    longest = 0.0
    for item in args.also_score:
        # An add-on tuned before, scored on these questions so it can be
        # compared and kept like the others.
        name, _, where = item.partition("=")
        if not where or name in PLANS:
            raise SystemExit(f"--also-score wants NAME=FOLDER with a name not in {list(PLANS)}")
        folders[name] = Path(where)

        def earlier(adapters: Path = Path(where)):
            return _mlx_answerer(args.model, adapters)

        runs[name] = {
            "steps": None,
            "pick": score(f"{name}-pick", earlier, picks, work, log),
            "test": score(name, earlier, tests, work, log),
        }
        (work / f"result-{name}.json").write_text(json.dumps(runs[name], indent=2) + "\n")
    for name in args.plans.split(","):
        started = time.time()
        finished = (work / f"result-{name}.json").is_file()
        # A new plan is started only if one as long as the longest so far
        # would still end in time. One already under way is always finished.
        under_way = (work / f"adapters-{name}").is_dir()
        if stop_at and not finished and not under_way and started + max(longest, reserve) > stop_at:
            log(f"Not starting '{name}': it would not finish by {args.until}.")
            break
        try:
            adapters = tune(args, name, work, log, stop_at - reserve if stop_at else None)
        except RuntimeError as error:
            # One setting that fails (out of graphics memory, say) does not
            # end the night: the others still run and are scored.
            log(f"Tuning '{name}' failed ({error}). Going on to the next settings.")
            continue
        folders[name] = adapters

        def tuned(adapters: Path = adapters):
            return _mlx_answerer(args.model, adapters)

        runs[name] = {
            "steps": steps_done(work, name),
            "pick": score(f"{name}-pick", tuned, picks, work, log),
            "test": score(name, tuned, tests, work, log),
        }
        (work / f"result-{name}.json").write_text(json.dumps(runs[name], indent=2) + "\n")
        if not finished:
            longest = max(longest, time.time() - started)
        # The most right on the choosing questions. A tie keeps the earlier.
        best = max(runs, key=lambda key: runs[key]["pick"]["all"]["right"])
        (work / "report.md").write_text(
            report(before, runs, best, args, len(tests)), encoding="utf-8"
        )
        (work / "result.json").write_text(
            json.dumps(
                {
                    "before": before,
                    "runs": runs,
                    "kept": best,
                    "better": verdict(before["test"], runs[best]["test"])[0],
                },
                indent=2,
            )
            + "\n"
        )
    if best is None:
        log("No tuning finished.")
        return 1
    fuse(args, folders[best], work, log)
    log()
    log(f"Kept: '{best}'. " + verdict(before["test"], runs[best]["test"])[1])
    log(f"Report: {work / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
