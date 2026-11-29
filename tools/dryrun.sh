#!/usr/bin/env bash
# Run a test's dry run (tests/<name>/_dryrun_test.py) inside the official Locust image
# (macOS / Linux; Windows: tools/dryrun.ps1).
# The dry run talks only to a fake server on 127.0.0.1 inside the container: nothing reaches sandbox.
#
#   ./tools/dryrun.sh stl-presign-upload                       with the VM's Locust version
#   VERSION=2.48.0 ./tools/dryrun.sh stl-presign-upload        another Locust version
#   ./tools/dryrun.sh stl-presign-upload stop hang             only some scenarios
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: $0 <test-name> [scenario ...]" >&2
  exit 1
fi

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test_name="$1"; shift
# The Locust version the VM runs: the image tag in vm/docker-compose.yml.
vm_version="$(sed -n 's/^ *image: locustio\/locust:\([^ ]*\).*/\1/p' "$repo_dir/vm/docker-compose.yml" | head -n 1 | tr -d '\r')"
version="${VERSION:-${vm_version:-latest}}"
test_dir="$repo_dir/tests/$test_name"

if [ ! -f "$test_dir/_dryrun_test.py" ]; then
  echo "No _dryrun_test.py in tests/$test_name" >&2
  exit 1
fi

# Git Bash on Windows: keep paths as they are and give Docker a Windows path
export MSYS_NO_PATHCONV=1
mount_dir="$repo_dir"
if pwd -W >/dev/null 2>&1; then mount_dir="$(cd "$repo_dir" && pwd -W)"; fi

# --network none: the container has no network access except its own 127.0.0.1.
# The whole repo is mounted and used as the working directory, so tests can import common/.
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$mount_dir:/mnt/locust" -w /mnt/locust \
  --entrypoint python "locustio/locust:$version" "tests/$test_name/_dryrun_test.py" "$@"
