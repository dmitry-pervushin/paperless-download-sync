#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
venv_dir="$project_dir/.venv"
recreate=false
install_dev=false

usage() {
    cat <<'EOF'
Usage: ./setup-venv.sh [--recreate] [--dev]

Creates .venv with Python 3.11+ and installs impots-paperless-sync.

Options:
  --recreate  Remove the existing .venv before creating it again.
  --dev       Install development dependencies, including pytest.
  -h, --help  Show this help.

Set PYTHON_BIN to select a particular interpreter, for example:
  PYTHON_BIN=python3.13 ./setup-venv.sh --recreate
EOF
}

while (($#)); do
    case "$1" in
        --recreate)
            recreate=true
            ;;
        --dev)
            install_dev=true
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

supports_project() {
    "$1" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' \
        >/dev/null 2>&1
}

python_bin="${PYTHON_BIN:-}"
if [[ -n "$python_bin" ]]; then
    if ! command -v "$python_bin" >/dev/null 2>&1; then
        echo "PYTHON_BIN is not executable: $python_bin" >&2
        exit 1
    fi
    if ! supports_project "$python_bin"; then
        echo "Python 3.11 or newer is required: $python_bin" >&2
        exit 1
    fi
else
    for candidate in python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1 \
            && supports_project "$candidate"; then
            python_bin="$candidate"
            break
        fi
    done
fi

if [[ -z "$python_bin" ]]; then
    echo "Python 3.11 or newer was not found." >&2
    echo "Install it or run with PYTHON_BIN=/path/to/python3.13." >&2
    exit 1
fi

if [[ "$recreate" == true && -d "$venv_dir" ]]; then
    echo "Removing $venv_dir"
    rm -rf -- "$venv_dir"
fi

if [[ ! -x "$venv_dir/bin/python" ]]; then
    echo "Creating .venv with $python_bin"
    "$python_bin" -m venv "$venv_dir"
elif ! supports_project "$venv_dir/bin/python"; then
    echo "Existing .venv uses an unsupported Python version." >&2
    echo "Run ./setup-venv.sh --recreate to replace it." >&2
    exit 1
else
    echo "Reusing existing .venv"
fi

venv_python="$venv_dir/bin/python"
"$venv_python" -m pip install --upgrade pip
if [[ "$install_dev" == true ]]; then
    "$venv_python" -m pip install -e "$project_dir[dev]"
else
    "$venv_python" -m pip install -e "$project_dir"
fi
"$venv_python" -m playwright install chromium

if [[ ! -e "$project_dir/config.yaml" ]]; then
    cp "$project_dir/config.example.yaml" "$project_dir/config.yaml"
    echo "Created config.yaml from config.example.yaml"
fi

echo
echo "Ready. Activate the environment with:"
echo "  source '$venv_dir/bin/activate'"
echo
echo "Then export PAPERLESS_TOKEN and run:"
echo "  paperless-toolbox --config '$project_dir/config.yaml' --dry-run import"
