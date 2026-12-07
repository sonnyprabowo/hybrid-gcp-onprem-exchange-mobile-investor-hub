.PHONY: fmt lint test verify plan deploy teardown

PYTHON ?= python3

fmt:
	@for stack in infra/gcp infra/ecosystem infra/onprem; do \
		terraform -chdir="$$stack" fmt -recursive; \
	done
	@if command -v go >/dev/null 2>&1; then \
		for mod in $$(find . -maxdepth 4 -name go.mod -not -path '*/node_modules/*' -exec dirname {} \;); do \
			(cd "$$mod" && gofmt -w .); \
		done; \
	fi
	@if command -v cargo >/dev/null 2>&1; then \
		for crate in $$(find . -maxdepth 4 -name Cargo.toml -not -path '*/node_modules/*' -exec dirname {} \;); do \
			(cd "$$crate" && cargo fmt); \
		done; \
	fi

lint:
	$(PYTHON) -B -X utf8 -m py_compile scripts/*.py tests/*.py
	@tmp_root="$$(mktemp -d)"; \
	trap 'rm -rf "$$tmp_root"' EXIT; \
	mkdir -p "$$tmp_root/infra"; \
	for stack in infra/gcp infra/ecosystem infra/onprem; do \
		terraform -chdir="$$stack" fmt -check -recursive; \
		cp -R "$$stack" "$$tmp_root/$$stack"; \
		terraform -chdir="$$tmp_root/$$stack" init -backend=false -input=false >/dev/null; \
		terraform -chdir="$$tmp_root/$$stack" validate; \
	done
	@if command -v go >/dev/null 2>&1; then \
		for mod in $$(find . -maxdepth 4 -name go.mod -not -path '*/node_modules/*' -exec dirname {} \;); do \
			(cd "$$mod" && go vet ./...); \
		done; \
	fi
	@if command -v cargo >/dev/null 2>&1; then \
		for crate in $$(find . -maxdepth 4 -name Cargo.toml -not -path '*/node_modules/*' -exec dirname {} \;); do \
			(cd "$$crate" && cargo check); \
		done; \
	fi
	@for overlay in k8s/base k8s/overlays/gcp-primary-mobile k8s/overlays/gcp-dr-mobile; do \
		kubectl kustomize "$$overlay" >/dev/null; \
	done

test:
	python3 -B -X utf8 scripts/run_test_suite.py

verify:
	bash scripts/verify_local.sh --verb create --env offline --json
	$(PYTHON) -B -X utf8 scripts/run_test_suite.py

plan:
	bash scripts/deploy.sh --verb preview --plane all --env offline --json

deploy:
	bash scripts/deploy.sh --verb change --plane all --env sandbox --confirm-live --json

teardown:
	bash scripts/teardown.sh --verb destroy --env offline --json
