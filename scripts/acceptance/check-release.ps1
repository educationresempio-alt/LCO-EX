# Windows acceptance for an isolated installation, without credentials or network actions by agents.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$work = Join-Path ([IO.Path]::GetTempPath()) ("LCO EX check " + [guid]::NewGuid().ToString('N'))
$target = Join-Path $work 'Alpha'
$py = Join-Path $target '.venv\Scripts\python.exe'
$previous = $env:LCO_DATA_DIR
$env:LCO_DATA_DIR = Join-Path $work 'Data'
function Assert-ReleaseCommand([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "Failed step $step" }
}
Push-Location $root
try {
    python -m build --outdir "$work\packages"
    Assert-ReleaseCommand 'source archive and wheel'
    $wheel = @(Get-ChildItem -LiteralPath "$work\packages" -Filter '*.whl')
    if ($wheel.Count -ne 1) { throw 'Expected one wheel' }
    & .\scripts\install-alpha.ps1 -Wheel $wheel[0].FullName -Target $target -NoShortcuts
    & $py -I scripts/smoke_dial.py
    Assert-ReleaseCommand 'installed GUI'
    $cases = @(
        'test_economy_governance.py',
        'test_action_policy_audit.py',
        'test_autonomous_task_a36.py::test_dynamic_task_composes_executes_persists_artifact_and_checkpoint',
        'test_autonomous_task_a36.py::test_stop_and_resume_long_running_workflow',
        'test_qwen_trial.py'
    )
    $paths = $cases | ForEach-Object { "tests/unit/$_" }
    & $py -I -m pytest -q --noconftest --import-mode=importlib @paths
    Assert-ReleaseCommand 'installed acceptance tests'
    $sentinel = Join-Path $env:LCO_DATA_DIR 'state\acceptance.txt'
    Set-Content -LiteralPath $sentinel -Value 'synthetic data'
    $hash = (Get-FileHash -LiteralPath $sentinel).Hash
    $resolved = (Resolve-Path -LiteralPath $target).Path
    if ($resolved -ne $target -or (Split-Path -Parent $resolved) -ne $work) { throw 'Unexpected target' }
    & .\scripts\uninstall-alpha.ps1 -Target $target -NoShortcuts
    if ((Test-Path -LiteralPath $target) -or (Get-FileHash -LiteralPath $sentinel).Hash -ne $hash) { throw 'Data retention failed' }
    $archive = @(Get-ChildItem -LiteralPath $work -Directory -Filter 'Alpha.backup-*')
    if ($archive.Count -ne 1 -or $archive[0].Parent.FullName -ne $work) { throw 'Unexpected backup' }
    Rename-Item -LiteralPath $archive[0].FullName -NewName 'Alpha'
    & $py -I scripts/smoke_dial.py
    Assert-ReleaseCommand 'restored GUI'
    Write-Output 'PASS Windows installation, activity, consent, audit, resume and restore'
} finally {
    $env:LCO_DATA_DIR = $previous
    Pop-Location
}
