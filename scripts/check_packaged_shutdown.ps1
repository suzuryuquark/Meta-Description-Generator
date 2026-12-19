[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ExecutablePath,

    [ValidateRange(1, 120)]
    [int]$ProcessTimeoutSeconds = 20
)

$ErrorActionPreference = 'Stop'
$resolvedExecutable = (Resolve-Path -LiteralPath $ExecutablePath).Path
$trackedNames = @('MetaDescriptionGenerator', 'flet')
$before = @(
    Get-Process -Name $trackedNames -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Id
)

$stopwatch = [Diagnostics.Stopwatch]::StartNew()
$process = Start-Process `
    -FilePath $resolvedExecutable `
    -ArgumentList '--check-shutdown' `
    -PassThru `
    -WindowStyle Hidden

if (-not $process.WaitForExit($ProcessTimeoutSeconds * 1000)) {
    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    throw "Packaged shutdown diagnostic exceeded $ProcessTimeoutSeconds seconds."
}
$stopwatch.Stop()
if ($process.ExitCode -ne 0) {
    throw "Packaged shutdown diagnostic failed with exit code $($process.ExitCode)."
}

Start-Sleep -Milliseconds 500
$remaining = @(
    Get-Process -Name $trackedNames -ErrorAction SilentlyContinue |
        Where-Object { $_.Id -notin $before }
)
if ($remaining) {
    $summary = ($remaining | ForEach-Object { "$($_.ProcessName):$($_.Id)" }) -join ', '
    throw "Packaged shutdown left related processes running: $summary"
}

Write-Host "Packaged shutdown total: $($stopwatch.ElapsedMilliseconds) ms"
Write-Host 'Packaged shutdown related processes remaining: none'
