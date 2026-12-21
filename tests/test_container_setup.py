"""The container stack's promises that can be checked without Docker.

scripts/stack_smoke.sh checks the running stack. These tests read the files
and run the secret maker, so a change that weakens the setup fails here first.
"""

import re
import stat
from pathlib import Path

import yaml
from cryptography import x509
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from medextract.auth import UserStore, configured_secret
from medextract.bootstrap import bootstrap, main
from medextract.cli import serve_problems
from medextract.paths import repo_root

ROOT = repo_root()


def _compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def test_only_the_proxy_publishes_a_port_and_only_on_this_computer():
    services = _compose()["services"]
    published = {name: svc["ports"] for name, svc in services.items() if svc.get("ports")}
    assert list(published) == ["proxy"]
    assert all(str(port).startswith("127.0.0.1:") for port in published["proxy"])


def test_the_app_and_database_have_no_route_to_the_internet():
    compose = _compose()
    assert compose["networks"]["backend"]["internal"] is True
    assert compose["services"]["app"]["networks"] == ["backend"]
    assert compose["services"]["db"]["networks"] == ["backend"]
    assert compose["services"]["secrets"]["network_mode"] == "none"


def test_every_long_running_container_is_locked_down():
    for name in ("db", "app", "proxy", "scanner", "scanner-updates"):
        service = _compose()["services"][name]
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert "cap_add" not in service, name
        assert "no-new-privileges:true" in service["security_opt"], name
        assert not str(service["user"]).startswith("0"), name
        assert "privileged" not in service, name


def test_no_secret_is_written_in_the_compose_file_or_a_dockerfile():
    files = [ROOT / "docker-compose.yml", *ROOT.glob("docker/*/Dockerfile"), ROOT / "Dockerfile"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        # Passwords and keys are named only as files, never given a value.
        for line in text.splitlines():
            match = re.search(r"(PASSWORD|SECRET|KEY)\w*\s*[:=]\s*(\S+)", line)
            # A name passed through from the environment with an empty
            # default carries no value in this file.
            passed_through = match and re.fullmatch(r"\$\{\w+:-\}", match.group(2))
            if match and "_FILE" not in line and not passed_through:
                raise AssertionError(f"{path.name}: {line.strip()}")
    database_url = _compose()["services"]["app"]["environment"]["MEDEXTRACT_DATABASE_URL"]
    assert "sslmode=verify-full" in database_url
    assert re.match(r"postgresql://[a-z_]+@db:", database_url), "no password in the URL"


def test_images_are_pinned_and_run_as_an_unprivileged_user():
    for path in [ROOT / "Dockerfile", *ROOT.glob("docker/*/Dockerfile")]:
        text = path.read_text(encoding="utf-8")
        images = re.findall(r"^FROM (\S+)", text, flags=re.MULTILINE)
        assert images, path
        assert all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in images), path
        users = re.findall(r"^USER (\S+)$", text, flags=re.MULTILINE)
        assert users and users[-1] not in {"root", "0", "0:0"}, path
    assert "--require-hashes" in (ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_the_database_refuses_unencrypted_connections():
    hba = (ROOT / "docker/db/pg_hba.conf").read_text(encoding="utf-8")
    rules = [line.split() for line in hba.splitlines() if line and not line.startswith("#")]
    assert {rule[0] for rule in rules} == {"local", "hostssl"}
    assert all(rule[-1] == "scram-sha-256" for rule in rules)
    conf = (ROOT / "docker/db/postgresql.conf").read_text(encoding="utf-8")
    assert re.search(r"^ssl = on$", conf, flags=re.MULTILINE)
    assert "ssl_min_protocol_version = 'TLSv1.3'" in conf
    assert "pgaudit" in conf


def test_bootstrap_makes_secrets_once_and_keeps_them(tmp_path):
    bootstrap(tmp_path, public_names=["localhost", "127.0.0.1"])
    first = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    names = {str(path) for path in first}
    assert {
        "app/data.key", "app/session.key", "app/db-password", "app/users.yaml",
        "app/app.crt", "app/app.key", "app/ca.crt",
        "db/server.crt", "db/server.key", "db/app-password", "db/owner-password",
        "proxy/tls.crt", "proxy/tls.key", "admin/ca.key", "admin/first-passwords.txt",
    } <= names  # fmt: skip
    # Private files are readable by their owner only.
    for name in ("app/data.key", "db/server.key", "proxy/tls.key", "admin/ca.key"):
        mode = stat.S_IMODE((tmp_path / name).stat().st_mode)
        assert mode == 0o400, name
    # The app and the database hold the same app password.
    assert first[Path("app/db-password")] == first[Path("db/app-password")]
    assert first[Path("db/owner-password")] != first[Path("db/app-password")]

    # A second start changes nothing.
    bootstrap(tmp_path, public_names=["localhost", "127.0.0.1"])
    second = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    assert second == first


def test_bootstrap_certificates_chain_to_its_own_authority(tmp_path):
    bootstrap(tmp_path, public_names=["review.example.test", "10.1.2.3"])
    ca = x509.load_pem_x509_certificate((tmp_path / "admin/ca.crt").read_bytes())
    for folder, stem, expected in (
        ("db", "server", {"db"}),
        ("app", "app", {"app"}),
        ("proxy", "tls", {"review.example.test", "10.1.2.3"}),
    ):
        cert = x509.load_pem_x509_certificate((tmp_path / folder / f"{stem}.crt").read_bytes())
        cert.verify_directly_issued_by(ca)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        assert {str(item.value) for item in san} == expected
        key = load_pem_private_key((tmp_path / folder / f"{stem}.key").read_bytes(), None)
        assert key.public_key().public_numbers() == cert.public_key().public_numbers()


def test_first_accounts_get_random_passwords_shown_only_on_request(tmp_path, capsys):
    assert main(["--out", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    lines = (tmp_path / "admin/first-passwords.txt").read_text(encoding="utf-8").split("\n")
    shown = {line.split()[0]: line.split()[1:] for line in lines if line}
    passwords = {name: parts[0] for name, parts in shown.items()}
    assert set(passwords) == {"adjuster", "nurse", "doctor", "admin"}
    # Each account also gets its own authenticator secret, shown beside it.
    secrets_shown = {name: parts[1] for name, parts in shown.items()}
    assert len(set(secrets_shown.values())) == 4
    assert all(value not in printed for value in secrets_shown.values())
    assert UserStore(tmp_path / "app/users.yaml").totp_secret("nurse") == secrets_shown["nurse"]
    assert all(len(value) >= 20 and value not in printed for value in passwords.values())
    store = UserStore(tmp_path / "app/users.yaml")
    assert store.authenticate("nurse", passwords["nurse"]).role == "clinician"
    assert store.authenticate("nurse", "nurse-demo") is None

    assert main(["--out", str(tmp_path), "--show-first-passwords"]) == 0
    assert passwords["admin"] in capsys.readouterr().out


def test_server_refuses_a_public_address_until_it_is_set_up_safely(tmp_path, monkeypatch):
    for name in ("MEDEXTRACT_SECRET", "MEDEXTRACT_SECRET_FILE", "MEDEXTRACT_COOKIE_SECURE",
                 "MEDEXTRACT_USERS", "MEDEXTRACT_TLS_AT_EDGE"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    assert serve_problems("127.0.0.1", tls=False) == []
    assert serve_problems("localhost", tls=False) == []
    assert len(serve_problems("0.0.0.0", tls=False)) == 4

    bootstrap(tmp_path, public_names=["localhost"])
    monkeypatch.setenv("MEDEXTRACT_SECRET_FILE", str(tmp_path / "app/session.key"))
    monkeypatch.setenv("MEDEXTRACT_COOKIE_SECURE", "1")
    monkeypatch.setenv("MEDEXTRACT_USERS", str(tmp_path / "app/users.yaml"))
    assert serve_problems("0.0.0.0", tls=False) == ["serve HTTPS: pass --tls-cert and --tls-key"]
    assert serve_problems("0.0.0.0", tls=True) == []
    assert len(configured_secret()) >= 32


def test_containers_get_no_swap():
    for name in ("db", "app", "proxy", "scanner", "scanner-updates"):
        service = _compose()["services"][name]
        assert service["mem_limit"] == service["memswap_limit"], name
        assert service["mem_swappiness"] == 0, name


def test_the_demo_accounts_and_samples_can_be_left_out_of_every_image_layer():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime = text.split(" AS runtime")[1]
    # The runtime stage copies only the filtered content, never the raw folders.
    assert "COPY --from=content /content ./" in runtime
    assert not re.search(r"^COPY (config|data)\b", runtime, flags=re.MULTILINE)
    content = text.split(" AS content")[1].split(" AS runtime")[0]
    assert "rm -f config/users.yaml" in content and "WITH_SAMPLES" in content


def test_the_app_runs_with_no_sample_packets_at_all(tmp_path, monkeypatch):
    """The production image ships none. The app must start empty and take uploads."""

    from fastapi.testclient import TestClient

    from medextract.api import create_app
    from medextract.pipeline import extract_samples
    from test_api_and_llm import sign_in, write_mini_pdf

    root = tmp_path / "root"
    for folder in ("config", "schema"):
        (root / folder).mkdir(parents=True)
    for path in (ROOT / "config").iterdir():
        (root / "config" / path.name).write_bytes(path.read_bytes())
    for path in (ROOT / "schema").iterdir():
        (root / "schema" / path.name).write_bytes(path.read_bytes())
    (root / "data" / "samples").mkdir(parents=True)
    monkeypatch.setenv("MEDEXTRACT_ROOT", str(root))
    monkeypatch.setenv("MEDEXTRACT_OUTPUT", str(tmp_path / "outputs"))
    monkeypatch.setenv("MEDEXTRACT_REVIEW", str(tmp_path / "review"))
    monkeypatch.setenv("MEDEXTRACT_INBOX", str(tmp_path / "inbox"))
    monkeypatch.delenv("MEDEXTRACT_FIXTURES", raising=False)

    assert extract_samples(provider="offline", only_missing=True) == []
    client = sign_in(TestClient(create_app()), "nurse")
    assert client.get("/api/cases").json()["cases"] == []
    write_mini_pdf(tmp_path / "note.pdf")
    sent = client.post(
        "/api/inbox", params={"name": "note.pdf"}, content=(tmp_path / "note.pdf").read_bytes()
    )
    assert sent.status_code == 200, sent.text
    assert [item["title"] for item in client.get("/api/cases").json()["cases"]] == ["note"]
