# Standalone: run from this folder. Python 3.10+; PY overrides the interpreter.
PY ?= python3.11
VENV := .venv
BIN := $(abspath $(VENV))/bin

.PHONY: setup sandbox test smoke fetch fetch-dev episodes estimate

setup:            ## environment with the API client and the sandbox renderer
	$(PY) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -e ".[dev,api,sandbox,data]"
	$(BIN)/python -m playwright install chromium

test:             ## offline, CPU, about 15 s (the render test skips without Chromium)
	$(BIN)/python -m pytest -q

smoke:            ## E0: free (ideal observer and stub), about a minute
	$(BIN)/python -m screen_gap.run --config configs/e0_smoke.yaml
	$(BIN)/python -m screen_gap.run --config configs/e0_smoke_two_faced.yaml
	$(BIN)/python -m screen_gap.sandbox.render --config configs/episodes_smoke.yaml
	$(BIN)/python -m screen_gap.run --config configs/e0_smoke_episodes.yaml

fetch:            ## Stage 1 screens: all ScreenSpot screenshots (Apache-2.0, about 600 MB)
	$(BIN)/python tools/fetch_screens.py --out data/screenshots

fetch-dev:        ## one ScreenSpot shard, for development
	$(BIN)/python tools/fetch_screens.py --out data/screenshots --shards 0

episodes:         ## Stage 2 dataset: 60 task pairs x 3 zooms, rendered once (about 3 minutes)
	$(BIN)/python -m screen_gap.sandbox.render --config configs/episodes.yaml

estimate:         ## calls, tokens and cost of every experiment (E1-E8); no call is made
	for c in e1_legibility e2_two_faced e3_detection e4_presentation e5_law e5_anchor e6_reading e7_split e7_anchor e8_window; do echo "== $$c"; $(BIN)/python -m screen_gap.run --config configs/$$c.yaml | grep -v "^  skipped"; done
