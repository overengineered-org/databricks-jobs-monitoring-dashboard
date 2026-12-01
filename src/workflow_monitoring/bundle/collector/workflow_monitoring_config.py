"""Load and validate the workflow monitoring configuration.

The collector runs this module on Databricks. The workflow-monitoring CLI imports the same module,
so a file that passes the CLI also passes the collector.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

CONFIGURATION_VERSION_2_MESSAGE = (
    "workflow-monitoring.yml uses version 2. Remove workspace_id and jobs_api_config, "
    "set version: 3, and set catalog and schema in the deployment block."
)
UNITY_CATALOG_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")
WORKSPACE_ID_PATTERN = re.compile(r"^[1-9][0-9]*$")


@dataclass(frozen=True)
class ServiceLevelAgreement:
    """A validated workflow completion schedule."""

    frequency: str
    completion_time: str
    timezone: str
    day_of_week: str | None = None
    first_deadline_date: date | None = None
    day_of_month: int | None = None


@dataclass(frozen=True)
class ConfiguredWorkflow:
    """One active workflow read from the configuration."""

    job_id: int
    sla: ServiceLevelAgreement


@dataclass(frozen=True)
class WorkflowMonitoringConfiguration:
    """Validated run-time configuration."""

    active_workflows: tuple[ConfiguredWorkflow, ...]
    configured_job_ids: frozenset[int] = frozenset()
    deployment: dict[str, Any] = field(default_factory=dict)


def validated_workspace_id(workspace_id: str) -> str:
    """Reject workspace IDs that could match no rows or no workspace."""

    if not WORKSPACE_ID_PATTERN.fullmatch(workspace_id):
        raise ValueError("workspace_id must contain only digits and cannot start with zero")
    return workspace_id


def validated_unity_catalog_identifier(identifier_name: str, identifier_value: str) -> str:
    """Reject catalog and schema names that need quoting."""

    if not UNITY_CATALOG_IDENTIFIER_PATTERN.fullmatch(identifier_value):
        raise ValueError(f"{identifier_name} is not a supported Unity Catalog identifier")
    return identifier_value


def load_workflow_monitoring_configuration(
    configuration_path: Path, schema_path: Path
) -> WorkflowMonitoringConfiguration:
    """Read and validate one configuration file."""

    return parse_workflow_monitoring_configuration(
        configuration_path.read_text(encoding="utf-8"), schema_path
    )


def parse_workflow_monitoring_configuration(
    configuration_text: str, schema_path: Path
) -> WorkflowMonitoringConfiguration:
    """Parse YAML, apply the JSON Schema, then check timezones and duplicate Job IDs.

    Every error is reported in one ValueError, one line per error, with its path.
    """

    try:
        document = yaml.safe_load(configuration_text)
    except yaml.YAMLError as error:
        raise ValueError(f"parse workflow monitoring configuration: {error}") from error

    if isinstance(document, dict) and document.get("version") == 2:
        raise ValueError(CONFIGURATION_VERSION_2_MESSAGE)

    _validate_configuration_schema(document, schema_path)

    default_timezone = document["default_timezone"]
    errors: list[str] = []
    if not _is_iana_timezone(default_timezone):
        errors.append(f'default_timezone: "{default_timezone}" is not an IANA timezone')

    active_workflows: list[ConfiguredWorkflow] = []
    first_index_by_job_id: dict[int, int] = {}
    for index, workflow in enumerate(document["workflows"]):
        job_id = workflow["job_id"]
        sla = workflow["sla"]
        timezone = sla.get("timezone") or default_timezone
        workflow_is_valid = True
        if job_id in first_index_by_job_id:
            errors.append(
                f"workflows[{index}].job_id: duplicates workflows[{first_index_by_job_id[job_id]}]"
            )
            workflow_is_valid = False
        else:
            first_index_by_job_id[job_id] = index
        if "timezone" in sla and not _is_iana_timezone(timezone):
            errors.append(f'workflows[{index}].sla.timezone: "{timezone}" is not an IANA timezone')
            workflow_is_valid = False
        if workflow_is_valid and workflow["monitoring_status"] == "active":
            first_deadline_date = sla.get("first_deadline_date")
            active_workflows.append(
                ConfiguredWorkflow(
                    job_id=job_id,
                    sla=ServiceLevelAgreement(
                        frequency=sla["frequency"],
                        completion_time=sla["completion_time"],
                        timezone=timezone,
                        day_of_week=sla.get("day_of_week"),
                        first_deadline_date=(
                            date.fromisoformat(first_deadline_date) if first_deadline_date else None
                        ),
                        day_of_month=sla.get("day_of_month"),
                    ),
                )
            )

    if errors:
        raise ValueError("workflow monitoring configuration is invalid:\n  " + "\n  ".join(errors))

    return WorkflowMonitoringConfiguration(
        active_workflows=tuple(active_workflows),
        configured_job_ids=frozenset(first_index_by_job_id),
        deployment=dict(document.get("deployment") or {}),
    )


def workflow_sla_config_rows(
    configuration: WorkflowMonitoringConfiguration,
    workspace_id: str,
    config_changed_at: datetime,
) -> list[dict[str, Any]]:
    """Build one table row for each active workflow."""

    return [
        {
            "workspace_id": workspace_id,
            "configured_order": configured_order,
            "configured_job_id": str(workflow.job_id),
            "frequency": workflow.sla.frequency,
            "completion_time": workflow.sla.completion_time,
            "timezone": workflow.sla.timezone,
            "day_of_week": workflow.sla.day_of_week,
            "first_deadline_date": workflow.sla.first_deadline_date,
            "day_of_month": workflow.sla.day_of_month,
            "config_changed_at": config_changed_at,
        }
        for configured_order, workflow in enumerate(configuration.active_workflows, start=1)
    ]


def _validate_configuration_schema(document: Any, schema_path: Path) -> None:
    """Use the same schema that provides editor completion."""

    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except (json.JSONDecodeError, SchemaError) as error:
        raise ValueError(f"load workflow monitoring schema: {error}") from error

    validation_errors = sorted(
        Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document),
        key=lambda error: [(isinstance(part, str), part) for part in error.absolute_path],
    )
    if not validation_errors:
        return

    lines: list[str] = []
    for error in validation_errors:
        path = error.json_path.removeprefix("$").removeprefix(".") or "root"
        if error.validator == "not" and error.validator_value is True:
            # A frequency rule forbids this field with {"not": true}. Name the frequency.
            sla = document
            for part in list(error.absolute_path)[:-1]:
                sla = sla[part]
            lines.append(f"{path}: not allowed when frequency is {sla.get('frequency')}")
        else:
            lines.append(f"{path}: {error.message}")
    raise ValueError(
        "workflow monitoring configuration does not match schema:\n  " + "\n  ".join(lines)
    )


def _is_iana_timezone(timezone_name: str) -> bool:
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True
