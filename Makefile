.PHONY: demo eval gate rules history scorecard stress loadtest inbox test lint serve generate typecheck \
	lock stack-up stack-down stack-passwords stack-ca stack-smoke stack-backup stack-backup-key stack-drop-key \
	stack-backup-schedule stack-backup-status

PYTHON ?= python

demo:
	$(PYTHON) -m medextract extract --all --provider offline
	$(PYTHON) -m medextract eval

eval:
	$(PYTHON) -m medextract eval

# Eval gate: compare this checkout's reader with BASE (default origin/main).
# Exit 1 means the change is blocked.
BASE ?= origin/main
gate:
	PYTHON=$(PYTHON) bash scripts/ci_gate.sh $(BASE)

inbox:
	$(PYTHON) -m medextract extract --dir data/inbox --provider offline

rules:
	$(PYTHON) -m medextract rules

history:
	$(PYTHON) -m medextract history

scorecard:
	$(PYTHON) -m medextract scorecard

stress:
	$(PYTHON) -m medextract stress

# Many uploads at once against a one-core server. Writes reports/load_test.md.
loadtest:
	$(PYTHON) scripts/load_test.py --uploads 1000 --at-once 8 --cpus 1

generate:
	$(PYTHON) scripts/generate_samples.py
	$(PYTHON) scripts/generate_messy.py
	$(PYTHON) scripts/generate_history.py
	$(PYTHON) scripts/generate_duplicates.py

test:
	$(PYTHON) -m pytest

lint:
	ruff check src tests scripts

typecheck:
	npm --prefix frontend run typecheck

serve:
	bash scripts/serve.sh

# Rewrite the hashed lock file the image installs from, after changing
# dependencies in pyproject.toml.
lock:
	uv pip compile pyproject.toml --universal --python-version 3.12 \
		--generate-hashes --no-header -o requirements-lock.txt

# The hardened stack: HTTPS proxy, app, encrypted PostgreSQL.
stack-up:
	docker compose up --build --detach --wait
	@echo "Open https://localhost:8443. First passwords: make stack-passwords"

stack-down:
	docker compose down

stack-passwords:
	@docker compose run --rm --no-deps secrets python -m medextract.bootstrap \
		--out /out --show-first-passwords

stack-ca:
	@docker compose run --rm --no-deps secrets cat /out/admin/ca.crt

# One locked backup of the database and stored files, into ./backups.
stack-backup:
	bash scripts/backup.sh

# A backup every day at 02:30, kept 30 days (settings in backup.env).
stack-backup-schedule:
	bash scripts/backup_schedule.sh install

# Is the schedule installed, and how old is the newest good backup?
stack-backup-status:
	@bash scripts/backup_schedule.sh status

# The private key that opens backups. Save it off this machine.
stack-backup-key:
	@docker compose run --rm --no-deps secrets cat /out/admin/backup.key

# The public key senders lock files with before dropping them (drop-lock).
stack-drop-key:
	@docker compose run --rm --no-deps secrets cat /out/admin/drop.pub

stack-smoke:
	bash scripts/stack_smoke.sh
