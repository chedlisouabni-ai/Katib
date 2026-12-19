<#
.SYNOPSIS
    Builds the React interface into src\katib\webui (served by "katib ui").

.DESCRIPTION
    Not needed to use Katib: the interface is already built and shipped. Run it only after
    changing web\. Node.js 20 or newer is needed (winget install OpenJS.NodeJS.LTS).
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_windows.ps1")

$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
$node = Get-Command node.exe -ErrorAction SilentlyContinue
if (-not $npm -or -not $node) {
    throw (T "npm not found. Install Node.js 20 or newer (winget install OpenJS.NodeJS.LTS), then run this script again." "npm introuvable. Installez Node.js 20 ou plus récent (winget install OpenJS.NodeJS.LTS), puis relancez ce script.")
}
$nodeMajor = [int](& $node.Path -p "process.versions.node.split('.')[0]")
if ($nodeMajor -lt 20) {
    throw ((T "Node.js {0} is too old: Node.js 20 or newer is needed." "Node.js {0} est trop ancien : Node.js 20 ou plus récent est requis.") -f $nodeMajor)
}

$registry = @()
if ($env:KATIB_NPM_REGISTRY) { $registry = @("--registry", $env:KATIB_NPM_REGISTRY) }

Push-Location (Join-Path $KatibRoot "web")
try {
    Write-Host (T "Installing the interface dependencies..." "Installation des dépendances de l'interface...")
    if (Test-Path "package-lock.json") {
        & $npm.Path ci --no-audit --no-fund @registry
        if ($LASTEXITCODE -ne 0) { & $npm.Path install --no-audit --no-fund @registry }
    } else {
        & $npm.Path install --no-audit --no-fund @registry
    }
    if ($LASTEXITCODE -ne 0) { throw ((T "npm install failed (code {0})." "npm install a échoué (code {0}).") -f $LASTEXITCODE) }

    Write-Host (T "Building..." "Construction...")
    & $npm.Path run build
    if ($LASTEXITCODE -ne 0) { throw ((T "the build failed (code {0})." "la construction a échoué (code {0}).") -f $LASTEXITCODE) }
} finally {
    Pop-Location
}

Write-Host ""
Write-Host (T "Interface built in src\katib\webui. Start it: .\.venv\Scripts\katib ui --open" "Interface construite dans src\katib\webui. Lancez : .\.venv\Scripts\katib ui --open") -ForegroundColor Green
