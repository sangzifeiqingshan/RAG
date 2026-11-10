# ============================================================
#  StarLan RAG - One-click launcher (PowerShell)
#  Starts backend + frontend, saves the LAN URL to 访问地址.txt
#  and opens it so you can always see / copy the address.
#
#  2026-10-20 修复：原来用 Start-Process -FilePath "npm" 拉起前端，
#  在 Windows 上会解析到 npm.ps1 / 无扩展名脚本而无法执行，导致 5173
#  根本没有监听、浏览器打开是空白。改为直接用 node 运行 vite，
#  并把后端/前端日志重定向到 logs\，失败时能看到原因。
# ============================================================

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

Write-Host ""
Write-Host " ==========================================" -ForegroundColor Cyan
Write-Host "  StarLan RAG - starting services..." -ForegroundColor Cyan
Write-Host " ==========================================" -ForegroundColor Cyan
Write-Host ""

# ---------- helpers ----------
function Test-Port([int]$port) {
    return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-Port([int]$port, [int]$timeoutSec) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-Port $port) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Wait-Http([string]$url, [int]$timeoutSec) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 3
    }
    return $false
}

# ---------- 1. detect LAN IP (exclude virtual adapters) ----------
$lanIP = ""
$adapter = Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -like '192.168.*' -and $_.InterfaceAlias -notmatch 'VMware|VirtualBox|vEthernet|Loopback'
} | Select-Object -First 1
if ($adapter) {
    $lanIP = $adapter.IPAddress
} else {
    $lanIP = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like '192.168.*' } | Select-Object -First 1).IPAddress
}
if (-not $lanIP) { $lanIP = "127.0.0.1" }

# ---------- 2. preflight ----------
$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
$node = (Get-Command node -ErrorAction SilentlyContinue).Source
$viteJs = Join-Path $root "frontend\node_modules\vite\bin\vite.js"

if (-not $uv) {
    Write-Host "  [ERR] 未找到 uv，请确认已安装并加入 PATH" -ForegroundColor Red
}
if (-not $node) {
    Write-Host "  [ERR] 未找到 node，请确认 Node.js 已安装并加入 PATH" -ForegroundColor Red
}
if (-not (Test-Path $viteJs)) {
    Write-Host "  [ERR] 未找到 frontend\node_modules，请先在 frontend 目录执行 npm install" -ForegroundColor Red
}

# ---------- 3. start backend ----------
if (Test-Port 8000) {
    Write-Host "  [OK] Backend already running on :8000" -ForegroundColor Green
} elseif ($uv) {
    Write-Host "  [..] Starting backend on :8000..." -ForegroundColor Yellow
    # 2026-10-21 修复：uv trampoline 在含中文的用户路径下报
    # "uv trampoline failed to canonicalize script path"，改用项目 .venv 直接启动
    $venvPython = Join-Path $root ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        $bkCmd = ".venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend > logs\uvicorn.log 2>&1"
    } else {
        $bkCmd = "uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir backend > logs\uvicorn.log 2>&1"
    }
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c $bkCmd" -WorkingDirectory $root -WindowStyle Minimized
}

# ---------- 4. start frontend ----------
if (Test-Port 5173) {
    Write-Host "  [OK] Frontend already running on :5173" -ForegroundColor Green
} elseif ($node -and (Test-Path $viteJs)) {
    Write-Host "  [..] Starting frontend on :5173..." -ForegroundColor Yellow
    $feDir = Join-Path $root "frontend"
    # 直接用 node 运行 vite，避免 Start-Process npm 解析失败；日志写到 ..\logs\vite.log
    $feCmd = "node node_modules\vite\bin\vite.js --host 0.0.0.0 --port 5173 > ..\logs\vite.log 2>&1"
    Start-Process -FilePath "cmd.exe" -ArgumentList "/c $feCmd" -WorkingDirectory $feDir -WindowStyle Minimized
}

# ---------- 5. wait for services ----------
Write-Host "  [..] Waiting for backend (model preload may take ~60s)..." -ForegroundColor Yellow
$bkOk = Wait-Http "http://127.0.0.1:8000/health" 120

Write-Host "  [..] Waiting for frontend..." -ForegroundColor Yellow
$feOk = Wait-Port 5173 60

$bkStatus = if ($bkOk) { "READY" } else { "NOT READY (查看 logs\uvicorn.log)" }
$feStatus = if ($feOk) { "READY" } else { "NOT READY (查看 logs\vite.log)" }

# ---------- 6. write address file ----------
$addrFile = Join-Path $root "访问地址.txt"
$content = @"
============================================
  StarLan RAG - Access URL
============================================

  [Local]           http://localhost:5173
  [For colleagues]  http://$lanIP`:5173

  Backend:  $bkStatus
  Frontend: $feStatus

  >>> Share the [For colleagues] URL with people on the same LAN <<<

  Note: LAN IP may change after reboot.
  Re-run start.bat to refresh this file.
============================================
"@
[System.IO.File]::WriteAllText($addrFile, $content, (New-Object System.Text.UTF8Encoding $true))

Write-Host ""
Write-Host " ==========================================" -ForegroundColor Cyan
Write-Host "  Done. Address saved to 访问地址.txt" -ForegroundColor Cyan
Write-Host " ==========================================" -ForegroundColor Cyan
Write-Host "  [For colleagues]  http://$lanIP`:5173" -ForegroundColor Green
Write-Host "  Backend: $bkStatus | Frontend: $feStatus" -ForegroundColor Gray
Write-Host " ==========================================" -ForegroundColor Cyan
Write-Host ""

# ---------- 7. open address file + browser ----------
Start-Process "notepad.exe" $addrFile
if ($feOk) {
    Start-Process "http://localhost:5173"
} else {
    Write-Host "  Frontend 未就绪，请查看 logs\vite.log 排查后再刷新浏览器。" -ForegroundColor Red
}

Write-Host "  You may close this window. Services keep running." -ForegroundColor Gray
Start-Sleep -Seconds 3
