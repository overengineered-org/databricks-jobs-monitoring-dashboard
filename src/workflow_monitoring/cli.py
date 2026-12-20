"""Monitor Databricks Lakeflow Jobs with a Jobs API collector and an AI/BI dashboard.

The package ships the Databricks bundle. Your project folder holds only workflow-monitoring.yml.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from workflow_monitoring.bundle.collector.workflow_monitoring_config import (
    WorkflowMonitoringConfiguration,
    parse_workflow_monitoring_configuration,
)

DISTRIBUTION_NAME = "databricks-jobs-monitoring-dashboard"
REPOSITORY_URL = "https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard"
MINIMUM_DATABRICKS_CLI_VERSION = (1, 22, 1)
BUNDLE_SOURCE = Path(__file__).resolve().parent / "bundle"
CONFIGURATION_FILE_NAME = "workflow-monitoring.yml"
SCHEMA_PATH = BUNDLE_SOURCE / "collector" / "workflow-monitoring.schema.json"
SCHEMA_REPOSITORY_PATH = "src/workflow_monitoring/bundle/collector/workflow-monitoring.schema.json"
COLLECTOR_JOB_KEY = "workflow_monitoring_jobs_api_collector"
DASHBOARD_KEY = "workflow_monitoring"
BUNDLE_TARGETS = ("dev", "prod")
DEFAULT_COMPLETION_TIME = "06:00"
# Bundle variables that the deployment block of workflow-monitoring.yml can set.
DEPLOYMENT_VARIABLES = (
    "catalog",
    "schema",
    "create_catalog_and_schema_if_missing",
    "dashboard_display_name",
    "dashboard_viewer_group",
)
WORKFLOWS_KEY_PATTERN = re.compile(r"^workflows:[ \t]*(#.*)?$")
EMPTY_WORKFLOWS_PATTERN = re.compile(r"^workflows:[ \t]*\[[ \t]*\]([ \t]*(?:#.*)?)$", re.MULTILINE)
LIST_ITEM_INDENT_PATTERN = re.compile(r"^([ \t]*)- ")
COMPLETION_TIME_PATTERN = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
SIGN_IN_HINT = (
    "Sign in to your workspace with 'databricks auth login --host <workspace-url>', "
    "then run this command again."
)


class CommandError(Exception):
    """A failure that the CLI reports as one message and exit code 1."""


@dataclass(frozen=True)
class WorkspaceJob:
    """One Job returned by the Jobs API."""

    job_id: int
    name: str


@dataclass(frozen=True)
class Prompts:
    """The interactive questions, replaceable in tests."""

    choose_one: Callable[[str, Sequence[tuple[str, str]]], str | None]
    choose_jobs: Callable[[Sequence[WorkspaceJob], set[int]], list[int]]
    confirm: Callable[[str], bool]


# Databricks CLI calls


def _run_databricks(
    arguments: list[str], *, capture: bool, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["databricks", *arguments], capture_output=capture, text=True, check=False, cwd=cwd
        )
    except FileNotFoundError as error:
        raise CommandError(
            "Databricks CLI not found. Install it from "
            "https://docs.databricks.com/dev-tools/cli/install, then try again."
        ) from error


def _databricks_json(arguments: list[str]) -> Any:
    completed = _run_databricks([*arguments, "--output", "json"], capture=True)
    command_text = " ".join(["databricks", *arguments[:2]])
    if completed.returncode != 0:
        raise CommandError(f"{command_text} failed: {completed.stderr.strip()}")
    try:
        return json.loads(completed.stdout or "null")
    except json.JSONDecodeError as error:
        raise CommandError(f"{command_text} returned invalid JSON: {error}") from error


def _profile_options(profile: str | None) -> list[str]:
    # No profile means the Databricks CLI uses DATABRICKS_HOST and its credential variables.
    return ["--profile", profile] if profile else []


def check_databricks_cli() -> None:
    """Stop early when the Databricks CLI is missing or older than the bundle needs."""

    version_text = _databricks_json(["version"])["Version"]
    # Source builds report 0.0.0-dev and have every current feature.
    if "dev" in version_text:
        return
    installed = tuple(int(part) for part in re.findall(r"\d+", version_text)[:3])
    if installed < MINIMUM_DATABRICKS_CLI_VERSION:
        minimum = ".".join(str(part) for part in MINIMUM_DATABRICKS_CLI_VERSION)
        raise CommandError(f"Databricks CLI {version_text} is too old. Install {minimum} or later.")


def resolve_profile(profile: str | None, prompts: Prompts) -> str | None:
    """Return the profile to use, or None for environment variable auth.

    The user always picks the profile. The CLI never picks one for them. A profile in
    DATABRICKS_CONFIG_PROFILE is the user's own choice, as it is for the Databricks CLI.
    """

    profile = profile or os.environ.get("DATABRICKS_CONFIG_PROFILE")
    if profile or os.environ.get("DATABRICKS_HOST"):
        if _run_databricks(
            ["current-user", "me", *_profile_options(profile)], capture=True
        ).returncode:
            raise CommandError(f"Databricks authentication failed. {SIGN_IN_HINT}")
        return profile

    profiles = _databricks_json(["auth", "profiles"]).get("profiles") or []
    choices = [
        (f"{entry['name']} ({entry.get('host', 'unknown host')})", entry["name"])
        for entry in profiles
        if entry.get("valid")
    ]
    if not choices:
        raise CommandError(f"No signed-in Databricks profile found. {SIGN_IN_HINT}")
    selected = prompts.choose_one("Databricks profile:", choices)
    if not selected:
        raise CommandError("No profile selected.")
    return selected


def list_workspace_jobs(profile: str | None) -> list[WorkspaceJob]:
    """Read every Job in the workspace with the read-only Jobs list API."""

    job_documents = _databricks_json(["jobs", "list", *_profile_options(profile)]) or []
    jobs = [
        WorkspaceJob(
            job_id=int(job_document["job_id"]),
            name=str(job_document.get("settings", {}).get("name") or "(unnamed)"),
        )
        for job_document in job_documents
    ]
    return sorted(jobs, key=lambda job: (job.name.casefold(), job.job_id))


def choose_warehouse_id(profile: str | None, target: str, prompts: Prompts) -> str:
    """Let the user pick the SQL warehouse for one target."""

    warehouses = _databricks_json(["warehouses", "list", *_profile_options(profile)]) or []
    if not warehouses:
        raise CommandError("No SQL warehouse found. Create one in the workspace, then try again.")
    warehouse_id = prompts.choose_one(
        f"SQL warehouse for the {target} dashboard:",
        [(f"{warehouse['name']} ({warehouse['id']})", warehouse["id"]) for warehouse in warehouses],
    )
    if not warehouse_id:
        raise CommandError("No SQL warehouse selected.")
    return warehouse_id


# Project files


def configuration_path(project_directory: Path) -> Path:
    return project_directory / CONFIGURATION_FILE_NAME


def schema_url() -> str:
    """Return the schema of this release, for editor completion in the user's project."""

    return f"{REPOSITORY_URL.replace('github.com', 'raw.githubusercontent.com')}/v{version(DISTRIBUTION_NAME)}/{SCHEMA_REPOSITORY_PATH}"


def ensure_configuration(project_directory: Path) -> Path:
    """Create workflow-monitoring.yml from the packaged template when the project has none."""

    if not project_directory.is_dir():
        raise CommandError(f"{project_directory} is not a folder.")
    path = configuration_path(project_directory)
    if not path.exists():
        template_lines = (BUNDLE_SOURCE / CONFIGURATION_FILE_NAME).read_text("utf-8").splitlines()
        # The packaged template points at the schema inside the bundle. Point at the release.
        template_lines[0] = f"# yaml-language-server: $schema={schema_url()}"
        path.write_text("\n".join(template_lines) + "\n", encoding="utf-8")
        print(f"Created {path}.")
    return path


def read_configuration(project_directory: Path) -> tuple[str, WorkflowMonitoringConfiguration]:
    """Read and validate workflow-monitoring.yml with the collector rules."""

    path = configuration_path(project_directory)
    if not path.is_file():
        raise CommandError(
            f"{path} not found. Run 'workflow-monitoring select-jobs' or "
            "'workflow-monitoring deploy' in your project folder, or pass --project-dir."
        )
    text = path.read_text(encoding="utf-8")
    try:
        return text, parse_workflow_monitoring_configuration(text, SCHEMA_PATH)
    except ValueError as error:
        raise CommandError(
            f"{path} is invalid. Fix it, then run the command again.\n{error}"
        ) from error


def state_directory(project_directory: Path) -> Path:
    """Return the folder that holds the rendered bundle and local deploy state.

    It lives outside the project, so it never enters the project's Git repository. The
    Databricks CLI honors .gitignore when it syncs files, so an ignored folder inside the
    repository could sync nothing.
    """

    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    resolved = project_directory.resolve()
    project_hash = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    return cache_root / "workflow-monitoring" / f"{resolved.name or 'root'}-{project_hash}"


def overrides_path(bundle_directory: Path, target: str) -> Path:
    """Return the bundle variable file that the Databricks CLI reads for one target."""

    return bundle_directory / ".databricks" / "bundle" / target / "variable-overrides.json"


def saved_warehouse_id(bundle_directory: Path, target: str) -> str | None:
    path = overrides_path(bundle_directory, target)
    if not path.is_file():
        return None
    try:
        overrides = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return overrides.get("warehouse_id") if isinstance(overrides, dict) else None


def write_overrides(
    bundle_directory: Path, target: str, warehouse_id: str, deployment: dict[str, Any]
) -> None:
    """Write the warehouse and the deployment block as bundle variables for one target."""

    overrides: dict[str, str] = {"warehouse_id": warehouse_id}
    for name in DEPLOYMENT_VARIABLES:
        if name in deployment:
            value = deployment[name]
            overrides[name] = str(value).lower() if isinstance(value, bool) else str(value)
    path = overrides_path(bundle_directory, target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(overrides, indent=2) + "\n", encoding="utf-8")


def render_bundle(project_directory: Path, deployment: dict[str, Any]) -> Path:
    """Copy the packaged bundle and the project config into the state folder.

    Local Databricks state in .databricks/ stays. Every other file is replaced, so the state
    folder always matches the installed release.
    """

    bundle_directory = state_directory(project_directory)
    bundle_directory.mkdir(parents=True, exist_ok=True)
    for child in bundle_directory.iterdir():
        if child.name == ".databricks":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()
    shutil.copytree(
        BUNDLE_SOURCE,
        bundle_directory,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", ".databricks"),
    )
    shutil.copyfile(
        configuration_path(project_directory), bundle_directory / CONFIGURATION_FILE_NAME
    )
    service_principal = deployment.get("prod_service_principal")
    if service_principal:
        bundle_file = bundle_directory / "databricks.yml"
        bundle = yaml.safe_load(bundle_file.read_text(encoding="utf-8"))
        bundle["targets"]["prod"]["run_as"] = {"service_principal_name": service_principal}
        bundle_file.write_text(yaml.safe_dump(bundle, sort_keys=False), encoding="utf-8")
    return bundle_directory


# select-jobs


def configured_job_ids(configuration_text: str) -> set[int]:
    """Return the Job IDs that the configuration already lists, active or inactive."""

    document = yaml.safe_load(configuration_text) or {}
    workflows = document.get("workflows") if isinstance(document, dict) else None
    return {
        workflow["job_id"]
        for workflow in workflows or []
        if isinstance(workflow, dict) and isinstance(workflow.get("job_id"), int)
    }


def workflows_insertion_point(configuration_text: str) -> tuple[int, str]:
    """Return the text offset after the last workflows item and the list item indent."""

    lines = configuration_text.splitlines(keepends=True)
    workflows_line_index = next(
        (index for index, line in enumerate(lines) if WORKFLOWS_KEY_PATTERN.match(line)),
        None,
    )
    if workflows_line_index is None:
        raise CommandError(
            f"{CONFIGURATION_FILE_NAME} has no block-style top-level 'workflows:' key. "
            "Add the Jobs by hand."
        )

    block_end_index = len(lines)
    indent = "  "
    for index in range(workflows_line_index + 1, len(lines)):
        line = lines[index]
        if line.strip() and not line[0].isspace() and not line.startswith("#"):
            block_end_index = index
            break
        list_item = LIST_ITEM_INDENT_PATTERN.match(line)
        if list_item:
            indent = list_item.group(1)

    # Blank lines and top-level comments before the next key stay after the new entries.
    while block_end_index > workflows_line_index + 1 and (
        not lines[block_end_index - 1].strip() or lines[block_end_index - 1].startswith("#")
    ):
        block_end_index -= 1
    return sum(len(line) for line in lines[:block_end_index]), indent


def workflow_entries_yaml(jobs: Sequence[WorkspaceJob], completion_time: str, indent: str) -> str:
    """Render one active daily workflow entry for each Job."""

    entry_lines: list[str] = []
    for job in jobs:
        # A Job name can contain a line break, which would end the comment early.
        comment_name = " ".join(job.name.split())
        entry_lines += [
            f"{indent}# {comment_name}",
            f"{indent}- job_id: {job.job_id}",
            f"{indent}  monitoring_status: active",
            f"{indent}  sla:",
            f"{indent}    frequency: daily",
            f'{indent}    completion_time: "{completion_time}"',
        ]
    return "".join(f"{line}\n" for line in entry_lines)


def insert_entries(configuration_text: str, offset: int, entries_yaml: str) -> str:
    """Insert rendered entries at the offset from workflows_insertion_point."""

    head = configuration_text[:offset]
    if not head.endswith("\n"):
        head += "\n"
    return head + entries_yaml + configuration_text[offset:]


def select_jobs(
    project_directory: Path,
    profile: str | None,
    *,
    name_contains: str | None,
    completion_time: str,
    dry_run: bool,
    prompts: Prompts,
) -> int:
    """Let the user tick Jobs, then add them to workflow-monitoring.yml."""

    if not COMPLETION_TIME_PATTERN.match(completion_time):
        raise CommandError("--completion-time must use HH:MM, for example 06:00.")
    path = configuration_path(project_directory)
    # The template starts with an empty flow list. Block style lets entries keep comments.
    configuration_text = EMPTY_WORKFLOWS_PATTERN.sub(
        r"workflows:\1", path.read_text(encoding="utf-8"), count=1
    )
    offset, indent = workflows_insertion_point(configuration_text)
    monitored_job_ids = configured_job_ids(configuration_text)

    jobs = list_workspace_jobs(profile)
    if name_contains:
        jobs = [job for job in jobs if name_contains.casefold() in job.name.casefold()]
    if not jobs:
        print("No Jobs found. Nothing changed.")
        return 0

    selected_job_ids = set(prompts.choose_jobs(jobs, monitored_job_ids)) - monitored_job_ids
    selected_jobs = [job for job in jobs if job.job_id in selected_job_ids]
    if not selected_jobs:
        print("No new Jobs selected. Nothing changed.")
        return 0

    job_count = f"{len(selected_jobs)} Job" + ("s" if len(selected_jobs) != 1 else "")
    entries_yaml = workflow_entries_yaml(selected_jobs, completion_time, indent)
    updated_text = insert_entries(configuration_text, offset, entries_yaml)
    try:
        parse_workflow_monitoring_configuration(updated_text, SCHEMA_PATH)
    except ValueError as error:
        raise CommandError(
            f"the updated configuration is invalid. Nothing changed.\n{error}"
        ) from error
    print(f"New entries for {path}:\n\n{entries_yaml}")
    if dry_run:
        print("Dry run. Nothing changed.")
        return 0
    if not prompts.confirm(f"Add {job_count} to {CONFIGURATION_FILE_NAME}?"):
        print("Cancelled. Nothing changed.")
        return 0
    path.write_text(updated_text, encoding="utf-8")
    print(
        f"Added {job_count} with a daily {completion_time} SLA. To change a schedule, edit "
        f"{CONFIGURATION_FILE_NAME}."
    )
    return 0


# deploy, open, destroy, validate


def deploy_project(
    project_directory: Path,
    profile: str | None,
    *,
    target: str,
    warehouse_id: str | None,
    assume_yes: bool,
    prompts: Prompts,
) -> int:
    """Check the config, then validate and deploy the bundle. In dev, run the collector once."""

    ensure_configuration(project_directory)
    _, configuration = read_configuration(project_directory)
    if not configuration.configured_job_ids and not assume_yes:
        print("No Jobs are monitored yet. Tick the Jobs to monitor.")
        select_jobs(
            project_directory,
            profile,
            name_contains=None,
            completion_time=DEFAULT_COMPLETION_TIME,
            dry_run=False,
            prompts=prompts,
        )
        _, configuration = read_configuration(project_directory)
        if not configuration.configured_job_ids:
            print("Nothing deployed. Run 'workflow-monitoring deploy' again to tick Jobs.")
            return 0

    bundle_directory = render_bundle(project_directory, configuration.deployment)
    warehouse_id = warehouse_id or saved_warehouse_id(bundle_directory, target)
    if not warehouse_id:
        if assume_yes:
            raise CommandError(f"No SQL warehouse saved for {target}. Pass --warehouse-id.")
        warehouse_id = choose_warehouse_id(profile, target, prompts)
    write_overrides(bundle_directory, target, warehouse_id, configuration.deployment)
    print(f"Using SQL warehouse {warehouse_id} for {target}.")

    bundle_options = ["-t", target, *_profile_options(profile)]
    validated = _run_databricks(
        ["bundle", "validate", "--strict", *bundle_options], capture=False, cwd=bundle_directory
    )
    if validated.returncode:
        return validated.returncode

    active_count = len(configuration.active_workflows)
    print(f"{active_count} active Job{'s' if active_count != 1 else ''} to monitor.")
    if target == "dev":
        print(
            "This creates the collector Job, three tables, and the dashboard, then runs the "
            "collector once on serverless compute. The run refreshes the dashboard, which "
            "starts the SQL warehouse."
        )
    else:
        print(
            "This creates the prod resources and unpauses the collector schedule. The collector "
            "then runs on serverless compute every 5 minutes, and each run starts the SQL "
            "warehouse to refresh the dashboard."
        )
    if not assume_yes and not prompts.confirm(f"Deploy to {target}?"):
        print("Cancelled. Nothing deployed.")
        return 0

    deployed = _run_databricks(
        ["bundle", "deploy", *bundle_options], capture=False, cwd=bundle_directory
    )
    if deployed.returncode:
        return deployed.returncode
    if target == "dev":
        collected = _run_databricks(
            ["bundle", "run", COLLECTOR_JOB_KEY, *bundle_options],
            capture=False,
            cwd=bundle_directory,
        )
        if collected.returncode:
            return collected.returncode

    open_command = "workflow-monitoring open" + (f" --target {target}" if target != "dev" else "")
    print(f"\nDone. Open the dashboard with:\n\n  {open_command}\n")
    return 0


def _deployed_bundle_directory(project_directory: Path, target: str) -> Path:
    """Render the bundle for a command that needs an earlier deploy of the target."""

    _, configuration = read_configuration(project_directory)
    if not saved_warehouse_id(state_directory(project_directory), target):
        raise CommandError(
            f"No {target} deploy found for {project_directory.resolve()} on this machine. "
            f"Run 'workflow-monitoring deploy --target {target}' first."
        )
    return render_bundle(project_directory, configuration.deployment)


def open_dashboard(project_directory: Path, profile: str | None, *, target: str) -> int:
    """Open the deployed dashboard in the browser."""

    bundle_directory = _deployed_bundle_directory(project_directory, target)
    return _run_databricks(
        ["bundle", "open", DASHBOARD_KEY, "-t", target, *_profile_options(profile)],
        capture=False,
        cwd=bundle_directory,
    ).returncode


def destroy_project(
    project_directory: Path,
    profile: str | None,
    *,
    target: str,
    assume_yes: bool,
    prompts: Prompts,
) -> int:
    """Delete the deployed Job and dashboard. The tables and their data stay."""

    bundle_directory = _deployed_bundle_directory(project_directory, target)
    print(
        f"This deletes the {target} collector Job and dashboard. The three tables and their "
        "data stay. Drop them in the SQL editor if you no longer need them."
    )
    if not assume_yes and not prompts.confirm(f"Destroy the {target} deployment?"):
        print("Cancelled. Nothing deleted.")
        return 0
    return _run_databricks(
        ["bundle", "destroy", "--auto-approve", "-t", target, *_profile_options(profile)],
        capture=False,
        cwd=bundle_directory,
    ).returncode


def validate_project(project_directory: Path) -> int:
    """Check workflow-monitoring.yml with the collector rules. Needs no workspace."""

    _, configuration = read_configuration(project_directory)
    active_count = len(configuration.active_workflows)
    inactive_count = len(configuration.configured_job_ids) - active_count
    print(
        f"{configuration_path(project_directory)} is valid: {active_count} active and "
        f"{inactive_count} inactive Jobs."
    )
    return 0


# Interactive prompts

NO_JOB_TICKED_HINT = "Press space to tick at least one Job, then Enter. Press Ctrl+C to cancel."


def _ask_one(message: str, choices: Sequence[tuple[str, str]]) -> str | None:
    import questionary

    return questionary.select(
        message, choices=[questionary.Choice(title=title, value=value) for title, value in choices]
    ).ask()


def _ask_jobs(jobs: Sequence[WorkspaceJob], monitored_job_ids: set[int]) -> list[int]:
    import questionary

    choices = [
        questionary.Choice(
            title=f"{job.name} ({job.job_id})",
            value=job.job_id,
            disabled="already monitored" if job.job_id in monitored_job_ids else None,
        )
        for job in jobs
    ]
    # Enter with nothing ticked is a common slip, so ask again. Ctrl+C still cancels.
    selected = questionary.checkbox(
        "Tick the Jobs to monitor (space to tick, enter to confirm):",
        choices=choices,
        validate=lambda ticked: bool(ticked) or NO_JOB_TICKED_HINT,
    ).ask()
    return list(selected or [])


def _ask_confirm(message: str) -> bool:
    import questionary

    return bool(questionary.confirm(message, default=False).ask())


INTERACTIVE_PROMPTS = Prompts(choose_one=_ask_one, choose_jobs=_ask_jobs, confirm=_ask_confirm)


def _build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workflow-monitoring", description=__doc__)
    parser.add_argument("--version", action="version", version=version(DISTRIBUTION_NAME))
    subcommands = parser.add_subparsers(dest="command", required=True)

    project_options = argparse.ArgumentParser(add_help=False)
    project_options.add_argument(
        "--project-dir",
        type=Path,
        default=Path("."),
        help=f"folder that holds {CONFIGURATION_FILE_NAME} (default: .)",
    )
    workspace_options = argparse.ArgumentParser(add_help=False, parents=[project_options])
    workspace_options.add_argument(
        "--profile",
        help="Databricks CLI profile. Without it, the CLI asks you to pick one, "
        "or uses DATABRICKS_HOST when that variable is set.",
    )
    target_options = argparse.ArgumentParser(add_help=False)
    target_options.add_argument("--target", choices=BUNDLE_TARGETS, default="dev")

    select_parser = subcommands.add_parser(
        "select-jobs", parents=[workspace_options], help="tick the Jobs to monitor"
    )
    select_parser.add_argument("--name-contains", help="show only Jobs whose name has this text")
    select_parser.add_argument(
        "--completion-time",
        default=DEFAULT_COMPLETION_TIME,
        help="daily SLA time for new Jobs, HH:MM",
    )
    select_parser.add_argument(
        "--dry-run", action="store_true", help="print the new entries, write nothing"
    )

    deploy_parser = subcommands.add_parser(
        "deploy",
        parents=[workspace_options, target_options],
        help="check the config, deploy, and load the first data",
    )
    deploy_parser.add_argument(
        "--warehouse-id", help="SQL warehouse for this target. Saved for the next deploy."
    )
    deploy_parser.add_argument(
        "--yes", action="store_true", help="deploy without questions, for example in CI"
    )

    subcommands.add_parser(
        "validate", parents=[project_options], help="check the config offline, for example in CI"
    )
    subcommands.add_parser(
        "open", parents=[workspace_options, target_options], help="open the deployed dashboard"
    )
    destroy_parser = subcommands.add_parser(
        "destroy",
        parents=[workspace_options, target_options],
        help="delete the deployed Job and dashboard, keep the tables",
    )
    destroy_parser.add_argument("--yes", action="store_true", help="destroy without questions")
    return parser


def main(argv: Sequence[str] | None = None, prompts: Prompts = INTERACTIVE_PROMPTS) -> int:
    arguments = _build_argument_parser().parse_args(argv)
    project_directory: Path = arguments.project_dir
    try:
        if arguments.command == "validate":
            return validate_project(project_directory)
        # Check the local files first, so a broken config fails before any network call.
        if arguments.command in ("select-jobs", "deploy"):
            ensure_configuration(project_directory)
        read_configuration(project_directory)
        check_databricks_cli()
        profile = resolve_profile(arguments.profile, prompts)
        if arguments.command == "select-jobs":
            exit_code = select_jobs(
                project_directory,
                profile,
                name_contains=arguments.name_contains,
                completion_time=arguments.completion_time,
                dry_run=arguments.dry_run,
                prompts=prompts,
            )
            print("Run 'workflow-monitoring deploy' to publish changes to the workspace.")
            return exit_code
        if arguments.command == "deploy":
            return deploy_project(
                project_directory,
                profile,
                target=arguments.target,
                warehouse_id=arguments.warehouse_id,
                assume_yes=arguments.yes,
                prompts=prompts,
            )
        if arguments.command == "open":
            return open_dashboard(project_directory, profile, target=arguments.target)
        return destroy_project(
            project_directory,
            profile,
            target=arguments.target,
            assume_yes=arguments.yes,
            prompts=prompts,
        )
    except CommandError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
