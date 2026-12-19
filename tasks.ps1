<#
.SYNOPSIS
    Windows equivalent of the Makefile.

.EXAMPLE
    .\tasks.ps1 setup       # install (scripts\bootstrap.ps1)
    .\tasks.ps1 ui          # web interface
    .\tasks.ps1 test        # offline tests
    If PowerShell refuses scripts: powershell -ExecutionPolicy Bypass -File tasks.ps1 test
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("help", "setup", "doctor", "demo", "fast-demo", "ui", "web", "ollama", "mic", "import", "test", "eval", "eval-llm", "clean")]
    [string]$Task = "help"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "scripts\_windows.ps1")
Set-Location $KatibRoot

function Assert-Installed {
    if (-not (Test-Path $VenvKatib)) { throw (T "Katib is not installed: run .\tasks.ps1 setup first" "Katib n'est pas installé : lancez d'abord .\tasks.ps1 setup") }
}

switch ($Task) {
    "help" {
        Write-Host (T "Tasks: setup, doctor, demo, fast-demo, ui, web, ollama, mic, import, test, eval, eval-llm, clean" "Tâches : setup, doctor, demo, fast-demo, ui, web, ollama, mic, import, test, eval, eval-llm, clean")
        Write-Host (T "Example: .\tasks.ps1 ui" "Exemple : .\tasks.ps1 ui")
    }
    "setup" { & (Join-Path $KatibRoot "scripts\bootstrap.ps1") }
    "doctor" { Assert-Installed; & $VenvKatib doctor --gpu-probe }
    "demo" { Assert-Installed; & $VenvKatib demo }
    "fast-demo" { Assert-Installed; & $VenvKatib demo --fast }
    "ui" { Assert-Installed; & $VenvKatib ui --open }
    "web" { & (Join-Path $KatibRoot "scripts\build_web.ps1") }
    "ollama" { & (Join-Path $KatibRoot "scripts\start_ollama.ps1") }
    "mic" { Assert-Installed; & $VenvKatib mic --test 3 }
    "import" { Assert-Installed; & $VenvKatib import-library }
    "test" { Assert-Installed; & $VenvPython -m pytest }
    "eval" { Assert-Installed; & $VenvKatib eval --mode rules }
    "eval-llm" { Assert-Installed; & $VenvKatib eval --mode llm --runs 3 }
    "clean" {
        # Caches and build leftovers only. Meetings (data\) are never deleted.
        foreach ($rel in @(".pytest_cache", ".ruff_cache", "web\node_modules\.vite")) {
            $p = Join-Path $KatibRoot $rel
            if (Test-Path $p) { Remove-Item -Recurse -Force -Path $p }
        }
        foreach ($dir in @("src", "tests")) {
            Get-ChildItem -Path (Join-Path $KatibRoot $dir) -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
                Remove-Item -Recurse -Force
        }
        Write-Host (T "Caches removed (data\ untouched)." "Caches supprimés (data\ intact).")
    }
}
exit $LASTEXITCODE
