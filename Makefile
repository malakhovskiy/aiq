# Development shortcuts. Run make for the list.
PY ?= python3
export PYTHONPATH := src

.PHONY: help test install uninstall doctor clean

help:
	@echo 'test      run the unit tests'
	@echo 'doctor    run aiq doctor against your own configuration'
	@echo 'install   install aiq into the active Python environment'
	@echo 'uninstall remove it again'
	@echo 'clean     delete caches and build artefacts'

test:
	$(PY) -m unittest discover -s tests -t . -v

doctor:
	$(PY) -m aiq.cli doctor

install:
	$(PY) -m pip install .

uninstall:
	$(PY) -m pip uninstall -y aiq

clean:
	rm -rf build dist *.egg-info .pytest_cache .mypy_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
