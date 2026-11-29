[CmdletBinding()]
param([string]$PythonExecutable)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $venvPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        if ($PythonExecutable) {
            & $PythonExecutable -m venv .venv
        } else {
            if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
                throw 'Install Python 3.12 with the Windows Python launcher, then rerun setup.'
            }
            & py -3.12 -m venv .venv
        }
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python 3.12 virtual environment.' }
    }
    & $venvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

    if (-not (Test-Path -LiteralPath .env)) {
        [System.IO.File]::Copy(
            (Join-Path $PSScriptRoot '.env.example'),
            (Join-Path $PSScriptRoot '.env'),
            $false
        )
    }
    Write-Host 'Edit .env locally, then double-click start.cmd or run it from PowerShell.'
} finally {
    Pop-Location
}
