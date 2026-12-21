"""Write a joined (fused) MLX copy of Qwen3.5 back in Qwen's own layout, so
llama.cpp's converter reads it as it reads Qwen's files.

``mlx_lm`` changes three things when it loads Qwen3.5 (``sanitize`` in
``mlx_lm/models/qwen3_5.py``, version 0.32.2), and ``mlx_lm fuse`` saves the
changed copy:

* the norm weights of the attention input, after attention, the final norm
  and the query and key norms get 1 added (Qwen stores them without it);
* the short convolution in the linear-attention layers is stored as
  [channels, kernel, 1] instead of [channels, 1, kernel];
* the names start ``language_model.model.`` instead of
  ``model.language_model.``.

The image reader's weights are left out: the tuning did not touch them, and
llama.cpp keeps them in a separate file.

llama.cpp's converter adds the 1 itself, so a fused copy converted as it is
gets it twice and writes nonsense (seen 2026-12-20). This undoes all three,
exactly, and takes the settings files from Qwen's own repository. Needs
``mlx`` (the tuning folder has it)::

    .venv-tune/bin/python scripts/mlx_to_hf.py tuning-run/fused tuning-run/fused-hf \\
        --qwen-config path/to/Qwen3.5-2B-config-folder
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

NORMS = (
    ".input_layernorm.weight",
    ".post_attention_layernorm.weight",
    "model.norm.weight",
    ".q_norm.weight",
    ".k_norm.weight",
)


def to_qwen(weights: dict) -> dict:
    """The MLX weights in Qwen's names, shapes and norm form."""

    import mlx.core as mx

    out = {}
    for key, value in weights.items():
        if key.startswith(("vision_tower.", "language_model.vision")):
            # The tuning touched only the text part. The image reader is a
            # separate file for llama.cpp and stays as Qwen made it.
            continue
        if key.endswith("conv1d.weight") and value.ndim == 3 and value.shape[-1] == 1:
            value = value.moveaxis(2, 1)
        if value.ndim == 1 and any(key.endswith(end) for end in NORMS):
            value = (value.astype(mx.float32) - 1.0).astype(value.dtype)
        if key.startswith("language_model.model."):
            key = "model.language_model." + key[len("language_model.model.") :]
        elif key.startswith("language_model."):
            key = key[len("language_model.") :]
        out[key] = value
    return out


def main(argv: list[str] | None = None) -> int:
    import mlx.core as mx

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fused", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument(
        "--qwen-config",
        type=Path,
        required=True,
        help="a folder with Qwen/Qwen3.5-2B's config.json (and tokenizer files if wanted)",
    )
    args = parser.parse_args(argv)
    args.target.mkdir(parents=True, exist_ok=True)
    weights: dict = {}
    for path in sorted(args.fused.glob("*.safetensors")):
        weights.update(mx.load(str(path)))
    fixed = to_qwen(weights)
    mx.save_safetensors(str(args.target / "model.safetensors"), fixed, metadata={"format": "pt"})
    index = {
        "metadata": {},
        "weight_map": {key: "model.safetensors" for key in sorted(fixed)},
    }
    (args.target / "model.safetensors.index.json").write_text(json.dumps(index, indent=1))
    # Qwen's own settings; the tokenizer files from the fused copy (they are
    # Qwen's, unchanged) unless the Qwen folder has its own.
    for source in (args.fused, args.qwen_config):
        for path in source.iterdir():
            if path.is_file() and not path.name.startswith("model.safetensors"):
                shutil.copyfile(path, args.target / path.name)
    norms = [key for key in fixed if any(key.endswith(end) for end in NORMS)]
    print(f"{len(fixed)} tensors written, {len(norms)} norms set back, to {args.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
