# Both projects from the repository root. Each project has its own Makefile with the full set of targets.
D1 := monitor_faithfulness
D2 := multimodal_monitoring

.PHONY: setup test setup-d1 setup-d2 test-d1 test-d2

setup: setup-d1 setup-d2   ## both virtual environments (Python 3.11; PY=... overrides)
test: test-d1 test-d2      ## both offline test suites: no API calls, no downloads

setup-d1:
	$(MAKE) -C $(D1) setup
setup-d2:
	$(MAKE) -C $(D2) setup
test-d1:
	$(MAKE) -C $(D1) test
test-d2:
	$(MAKE) -C $(D2) test
