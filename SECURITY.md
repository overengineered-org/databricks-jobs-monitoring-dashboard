# Security policy

## Report a vulnerability

Do not open a public issue for a security problem. Report it privately on GitHub:

1. Open the repository's **Security** tab.
2. Select **Report a vulnerability**.
3. Describe the problem, the affected version, and the steps to reproduce it.

Do not include real workspace URLs, tokens, or other credentials in the report. Use fake values.

The maintainers answer as soon as they can and agree a disclosure date with you.

## Supported versions

Only the latest release gets security fixes. Upgrade the CLI, as the
[README](README.md#upgrade) describes.

## Scope

In scope:

- The `workflow-monitoring` CLI in `src/workflow_monitoring/cli.py`
- The packaged bundle in `src/workflow_monitoring/bundle/`, including the collector and its
  config rules
- The GitHub workflows in `.github/workflows/`

Out of scope: Databricks itself, the Databricks CLI, and your workspace configuration. Report
those to Databricks.
