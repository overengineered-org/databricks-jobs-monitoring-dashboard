# Manual setup

Use this page to deploy the bundle with the Databricks CLI only, without the `workflow-monitoring`
CLI. The CLI does the same steps for you, so prefer the [Quickstart](../README.md#quickstart).

You need the Databricks CLI and Git, and a signed-in profile.

## 1. Get the bundle

The bundle is the folder `src/workflow_monitoring/bundle/` of a release tag. Copy it somewhere
outside Git, so the Databricks CLI syncs every file:

```sh
git clone --depth 1 --branch v0.5.0 \
  https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard.git /tmp/jobs-monitoring
cp -R /tmp/jobs-monitoring/src/workflow_monitoring/bundle ~/jobs-monitoring-bundle
cd ~/jobs-monitoring-bundle
```

## 2. Set your values

```sh
PROFILE=DEFAULT
WAREHOUSE_ID=1234567890abcdef
```

To find them, run `databricks auth profiles`, `databricks warehouses list --profile "$PROFILE"`,
and `databricks jobs list --profile "$PROFILE"`.

Save the warehouse for each target. Add any other bundle variable from `databricks.yml` to the
same file, for example `"catalog": "ops"`:

```sh
mkdir -p .databricks/bundle/dev .databricks/bundle/prod
printf '{"warehouse_id": "%s"}\n' "$WAREHOUSE_ID" > .databricks/bundle/dev/variable-overrides.json
cp .databricks/bundle/dev/variable-overrides.json .databricks/bundle/prod/
```

## 3. Add the Jobs

Edit `workflow-monitoring.yml` in the bundle folder:

```yaml
workflows:
  - job_id: 123456
    monitoring_status: active
    sla:
      frequency: daily
      completion_time: "06:00"
```

`bundle validate` does not check this file. The collector run checks it and lists every error.

## 4. Deploy

The deploy and run commands create workspace resources and run serverless compute:

```sh
databricks bundle validate --strict -t dev --profile "$PROFILE"
databricks bundle deploy -t dev --profile "$PROFILE"
databricks bundle run workflow_monitoring_jobs_api_collector -t dev --profile "$PROFILE"
```

For prod, complete [Deploy to production](../README.md#deploy-to-production). Add `run_as` under
`targets.prod` in `databricks.yml` yourself, then deploy with `-t prod`. Development mode pauses
the collector schedule, so in dev run the collector again after each change.
