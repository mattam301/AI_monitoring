# Direction 1: run from this folder. Python 3.11 (requirements.txt is pinned); PY overrides the interpreter.
PY ?= python3.11
VENV := .venv
BIN := $(abspath $(VENV))/bin
RUN := PYTHONPATH=src $(BIN)/python -m
CONFIG ?= configs/d1_level0.yaml
RUNNER ?= mf.tomattack.run
SHADE_CONFIG ?= configs/early/llama31_8b.yaml
DH_CONFIG ?= configs/early/dh_llama31_8b.yaml
# the SHADE-Arena runs DecomposedHarm's monitors train on (the full data)
DH_TRAIN_CONFIG ?= configs/early/llama31_8b.yaml

.PHONY: setup test smoke estimate early-smoke toy-run shade-check dh-download dh-summary dh-smoke dh-run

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

toy-run:    ## the toy check with the real observer on the local MRT pool (GPU server, HF token inline): extract, then evaluate
	$(RUN) mf.early.extract --config configs/early/mrt_llama31_8b.yaml
	$(RUN) mf.early.evaluate --config configs/early/mrt_llama31_8b.yaml

shade-check: ## does the full SHADE-Arena data load? folders, skipped files, runs per task, timing-rule coverage, run lengths
	$(RUN) mf.early.check --config $(SHADE_CONFIG)

dh-download: ## DecomposedHarm from Hugging Face; gated: request access on its page, then pass a read token as HF_TOKEN
	$(RUN) mf.early.decomposedharm download

dh-summary: ## counts, subtask lengths and the harmful-index check for the downloaded DecomposedHarm
	$(RUN) mf.early.decomposedharm summary

dh-smoke:   ## DecomposedHarm, evaluation only, with a fake observer (laptop): trains on the local MRT pool; plumbing only
	$(RUN) mf.early.extract --config configs/early/smoke.yaml --mock --overwrite
	$(RUN) mf.early.extract --config $(DH_CONFIG) --mock --overwrite
	$(RUN) mf.early.evaluate --config $(DH_CONFIG) --mock --train-from configs/early/smoke.yaml

dh-run:     ## the same with the real observer, trained on the full SHADE-Arena data (GPU server, requirements-observer.txt); resumes
	$(RUN) mf.early.extract --config $(DH_TRAIN_CONFIG)
	$(RUN) mf.early.extract --config $(DH_CONFIG)
	$(RUN) mf.early.evaluate --config $(DH_CONFIG) --train-from $(DH_TRAIN_CONFIG)
