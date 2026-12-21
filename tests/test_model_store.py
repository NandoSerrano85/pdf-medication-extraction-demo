"""The model service picks up a model published to a private bucket.

A local stand-in for the bucket (moto's S3 server) and a stand-in for
llama-server run the real shell scripts. Skipped where moto_server or curl
with --aws-sigv4 is not available.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MOTO = os.environ.get("MOTO_SERVER") or shutil.which("moto_server")

pytestmark = pytest.mark.skipif(not MOTO or not shutil.which("curl"), reason="needs moto_server")


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def bucket(tmp_path):
    port = _port()
    server = subprocess.Popen(
        [MOTO, "-p", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base, timeout=1)  # noqa: S310
            break
        except OSError:
            time.sleep(0.1)
    env = {
        **os.environ,
        "MODEL_STORE_URL": f"{base}/models-bucket",
        "MODEL_STORE_KEY_ID": "test",
        "MODEL_STORE_SECRET": "test",
        "MODEL_STORE_REGION": "us-east-1",
    }
    request = urllib.request.Request(f"{base}/models-bucket", method="PUT")
    urllib.request.urlopen(request, timeout=5)  # noqa: S310
    yield env
    server.terminate()
    server.wait()


def publish(env, *args):
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / "publish_model.sh"), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _wait_for(path: Path, text: str, seconds: float = 20) -> str:
    end = time.time() + seconds
    while time.time() < end:
        if path.is_file() and text in path.read_text():
            return path.read_text()
        time.sleep(0.2)
    return path.read_text() if path.is_file() else ""


def test_a_published_model_is_downloaded_checked_and_served(bucket, tmp_path):
    first = tmp_path / "one.gguf"
    first.write_bytes(b"model one" * 1000)
    second = tmp_path / "two.gguf"
    second.write_bytes(b"model two" * 1000)
    assert publish(bucket, str(first), "tuned-one").returncode == 0

    # A stand-in for llama-server: writes the model it was given, then waits.
    served = tmp_path / "served.log"
    fake = tmp_path / "llama-server"
    fake.write_text(
        f'#!/bin/bash\necho "$LLAMA_ARG_MODEL $*" >> {served}\n'
        "trap 'exit 0' TERM\nwhile true; do sleep 0.1; done\n"
    )
    fake.chmod(0o755)
    models = tmp_path / "models"
    env = {
        **bucket,
        "LLAMA_SERVER": str(fake),
        "MODEL_DIR": str(models),
        "MODEL_CHECK_SECONDS": "1",
        "LLAMA_ARG_MODEL": "/built/in.gguf",
    }
    log = (tmp_path / "serve.err").open("w")
    service = subprocess.Popen(
        ["bash", str(ROOT / "docker" / "llm" / "serve.sh"), "--reasoning-budget", "0"],
        env=env,
        stderr=log,
    )
    try:
        text = _wait_for(served, ".gguf --reasoning-budget 0")
        assert "/built/in.gguf" not in text
        [line] = text.splitlines()
        path = Path(line.split()[0])
        assert path.read_bytes() == first.read_bytes()

        # A file whose hash does not match is never served.
        bad = tmp_path / "current.txt"
        bad.write_text("file=models/tuned-one.gguf\nsha256=" + "0" * 64 + "\nname=bad\n")
        subprocess.run(
            ["bash", "-c", f". {ROOT}/docker/llm/store.sh; store_put current.txt {bad}"],
            env=bucket,
            check=True,
            capture_output=True,
        )
        time.sleep(3)
        assert len(served.read_text().splitlines()) == 1

        # A new publish is picked up, and the old file is removed.
        assert publish(bucket, str(second), "tuned-two").returncode == 0
        end = time.time() + 20
        while time.time() < end and len(served.read_text().splitlines()) < 2:
            time.sleep(0.2)
        lines = served.read_text().splitlines()
        assert len(lines) == 2
        assert Path(lines[1].split()[0]).read_bytes() == second.read_bytes()
        time.sleep(1.5)
        assert [p.read_bytes() for p in models.glob("*.gguf")] == [second.read_bytes()]

        # Going back names the earlier note again; here that is the bad one,
        # which is refused, so the good model keeps running.
        assert "bad" in publish(bucket, "--rollback").stdout
        time.sleep(3)
        assert len(served.read_text().splitlines()) == 2
        assert service.poll() is None
    finally:
        service.terminate()
        service.wait(timeout=10)
        log.close()
    assert "does not match its sha256" in (tmp_path / "serve.err").read_text()


def test_without_a_bucket_the_built_in_model_is_served(tmp_path):
    served = tmp_path / "served.log"
    fake = tmp_path / "llama-server"
    fake.write_text(f'#!/bin/bash\necho "$LLAMA_ARG_MODEL $*" > {served}\n')
    fake.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODEL_STORE")}
    env.update(LLAMA_SERVER=str(fake), LLAMA_ARG_MODEL="/srv/model/model.gguf")
    subprocess.run(["bash", str(ROOT / "docker" / "llm" / "serve.sh"), "-x"], env=env, check=True)
    assert served.read_text().strip() == "/srv/model/model.gguf -x"


def test_publishing_refuses_a_bad_name(bucket, tmp_path):
    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    result = publish(bucket, str(model), "../escape")
    assert result.returncode == 2
    assert "letters, numbers" in result.stderr


def test_two_services_share_one_bucket_in_their_own_folders(bucket, tmp_path):
    # The embedding service uses the same scripts with a folder on the end of
    # MODEL_STORE_URL, so its note and files never touch the model's.
    embed = {**bucket, "MODEL_STORE_URL": bucket["MODEL_STORE_URL"] + "/embed"}
    model = tmp_path / "m.gguf"
    model.write_bytes(b"answering model")
    vectors = tmp_path / "e.gguf"
    vectors.write_bytes(b"embedding model")
    assert publish(bucket, str(model), "answers-one").returncode == 0
    assert publish(embed, str(vectors), "lookup-one").returncode == 0
    assert "name=answers-one" in publish(bucket, "--show").stdout
    shown = publish(embed, "--show").stdout
    assert "name=lookup-one" in shown
    assert "file=models/lookup-one.gguf" in shown
    fetched = tmp_path / "fetched.gguf"
    subprocess.run(
        ["bash", "-c", f". {ROOT}/docker/llm/store.sh; store_get models/lookup-one.gguf {fetched}"],
        env=embed,
        check=True,
        capture_output=True,
    )
    assert fetched.read_bytes() == vectors.read_bytes()
