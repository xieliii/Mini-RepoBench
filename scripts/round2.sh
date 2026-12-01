#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
action=${1:-run}
out=${2:-results/round2/replications/local}
runner=.cache/inference/bin/python
case "$action" in
  report) exec python3 -m bench.analysis_round2 --out "$out" ;;
  test|gold) exec scripts/reproduce.sh "$action" ;;
  audit|controls|run) ;;
  *) echo 'Usage: scripts/round2.sh {run|test|gold|audit|controls|report} [results/round2/directory]' >&2; exit 2 ;;
esac
offline=()
download=(--download)
if [[ ${BENCH_OFFLINE:-0} == 1 ]]; then
  export HF_HUB_OFFLINE=1
  offline=(--offline)
  download=()
fi
python3 -m bench.corpus prepare ${offline[@]+"${offline[@]}"}
if [[ "$action" == controls ]]; then
  exec python3 -m bench.audit_round2 --out "$out" --controls
fi
if [[ ! -x "$runner" ]]; then
  py=${BENCH_PYTHON:-python3.12}
  if ! command -v "$py" >/dev/null && [[ -z ${BENCH_PYTHON:-} ]]; then
    py="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3.12"
  fi
  "$py" -m venv .cache/inference
fi
wheels=.cache/inference-wheels
mkdir -p "$wheels"
if ! "$runner" -m pip install --disable-pip-version-check --no-index --find-links "$wheels" -r scripts/inference-requirements.txt; then
  [[ ${BENCH_OFFLINE:-0} != 1 ]] || { echo 'Missing offline inference wheels.' >&2; exit 1; }
  "$runner" -m pip download --only-binary=:all: --timeout 90 -d "$wheels" -r scripts/inference-requirements.txt
  "$runner" -m pip install --no-index --find-links "$wheels" -r scripts/inference-requirements.txt
fi
if [[ "$action" == audit ]]; then
  exec "$runner" -m bench.audit_round2 --out "$out" --check-tokens
fi
.cache/venv/bin/python -m pytest -q tests
python3 -m bench.corpus verify --offline
for model in general coder; do
  "$runner" -m bench.models_v2 "$model" ${download[@]+"${download[@]}"}
done
export HF_HUB_OFFLINE=1
"$runner" -m bench.round2 --out "$out" --freeze
if [[ ! -e "$out/gold.json" && ! -L "$out/gold.json" ]]; then
  cp .cache/verification.json "$out/gold.json"
fi
"$runner" -m bench.round2 --out "$out"
python3 -m bench.audit_round2 --out "$out" --controls
"$runner" -m bench.audit_round2 --out "$out" --check-tokens
python3 -m bench.analysis_round2 --out "$out"
