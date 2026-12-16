.PHONY: demo eval rules inbox test lint serve generate typecheck

PYTHON ?= python

demo:
	$(PYTHON) -m medextract extract --all --provider offline
	$(PYTHON) -m medextract eval

eval:
	$(PYTHON) -m medextract eval

inbox:
	$(PYTHON) -m medextract extract --dir data/inbox --provider offline

rules:
	$(PYTHON) -m medextract rules

generate:
	$(PYTHON) scripts/generate_samples.py
	$(PYTHON) scripts/generate_messy.py
	$(PYTHON) scripts/generate_handwritten.py

test:
	$(PYTHON) -m pytest

lint:
	ruff check src tests scripts

typecheck:
	npm --prefix frontend run typecheck

serve:
	bash scripts/serve.sh
