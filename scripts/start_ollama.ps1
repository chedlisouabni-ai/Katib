<#
.SYNOPSIS
    Starts Ollama locally (127.0.0.1 only) and checks that the model is there.

.DESCRIPTION
    Looks for ollama.exe (PATH, %LOCALAPPDATA%\Programs\Ollama, .tools\ollama). If missing,
    installs it for the current user (winget, else the official installer from ollama.com),
    without administrator rights. Downloads the model once (~4.7 GB).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1
    powershell -ExecutionPolicy Bypass -File scripts\start_ollama.ps1 -NoInstall   # install and download nothing
#>
[CmdletBinding()]
param(
    [string]$Model = "",
    [switch]$NoInstall
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_windows.ps1")

if (-not $Model) {
    if ($env:KATIB_LLM_MODEL) { $Model = $env:KATIB_LLM_MODEL } else { $Model = "qwen2.5:7b-instruct" }
}
$OllamaUrl = Get-OllamaUrl

# 1. Find (or install) Ollama -----------------------------------------------------------------
$ollama = Find-Ollama
if (-not $ollama -and -not (Test-OllamaServer $OllamaUrl)) {
    if ($NoInstall) {
        Write-Warn (T "Ollama is not installed. Run scripts\start_ollama.ps1 (without -NoInstall) to install it." "Ollama n'est pas installé. Lancez scripts\start_ollama.ps1 (sans -NoInstall) pour l'installer.")
        exit 1
    }
    Write-Host (T "Ollama is not installed: installing it for this user (no administrator rights)." "Ollama n'est pas installé : installation pour cet utilisateur (sans droits administrateur).")
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) {
        & $winget.Path install --id Ollama.Ollama --exact --accept-source-agreements --accept-package-agreements
        $ollama = Find-Ollama
    }
    if (-not $ollama) {
        $downloads = Join-Path $KatibRoot "data\downloads"
        New-Item -ItemType Directory -Force -Path $downloads | Out-Null
        $setup = Join-Path $downloads "OllamaSetup.exe"
        Write-Host (T "Downloading the official installer (ollama.com)..." "Téléchargement de l'installateur officiel (ollama.com)...")
        $ProgressPreference = "SilentlyContinue"
        Invoke-WebRequest -Uri "https://ollama.com/download/OllamaSetup.exe" -OutFile $setup -UseBasicParsing
        Write-Host (T "Follow the Ollama installer that opens, then come back here." "Suivez l'installateur Ollama qui s'ouvre, puis revenez ici.")
        # Wait for the installer only (not for the Ollama app it starts afterwards).
        $installer = Start-Process -FilePath $setup -PassThru
        $installer.WaitForExit()
        Remove-Item -Path $setup -ErrorAction SilentlyContinue
        $ollama = Find-Ollama
    }
    if (-not $ollama) {
        Write-Warn (T "Ollama cannot be found after the install. Install it from https://ollama.com/download then run this script again." "Ollama est introuvable après l'installation. Installez-le depuis https://ollama.com/download puis relancez ce script.")
        exit 1
    }
}

# 2. Start the server if it does not answer -----------------------------------------------------
if (-not (Test-OllamaServer $OllamaUrl)) {
    Write-Host (T "Starting Ollama..." "Démarrage d'Ollama...")
    $dataDir = Join-Path $KatibRoot "data"
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    $env:OLLAMA_HOST = "127.0.0.1:" + ([Uri]$OllamaUrl).Port   # never exposed to the network
    # GPU memory: flash attention and an 8-bit context cache (about half the memory for the
    # context), unless you already chose another value.
    if (-not $env:OLLAMA_FLASH_ATTENTION) { $env:OLLAMA_FLASH_ATTENTION = "1" }
    if (-not $env:OLLAMA_KV_CACHE_TYPE) { $env:OLLAMA_KV_CACHE_TYPE = "q8_0" }
    Start-Process -FilePath $ollama -ArgumentList "serve" -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $dataDir "ollama.log") `
        -RedirectStandardError (Join-Path $dataDir "ollama.err.log")
    for ($i = 0; $i -lt 30; $i++) {
        if (Test-OllamaServer $OllamaUrl) { break }
        Start-Sleep -Seconds 1
    }
}
if (-not (Test-OllamaServer $OllamaUrl)) {
    Write-Warn (T "Ollama does not start. See data\ollama.err.log, or start the Ollama app from the Start menu." "Ollama ne démarre pas. Voir data\ollama.err.log, ou lancez l'application Ollama depuis le menu Démarrer.")
    exit 1
}

# 3. Model ----------------------------------------------------------------------------------
$tags = Invoke-RestMethod -Uri "$OllamaUrl/api/tags" -TimeoutSec 10 -UseBasicParsing
$names = @()
if ($tags -and $tags.models) { $names = @($tags.models | ForEach-Object { $_.name }) }
if ($names -notcontains $Model) {
    if ($NoInstall) {
        Write-Warn ((T "The model {0} is not downloaded. Run: ollama pull {0}" "Le modèle {0} n'est pas téléchargé. Lancez : ollama pull {0}") -f $Model)
        exit 1
    }
    if (-not $ollama) {
        Write-Warn ((T "The model {0} is missing and ollama.exe cannot be found to download it." "Le modèle {0} manque et ollama.exe est introuvable pour le télécharger.") -f $Model)
        exit 1
    }
    Write-Host ((T "Downloading {0} (once, ~4.7 GB)..." "Téléchargement de {0} (une seule fois, ~4,7 Go)...") -f $Model)
    & $ollama pull $Model
    if ($LASTEXITCODE -ne 0) {
        Write-Warn ((T "The download of {0} failed." "Le téléchargement de {0} a échoué.") -f $Model)
        exit 1
    }
}

Write-Host ((T "Ollama ready on {0} with the model {1}." "Ollama prêt sur {0} avec le modèle {1}.") -f $OllamaUrl, $Model) -ForegroundColor Green
exit 0
