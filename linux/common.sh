#!/bin/bash
# Linux-specific helpers. Sourced after caller cd's to repo root.

source shared/runtime.sh

SERVICE_NAME=proxies-cfg-singbox

restart_service=(systemctl restart "$SERVICE_NAME")
