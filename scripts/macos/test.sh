#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
test "$(uname -sm)" = "Darwin arm64"
sw_vers
uname -m
export FITNESS_OFFLINE_STORAGE=1
export TZ=Asia/Shanghai
mkdir -p .publish
profile=$(mktemp -d "$PWD/.publish/macos-tests.XXXXXX")
trap 'rm -rf "$profile"' EXIT
export LOCALAPPDATA="$profile"
# These public tests use synthetic accounts, isolated stores and mocked APIs.
# Windows native notification, tray and DPAPI tests stay in the Windows job.
python -X faulthandler tests/run.py -v \
  test_captcha_solver test_behavior_captcha test_booking test_booking_limits \
  test_desktop_bridge test_runtime_macos test_platform_support test_macos_web test_local_web \
  test_event_notifications test_preflight_notifications \
  test_account_deadline test_plan_regressions test_reminder_runtime test_statistics_runtime \
  test_order_sync_optimization test_cancelled_rebooking test_cancelled_endpoint_cache \
  test_multi_ledger test_orders test_orders_detail_state test_order_display_priority \
  test_queue_engine test_queue_runner test_queue_preflight_runtime test_queue_slot_preview \
  test_weekly_bridge test_weekly_runtime
