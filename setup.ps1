$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Find-Python {
    $candidates = @(
        @{ Cmd = "py"; Args = @("-3.12") },
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "python"; Args = @() }
    )
    foreach ($cand in $candidates) {
        $exe = Get-Command $cand.Cmd -ErrorAction SilentlyContinue
        if ($exe) {
            try {
                & $cand.Cmd @($cand.Args + @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)")) 2>$null
                if ($LASTEXITCODE -eq 0) {
                    return $cand
                }
            } catch {
            }
        }
    }
    return $null
}

$Py = Find-Python
if (-not $Py) {
    Write-Error "Python 3.10+ is required. Install it from https://www.python.org/downloads/ or run: winget install Python.Python.3.12"
    exit 1
}

$VenvDir = Join-Path $Root ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "Creating virtual environment in $VenvDir ..."
    & $Py.Cmd @($Py.Args + @("-m", "venv", $VenvDir))
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
& $VenvPy -m pip install --upgrade pip
& $VenvPy -m pip install -e $Root
Write-Host "Installing faster-whisper for local offline transcription on Windows..."
& $VenvPy -m pip install "faster-whisper>=1.1.0"

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "ffmpeg was not found on PATH. Install it with: winget install Gyan.FFmpeg (then reopen PowerShell)."
}

Write-Host ""
Write-Host "Running setup diagnostics..."
& (Join-Path $Root "bin\wa-transcribe.cmd") doctor
