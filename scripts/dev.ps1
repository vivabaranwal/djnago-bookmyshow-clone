<#
.SYNOPSIS
    Developer commands for Windows.
.EXAMPLE
    .\scripts\dev.ps1 services   # start PostgreSQL + Redis in Docker
    .\scripts\dev.ps1 run        # Django dev server
    .\scripts\dev.ps1 test       # full test suite
    .\scripts\dev.ps1 worker     # Celery worker (solo pool: Windows has no fork)
    .\scripts\dev.ps1 beat       # Celery beat scheduler
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("services", "install", "migrate", "seed", "run", "test", "coverage", "worker", "beat", "lint")]
    [string]$Command
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
Set-Location $Root

switch ($Command) {
    "services" { docker compose up -d --wait }
    "install"  { & $Py -m pip install -r requirements-dev.txt }
    "migrate"  { & $Py manage.py migrate }
    "seed"     { & $Py manage.py seed_demo }
    "run"      { & $Py manage.py runserver }
    "test"     { & $Py manage.py test --noinput }
    "coverage" { & $Py -m coverage run manage.py test --noinput; & $Py -m coverage report }
    "worker"   { & $Py -m celery -A bookmyseat worker -l info --pool=solo }
    "beat"     { & $Py -m celery -A bookmyseat beat -l info }
    "lint"     { & $Py -m ruff check . }
}
