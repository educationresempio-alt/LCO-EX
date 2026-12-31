param(
    [string]$Target = "$env:LOCALAPPDATA\LCO\Alpha",
    [string]$Wheel = "",
    [switch]$NoShortcuts
)
$ErrorActionPreference = 'Stop'
$Target = [IO.Path]::GetFullPath($Target).TrimEnd('\')
if (-not (Split-Path -Parent $Target)) { throw 'A dedicated installation directory is required' }
$root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $root 'assets'))) { $root = $PSScriptRoot }
$venv = Join-Path $Target '.venv'
$dataDir = if ($env:LCO_DATA_DIR) { $env:LCO_DATA_DIR } else { Join-Path (Split-Path -Parent $Target) 'Data' }
$iconTarget = Join-Path $Target 'assets\lco.ico'
$launcherTarget = Join-Path $Target 'launch_lco.pyw'
& python -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ with Tk is required' }
if (-not $Wheel) {
    $project = Join-Path $root 'pyproject.toml'
    $dist = Join-Path $root 'dist'
    if (Test-Path -LiteralPath $project) {
        $versionLine = Select-String -LiteralPath $project -Pattern '^version = "([^"]+)"$'
        if (-not $versionLine) { throw 'Project version not found' }
        $version = $versionLine.Matches[0].Groups[1].Value
        $dist = Join-Path $dist 'source-build'
        & python -m pip wheel --no-deps --wheel-dir $dist $root
        if ($LASTEXITCODE -ne 0) { throw 'Cannot build LCO EX from source' }
        $Wheel = Join-Path $dist "lco_local-$version-py3-none-any.whl"
    } else {
        $packages = @(Get-ChildItem -LiteralPath $dist -Recurse -Filter 'lco_local-*.whl' -File)
        if ($packages.Count -ne 1) { throw 'Specify a single package with -Wheel' }
        $Wheel = $packages[0].FullName
    }
}
$Wheel = (Resolve-Path -LiteralPath $Wheel).Path
$wheelName = Split-Path -Leaf $Wheel
if ($wheelName -match '^lco_local-(?<Version>.+)-py3-none-any\.whl$') {
    $expectedVersion = $Matches.Version
} else {
    throw "Unable to infer version from wheel name: $wheelName"
}
if ((Test-Path -LiteralPath $Target) -and (Get-ChildItem -LiteralPath $Target -Force) -and
    -not ((Test-Path -LiteralPath $launcherTarget) -and (Test-Path -LiteralPath "$venv\Scripts\python.exe"))) {
    throw 'Select an empty folder or an existing LCO EX installation'
}
New-Item -ItemType Directory -Force -Path $Target | Out-Null
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataDir 'state') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataDir 'logs') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dataDir 'workspace') | Out-Null
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) { python -m venv $venv }
& (Join-Path $venv 'Scripts\python.exe') -m pip install --upgrade --force-reinstall $Wheel
if ($LASTEXITCODE -ne 0) { throw 'Installation of wheel failed' }
$installedVersion = & (Join-Path $venv 'Scripts\python.exe') -c "import importlib.metadata as m; import lco; print(lco.__version__); print(m.version('lco-local'))"
$versionLines = $installedVersion -split "`r?`n" | Where-Object { $_ -ne '' }
if ($versionLines.Count -lt 2) { throw "Version verification failed after installing $wheelName" }
if ($versionLines[0].Trim() -ne $expectedVersion -or $versionLines[1].Trim() -ne $expectedVersion) {
    throw "Installed version mismatch: expected $expectedVersion, got [$($versionLines -join ', ')]"
}
New-Item -ItemType Directory -Force -Path (Split-Path $iconTarget) | Out-Null
Copy-Item (Join-Path $root 'assets\lco.ico') $iconTarget -Force
$pythonw = Join-Path $venv 'Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found at $pythonw" }
& (Join-Path $venv 'Scripts\python.exe') -I -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed' }
Copy-Item (Join-Path $root 'launch_lco.pyw') $launcherTarget -Force
Set-Content -LiteralPath (Join-Path $Target '.lco-install') -Value $Target -Encoding UTF8
if ($NoShortcuts) { Write-Host "LCO $expectedVersion installed"; return }
$shell = New-Object -ComObject WScript.Shell
$desktopDir = [Environment]::GetFolderPath('Desktop')
$desktop = Join-Path $desktopDir 'LCO EX.lnk'
$startDir = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\LCO'
New-Item -ItemType Directory -Force -Path $startDir | Out-Null
foreach ($linkPath in @($desktop, (Join-Path $startDir 'LCO EX.lnk'))) {
    $shortcut = $shell.CreateShortcut($linkPath)
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = "`"$launcherTarget`""
    $shortcut.WorkingDirectory = $Target
    $shortcut.IconLocation = "$iconTarget,0"
    $shortcut.Description = "LCO EX $expectedVersion"
    $shortcut.Save()
}
Write-Host "LCO Alpha installed in $Target"
Write-Host "User data preserved in $dataDir"
Write-Host "Desktop shortcut: $desktop"
Write-Host "Start shortcut: $(Join-Path $startDir 'LCO EX.lnk')"
