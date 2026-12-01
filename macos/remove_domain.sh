#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
source macos/common.sh
source shared/edit_route.sh remove-domain "$@"
