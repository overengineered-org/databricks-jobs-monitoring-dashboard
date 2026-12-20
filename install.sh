#!/bin/sh
# Install the workflow-monitoring CLI with only Python 3.11 or later. It needs no uv, pipx, or Git.
#
#   curl -fsSL https://raw.githubusercontent.com/overengineered-org/databricks-jobs-monitoring-dashboard/v0.5.0/install.sh | sh
#
# Run the command again with a newer tag to upgrade. The script installs into a private virtual
# environment and links the command into ~/.local/bin. It never uses sudo.
set -eu

version="${WORKFLOW_MONITORING_VERSION:-0.5.0}"
source_url="${WORKFLOW_MONITORING_SOURCE:-https://github.com/overengineered-org/databricks-jobs-monitoring-dashboard/archive/refs/tags/v${version}.tar.gz}"
data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
install_directory="${WORKFLOW_MONITORING_HOME:-$data_home/workflow-monitoring}"
bin_directory="${WORKFLOW_MONITORING_BIN:-$HOME/.local/bin}"

fail() {
  echo "error: $1" >&2
  exit 1
}

python_command=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 &&
    "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    python_command="$candidate"
    break
  fi
done
[ -n "$python_command" ] || fail "Python 3.11 or later is required. Install it from https://www.python.org/downloads/ and run this again."

echo "Installing workflow-monitoring $version with $("$python_command" --version)."
# A fresh environment on every run keeps upgrades clean. Remove only a folder that this script
# made, so a wrong WORKFLOW_MONITORING_HOME can never delete other files.
if [ -e "$install_directory" ]; then
  [ -f "$install_directory/pyvenv.cfg" ] ||
    fail "$install_directory exists and is not a virtual environment. Remove it or set WORKFLOW_MONITORING_HOME."
  rm -rf "$install_directory"
fi
"$python_command" -m venv "$install_directory" ||
  fail "could not create a virtual environment. On Debian or Ubuntu, install python3-venv."
"$install_directory/bin/python" -m pip install --quiet --disable-pip-version-check "$source_url" ||
  fail "pip could not install $source_url"

mkdir -p "$bin_directory"
ln -sf "$install_directory/bin/workflow-monitoring" "$bin_directory/workflow-monitoring"
echo "Installed $("$bin_directory/workflow-monitoring" --version) at $bin_directory/workflow-monitoring."

case ":$PATH:" in
  *":$bin_directory:"*) ;;
  *) echo "Add $bin_directory to your PATH, for example: export PATH=\"$bin_directory:\$PATH\"" ;;
esac
if ! command -v databricks >/dev/null 2>&1; then
  echo "Also install the Databricks CLI: https://docs.databricks.com/dev-tools/cli/install"
fi
echo "Next: in your project folder, run 'workflow-monitoring deploy'."
