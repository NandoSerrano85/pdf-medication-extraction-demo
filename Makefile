.PHONY: demo eval gate rules inbox test lint serve generate typecheck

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

generate:
	$(PYTHON) scripts/generate_samples.py

test:
	$(PYTHON) -m pytest

lint:
	ruff check src tests scripts

typecheck:
	npm --prefix frontend run typecheck

serve:
	bash scripts/serve.sh
