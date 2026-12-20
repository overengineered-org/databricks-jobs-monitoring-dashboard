"""Tests for repository documentation and release tool contracts."""

from __future__ import annotations

import re
import subprocess
import tomllib
import unittest

import yaml

from tests._paths import REPOSITORY_ROOT

# isort: split
from workflow_monitoring.cli import MINIMUM_DATABRICKS_CLI_VERSION

BUNDLE_PATH = REPOSITORY_ROOT / "src/workflow_monitoring/bundle/databricks.yml"
RELEASE_SCRIPT_PATH = REPOSITORY_ROOT / "scripts/release.sh"
INSTALL_SCRIPT_PATH = REPOSITORY_ROOT / "install.sh"
DEV_SMOKE_TEST_SCRIPT_PATH = REPOSITORY_ROOT / "scripts/dev-smoke-test.sh"
LOCAL_VALIDATION_SCRIPT_PATH = REPOSITORY_ROOT / "scripts/run-local-validation.sh"
ACT_DOCKERFILE_PATH = REPOSITORY_ROOT / ".act/Dockerfile"


class RepositoryContractTests(unittest.TestCase):
    """Keep deployment and release tools on one reviewed contract."""

    def test_local_documentation_links_resolve(self) -> None:
        documentation_paths = tuple(REPOSITORY_ROOT.rglob("*.md"))
        self.assertGreaterEqual(len(documentation_paths), 4)

        for documentation_path in documentation_paths:
            documentation_text = documentation_path.read_text(encoding="utf-8")
            relative_links = re.findall(r"(?<!!)\[[^]]+\]\(([^)]+)\)", documentation_text)
            for relative_link in relative_links:
                if relative_link.startswith(("http://", "https://", "mailto:")):
                    continue
                relative_target, _, target_anchor = relative_link.partition("#")
                linked_document_path = (
                    (documentation_path.parent / relative_target).resolve()
                    if relative_target
                    else documentation_path
                )
                self.assertTrue(
                    linked_document_path.is_file(),
                    f"{documentation_path}: missing linked file {relative_link}",
                )
                if not target_anchor:
                    continue
                linked_document_text = linked_document_path.read_text(encoding="utf-8")
                linked_headings = re.findall(r"^#{1,6}\s+(.+)$", linked_document_text, re.MULTILINE)
                linked_anchors = {
                    re.sub(r"[ _]+", "-", re.sub(r"[^a-z0-9 _-]", "", heading.lower()))
                    for heading in linked_headings
                }
                self.assertIn(
                    target_anchor,
                    linked_anchors,
                    f"{documentation_path}: missing linked section {relative_link}",
                )


class ReleaseTagContractTests(unittest.TestCase):
    """Docs must install the release that pyproject.toml describes."""

    def test_documented_install_tags_match_the_project_version(self) -> None:
        project_version = tomllib.loads(
            (REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )["project"]["version"]
        # Matches `...dashboard@v0.5.0`, `git clone --branch v0.5.0`, and `.../v0.5.0/install.sh`.
        tag_pattern = re.compile(r"(?:@|--branch |/)v(\d+\.\d+\.\d+)")
        documented_tags = []
        for documentation_path in (
            REPOSITORY_ROOT / "README.md",
            REPOSITORY_ROOT / "docs/manual-setup.md",
            INSTALL_SCRIPT_PATH,
        ):
            text = documentation_path.read_text(encoding="utf-8")
            documented_tags += [(documentation_path.name, tag) for tag in tag_pattern.findall(text)]

        self.assertGreaterEqual(len(documented_tags), 4)
        for documentation_name, tag in documented_tags:
            self.assertEqual(tag, project_version, documentation_name)
        # The installer installs this version when the user sets none.
        self.assertIn(
            f'version="${{WORKFLOW_MONITORING_VERSION:-{project_version}}}"',
            INSTALL_SCRIPT_PATH.read_text(encoding="utf-8"),
        )


class BundleAndCliVersionContractTests(unittest.TestCase):
    """Keep the bundle minimum, the wrapper minimum, and the Act CLI pin on one number."""

    def test_bundle_cli_minimum_matches_wrapper_and_act_pin(self) -> None:
        bundle_configuration = yaml.safe_load(BUNDLE_PATH.read_text(encoding="utf-8"))
        minimum_requirement = bundle_configuration["bundle"]["databricks_cli_version"]
        minimum_version = minimum_requirement.removeprefix(">=").strip()

        act_dockerfile = ACT_DOCKERFILE_PATH.read_text(encoding="utf-8")
        dockerfile_pin = re.search(r"setup-cli/v([^/]+)/install\.sh", act_dockerfile)
        self.assertIsNotNone(dockerfile_pin, "act Dockerfile must pin the setup-cli version")

        wrapper_minimum = ".".join(str(part) for part in MINIMUM_DATABRICKS_CLI_VERSION)

        self.assertEqual(minimum_version, dockerfile_pin.group(1))
        self.assertEqual(minimum_version, wrapper_minimum)


class DevContainerContractTests(unittest.TestCase):
    """Keep the dev container on the same tool versions as the Act image."""

    def test_dev_container_pins_match_act_image(self) -> None:
        post_create = (REPOSITORY_ROOT / ".devcontainer/post-create.sh").read_text(encoding="utf-8")
        act_dockerfile = ACT_DOCKERFILE_PATH.read_text(encoding="utf-8")

        self.assertEqual(
            re.search(r'uv_version="([^"]+)"', post_create).group(1),
            re.search(r"astral-sh/uv:([0-9.]+)", act_dockerfile).group(1),
        )
        self.assertEqual(
            re.search(r'databricks_cli_version="([^"]+)"', post_create).group(1),
            re.search(r"setup-cli/v([0-9.]+)/install\.sh", act_dockerfile).group(1),
        )


class AgentInstructionTests(unittest.TestCase):
    """Keep AGENTS.md the only agent instruction file. A CLAUDE.md hides AGENTS.md from Claude Code."""

    def test_no_tool_specific_instruction_files(self) -> None:
        tool_specific_files = (
            "CLAUDE.md",
            "GEMINI.md",
            ".cursorrules",
            ".windsurfrules",
            ".clinerules",
            ".github/copilot-instructions.md",
        )
        present = [name for name in tool_specific_files if (REPOSITORY_ROOT / name).exists()]

        self.assertEqual(present, [], "put these rules in AGENTS.md instead")
        self.assertTrue((REPOSITORY_ROOT / "AGENTS.md").is_file())


class LocalValueSafetyTests(unittest.TestCase):
    """Keep account values out of the tracked bundle. Adopters commit their clones."""

    def test_bundle_stores_no_profile_host_or_warehouse(self) -> None:
        bundle_configuration = yaml.safe_load(BUNDLE_PATH.read_text(encoding="utf-8"))

        self.assertNotIn("default", bundle_configuration["variables"]["warehouse_id"])
        for scope in (bundle_configuration, *bundle_configuration["targets"].values()):
            workspace = scope.get("workspace", {})
            self.assertNotIn("profile", workspace)
            self.assertNotIn("host", workspace)
        for target in bundle_configuration["targets"].values():
            self.assertNotIn("warehouse_id", target.get("variables", {}))

    def test_local_databricks_state_is_git_ignored(self) -> None:
        ignored_patterns = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

        # A manual bundle run saves Databricks state under .databricks/. A config made by trying
        # the CLI in this clone can hold real Job IDs.
        self.assertIn(".databricks/", ignored_patterns)
        self.assertIn("/workflow-monitoring.yml", ignored_patterns)


class ShellScriptContractTests(unittest.TestCase):
    """Keep the shell scripts parseable and the release help stable."""

    def test_release_and_validation_scripts_pass_bash_syntax_check(self) -> None:
        for script_path in (RELEASE_SCRIPT_PATH, LOCAL_VALIDATION_SCRIPT_PATH):
            with self.subTest(script_path=script_path):
                syntax_check = subprocess.run(
                    ["bash", "-n", str(script_path)],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(syntax_check.returncode, 0, syntax_check.stderr)

    def test_installer_and_smoke_test_pass_posix_sh_syntax_check(self) -> None:
        for script_path in (INSTALL_SCRIPT_PATH, DEV_SMOKE_TEST_SCRIPT_PATH):
            syntax_check = subprocess.run(
                ["sh", "-n", str(script_path)], check=False, capture_output=True, text=True
            )
            self.assertEqual(
                syntax_check.returncode, 0, f"{script_path.name}: {syntax_check.stderr}"
            )

    def test_smoke_test_never_destroys(self) -> None:
        script = DEV_SMOKE_TEST_SCRIPT_PATH.read_text(encoding="utf-8")
        commands = [line for line in script.splitlines() if line.lstrip().startswith('"$cli"')]
        self.assertGreaterEqual(len(commands), 4)
        self.assertFalse([command for command in commands if "destroy" in command])

    def test_release_script_help_documents_check_or_publish(self) -> None:
        help_check = subprocess.run(
            ["bash", str(RELEASE_SCRIPT_PATH), "--help"],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_check.returncode, 0, help_check.stderr)
        self.assertIn("--check|--publish", help_check.stdout)


if __name__ == "__main__":
    unittest.main()
