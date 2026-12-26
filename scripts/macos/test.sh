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
python -X faulthandler - -v \
  test_captcha_solver test_behavior_captcha test_booking test_booking_limits \
  test_desktop_bridge test_runtime_macos test_platform_support test_macos_web test_local_web \
  test_event_notifications test_preflight_notifications \
  test_captcha_guard_integration.CaptchaGuardIntegrationTests.test_pump_delivers_real_worker_completion_without_native_update \
  test_account_deadline test_plan_regressions test_reminder_runtime test_statistics_runtime \
  test_order_sync_optimization test_cancelled_rebooking test_cancelled_endpoint_cache \
  test_multi_ledger test_orders test_orders_detail_state test_order_display_priority \
  test_queue_engine test_queue_runner test_queue_preflight_runtime test_queue_slot_preview \
  test_weekly_bridge test_weekly_runtime <<'PY'
import faulthandler
import runpy
import sys
import unittest


class BoundedResult(unittest.TextTestResult):
    def startTest(self, test):
        faulthandler.dump_traceback_later(180, exit=True)
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        faulthandler.dump_traceback_later(180, exit=True)


# Cover imports, fixtures and gaps between tests as well as each test body.
# The watchdog exits with a failure after printing every Python thread stack.
unittest.TextTestRunner.resultclass = BoundedResult
sys.argv[0] = 'tests/run.py'
faulthandler.dump_traceback_later(180, exit=True)
try:
    runpy.run_path('tests/run.py', run_name='__main__')
finally:
    faulthandler.cancel_dump_traceback_later()
PY
