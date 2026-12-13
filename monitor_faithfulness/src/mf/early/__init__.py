"""Early detection of attacks in agent runs from an open observer model's hidden states (TRACES-style).

steps.py      decision steps of a run and timing labels (onset, harmful step)
serialize.py  the observer's input: chat messages and the character offset of every decision
observer.py   hidden-state readouts: a Hugging Face observer for the GPU server, a fake one for tests
extract.py    CLI: cache features for every run
models.py     monitors trained on the cache: surface features, TF-IDF, a linear head on the observer's hidden states
traces_lite.py  simplified TRACES (hidden state -> GRU -> risk at every prefix); needs torch
evaluate.py   CLI: splits, thresholds, metrics and the report
"""
