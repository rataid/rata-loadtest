# Run a test's dry run (tests/<name>/_dryrun_test.py) inside the official Locust image.
# The dry run talks only to a fake server on 127.0.0.1 inside the container: nothing reaches sandbox.
#
#   .\tools\dryrun.ps1 -Test stl-presign-upload
#   .\tools\dryrun.ps1 -Test stl-presign-upload -Version 2.47.0      same Locust version as the VM
#   .\tools\dryrun.ps1 -Test stl-presign-upload stop hang            only some scenarios
param(
  [Parameter(Mandatory = $true)][string]$Test,
  [string]$Version = "latest",
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$Scenarios
)

$repoDir = Split-Path $PSScriptRoot -Parent
$testDir = Join-Path $repoDir "tests\$Test"
if (-not (Test-Path (Join-Path $testDir "_dryrun_test.py"))) {
  Write-Error "No _dryrun_test.py in tests\$Test"
  exit 1
}

# --network none: the container has no network access except its own 127.0.0.1.
# The whole repo is mounted and used as the working directory, so tests can import common/.
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "${repoDir}:/mnt/locust" -w /mnt/locust --entrypoint python "locustio/locust:$Version" "tests/$Test/_dryrun_test.py" @Scenarios
exit $LASTEXITCODE
