# Databricks Jobs Monitoring Dashboard

Monitor the Databricks [Lakeflow Jobs](https://docs.databricks.com/aws/en/jobs/monitor) that
matter to your team in one AI/BI dashboard: current health, failures, run duration, and SLA
deadlines that were met or missed.

You install one command-line tool. It deploys everything into your workspace:

```text
workflow-monitoring.yml        your Jobs and their SLAs, in your own repository
  -> collector Job             polls the Jobs API every 5 minutes on serverless compute
  -> three Delta tables        governed by Unity Catalog
  -> one AI/BI dashboard       shared with a group you choose
```

Lakeflow Jobs shows run history one Job at a time, and system tables can lag. This project reads
the Jobs API for only the Jobs you select, so the view stays fresh and focused.

## Quickstart

A first deploy takes about 10 minutes.

**1. Check the prerequisites:** the
[Databricks CLI](https://docs.databricks.com/dev-tools/cli/install) 1.22.1 or later, and Python
3.11 or later. You need no other tool. On macOS with Homebrew:

```sh
brew tap databricks/tap
brew install databricks python
```

**2. Sign in to your workspace.** Skip this if `databricks auth profiles` already shows a valid
profile.

```sh
databricks auth login --host https://dbc-1234.cloud.databricks.com
```

**3. Install `workflow-monitoring`:**

```sh
curl -fsSL https://raw.githubusercontent.com/overengineered-org/databricks-jobs-monitoring-dashboard/v0.5.0/install.sh | sh
```

The installer uses only Python. It puts the tool in a private virtual environment under
`~/.local/share/workflow-monitoring/` and the command in `~/.local/bin/`. It never uses `sudo`.
If you already use [uv](https://docs.astral.sh/uv/) or pipx, install the same release with
`uv tool install git+https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard@v0.5.0`
or the matching `pipx install` command instead.

On Windows, install into a virtual environment yourself:

```powershell
py -m venv $HOME\workflow-monitoring
& $HOME\workflow-monitoring\Scripts\pip install https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard/archive/refs/tags/v0.5.0.tar.gz
& $HOME\workflow-monitoring\Scripts\workflow-monitoring --version
```

**4. Deploy from a project folder.** Use a new folder, or a folder in your team's repository:

```sh
mkdir jobs-monitoring && cd jobs-monitoring
workflow-monitoring deploy
```

`deploy` walks you through the setup:

1. It creates `workflow-monitoring.yml`.
2. You pick one of your signed-in Databricks profiles. The tool never picks one for you.
3. You tick the Jobs to monitor. Each gets an active daily SLA at `06:00`.
4. You pick the SQL warehouse that runs the dashboard queries.
5. It validates the bundle and asks you to confirm.
6. It deploys to the `dev` target and runs the collector once.

**5. Open the dashboard:**

```sh
workflow-monitoring open
```

Commit `workflow-monitoring.yml` to your repository. It is the only file your project needs.

## Commands

| Command | What it does | Touches the workspace |
| --- | --- | --- |
| `workflow-monitoring deploy` | Check the config, deploy, and in dev run the collector once. | Creates resources and runs compute |
| `workflow-monitoring select-jobs` | Tick more Jobs to monitor. | Reads the Jobs list |
| `workflow-monitoring validate` | Check `workflow-monitoring.yml` offline, for example in CI. | No |
| `workflow-monitoring open` | Open the deployed dashboard. | No |
| `workflow-monitoring destroy` | Delete the collector Job and dashboard. The tables stay. | Deletes resources |

| Option | Commands | Use |
| --- | --- | --- |
| `--project-dir <path>` | All | The folder with `workflow-monitoring.yml`. Default: the current folder. |
| `--profile <name>` | All except `validate` | Use this Databricks profile instead of picking one. |
| `--target dev\|prod` | `deploy`, `open`, `destroy` | Choose the bundle target. Default: `dev`. |
| `--warehouse-id <id>` | `deploy` | Use and save this SQL warehouse for the target. |
| `--yes` | `deploy`, `destroy` | Ask no questions. |
| `--name-contains <text>` | `select-jobs` | Show only Jobs whose name has this text. |
| `--completion-time <HH:MM>` | `select-jobs` | Daily SLA time for the new Jobs. |
| `--dry-run` | `select-jobs` | Print the new entries and write nothing. |

Every command checks `workflow-monitoring.yml` with the collector's own rules before it calls
Databricks. A config that passes the CLI also passes the collector.

## Configure

`workflow-monitoring.yml` holds everything you change. Editors with the YAML language server
complete and check it while you type.

```yaml
version: 3
default_timezone: "Australia/Melbourne"

deployment:                      # Optional. Defaults shown in the table below.
  catalog: ops
  schema: job_monitoring

workflows:
  # orders nightly
  - job_id: 123456
    monitoring_status: active    # Set to inactive to pause monitoring and keep the entry.
    sla:
      frequency: daily
      completion_time: "06:00"
```

After a change, run `workflow-monitoring deploy` again. In prod, the next scheduled collector run
applies it.

### SLA schedules

Every workflow needs a `completion_time` in `HH:MM`. `timezone` is optional and defaults to
`default_timezone`.

| Frequency | Extra field |
| --- | --- |
| `daily` | None |
| `weekly` | `day_of_week`, for example `monday` |
| `fortnightly` | `first_deadline_date`, for example `"2026-01-12"` |
| `monthly` | `day_of_month`, 1 to 31. Short months use their final day. |

The dashboard reports each deadline as `Pending` (not arrived yet), `Met` (a successful run
completed before it), or `Missed`. A later success does not rewrite a historical miss.

### Deployment settings

| Field | Default | Use |
| --- | --- | --- |
| `catalog` | `workflow_monitoring` | Where the collector writes its three tables. |
| `schema` | `lakeflow_jobs` | Where the collector writes its three tables. |
| `create_catalog_and_schema_if_missing` | `true` | Set `false` to use an existing catalog and schema. |
| `dashboard_display_name` | `Databricks Workflow Monitoring Dashboard` | Dashboard name and collector Job name prefix. |
| `dashboard_viewer_group` | `users` | Group that can view the dashboard. |
| `prod_service_principal` | None | Application ID of the service principal that runs prod. |

The SQL warehouse is not in this file. `deploy` asks for it once per target and saves it on your
machine. In CI, pass `--warehouse-id`.

## Deploy to production

1. Set `deployment.prod_service_principal` to the application ID of a service principal.
2. Grant that service principal access to the monitored Jobs, the catalog and schema, the SQL
   warehouse, and dashboard refresh.
3. Confirm `deployment.dashboard_viewer_group`.
4. Deploy:

```sh
workflow-monitoring deploy --target prod
```

The prod target unpauses the collector schedule, so the collector runs every 5 minutes. Without
`prod_service_principal`, prod runs as the deploying user.

### Deploy from CI

Without `--profile`, the CLI uses the Databricks CLI environment variables when `DATABRICKS_HOST`
is set:

```sh
export DATABRICKS_HOST=https://dbc-1234.cloud.databricks.com
export DATABRICKS_CLIENT_ID=00000000-0000-0000-0000-000000000000
export DATABRICKS_CLIENT_SECRET="$SERVICE_PRINCIPAL_SECRET"
curl -fsSL https://raw.githubusercontent.com/overengineered-org/databricks-jobs-monitoring-dashboard/v0.5.0/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
workflow-monitoring validate
workflow-monitoring deploy --target prod --warehouse-id 1234567890abcdef --yes
```

## Upgrade

Run the installer of the new release, then deploy each target you use:

```sh
curl -fsSL https://raw.githubusercontent.com/overengineered-org/databricks-jobs-monitoring-dashboard/v<new-version>/install.sh | sh
workflow-monitoring deploy
```

Read the [release notes](https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard/releases)
first. The "Upgrade steps" section lists any action that a release needs.

### From a clone of this repository (v0.4.x and earlier)

Earlier releases asked you to clone or fork this repository. To move to the CLI:

1. Install the CLI, as in [Quickstart step 3](#quickstart).
2. Copy your clone's `workflow-monitoring.yml` into your project folder.
3. If you changed variable defaults in the clone's `databricks.yml`, set the same values in the
   [deployment block](#deployment-settings).
4. If you added `run_as` for prod, set `deployment.prod_service_principal` instead.
5. Run `workflow-monitoring deploy` for each target. It asks for the SQL warehouse once more.

The bundle name stays `workflow_monitoring`, so the deploy updates your existing Job, tables, and
dashboard.

## Uninstall

```sh
workflow-monitoring destroy --target dev
rm -rf ~/.local/share/workflow-monitoring ~/.local/bin/workflow-monitoring ~/.cache/workflow-monitoring
```

`destroy` deletes the collector Job and the dashboard. It keeps the three tables, so no history is
lost by accident. To delete them, run this in the SQL editor:

```sql
DROP TABLE <catalog>.<schema>.workflow_run_api_state;
DROP TABLE <catalog>.<schema>.workflow_job_api_state;
DROP TABLE <catalog>.<schema>.workflow_sla_config;
```

## What the dashboard answers

- Which selected Jobs need attention now?
- Which runs failed or did not complete successfully?
- Which SLA deadlines were met, missed, or completed late?
- How are success rate and run duration changing?
- Is Jobs API collection healthy and current?

## Limits

Five minutes is a polling target, not real-time alerting. Run state follows the 60-day Jobs API
history window. Runs outside that window, or no longer returned by the API, are removed instead of
being shown with stale state. Cost, task details, parameters, identities, and notebook output are
out of scope.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `workflow-monitoring.yml is invalid` | Fix each listed line. Each error names its path, for example `workflows[0].sla.day_of_week`. |
| Storage creation denied | Grant namespace rights, or set `create_catalog_and_schema_if_missing: false` and use an existing catalog and schema. |
| Dashboard data stale | Check the collector schedule, its latest run, and the run identity's access. |
| `No dev deploy found` | `open` and `destroy` use the state of an earlier `deploy` on this machine. Run `deploy` first. |

The collector reads the config before it writes any table. A bad config fails the run, and the
tables keep the last good data. Collector errors per Job are stored in `workflow_job_api_state`.

The CLI keeps the rendered bundle and the saved warehouse under
`~/.cache/workflow-monitoring/` (or `$XDG_CACHE_HOME`), outside your repository. Deleting that
folder is safe. The next `deploy` asks for the warehouse again.

### Remove data from an old workspace

Retention deletes only rows of the current workspace. Rows from a workspace you no longer monitor
stay. Delete them with one statement per table:

```sql
DELETE FROM <catalog>.<schema>.workflow_run_api_state WHERE workspace_id = '<old-workspace-id>';
DELETE FROM <catalog>.<schema>.workflow_job_api_state WHERE workspace_id = '<old-workspace-id>';
DELETE FROM <catalog>.<schema>.workflow_sla_config WHERE workspace_id = '<old-workspace-id>';
```

## More

| Goal | Read |
| --- | --- |
| Deploy the bundle without the CLI | [Manual setup](docs/manual-setup.md) |
| Try the dashboard with sample Jobs | [Fast Logistics example](examples/fast-logistics/README.md) |
| Change this project | [Contributing](CONTRIBUTING.md) |
| Publish a version | [Releasing](RELEASING.md) |

## License

[Apache License 2.0](LICENSE).
