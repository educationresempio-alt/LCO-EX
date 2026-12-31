param(
    [string]$Target = "$env:LOCALAPPDATA\LCO\Alpha",
    [switch]$NoShortcuts
)
$ErrorActionPreference = 'Stop'
$folder = Get-Item -LiteralPath $Target -Force
$Target = $folder.FullName.TrimEnd('\')
$marker = Join-Path $Target '.lco-install'
$python = Join-Path $Target '.venv\Scripts\pythonw.exe'
$launcher = Join-Path $Target 'launch_lco.pyw'
if (-not $folder.PSIsContainer -or -not $folder.Parent -or
    ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
    -not (Test-Path -LiteralPath $marker -PathType Leaf) -or
    (Get-Content -LiteralPath $marker -Raw).Trim().TrimEnd('\') -ne $Target -or
    -not (Test-Path -LiteralPath $python -PathType Leaf) -or
    -not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw 'Unrecognized installation. Use the installer for this version first.'
}
$backup = $folder.Name + '.backup-' + [guid]::NewGuid().ToString('N')
Rename-Item -LiteralPath $Target -NewName $backup
Write-Host "LCO EX archived in $(Join-Path $folder.Parent.FullName $backup)"
if (-not $NoShortcuts) {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($path in @(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'LCO EX.lnk'),
        (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\LCO\LCO EX.lnk')
    )) {
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $link = $shell.CreateShortcut($path)
            if ($link.TargetPath -eq $python -and $link.Arguments.Trim('"') -eq $launcher) {
                Remove-Item -LiteralPath $path
            }
        }
    }
}
Write-Host 'Data retained. Restore by renaming the backup to its original name.'
