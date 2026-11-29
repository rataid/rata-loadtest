# Run every check of this repo inside the official Locust image.
# Do it before you push: master goes live on the Locust VM within minutes.
# Everything stays on 127.0.0.1 inside the container (no network): nothing reaches sandbox.
#
#   .\tools\check.ps1                      everything: unit tests, tests load, dry runs, dashboard add-ons,
#                                          VM supervisor
#   .\tools\check.ps1 unit                 only the steps whose name contains one of these words
#   .\tools\check.ps1 dashboard vm
#   .\tools\check.ps1 -Version 2.48.0      another Locust version (default: the VM's, from vm\docker-compose.yml)
[CmdletBinding(PositionalBinding = $false)]
param(
  [string]$Version = "",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Steps
)

$repoDir = Split-Path $PSScriptRoot -Parent
if (-not $Version) {
  # The Locust version the VM runs: the image tag in vm\docker-compose.yml.
  $tag = Select-String -Path (Join-Path $repoDir "vm\docker-compose.yml") -Pattern 'image:\s*locustio/locust:(\S+)' |
    Select-Object -First 1
  $Version = if ($tag) { $tag.Matches[0].Groups[1].Value } else { "latest" }
}

Write-Host "Locust $Version"
# --network none: the container has no network access except its own 127.0.0.1.
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "${repoDir}:/mnt/locust" -w /mnt/locust --entrypoint python "locustio/locust:$Version" tools/check_all.py @Steps
exit $LASTEXITCODE
