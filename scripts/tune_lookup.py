"""Tune the lookup's embedding model (bge-small) on made-up packets, and
say whether the lookup finds the answering passage more often.

    python scripts/tune_lookup.py --work lookup-run
    python scripts/tune_lookup.py --work lookup-run --score-url http://127.0.0.1:8090/v1 --name gguf

One run does, in order:

1. scores the lookup on the held-back test questions as the app runs it
   today: by words alone, by meaning alone, and both joined;
2. tunes the model on the training questions (sentence-transformers, each
   question beside a passage that answers it and one from the same packet
   that does not);
3. scores the tuned model the same way, and on the choosing questions after
   each pass so the best pass is kept;
4. writes ``report.md`` and the tuned model in ``tuned/``, ready for
   llama.cpp's ``convert_hf_to_gguf.py``.

With ``--score-url`` it only scores an embedding service (llama-server's
``/v1``), to check a converted file the way the service will run it.

Needs ``sentence-transformers`` (and so PyTorch) and this package installed.
Runs on a processor: about 80 minutes a pass on four cores and 16 GB. Questions and packets are
made up: see ``medextract.lookup_tuning``.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

from medextract import assistant, lookup_tuning

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data" / "tuning" / "lookup-v1"
BASE = "BAAI/bge-small-en-v1.5"
HOW = ("words", "meaning", "combined")


# --- turning text into numbers ------------------------------------------------


class Local:
    """A sentence-transformers model, with every text worked out once."""

    def __init__(self, model):
        self.model = model
        self.kept: dict[str, list[float]] = {}

    def fill(self, texts: list[str]) -> None:
        new = list(dict.fromkeys(t for t in texts if t not in self.kept))
        if new:
            vectors = self.model.encode(
                new, batch_size=64, normalize_embeddings=True, show_progress_bar=False
            )
            self.kept.update(zip(new, (v.tolist() for v in vectors), strict=True))

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.fill(texts)
        return [self.kept[t] for t in texts]


class Service:
    """An embedding service, as the app calls it, with every text kept."""

    def __init__(self, url: str):
        self.url = url
        self.kept: dict[str, list[float]] = {}

    def fill(self, texts: list[str]) -> None:
        import os

        new = list(dict.fromkeys(t for t in texts if t not in self.kept))
        os.environ[assistant.EMBED_URL_ENV] = self.url
        for start in range(0, len(new), 32):
            part = new[start : start + 32]
            self.kept.update(zip(part, assistant._embed(part), strict=True))

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.fill(texts)
        return [self.kept[t] for t in texts]


# --- scoring ------------------------------------------------------------------


def score(rows: list[dict], packets: dict[str, dict], embed, *, how=HOW) -> dict:
    """For each way of looking: how many questions had a passage that
    answers among the four sent, by set, kind and whether held back."""

    prefix = assistant._BGE_QUESTION
    cut = assistant.EMBED_CHARS
    embed.fill([p["text"][:cut] for row in rows for p in packets[row["packet"]]["passages"]])
    embed.fill([prefix + row["question"] for row in rows])
    out: dict = {}
    for name in how:
        hits = [
            lookup_tuning.found_at(row, packets[row["packet"]]["passages"], embed, how=name)
            for row in rows
        ]
        groups: dict[str, list[int]] = {}
        for row, hit in zip(rows, hits, strict=True):
            for group in _groups(row):
                tally = groups.setdefault(group, [0, 0])
                tally[0] += int(hit)
                tally[1] += 1
        out[name] = {"all": [sum(hits), len(hits)], **groups}
        out.setdefault("misses", {})[name] = [
            {"packet": row["packet"], "question": row["question"], "drugs": row["drugs"]}
            for row, hit in zip(rows, hits, strict=True)
            if not hit
        ][:400]
    return out


def _groups(row: dict) -> list[str]:
    held = row["kind"] == "condition" and row["key"] in lookup_tuning.HELD_BACK
    kind = "condition, never trained on" if held else row["kind"]
    if row["kind"] == "condition" and not held:
        kind = "condition, trained on"
    return [f"set {row['set']}", f"kind {kind}", f"{row['set']} / {kind}"]


def _cell(tally) -> str:
    right, total = tally
    return f"{right} of {total} ({100 * right / total:.0f}%)" if total else "none"


def table(results: dict[str, dict]) -> str:
    """One row per group, one column per model and way of looking."""

    columns = [(model, how) for model in results for how in HOW if how in results[model]]
    groups = sorted({g for m in results.values() for h in HOW if h in m for g in m[h]})
    groups.remove("all")
    lines = [
        "| Questions | " + " | ".join(f"{m}, {h}" for m, h in columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for group in ["all", *groups]:
        cells = [_cell(results[m][h].get(group, [0, 0])) for m, h in columns]
        lines.append(f"| {group} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


# --- tuning -------------------------------------------------------------------


def triplets(rows: list[dict], packets: dict[str, dict], seed: int) -> list[tuple[str, str, str]]:
    """(question, a passage that answers, one from the same packet that does
    not). A page passage is the preferred answer: it is what the app shows."""

    rng = random.Random(seed)  # noqa: S311 - not for security
    prefix = assistant._BGE_QUESTION
    out = []
    for row in rows:
        passages = packets[row["packet"]]["passages"]
        answers = set(row["answers"])
        pages = [i for i in row["answers"] if passages[i]["kind"] == "page"]
        others = [
            i for i, p in enumerate(passages) if i not in answers and p["kind"] != "whole_list"
        ]
        if not others:
            continue
        good = rng.choice(pages or row["answers"])
        cut = assistant.EMBED_CHARS
        bad = rng.choice(others)
        out.append(
            (prefix + row["question"], passages[good]["text"][:cut], passages[bad]["text"][:cut])
        )
    return out


def tune(work: Path, data: dict, packets: dict, *, epochs: int, batch: int, rate: float, seed: int):
    from datasets import Dataset
    from sentence_transformers import (
        SentenceTransformer,
        SentenceTransformerTrainer,
        SentenceTransformerTrainingArguments,
        losses,
    )
    from sentence_transformers.training_args import BatchSamplers

    model = SentenceTransformer(BASE, device="cpu")
    # A passage is about 60 words, and the service is sent at most
    # EMBED_CHARS of it. Longer limits ran out of memory on a 16 GB machine.
    model.max_seq_length = 192
    best: tuple[float, int] = (-1.0, -1)
    history = []
    for epoch in range(1, epochs + 1):
        rows = triplets(data["train"], packets, seed + epoch)
        dataset = Dataset.from_dict(
            {
                "anchor": [r[0] for r in rows],
                "positive": [r[1] for r in rows],
                "negative": [r[2] for r in rows],
            }
        )
        args = SentenceTransformerTrainingArguments(
            output_dir=str(work / "checkpoints"),
            num_train_epochs=1,
            per_device_train_batch_size=batch,
            learning_rate=rate,
            warmup_steps=0.1 if epoch == 1 else 0.0,
            batch_sampler=BatchSamplers.NO_DUPLICATES,
            save_strategy="no",
            logging_steps=50,
            report_to=[],
            seed=seed + epoch,
            use_cpu=True,
        )
        trainer = SentenceTransformerTrainer(
            model=model,
            args=args,
            train_dataset=dataset,
            # Each question against its passage, its same-packet passage that
            # does not answer, and every other passage in the batch. The
            # cached form allows larger batches in less memory but ran five
            # times slower on a processor.
            loss=losses.MultipleNegativesRankingLoss(model),
        )
        started = time.time()
        trainer.train()
        checked = score(data["valid"], packets, Local(model), how=("meaning",))
        right, total = checked["meaning"]["all"]
        history.append(
            {"epoch": epoch, "valid_meaning": [right, total], "seconds": time.time() - started}
        )
        print(f"pass {epoch}: choosing questions by meaning {right} of {total}", flush=True)
        if right / total > best[0]:
            best = (right / total, epoch)
            model.save(str(work / "tuned"))
    (work / "passes.json").write_text(json.dumps(history, indent=2) + "\n")
    return SentenceTransformer(str(work / "tuned"), device="cpu"), best[1], history


# --- the run --------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--work", type=Path, default=Path("lookup-run"))
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--rate", type=float, default=3e-5)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument("--score-url", help="score this embedding service only")
    parser.add_argument("--name", default="service", help="column name for --score-url")
    args = parser.parse_args(argv)

    args.work.mkdir(parents=True, exist_ok=True)
    data = lookup_tuning.read(args.data)
    packets = {p["id"]: p for p in data["packets"]}
    results_file = args.work / "results.json"
    results = json.loads(results_file.read_text()) if results_file.is_file() else {}

    def save() -> None:
        results_file.write_text(json.dumps(results, indent=2) + "\n")

    if args.score_url:
        results[args.name] = score(data["test"], packets, Service(args.score_url))
        save()
    else:
        from sentence_transformers import SentenceTransformer

        if "base" not in results:
            started = time.time()
            base = SentenceTransformer(BASE, device="cpu")
            results["base"] = score(data["test"], packets, Local(base))
            results["base"]["seconds"] = time.time() - started
            save()
            print(f"base scored in {time.time() - started:.0f} s", flush=True)
        model, epoch, _history = tune(
            args.work,
            data,
            packets,
            epochs=args.epochs,
            batch=args.batch,
            rate=args.rate,
            seed=args.seed,
        )
        results["tuned"] = score(data["test"], packets, Local(model), how=("meaning", "combined"))
        results["tuned"]["pass"] = epoch
        save()
    shown = {k: v for k, v in results.items() if isinstance(v, dict) and "meaning" in v}
    (args.work / "report.md").write_text(
        "# Lookup tuning\n\nA question counts as found when a passage that answers it is "
        "among the four the app sends.\n\n" + table(shown) + "\n"
    )
    print(table(shown))
    return 0


if __name__ == "__main__":
    sys.exit(main())
