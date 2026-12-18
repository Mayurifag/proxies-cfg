#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source macos/common.sh
assert_root "$@"
update_releases
