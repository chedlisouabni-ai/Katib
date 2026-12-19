<#
.SYNOPSIS
    Installs Katib on Windows 10/11, without administrator rights.

.DESCRIPTION
    Everything goes into the project folder: uv (.tools\uv), Python 3.12 and the
    dependencies (.venv), the models (data\models). Ollama is installed for the current
    user. With an NVIDIA card, the CUDA 12 libraries (cuBLAS, cuDNN) are installed in .venv:
    neither the CUDA Toolkit nor administrator rights are needed.
    At the end a "Katib" shortcut is put on the desktop (current user only).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1
    powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1 -Whisper speed   # smaller, faster model
    powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1 -Cpu             # no GPU
    powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1 -Lang fr         # messages en français
#>
[CmdletBinding()]
param(
    [switch]$Cpu,           # install without GPU support, even with an NVIDIA card
    [ValidateSet("", "quality", "balanced", "speed", "low_memory")]
    [string]$Whisper = "",  # transcription model profile (asked during the install when omitted)
    [switch]$SkipModels,    # download neither Whisper nor Kokoro
    [switch]$SkipOllama,    # do not install or start Ollama
    [switch]$BuildWeb,      # rebuild the React interface (Node.js 20+ needed)
    [switch]$NoShortcut,    # no desktop shortcut
    [switch]$NoMic,         # do not install sounddevice (command-line microphone)
    [ValidateSet("", "en", "fr")]
    [string]$Lang = ""      # language of the messages (default: English)
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_windows.ps1")
Set-KatibLanguage $Lang
Set-Location -LiteralPath $KatibRoot

# Whisper profiles: same names and models as src\katib\whisper_models.py (CATALOG).
$WhisperProfiles = [ordered]@{
    "quality"    = @{ Model = "large-v3";       Size = "3.1 GB"; En = "best accuracy, slowest, ~3 GB of GPU memory"; Fr = "meilleure précision, plus lent, ~3 Go de mémoire GPU" }
    "balanced"   = @{ Model = "large-v3-turbo"; Size = "1.6 GB"; En = "near the best accuracy, fast on a GPU (recommended)"; Fr = "précision proche du meilleur, rapide sur GPU (recommandé)" }
    "speed"      = @{ Model = "small";          Size = "0.5 GB"; En = "fast, also on a processor without GPU; less accurate"; Fr = "rapide, même sur processeur sans GPU ; moins précis" }
    "low_memory" = @{ Model = "base";           Size = "0.15 GB"; En = "for small computers; noticeably less accurate"; Fr = "pour les petits ordinateurs ; nettement moins précis" }
}

# 1. uv ---------------------------------------------------------------------------------
$uv = Find-Uv
if (-not $uv) {
    Write-Step (T "Installing uv in .tools\uv (Python manager, once)" "Installation de uv dans .tools\uv (gestionnaire Python, une seule fois)")
    $uvDir = Join-Path $KatibRoot ".tools\uv"
    New-Item -ItemType Directory -Force -Path $uvDir | Out-Null
    $env:UV_INSTALL_DIR = $uvDir
    $env:UV_NO_MODIFY_PATH = "1"
    # Separate process: the official installer cannot stop this script.
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    $uv = Find-Uv
    if (-not $uv) { throw (T "uv could not be installed. Install it (https://docs.astral.sh/uv/) then run this script again." "uv n'a pas pu être installé. Installez-le (https://docs.astral.sh/uv/) puis relancez ce script.") }
}
Write-Host "uv: $uv"

# 2. Python environment ------------------------------------------------------------------
$venvDir = Join-Path $KatibRoot ".venv"
if ((Test-Path -LiteralPath $venvDir) -and -not (Test-Path -LiteralPath $VenvPython)) {
    # A .venv made on Linux (synced folder) does not work on Windows: it is set aside.
    $aside = ".venv-other-system-" + (Get-Date -Format "yyyyMMdd-HHmmss")
    Write-Warn ((T ".venv was not made on Windows: renamed to {0} (nothing is deleted)." "Le dossier .venv ne vient pas de Windows : il est renommé en {0} (rien n'est supprimé).") -f $aside)
    Rename-Item -LiteralPath $venvDir -NewName $aside
}
if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Step (T "Creating the Python 3.12 environment (.venv)" "Création de l'environnement Python 3.12 (.venv)")
    Invoke-Checked $uv @("venv", "--python", "3.12", ".venv")
}

# 3. Dependencies (with or without GPU) --------------------------------------------------
$extras = "ui,export,dev"
if (-not $NoMic) { $extras = "$extras,mic" }
$gpuName = $null
$gpuMb = 0
if (-not $Cpu) { $gpuName = Get-NvidiaGpu }
if ($gpuName) {
    $extras = "$extras,gpu"
    $gpuMb = Get-NvidiaMemoryMb
    Write-Host ((T "NVIDIA card found ({0}): installing cuBLAS and cuDNN for CUDA 12 in .venv." "Carte NVIDIA détectée ({0}) : installation de cuBLAS et cuDNN pour CUDA 12 dans .venv.") -f $gpuName)
} elseif ((-not $Cpu) -and (Test-NvidiaCardWithoutDriver)) {
    Write-Warn (T "NVIDIA card found but its driver does not answer (nvidia-smi). Install the latest NVIDIA driver then run this script again to use the GPU. Processor install for now." "Carte NVIDIA trouvée mais le pilote ne répond pas (nvidia-smi). Installez le pilote NVIDIA récent puis relancez ce script pour utiliser le GPU. Installation CPU pour l'instant.")
} else {
    Write-Host (T "No NVIDIA GPU used: transcription on the processor (slower, same results)." "Pas de GPU NVIDIA utilisé : transcription sur le processeur (plus lente, mêmes résultats).")
}

Write-Step ((T "Installing the Python dependencies ({0})" "Installation des dépendances Python ({0})") -f $extras)
Invoke-Checked $uv @("pip", "install", "--python", $VenvPython, "-e", (".[" + $extras + "]"))

# 4. Whisper profile ---------------------------------------------------------------------
$recommended = "balanced"
if (-not $gpuName) { $recommended = "speed" }
$ramGb = 0
try { $ramGb = [math]::Round((Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop).TotalPhysicalMemory / 1GB) } catch { }
if (($ramGb -gt 0) -and ($ramGb -lt 8)) { $recommended = "low_memory" }

$interactive = [Environment]::UserInteractive
try { if ([Console]::IsInputRedirected) { $interactive = $false } } catch { }
if (-not $Whisper -and $interactive) {
    Write-Step (T "Transcription model (Whisper)" "Modèle de transcription (Whisper)")
    if ($gpuName) {
        Write-Host ((T "GPU: {0}, {1} MB. Memory: {2} GB." "GPU : {0}, {1} Mo. Mémoire : {2} Go.") -f $gpuName, $gpuMb, $ramGb)
    }
    $i = 1
    $keys = @($WhisperProfiles.Keys)
    foreach ($key in $keys) {
        $p = $WhisperProfiles[$key]
        $mark = ""
        if ($key -eq $recommended) { $mark = T "  <- recommended for this PC" "  <- recommandé pour ce PC" }
        Write-Host ("  {0}. {1,-11} {2,-15} {3,8}  {4}{5}" -f $i, $key, $p.Model, $p.Size, (T $p.En $p.Fr), $mark)
        $i++
    }
    $answer = Read-Host ((T "Choose 1-4 (Enter = {0})" "Choisissez 1-4 (Entrée = {0})") -f $recommended)
    $n = 0
    if ([int]::TryParse($answer, [ref]$n) -and ($n -ge 1) -and ($n -le $keys.Count)) { $Whisper = $keys[$n - 1] }
}
if (-not $Whisper) { $Whisper = $recommended }
$whisperModel = $WhisperProfiles[$Whisper].Model
Write-Host ((T "Whisper profile: {0} ({1})." "Profil Whisper : {0} ({1}).") -f $Whisper, $whisperModel)

# Remember the choice in config.toml only when it is not the default, and only if the user
# has no config.toml yet: an existing config.toml is never rewritten.
$configPath = Join-Path $KatibRoot "config.toml"
$settingsToWrite = @()
if ($whisperModel -ne "large-v3-turbo") { $settingsToWrite += "[asr]", "model = `"$whisperModel`"" }
if ($Lang -eq "fr") { $settingsToWrite = @("[app]", "ui_language = `"fr`"", "") + $settingsToWrite }
if ($settingsToWrite.Count -gt 0) {
    if (Test-Path -LiteralPath $configPath) {
        $current = Select-String -LiteralPath $configPath -Pattern '^\s*model\s*=\s*"([^"]+)"' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($whisperModel -ne "large-v3-turbo" -and (-not $current -or $current.Matches[0].Groups[1].Value -ne $whisperModel)) {
            Write-Warn ((T "config.toml exists and is left unchanged. To use {0} by default, set model = `"{0}`" in its [asr] section." "config.toml existe et n'est pas modifié. Pour utiliser {0} par défaut, mettez model = `"{0}`" dans sa section [asr].") -f $whisperModel)
        }
    } else {
        $header = T "# Written by windows-install.cmd. Edit freely: the installer never rewrites this file." "# Écrit par windows-install.cmd. Modifiable librement : l'installation ne réécrit jamais ce fichier."
        $utf8NoBom = New-Object System.Text.UTF8Encoding $false
        [System.IO.File]::WriteAllLines($configPath, [string[]](@($header, "") + $settingsToWrite), $utf8NoBom)
        Write-Host ((T "Saved in config.toml: {0}" "Enregistré dans config.toml : {0}") -f (($settingsToWrite | Where-Object { $_ -match "=" }) -join ", "))
    }
}

# 5. Models (once; never while a meeting is processed) -----------------------------------
if ($SkipModels) {
    Write-Warn (T "Models not downloaded (-SkipModels)." "Modèles non téléchargés (-SkipModels).")
} else {
    Write-Step (T "Downloading the Kokoro voice (once, ~340 MB)" "Téléchargement de la voix Kokoro (une fois, ~340 Mo)")
    & $VenvPython (Join-Path $KatibRoot "scripts\download_kokoro.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Warn (T "Kokoro download failed: the summary will be text only. Run again: .venv\Scripts\python scripts\download_kokoro.py" "Échec du téléchargement Kokoro : le résumé sera en texte seulement. Relancez : .venv\Scripts\python scripts\download_kokoro.py")
    }
    Write-Step ((T "Preparing the Whisper model {0} (once, {1})" "Préparation du modèle Whisper {0} (une fois, {1})") -f $whisperModel, $WhisperProfiles[$Whisper].Size)
    & $VenvPython (Join-Path $KatibRoot "scripts\download_whisper.py") --model $whisperModel
    if ($LASTEXITCODE -ne 0) {
        Write-Warn ((T "Whisper download failed. Run again: .venv\Scripts\python scripts\download_whisper.py --model {0} (Katib never downloads during a meeting)." "Échec du téléchargement Whisper. Relancez : .venv\Scripts\python scripts\download_whisper.py --model {0} (Katib ne télécharge jamais pendant une réunion).") -f $whisperModel)
    }
}

# 6. Ollama ------------------------------------------------------------------------------
if ($SkipOllama) {
    Write-Warn (T "Ollama skipped (-SkipOllama): Katib still works, with rule-based extraction." "Ollama ignoré (-SkipOllama) : Katib fonctionne quand même, avec l'extraction par règles.")
} else {
    Write-Step (T "Ollama (local language model)" "Ollama (modèle de langue local)")
    try {
        & (Join-Path $PSScriptRoot "start_ollama.ps1")
        if ($LASTEXITCODE -ne 0) { throw "code $LASTEXITCODE" }
    } catch {
        Write-Warn ((T "Ollama is not ready ({0}). Katib still works, with rule-based extraction (less complete)." "Ollama n'est pas prêt ({0}). Katib fonctionne quand même, avec l'extraction par règles (moins complète).") -f $_.Exception.Message)
    }
}

# 7. Web interface -----------------------------------------------------------------------
$webuiIndex = Join-Path $KatibRoot "src\katib\webui\index.html"
if ($BuildWeb -or -not (Test-Path -LiteralPath $webuiIndex)) {
    Write-Step (T "Building the web interface" "Construction de l'interface web")
    try {
        & (Join-Path $PSScriptRoot "build_web.ps1")
    } catch {
        Write-Warn ((T "Cannot build the interface ({0}). The API still works." "Construction de l'interface impossible ({0}). L'API fonctionne quand même.") -f $_.Exception.Message)
    }
} else {
    Write-Host ""
    Write-Host (T "Web interface already built (src\katib\webui)." "Interface web déjà construite (src\katib\webui).")
}

# 8. Desktop shortcut --------------------------------------------------------------------
if (-not $NoShortcut) {
    try {
        $shortcut = New-KatibShortcut
        if ($shortcut) { Write-Host ((T "Desktop shortcut: {0}" "Raccourci sur le Bureau : {0}") -f $shortcut) }
    } catch {
        Write-Warn ((T "No desktop shortcut ({0}): start Katib with windows-start.cmd." "Pas de raccourci sur le Bureau ({0}) : lancez Katib avec windows-start.cmd.") -f $_.Exception.Message)
    }
}

# 9. Check -------------------------------------------------------------------------------
Write-Step (T "Checking the installation" "Vérification de l'installation")
& $VenvKatib doctor

# An older library (for example Desktop\katib\data) is only previewed, never changed.
$oldLibraries = @()
foreach ($base in @([Environment]::GetFolderPath("Desktop"), (Join-Path $env:USERPROFILE "Desktop"), (Join-Path $env:USERPROFILE "Documents"))) {
    if (-not $base) { continue }
    $candidate = Join-Path $base "katib\data"
    if ((Test-Path -LiteralPath (Join-Path $candidate "meetings")) -and ($oldLibraries -notcontains $candidate) -and ($candidate -ne (Join-Path $KatibRoot "data"))) {
        $oldLibraries += $candidate
    }
}
foreach ($old in $oldLibraries) {
    Write-Step ((T "Older Katib library found: {0} (preview only, nothing is copied)" "Ancienne bibliothèque Katib trouvée : {0} (aperçu seulement, rien n'est copié)") -f $old)
    & $VenvKatib import-library $old
    Write-Host ((T "To copy its new meetings: .\.venv\Scripts\katib import-library `"{0}`" --apply (or Settings > Import in Katib)." "Pour copier ses nouvelles réunions : .\.venv\Scripts\katib import-library `"{0}`" --apply (ou Réglages > Importer dans Katib).") -f $old)
}

Write-Host ""
Write-Host (T "Installation finished." "Installation terminée.") -ForegroundColor Green
Write-Host (T "  Start Katib : double-click the Katib shortcut on the desktop (or windows-start.cmd)" "  Lancer Katib : double-cliquez sur le raccourci Katib du Bureau (ou windows-start.cmd)")
Write-Host (T "  Quick test  : .\.venv\Scripts\katib demo --fast" "  Essai rapide : .\.venv\Scripts\katib demo --fast")
Write-Host (T "  Address     : http://127.0.0.1:7860" "  Adresse      : http://127.0.0.1:7860")
exit 0
