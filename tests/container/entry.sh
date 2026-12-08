#!/bin/sh
# In-container entry point of tests/container/run.sh (owner: stream E).
# Copies the read-only repository mount (/src) to the writable work tree (/work) without the
# host's virtualenvs, git metadata and caches, records the copy as a throwaway git repository
# (so tests that use git on the tree work), and runs pytest there with the given arguments.
# Exits with pytest's status; 4 when the mount is missing.
set -eu

src=${MU2EDAQ_SRC:-/src}
work=${MU2EDAQ_WORK:-/work}
if [ ! -d "$src" ]; then
  echo "entry.sh: $src is not mounted" >&2
  exit 4
fi
cd "$work"
tar -C "$src" \
  --exclude=./venv --exclude=./.venv --exclude='./.venv-*' --exclude=./.git \
  --exclude=./build --exclude=./dist --exclude=./runs --exclude=./reports \
  --exclude=.pytest_cache --exclude=__pycache__ --exclude='*.pyc' \
  -cf - . | tar -C "$work" -xf -

if command -v git >/dev/null 2>&1; then
  git init -q . 2>/dev/null
  git add -A
  GIT_AUTHOR_NAME="mu2edaq test snapshot" GIT_AUTHOR_EMAIL=test@localhost \
    GIT_COMMITTER_NAME="mu2edaq test snapshot" GIT_COMMITTER_EMAIL=test@localhost \
    git -c commit.gpgsign=false commit -q -m "test snapshot of $src" || :
fi

shells="bash sh posix tcsh"
if command -v dash >/dev/null 2>&1; then
  shells="$shells dash"
fi
MU2EDAQ_TEST_REQUIRE_SHELLS=$shells
export MU2EDAQ_TEST_REQUIRE_SHELLS

if [ -r /etc/os-release ]; then
  # shellcheck source=/dev/null # the image's os-release, read for the log line only
  os=$(. /etc/os-release && printf '%s' "$PRETTY_NAME")
else
  os=$(uname -sr)
fi
printf 'entry.sh: %s (%s), %s, bash %s, user %s, required shells: %s\n' \
  "${MU2EDAQ_TEST_CONTAINER:-?}" "$os" "$(python3 --version 2>&1)" \
  "$(bash -c 'printf %s "$BASH_VERSION"')" "$(id -un)" "$shells" >&2
exec python3 -m pytest -p no:cacheprovider "$@"
