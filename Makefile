.PHONY: setup doctor demo fast-demo ui web test eval eval-llm clean

setup:
	bash scripts/bootstrap.sh

doctor:
	.venv/bin/katib doctor --gpu-probe

demo:
	.venv/bin/katib demo

fast-demo:
	.venv/bin/katib demo --fast

ui:
	.venv/bin/katib ui

web:
	bash scripts/build_web.sh

test:
	.venv/bin/python -m pytest

eval:
	.venv/bin/katib eval --mode rules

eval-llm:
	.venv/bin/katib eval --mode llm --runs 3

# Removes caches and build leftovers only. Meetings in data/ are never deleted by make.
clean:
	rm -rf .pytest_cache .ruff_cache web/node_modules/.vite
	find src tests -name __pycache__ -type d -prune -exec rm -rf {} +
