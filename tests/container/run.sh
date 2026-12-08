#!/bin/sh
# Run the pytest suite inside an AlmaLinux test container (owner: stream E; INTERFACES 15).
#   tests/container/run.sh {alma9|alma10} [pytest args...]
# Builds tests/container/Dockerfile.<target> (docker's layer cache keeps rebuilds cheap), mounts
# the repository read-only at /src, copies it to /work and runs python3 -m pytest there as the
# unprivileged user dfbuild (not mu2etest: fixtures use that account name), with no network. Exits with pytest's status; 2 on usage errors,
# 4 when docker is missing, 125 and up for docker's own errors.
set -eu

usage() {
  cat <<'USAGE'
usage: tests/container/run.sh {alma9|alma10} [pytest args...]
       tests/container/run.sh -h|--help

Build the AlmaLinux 9 or 10 test image and run the pytest suite inside it, as an unprivileged
user with a real home, on a copy of this repository, without network access.

Environment:
  MU2EDAQ_DOCKER         container CLI (default: docker)
  MU2EDAQ_TEST_NO_BUILD  1 = reuse the existing image, do not build
  MU2EDAQ_TEST_NETWORK   docker network for the test run (default: none)
  MU2EDAQ_TEST_PLATFORM  docker --platform, e.g. linux/amd64 (default: the engine's choice)
  MU2EDAQ_TEST_IMAGE     image name without tag (default: mu2edaq-bootstrap-test)
  MU2EDAQ_TEST_CA_FILE   PEM file of extra root CAs, trusted only while the image installs
                         packages (TLS-inspecting proxies). On macOS, for example:
                         security find-certificate -a -c Zscaler -p \
                           /Library/Keychains/System.keychain > ~/extra-ca.pem
USAGE
}

case ${1:-} in
  -h|--help) usage; exit 0 ;;
  alma9|alma10) target=$1; shift ;;
  *) usage >&2; exit 2 ;;
esac

here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
docker=${MU2EDAQ_DOCKER:-docker}
image=${MU2EDAQ_TEST_IMAGE:-mu2edaq-bootstrap-test}:$target
platform=${MU2EDAQ_TEST_PLATFORM:-}
ca_file=${MU2EDAQ_TEST_CA_FILE:-}

if ! command -v "$docker" >/dev/null 2>&1; then
  echo "run.sh: $docker not found" >&2
  exit 4
fi
if [ -n "$ca_file" ] && [ ! -r "$ca_file" ]; then
  echo "run.sh: MU2EDAQ_TEST_CA_FILE=$ca_file is not readable" >&2
  exit 2
fi

# build: docker build with its own positional parameters (the pytest arguments stay in "$@").
build() {
  set -- -t "$image" -f "$here/Dockerfile.$target"
  if [ -n "$ca_file" ]; then
    set -- "$@" --secret "id=extra_ca,src=$ca_file"
  fi
  if [ -n "$platform" ]; then
    set -- "$@" --platform "$platform"
  fi
  echo "run.sh: building $image from $here/Dockerfile.$target" >&2
  "$docker" build "$@" "$here" >&2
}

if [ "${MU2EDAQ_TEST_NO_BUILD:-0}" != 1 ]; then
  build
fi
if [ -n "$platform" ]; then
  set -- --platform "$platform" "$image" /bin/sh /src/tests/container/entry.sh "$@"
else
  set -- "$image" /bin/sh /src/tests/container/entry.sh "$@"
fi
exec "$docker" run --rm --init --network "${MU2EDAQ_TEST_NETWORK:-none}" -v "$repo:/src:ro" "$@"
