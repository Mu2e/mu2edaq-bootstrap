#!/usr/bin/env bash
# bootstrap.sh -- set up the operator side of mu2edaq-bootstrap in this checkout:
# create (or reuse) the virtual environment ./venv with Python 3.9 or later, upgrade pip,
# and install this checkout editable with the dev extra (pip install -e '.[dev]':
# PyYAML for the fleet tools, pytest for the test suite). Re-running it updates the
# installed packages in place.
#
# It runs on an operator laptop or operator host, never on a DAQ account: the login
# environment itself needs no Python (see INSTALL.md).
#
# Usage: ./bootstrap.sh [--python PY] [--recreate] [--version] [-h|--help]
#
#   --python PY   interpreter for a new venv (default: $PYTHON, else python3)
#   --recreate    delete ./venv first and build it again
#   --version     print "mu2edaq-bootstrap <VERSION>" and exit
#   -h, --help    print this text and exit
#
# Environment: PYTHON (interpreter for a new venv; --python wins). pip honours its own
# variables, e.g. PIP_INDEX_URL, and PIP_CERT behind a TLS-inspecting proxy.
# Exit status: 0 done, 1 no Python >= 3.9, 2 usage, 4 venv or pip failed.
# Man page: man/man1/bootstrap.sh.1
set -u

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P) || exit 4
venv=$here/venv
python=${PYTHON:-python3}
recreate=0

usage() {
    # The comment block above (from line 2 to the first non-comment line) is the help text.
    sed -n '2,/^[^#]/{/^#/s/^# \{0,1\}//p;}' "$here/bootstrap.sh"
}

die() {
    code=$1
    shift
    printf 'bootstrap.sh: %s\n' "$*" >&2
    exit "$code"
}

while [ $# -gt 0 ]; do
    case $1 in
        --python)
            [ $# -ge 2 ] || die 2 "--python needs a value"
            python=$2
            shift
            ;;
        --python=*) python=${1#--python=} ;;
        --recreate) recreate=1 ;;
        --version)
            printf 'mu2edaq-bootstrap %s\n' "$(tr -d '[:space:]' < "$here/VERSION")"
            exit 0
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *) die 2 "unknown option: $1 (see --help)" ;;
    esac
    shift
done

cd "$here" || die 4 "cannot enter $here"

if [ "$recreate" = 1 ] && [ -d "$venv" ]; then
    printf 'Removing %s\n' "$venv"
    rm -rf "$venv" || die 4 "cannot remove $venv"
fi

if [ ! -x "$venv/bin/python" ]; then
    command -v "$python" >/dev/null 2>&1 || die 1 "$python not found; install Python 3.9 or later, or pass --python"
    "$python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' ||
        die 1 "$python is older than Python 3.9"
    printf 'Creating %s with %s (%s)\n' "$venv" "$python" "$("$python" -c 'import sys; print(sys.version.split()[0])')"
    "$python" -m venv "$venv" || die 4 "python -m venv failed"
    [ -x "$venv/bin/python" ] || die 4 "$venv/bin/python is missing (Windows layout? use WSL)"
else
    printf 'Reusing %s (%s); --recreate builds it again\n' "$venv" "$("$venv/bin/python" -c 'import sys; print(sys.version.split()[0])')"
fi

"$venv/bin/python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' ||
    die 1 "$venv uses a Python older than 3.9; run ./bootstrap.sh --recreate --python python3.9"

"$venv/bin/python" -m pip install --disable-pip-version-check --upgrade pip >/dev/null ||
    die 4 "pip upgrade failed"
printf "Installing %s in editable mode with the dev extra (.[dev])\n" "$here"
"$venv/bin/python" -m pip install --disable-pip-version-check --upgrade -e '.[dev]' ||
    die 4 "pip install -e '.[dev]' failed"
"$venv/bin/python" -c 'import yaml, pytest, mu2edaq_bootstrap' ||
    die 4 "the venv cannot import yaml, pytest and mu2edaq_bootstrap"

cat <<EOF

Done: $venv
  venv/bin/pytest -q -m "not slow"                  # quick hermetic tests
  bin/mu2edaq-dotfiles-deploy --show-config         # fleet deploy tool (uses ./venv)
  bin/mu2edaq-dotfiles-report --help                # fleet report tool
EOF
exit 0
