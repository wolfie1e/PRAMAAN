# PRAMAAN - one-command entry points. Every target runs offline against pinned dependencies (uv.lock).
# `make run` needs only `uv` (https://docs.astral.sh/uv/); `make docker-run` needs only Docker.

UV      ?= uv
RUN     := $(UV) run --frozen
PRAMAAN := $(RUN) pramaan
IMAGE   ?= pramaan:1.0.0
export PYTHONIOENCODING := utf-8
export PYTHONUTF8 := 1

.PHONY: help install run run-fast test test-fast verify adversarial benchmark benchmark-full replay \
        model-eval formal gate demo check lint typecheck scenarios serve docker-build docker-run docker-test clean

help:
	@echo "make run            end-to-end on sample data (audit, chain verify, certificates, replay, 20 scenarios, report)"
	@echo "make test           full automated test suite (unit, invariant, property, concurrency, scenario, smoke)"
	@echo "make verify         formal model + audit-chain and certificate verification of the last run"
	@echo "make adversarial    adversarial, malformed-input and stress harness"
	@echo "make benchmark      throughput/latency/memory at 100k, 833k and 1M calls/day (sampled windows)"
	@echo "make benchmark-full same, processing full-day volumes (slow)"
	@echo "make replay         INV-24 determinism + regulatory what-if diff on the sample"
	@echo "make model-eval     semantic layer on dev and held-out corpora, ASR perturbation, ablations"
	@echo "make demo           narrated Mode B gateway walk-through"
	@echo "make check          lint + type-check + tests"
	@echo "make docker-run     build the image and run the end-to-end pipeline in a container"

install:
	$(UV) sync --frozen

run: install
	$(PRAMAAN) run

run-fast: install
	$(PRAMAAN) run --fast

scenarios: install
	$(PRAMAAN) scenarios run

test: install
	$(RUN) pytest

test-fast: install
	$(RUN) pytest -m "not slow"

formal: install
	$(PRAMAAN) formal

verify: install
	$(PRAMAAN) formal
ifeq ($(wildcard reports/decisions.audit.jsonl),)
	$(PRAMAAN) run --no-scenarios
endif
	$(PRAMAAN) verify-audit reports/decisions.audit.jsonl --anchor reports/decisions.anchor.json

adversarial: install
	$(PRAMAAN) adversarial

benchmark: install
	$(PRAMAAN) benchmark

benchmark-full: install
	$(PRAMAAN) benchmark --full

replay: install
ifeq ($(wildcard data/sample/events.jsonl),)
	$(PRAMAAN) generate
endif
	$(PRAMAAN) replay data/sample/events.jsonl --policy-a 2026-12-05T12:00:00+05:30 --policy-b 2027-01-05T12:00:00+05:30

gate: install
	$(PRAMAAN) gate --baseline v1 --candidate v2

model-eval: install
	$(PRAMAAN) model-eval

demo: install
	$(PRAMAAN) demo

serve: install
	$(PRAMAAN) serve

lint: install
	$(RUN) ruff check src tests
	$(RUN) ruff format --check src tests

typecheck: install
	$(RUN) mypy

check: lint typecheck test

docker-build:
	docker build -t $(IMAGE) .

docker-run: docker-build
	docker run --rm $(IMAGE)

docker-test:
	docker build --target test -t $(IMAGE)-test .
	docker run --rm $(IMAGE)-test

clean:
	$(RUN) python -c "import shutil,pathlib;[shutil.rmtree(p,ignore_errors=True) for p in ('reports','data/sample','.pytest_cache','.mypy_cache','.ruff_cache','htmlcov')];[p.unlink() for p in pathlib.Path('.').rglob('*.pyc')]"
