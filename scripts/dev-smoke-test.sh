#!/bin/sh
# Smoke test one Git ref (branch or tag) end to end against a real dev target.
#
#   sh dev-smoke-test.sh <databricks-profile> [git-ref]
#
# Run it in an empty folder. It installs the CLI from the ref with install.sh, then runs deploy,
# open, a second deploy, and validate. It never runs destroy. The first deploy creates the dev
# Job, tables, and dashboard and runs the collector once, so it uses serverless compute and a
# SQL warehouse. Deploy asks you to tick Jobs, choose a warehouse, and confirm.
set -eu

repository="https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard"
raw_repository="https://raw.githubusercontent.com/overengineered-org/databricks-jobs-monitoring-dashboard"

[ "$#" -ge 1 ] && [ -n "$1" ] || {
  echo "usage: sh dev-smoke-test.sh <databricks-profile> [git-ref]" >&2
  exit 2
}
profile="$1"
ref="${2:-main}"
bin_directory="${WORKFLOW_MONITORING_BIN:-$HOME/.local/bin}"
cli="$bin_directory/workflow-monitoring"

step() {
  printf '\n==> %s\n' "$1"
}

command -v databricks >/dev/null 2>&1 || {
  echo "error: install the Databricks CLI first: https://docs.databricks.com/dev-tools/cli/install" >&2
  exit 1
}

step "Install workflow-monitoring from $ref"
curl -fsSL "$raw_repository/$ref/install.sh" |
  WORKFLOW_MONITORING_SOURCE="$repository/archive/$ref.tar.gz" sh
"$cli" --version

step "Deploy to dev with profile $profile (tick Jobs, choose a warehouse, confirm)"
"$cli" deploy --profile "$profile"
# Deploy exits 0 when the picker was cancelled, so check that a Job was really added.
grep -q "^[[:space:]]*- job_id:" workflow-monitoring.yml || {
  echo "error: no Job was ticked, so nothing was deployed. Run this script again and press space to tick a Job." >&2
  exit 1
}

step "Open the dashboard"
"$cli" open --profile "$profile"

step "Deploy again (it should not ask for a warehouse)"
"$cli" deploy --profile "$profile"

step "Validate the configuration offline"
"$cli" validate

step "All steps passed in $(pwd)"
echo "Nothing was destroyed. To remove the dev deployment later: $cli destroy --profile $profile"
