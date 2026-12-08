#!/usr/bin/env bash
# Compare the Core API's database work and speed against a base commit (docs/pages/benchmarking.md).
# CI's result is the one to cite; a local run is for working only.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m bench.run "$@"
