# Live "30/30" demo on the real dask test, with no AI calls and no cost.
# It replays the reproducer and fix Claude wrote in the saved run (bench/results/runs/failedworker_claude.*)
# and lets pytest count the failures live. The worktree is restored at the end.
#
#   powershell -File scripts/demo_30.ps1                 # all three steps (~3 min)
#   powershell -File scripts/demo_30.ps1 -Step repro     # only "with reproducer" (~45 s)
#   steps: baseline | repro (expect 30 failed) | fix (expect 30 passed) | all
param(
    [string]$Step = "all",
    [int]$Runs = 30,
    [string]$Worktree = "$HOME\heisenhound-work\wt\failed_worker",
    [string]$Python = "$HOME\heisenhound-work\distributed\.venv\Scripts\python.exe"
)
$ErrorActionPreference = "Stop"
$test = "distributed/tests/test_actor.py::test_failed_worker"
$repro = (Resolve-Path "$PSScriptRoot\..\bench\replay\failed_worker\repro.diff").Path
$fix = (Resolve-Path "$PSScriptRoot\..\bench\replay\failed_worker\fix.diff").Path

if (git -C $Worktree status --porcelain) { throw "worktree $Worktree has changes; commit or restore them first" }

function Run-Test([string]$label, [string]$meaning) {
    Write-Host "`n=== $label : running the test $Runs times ===" -ForegroundColor Cyan
    Push-Location $Worktree
    try {
        & $Python -m pytest $test "--count=$Runs" --runslow -q -p no:cacheprovider --tb=no -p no:randomly 2>&1 |
            Select-String -Pattern "passed|failed|error" | Select-Object -Last 1 | ForEach-Object { Write-Host $_.Line -ForegroundColor Yellow }
    } finally { Pop-Location }
    Write-Host "  -> $meaning" -ForegroundColor Green
}

try {
    if ($Step -in "baseline", "all") { Run-Test "1. AS-IS (no changes)" "Some runs fail, some pass, on the same code: the test is flaky." }
    if ($Step -in "repro", "fix", "all") {
        git -C $Worktree apply $repro
        Write-Host "`nApplied the reproducer (adds a 3 s delay to the 'worker lost' messages):" -ForegroundColor Cyan
        git -C $Worktree --no-pager diff --stat
    }
    if ($Step -in "repro", "all") { Run-Test "2. WITH THE REPRODUCER" "Expected: 30 failed. The reproducer forces the bug on every run, so the theory is confirmed." }
    if ($Step -in "fix", "all") {
        git -C $Worktree apply $fix
        Write-Host "`nApplied the fix on top (wait until the client knows the worker is gone)." -ForegroundColor Cyan
        Run-Test "3. FIX + REPRODUCER (failure still forced)" "Expected: 30 passed. Claude's fix survives the forced failure."
    }
} finally {
    git -C $Worktree checkout -- .
    Write-Host "`nWorktree restored." -ForegroundColor DarkGray
}


