# Collects postings and publishes docs/data.js to GitHub Pages.
# Registered in Windows Task Scheduler as "GonggoCollect". ASCII only: PowerShell 5.1 misreads UTF-8 without BOM.
$ErrorActionPreference = 'Continue'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = 'utf-8'
$env:GIT_TERMINAL_PROMPT = '0'
$log = Join-Path $PSScriptRoot 'run.log'
function Log($m) { Add-Content -LiteralPath $log -Value ("{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding utf8 }

$out = & python collect.py 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) { Log "COLLECT FAILED: $out"; exit 1 }

$git = @('-c', 'safe.directory=*')
& git @git add docs/data.js
& git @git diff --cached --quiet
if ($LASTEXITCODE -eq 0) { Log 'ok, no change'; exit 0 }
& git @git commit -q -m 'Update postings data'
$push = & git @git push -q origin main 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) { Log "PUSH FAILED: $push"; exit 1 }
Log 'ok, pushed'

# keep the log small
$lines = Get-Content -LiteralPath $log -Encoding utf8
if ($lines.Count -gt 300) { $lines | Select-Object -Last 200 | Set-Content -LiteralPath $log -Encoding utf8 }
