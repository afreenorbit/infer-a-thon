# With vs without SIE using a WEAKER model (Groq gpt-oss-120b), one run at a time (Windows / PowerShell).
# usage: powershell -File scripts/sie_ab_groq.ps1 [-Reps 1] [-StartRep 1] [-Cases mixing,failedworker,issue6973,memory,issue6999]
# SIE side runs on SIE Serverless (bge-m3 index at .heisenhound/index_bge); needs SIE_API_KEY and GROQ_API_KEY in .env.
param([int]$Reps = 1, [int]$StartRep = 1, [string[]]$Cases = @("mixing", "failedworker", "issue6973"))
$ErrorActionPreference = "Continue"
Set-Location (Split-Path $PSScriptRoot -Parent)
$out = "bench/results/sie_ab_groq"; New-Item -ItemType Directory -Force "$out/cli" | Out-Null
$w = "$HOME\heisenhound-work\wt"
$spec = @{
  mixing       = @{ log = "bench/replay/mixing_clients/ci.log"; t = "distributed/tests/test_client.py::test_mixing_clients_same_scheduler"; repo = "$w\mixing"; n = 30 }
  failedworker = @{ log = "bench/logs/failed_worker.local.log"; t = "distributed/tests/test_actor.py::test_failed_worker"; repo = "$w\failed_worker"; n = 30 }
  memory       = @{ log = "bench/logs/memory.log"; t = "distributed/tests/test_scheduler.py::test_memory"; repo = "$w\memory"; n = 20 }
  issue6999    = @{ log = "bench/real/issue_6999/ci.log"; t = "distributed/tests/test_steal.py::test_steal_reschedule_reset_in_flight_occupancy"; repo = "$w\issue6999"; n = 20 }
  issue6973    = @{ log = "bench/real/issue_6973/ci.log"; t = "distributed/tests/test_client.py::test_upload_directory"; repo = "$w\cmp6973"; n = 20 }
}
$env:LLM_PROVIDER = "openai"      # force Groq even though CLAUDE_API_KEY exists
$env:PYTHONIOENCODING = "utf-8"; $env:PYTHONUTF8 = "1"
$env:SIE_BASE_URL = "https://api.superlinked.com"; $env:SIE_EMBED_MODEL = "BAAI/bge-m3"
$env:SIE_RERANK_MODEL = "Qwen/Qwen3-Reranker-0.6B"; $env:SIE_CLASSIFY_MODEL = "knowledgator/gliclass-instruct-large-v1.0"
foreach ($rep in $StartRep..($StartRep + $Reps - 1)) {
  foreach ($c in $Cases) {
    foreach ($mode in "sie", "nosie") {
      $s = $spec[$c]; $name = "${c}_${mode}_${rep}"
      $flag = if ($mode -eq "sie") { "--sie --index-dir .heisenhound/index_bge" } else { "--no-sie" }
      Write-Host "START $name $(Get-Date -Format HH:mm:ss)"
      cmd /c "python -m heisenhound.cli run $($s.log) --test $($s.t) --repo $($s.repo) --runs $($s.n) --max-attempts 4 $flag --yes --no-commit --out $out/$name.json > $out/cli/$name.txt 2>&1"
      $dirty = git -C $s.repo status --porcelain
      Write-Host "END $name exit=$LASTEXITCODE"
      if ($dirty) { Write-Host "DIRTY $($s.repo)"; exit 4 }
    }
  }
}
Write-Host "ALL DONE"
