#!/bin/sh
# Local, non-deploying smoke test. No real bot or wallet operations.
set -eu
cd "$(dirname "$0")/.."
python=${ADS_TEST_PYTHON:-.venv/bin/python}
tmp=$(mktemp -d)
trap 'rm -f -- "$tmp/check.sqlite3" "$tmp/migrations.log"; rmdir -- "$tmp"' EXIT
export DATABASE_URL="sqlite:///$tmp/check.sqlite3" APP_ENV=test PYTHONDONTWRITEBYTECODE=1
export REWARDED_ADS_EARN_ROOT=0 REWARDED_ADS_ENTRY=0 REWARDED_ADS_MISSION=0 REWARDED_ADS_ALLOW_CREDITS=0
export REWARDED_ADS_PRODUCTION_CREDITS=0
export SENTRY_DSN= TELEGRAM_BOT_TOKEN=
unset REWARDED_ADS_TEST_DATABASE_URL
if ! "$python" -m alembic upgrade head >"$tmp/migrations.log" 2>&1; then
  printf '%s\n' "Migration failed; check your Alembic dependencies and configuration."
  exit 1
fi
"$python" -m app.ad_report_delivery --dry-run
"$python" -m unittest \
  tests.test_rewarded_ads_rules tests.test_rewarded_ads_media \
  tests.test_rewarded_ads_availability tests.test_rewarded_ads_context \
  tests.test_rewarded_ads_service tests.test_admin_rewarded_ads \
  tests.test_admin_system_settings tests.test_ad_reports tests.test_telegram_bot \
  tests.test_mission_engine_accept tests.test_solo_location_proof \
  tests.test_geo_spawn tests.test_content_contract
cd ..
node --test tests/rewardedAds.test.ts
./node_modules/.bin/tsc -b --pretty false
