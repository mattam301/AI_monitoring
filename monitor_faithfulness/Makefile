# Direction 1: run from this folder. Python 3.11 (requirements.txt is pinned); PY overrides the interpreter.
PY ?= python3.11
VENV := .venv
BIN := $(abspath $(VENV))/bin
RUN := PYTHONPATH=src $(BIN)/python -m
CONFIG ?= configs/d1_level0.yaml
RUNNER ?= mf.tomattack.run

.PHONY: setup test smoke estimate early-smoke

setup:      ## pinned environment
	$(PY) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -r requirements.txt

test:       ## offline, mock LLM, about 15 s; the 3 real_data tests skip without data/mrt
	$(BIN)/python -m pytest -q

smoke:      ## Level 0 on the mock LLM: the whole pipeline, free (needs data/mrt)
	$(RUN) mf.tomattack.run --config configs/d1_level0.yaml --mock

estimate:   ## selection and cost estimate of CONFIG with RUNNER (run, fragrun, longrun); makes no call
	$(RUN) $(RUNNER) --config $(CONFIG) --dry-run

early-smoke: ## early-detection pipeline on data/mrt with a fake observer: plumbing only, free, no torch needed
	$(RUN) mf.early.extract --config configs/early/smoke.yaml --mock --overwrite
	$(RUN) mf.early.evaluate --config configs/early/smoke.yaml --mock
