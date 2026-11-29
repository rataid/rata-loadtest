#!/usr/bin/env bash
# Run every check of this repo inside the official Locust image (macOS / Linux; Windows: tools/check.ps1).
# Do it before you push: master goes live on the Locust VM within minutes.
# Everything stays on 127.0.0.1 inside the container (no network): nothing reaches sandbox.
#
#   ./tools/check.sh                       everything: unit tests, tests load, dry runs, dashboard add-ons,
#                                          VM supervisor
#   ./tools/check.sh unit                  only the steps whose name contains one of these words
#   ./tools/check.sh dashboard vm
#   VERSION=2.48.0 ./tools/check.sh        another Locust version (default: the VM's, from vm/docker-compose.yml)
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The Locust version the VM runs: the image tag in vm/docker-compose.yml.
vm_version="$(sed -n 's/^ *image: locustio\/locust:\([^ ]*\).*/\1/p' "$repo_dir/vm/docker-compose.yml" | head -n 1 | tr -d '\r')"
version="${VERSION:-${vm_version:-latest}}"

# Git Bash on Windows: keep paths as they are and give Docker a Windows path
export MSYS_NO_PATHCONV=1
mount_dir="$repo_dir"
if pwd -W >/dev/null 2>&1; then mount_dir="$(cd "$repo_dir" && pwd -W)"; fi

echo "Locust $version"
# --network none: the container has no network access except its own 127.0.0.1.
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$mount_dir:/mnt/locust" -w /mnt/locust \
  --entrypoint python "locustio/locust:$version" tools/check_all.py "$@"
