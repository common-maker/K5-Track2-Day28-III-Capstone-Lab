PYTHON ?= python3
.PHONY: models up verify test status stop switch
models up verify test status stop:
	$(PYTHON) scripts/cli.py $@
switch:
	$(PYTHON) scripts/cli.py switch $(MODE)
