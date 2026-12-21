[CmdletBinding()]
param(
    [switch]$SkipBuild,
    # The python to run; the project .venv when empty (a test passes a stand-in).
    [string]$Python = ''
)

# Continue, not Stop: under Stop, Windows PowerShell 5.1 can turn a line a native command
# writes on stderr (uvicorn logs there) into an error that ends the script before the web
# command's exit code is read. The checks below still throw on their own.
$ErrorActionPreference = 'Continue'
$projectRoot = Split-Path $PSScriptRoot -Parent
if ($Python) {
    $pythonPath = $Python
} else {
    $pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw 'Create the project .venv and install requirements-workspace.txt first.'
}
$webExit = 1
Push-Location $projectRoot
try {
    if (-not $SkipBuild) {
        if (-not (Test-Path -LiteralPath 'frontend\node_modules')) {
            npm --prefix frontend ci
            if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
        }
        npm --prefix frontend run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }
    $global:LASTEXITCODE = $null
    & $pythonPath -m research_desk web
    $webExit = $LASTEXITCODE
    if ($null -eq $webExit) { $webExit = 1 }
} finally {
    Pop-Location
}
# End with the web command's own code: 0 it stopped, 4 it refused to start (a login-less
# opening, a bad web setting), 1 a port that is not a port. A scheduler sees the refusal.
exit $webExit
