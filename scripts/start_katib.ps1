<#
.SYNOPSIS
    Starts Katib: checks the installation, starts Ollama if installed, then the web
    interface (http://127.0.0.1:7860). If Katib is already running, opens it instead.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\start_katib.ps1
    powershell -ExecutionPolicy Bypass -File scripts\start_katib.ps1 -Port 7870 -NoBrowser
    powershell -ExecutionPolicy Bypass -File scripts\start_katib.ps1 -Lang fr
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$NoBrowser,
    [ValidateSet("", "en", "fr")]
    [string]$Lang = ""
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_windows.ps1")
Set-KatibLanguage $Lang
Set-Location -LiteralPath $KatibRoot

# 1. Installation present and working -----------------------------------------------------
if (-not (Test-Path -LiteralPath $VenvKatib)) {
    Write-Warn (T "Katib is not installed on this PC yet. Double-click windows-install.cmd first." "Katib n'est pas encore installé sur ce PC. Double-cliquez d'abord sur windows-install.cmd.")
    exit 1
}
$ErrorActionPreference = "Continue"  # PowerShell 5.1 would stop on any text written to stderr
& $VenvPython -c "import katib, fastapi, uvicorn" 2>$null
$importCode = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if ($importCode -ne 0) {
    Write-Warn (T "The Katib installation is incomplete (Python packages missing). Double-click windows-install.cmd again: your meetings in data\ are kept." "L'installation de Katib est incomplète (paquets Python manquants). Relancez windows-install.cmd : vos réunions dans data\ sont conservées.")
    exit 1
}
if (-not (Test-Path -LiteralPath (Join-Path $KatibRoot "src\katib\webui\index.html"))) {
    Write-Warn (T "The web interface is not built: run scripts\build_web.ps1 (Node.js 20+). The API still starts." "L'interface web n'est pas construite : lancez scripts\build_web.ps1 (Node.js 20+). L'API démarre quand même.")
}

# 2. Already running? Open it instead of starting a second copy ---------------------------
$effectivePort = $Port
if ($effectivePort -le 0) {
    $effectivePort = 7860
    if ($env:KATIB_PORT) { $effectivePort = [int]$env:KATIB_PORT }
}
$url = "http://127.0.0.1:$effectivePort"
try {
    Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 2 -UseBasicParsing | Out-Null
    Write-Host ((T "Katib is already running: {0}" "Katib tourne déjà : {0}") -f $url) -ForegroundColor Green
    if (-not $NoBrowser) { Start-Process $url }
    exit 0
} catch { }

# 3. Ollama is optional: without it, Katib uses rule-based extraction ----------------------
try {
    & (Join-Path $PSScriptRoot "start_ollama.ps1") -NoInstall
    if ($LASTEXITCODE -ne 0) {
        Write-Warn (T "Katib starts without Ollama: rule-based minutes (less complete)." "Katib démarre sans Ollama : compte rendu par règles (moins complet).")
    }
} catch {
    Write-Warn ((T "Katib starts without Ollama ({0})." "Katib démarre sans Ollama ({0}).") -f $_.Exception.Message)
}

# 4. Web interface ------------------------------------------------------------------------
$uiArgs = @("ui")
if (-not $NoBrowser) { $uiArgs += "--open" }
if ($Port -gt 0) { $uiArgs += @("--port", "$Port") }
Write-Host ""
Write-Host (T "Katib runs in this window. Close it (or press Ctrl+C) to stop it." "Katib tourne dans cette fenêtre. Fermez-la (ou Ctrl+C) pour l'arrêter.") -ForegroundColor Cyan
& $VenvKatib @uiArgs
exit $LASTEXITCODE
