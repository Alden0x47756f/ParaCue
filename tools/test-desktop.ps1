# Private QA build only. Never point the harness at a production workspace.
[CmdletBinding()]
param(
    [ValidateSet('window','flows','interface','gpu','dynamic','latency','capture','small','profile','startup','web','timing','revision','dialogs','playback','polish','select','drop')]
    [string[]]$Cases = @('startup','dialogs','window','flows','playback','interface','timing','dynamic','latency','capture','small','profile','gpu'),
    [switch]$PublicSample,
    [string]$Report = 'desktop-tests'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$node = (Get-Command node -CommandType Application | Select-Object -First 1).Source
$player = Get-Command ffplay -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$stored = @{}
foreach ($k in @('Path','PYTHONPATH','EMOTIONSCOPE_ROOT','EMOTIONSCOPE_QA_EXE','ES_LATENCY_COUNT','ES_TEST_WEB')) {
    $stored[$k] = [Environment]::GetEnvironmentVariable($k,'Process')
}
if ($Report -notmatch '^[A-Za-z0-9_-]+$') {throw 'Bad report name'}
if ($Cases -contains 'web' -and -not $PublicSample) {throw 'Network test requires -PublicSample'}
$summary = @()
Push-Location $root
try {
    & "$root\engine\.venv\Scripts\python.exe" tools/package.py --only stage --qa
    if ($LASTEXITCODE -ne 0) {throw 'QA staging failed'}
    $env:EMOTIONSCOPE_QA_EXE = "$root\.dev\portable\EmotionScope\EmotionScope.exe"
    $env:EMOTIONSCOPE_ROOT = $null
    $env:PYTHONPATH = $null
    $env:ES_LATENCY_COUNT = '60'
    foreach ($case in $Cases) {
        $env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
        if ($case -in @('capture','small')) {
            if (-not $player) {throw 'ffplay is required for the isolated audio fixture'}
            $env:Path += ';' + (Split-Path -Parent $player.Source)
        }
        $env:ES_TEST_WEB = if ($case -eq 'web') {'1'} else {$null}
        $log = "$root\.dev\portable-$case.log"
        $watch = [Diagnostics.Stopwatch]::StartNew()
        Write-Output "Testing $case"
        & $node "desktop/e2e/$case.cjs" *> $log
        $result = $LASTEXITCODE
        $summary += [ordered]@{name=$case;passed=($result -eq 0);seconds=[Math]::Round($watch.Elapsed.TotalSeconds,2)}
        $summary | ConvertTo-Json -AsArray | Set-Content -Encoding utf8 "benchmarks/$Report.json"
        if ($result -ne 0) {Get-Content $log -First 14} else {Get-Content $log -Tail 2}
    }
} finally {
    foreach ($key in $stored.Keys) {[Environment]::SetEnvironmentVariable($key,$stored[$key],'Process')}
    Pop-Location
}
if ($summary.passed -contains $false) {throw 'Inspect the failing test logs in .dev'}
