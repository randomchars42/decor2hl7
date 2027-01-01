.PHONY: baseline check check-unit check-reference mypy-report testrun

UNIT_TEST_MODULES := $(patsubst %.py,%,$(subst /,.,$(filter-out tests/reference/test_closure.py,$(wildcard tests/*/test_*.py))))
REFERENCE_WORKSPACE ?= ../test-workplace

check: check-unit check-reference

check-unit:
	python3 scripts/check_docs.py
	python3 -m mypy src tests
	python3 -m unittest $(UNIT_TEST_MODULES)

check-reference:
	DECOR2HL7_REFERENCE_WORKSPACE="$(REFERENCE_WORKSPACE)" python3 -m unittest tests.reference.test_closure
	$(MAKE) testrun

baseline:
	python3 scripts/update_reference_baseline.py

mypy-report:
	@{ \
		echo '=== Python ==='; \
		python --version; \
		echo; \
		echo '=== mypy ==='; \
		python -m mypy --version; \
		echo; \
		echo '=== configuration ==='; \
		grep -A100 '^\[tool\.mypy\]' pyproject.toml 2>/dev/null || true; \
		echo; \
		echo '=== mypy output ==='; \
		python -m mypy --show-error-codes --show-column-numbers src tests; \
		status=$$?; \
		echo; \
		echo "=== mypy exit status: $$status ==="; \
		true; \
	} > mypy-output.txt 2>&1
	@echo "Wrote mypy-output.txt"

testrun:
	python3 -m decor2hl7.specification.cli --root "$(REFERENCE_WORKSPACE)" check-cda-mapping && \
	python3 -m decor2hl7.specification.cli --root "$(REFERENCE_WORKSPACE)" setup-test --force \
		--scenario valid-reference-cases && \
	python3 -m decor2hl7.specification.cli --root "$(REFERENCE_WORKSPACE)" test-cda-mapping
