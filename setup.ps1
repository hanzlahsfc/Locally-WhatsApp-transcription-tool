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
    Write-Error "Python 3.10+ is required. Install it with: winget install Python.Python.3.12"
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
Write-Host "Installing winsdk for offline image/screenshot OCR..."
& $VenvPy -m pip install "winsdk>=1.0.0b10"

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "ffmpeg was not found on PATH. Install it with: winget install Gyan.FFmpeg (then reopen PowerShell)."
}

$BridgeDir = Join-Path $Root "wa_bridge"
if ((Get-Command node -ErrorAction SilentlyContinue) -and (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Node dependencies for the WhatsApp companion bridge..."
    & npm --prefix $BridgeDir install --no-audit --no-fund
} else {
    Write-Warning "Node.js (for the Windows WhatsApp companion bridge) was not found. Install it with: winget install OpenJS.NodeJS.LTS"
}

Write-Host ""
Write-Host "Running setup diagnostics..."
& (Join-Path $Root "bin\wa-transcribe.cmd") doctor

Write-Host ""
Write-Host "Next step for Windows:"
Write-Host "  Run .\bin\wa-bridge.cmd and scan the QR code once in WhatsApp -> Linked Devices to sync your groups & voice messages."
