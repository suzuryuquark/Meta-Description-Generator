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

function Invoke-ProbePhase {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Phase,
        [switch]$AllowFailure
    )

    $process = Start-Process `
        -FilePath $resolvedExecutable `
        -ArgumentList "--check-api-key-storage-$Phase" `
        -PassThru `
        -WindowStyle Hidden
    if (-not $process.WaitForExit($ProcessTimeoutSeconds * 1000)) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        if (-not $AllowFailure) {
            throw "Packaged API-key storage $Phase phase exceeded $ProcessTimeoutSeconds seconds."
        }
        return $false
    }
    if ($process.ExitCode -ne 0 -and -not $AllowFailure) {
        throw "Packaged API-key storage $Phase phase failed with exit code $($process.ExitCode)."
    }
    return $process.ExitCode -eq 0
}

try {
    [void](Invoke-ProbePhase -Phase 'write')
    [void](Invoke-ProbePhase -Phase 'read')
}
finally {
    [void](Invoke-ProbePhase -Phase 'cleanup' -AllowFailure)
}

Start-Sleep -Milliseconds 500
$remaining = @(
    Get-Process -Name $trackedNames -ErrorAction SilentlyContinue |
        Where-Object { $_.Id -notin $before }
)
if ($remaining) {
    $summary = ($remaining | ForEach-Object { "$($_.ProcessName):$($_.Id)" }) -join ', '
    throw "Packaged API-key storage diagnostic left related processes running: $summary"
}

Write-Host 'Packaged API-key storage: DPAPI migration, restart restore, plaintext absence, and delete passed'
Write-Host 'Packaged API-key storage related processes remaining: none'
