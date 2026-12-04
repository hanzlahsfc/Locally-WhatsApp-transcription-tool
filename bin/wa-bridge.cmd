@echo off
setlocal
set "ROOT=%~dp0.."
set "BRIDGE_DIR=%ROOT%\wa_bridge"

where node >nul 2>nul
if errorlevel 1 (
  echo Error: Node.js is required for the WhatsApp companion bridge. Install with: winget install OpenJS.NodeJS.LTS 1>&2
  exit /b 1
)

if not exist "%BRIDGE_DIR%\node_modules" (
  echo Installing WhatsApp bridge dependencies... 1>&2
  call npm --prefix "%BRIDGE_DIR%" install --no-audit --no-fund
  if errorlevel 1 exit /b 1
)

node "%BRIDGE_DIR%\index.mjs" %*
