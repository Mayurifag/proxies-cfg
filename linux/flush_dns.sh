#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source linux/common.sh
assert_root "$@"
exec resolvectl flush-caches
