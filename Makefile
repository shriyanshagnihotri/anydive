# AnyDive top-level build (A-0.2). Targets: setup gen lint test conformance e2e.
SHELL := /bin/bash
UNAME := $(shell uname -s)
GO_DIRS := executor
PY := cd brain && uv run --frozen

.PHONY: help setup gen gen-check lint lint-go lint-py lint-swift test test-go test-py test-swift conformance e2e build clean check-images docs-check docs-cli docs-site docs-serve

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install toolchains' dependencies (Go modules, Python venv via uv)
	cd executor && go mod download
	cd brain && uv sync --frozen

gen: ## Regenerate Go, Python and Swift types from proto/ (A-1)
	@if [ -x tools/codegen/gen.sh ]; then tools/codegen/gen.sh; else echo "gen: no generator yet (A-1.2)"; fi

gen-check: ## Fail when any generated output (Go, Python, Swift, mock copy) is out of date
	uv run --project brain python tools/codegen/gen.py --check

lint: lint-go lint-py lint-swift check-images docs-check ## Lint and format-check all languages, check docs

lint-go:
	@test -z "$$(gofmt -l $(GO_DIRS))" || (gofmt -l $(GO_DIRS) && echo "gofmt: files above need formatting" && exit 1)
	cd executor && go vet ./...

lint-py:
	$(PY) ruff check .
	$(PY) ruff format --check .
	$(PY) mypy anydive tests

lint-swift:
ifeq ($(UNAME),Darwin)
	swift format lint --strict --recursive shims/macos/Sources shims/macos/Tests
else
	@echo "lint-swift: skipped (not macOS)"
endif

docs-check: ## A-11: links, config keys and CLI commands in README.md, docs/ and examples/ (offline)
	uv run --project brain --frozen python -m unittest discover -s docs/tools -q
	python3 docs/tools/check_links.py
	python3 docs/tools/check_config_keys.py
	uv run --project brain --frozen python docs/tools/cli_reference.py --check

docs-cli: ## A-11: regenerate docs/cli.md from the anydive parser
	uv run --project brain --frozen python docs/tools/cli_reference.py --write

# A-12: docs site (MkDocs Material, pinned in tools/docs-site/requirements.txt). Needs the network the
# first time uv fetches the packages, so it is not part of lint; CI runs it in the docs-site job.
DOCS_SITE := NO_MKDOCS_2_WARNING=1 uv run --no-project --python 3.12 --with-requirements tools/docs-site/requirements.txt

docs-site: ## A-12: build the docs site into site/ (strict: any broken link fails)
	$(DOCS_SITE) mkdocs build --strict

docs-serve: ## A-12: preview the docs site at http://127.0.0.1:8000 with live reload
	$(DOCS_SITE) mkdocs serve --strict

check-images: ## R-8: no images outside assets/ and bench/fixtures/
	@.github/scripts/check-images.sh

test: test-go test-py test-swift ## Unit tests for all languages

test-go:
	cd executor && go test -race ./...

test-py:
	$(PY) pytest

test-swift:
ifeq ($(UNAME),Darwin)
	cd shims/macos && swift test
else
	@echo "test-swift: skipped (not macOS)"
endif

conformance: ## Run the conformance kit (A-1.5)
	@if [ -x tests/conformance/run.sh ]; then tests/conformance/run.sh; else echo "conformance: kit not present yet (A-1.5)"; fi
	@if [ -x executor/scripts/conformance.sh ]; then executor/scripts/conformance.sh -q -j 4; fi

e2e: ## End-to-end checks that need no OS permissions
	@if [ -x tests/e2e.sh ]; then tests/e2e.sh; else echo "e2e: nothing yet"; fi

build: ## Build the executor and shim binaries into bin/
	mkdir -p bin
	cd executor && go build -o ../bin/ ./cmd/...
ifeq ($(UNAME),Darwin)
	cd shims/macos && swift build -c release && cp .build/release/anydive-shim ../../bin/
endif

clean:
	rm -rf bin shims/macos/.build
