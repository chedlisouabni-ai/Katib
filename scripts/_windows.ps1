# Shared helpers for the Katib Windows scripts (loaded with ". $PSScriptRoot\_windows.ps1").
# Compatible with Windows PowerShell 5.1 (Windows 10/11) and PowerShell 7.
# Messages are in English; French when -Lang fr is passed, KATIB_UI_LANGUAGE=fr is set,
# or config.toml says ui_language = "fr".

$KatibRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $KatibRoot ".venv\Scripts\python.exe"
$VenvKatib = Join-Path $KatibRoot ".venv\Scripts\katib.exe"

# Python and the console in UTF-8: accents, Arabic and symbols print without errors.
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
# TLS 1.2 for downloads on Windows PowerShell 5.1.
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

function Get-KatibLanguage {
    param([string]$Requested = "")
    foreach ($candidate in @($Requested, $env:KATIB_UI_LANGUAGE)) {
        if ($candidate -and ($candidate.ToLower() -in @("en", "fr"))) { return $candidate.ToLower() }
    }
    $config = Join-Path $KatibRoot "config.toml"
    if (Test-Path -LiteralPath $config) {
        $line = Select-String -LiteralPath $config -Pattern '^\s*ui_language\s*=\s*"(en|fr)"' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($line) { return $line.Matches[0].Groups[1].Value }
    }
    return "en"
}

function Set-KatibLanguage {
    # Called by a script that has a -Lang parameter; Katib itself (doctor, ui) follows it too.
    param([string]$Requested = "")
    $script:KatibLang = Get-KatibLanguage $Requested
    if ($Requested) { $env:KATIB_UI_LANGUAGE = $script:KatibLang }
}

$KatibLang = Get-KatibLanguage

function T {
    # Text in the language of the scripts: T "English" "Français"
    param([string]$En, [string]$Fr)
    if ($KatibLang -eq "fr") { return $Fr }
    return $En
}

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Warn {
    param([string]$Message)
    Write-Host $Message -ForegroundColor Yellow
}

function Invoke-Checked {
    # Run a program and stop if it fails (Windows PowerShell 5.1 does not do it by itself).
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ((T "{0} failed (code {1})." "{0} a échoué (code {1}).") -f [System.IO.Path]::GetFileName($FilePath), $LASTEXITCODE)
    }
}

function Find-Uv {
    $cmd = Get-Command uv.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Path }
    foreach ($candidate in @((Join-Path $KatibRoot ".tools\uv\uv.exe"), (Join-Path $KatibRoot ".tools\uv\bin\uv.exe"))) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

function Find-Ollama {
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Path }
    $candidates = @((Join-Path $KatibRoot ".tools\ollama\ollama.exe"))
    if ($env:LOCALAPPDATA) {
        $candidates = @((Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe")) + $candidates
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return $null
}

function Get-OllamaUrl {
    if ($env:KATIB_LLM_URL) { return $env:KATIB_LLM_URL.TrimEnd("/") }
    return "http://127.0.0.1:11434"
}

function Test-OllamaServer {
    param([string]$Url)
    try {
        Invoke-RestMethod -Uri "$Url/api/tags" -TimeoutSec 3 -UseBasicParsing | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Get-NvidiaGpu {
    # Name of the NVIDIA card if its driver answers (nvidia-smi), else $null.
    $ErrorActionPreference = "Continue"
    $smi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
    if (-not $smi) { return $null }
    $names = & $smi.Path "--query-gpu=name,driver_version" "--format=csv,noheader"
    if ($LASTEXITCODE -ne 0 -or -not $names) { return $null }
    return (@($names)[0]).ToString().Trim()
}

function Get-NvidiaMemoryMb {
    # Total GPU memory in MB (first card), or 0.
    $ErrorActionPreference = "Continue"
    $smi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
    if (-not $smi) { return 0 }
    $out = & $smi.Path "--query-gpu=memory.total" "--format=csv,noheader,nounits"
    if ($LASTEXITCODE -ne 0 -or -not $out) { return 0 }
    $value = 0
    if ([int]::TryParse((@($out)[0]).ToString().Trim(), [ref]$value)) { return $value }
    return 0
}

function Test-NvidiaCardWithoutDriver {
    try {
        $cards = Get-CimInstance -ClassName Win32_VideoController -ErrorAction Stop | Where-Object { $_.Name -match "NVIDIA" }
        return [bool]$cards
    } catch {
        return $false
    }
}

function New-KatibShortcut {
    # "Katib" shortcut on the desktop of the current user (no administrator rights).
    # An existing shortcut of another Katib folder is kept: this one gets the folder name.
    $desktop = [Environment]::GetFolderPath("Desktop")
    if (-not $desktop -or -not (Test-Path -LiteralPath $desktop)) { return $null }
    $target = Join-Path $KatibRoot "windows-start.cmd"
    $shell = New-Object -ComObject WScript.Shell
    $path = Join-Path $desktop "Katib.lnk"
    if (Test-Path -LiteralPath $path) {
        $existing = $shell.CreateShortcut($path)
        if ($existing.TargetPath -and ($existing.TargetPath -ne $target)) {
            $path = Join-Path $desktop ("Katib (" + (Split-Path -Leaf $KatibRoot) + ").lnk")
        }
    }
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $target
    $link.WorkingDirectory = $KatibRoot
    $link.Description = T "Katib: local meeting secretary" "Katib : secrétaire de réunion locale"
    $icon = Join-Path $KatibRoot "scripts\katib.ico"
    if (Test-Path -LiteralPath $icon) { $link.IconLocation = "$icon,0" }
    $link.Save()
    return $path
}
