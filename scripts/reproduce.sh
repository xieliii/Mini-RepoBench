#!/bin/bash
# Fresh experiments default to a separate output directory.
set -eu
cd "$(dirname "$0")/.."
action=${1:-run}
out=${2:-results/reproduction}
if [[ ${BENCH_OFFLINE:-0} == 1 ]]; then
  export HF_HUB_OFFLINE=1
fi
case "$action" in
  report) exec python3 -m bench.analysis --out "$out" ;;
  logs) exec python3 -m bench.audit --out "$out" --logs-only ;;
  run|test|audit|gold|controls) ;;
  *) echo 'Usage: scripts/reproduce.sh {run|test|audit|gold|controls|report|logs} [output-directory]' >&2; exit 2 ;;
esac
if [[ ${BENCH_OFFLINE:-0} == 1 ]]; then
  python3 -m bench.corpus prepare --offline
else
  python3 -m bench.corpus prepare
fi
if [[ "$action" == test ]]; then
  exec .cache/venv/bin/python -m pytest -q tests
fi
if [[ "$action" == gold ]]; then
  exec python3 -m bench.corpus verify --offline
fi
if [[ "$action" == controls ]]; then
  exec python3 -m bench.audit --out "$out" --controls-only
fi
if [[ "$action" == audit ]]; then
  exec python3 -m bench.audit --out "$out"
fi
python3 -m bench.corpus verify --offline
.cache/venv/bin/python -m pytest -q tests
runner=.cache/inference/bin/python
if [[ ! -x "$runner" ]]; then
  py=${BENCH_PYTHON:-python3.12}
  if ! command -v "$py" >/dev/null && [[ -z ${BENCH_PYTHON:-} ]]; then
    py="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3.12"
  fi
  "$py" -m venv .cache/inference
fi
wheelhouse=.cache/inference-wheels
mkdir -p "$wheelhouse"
if ! "$runner" -m pip install --disable-pip-version-check --no-index --find-links "$wheelhouse" -r scripts/inference-requirements.txt; then
  [[ ${BENCH_OFFLINE:-0} != 1 ]] || { echo 'Missing offline inference wheels.' >&2; exit 1; }
  "$runner" -m pip download --only-binary=:all: --timeout 90 -d "$wheelhouse" -r scripts/inference-requirements.txt
  "$runner" -m pip install --no-index --find-links "$wheelhouse" -r scripts/inference-requirements.txt
fi
"$runner" -m bench.model
"$runner" -m bench.experiment --out "$out"
python3 -m bench.analysis --out "$out"
audit_file=$(mktemp "$out/.audit-XXXXXX")
trap 'rm -f -- "$audit_file"' EXIT
"$runner" -m bench.audit --out "$out" --check-tokens > "$audit_file"
mv "$audit_file" "$out/audit.json"
cat "$out/audit.json"
python3 -m bench.audit --out "$out" --controls-only
