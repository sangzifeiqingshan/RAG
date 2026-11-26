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

# ---------- 2.4 中间件容器：Docker Desktop 自动拉起 + compose up ----------
# 说明：本项目中间件（MySQL / Redis / Milvus / MinIO / etcd）全部走本机 docker compose，
# 不再依赖虚拟机。脚本会：① 引擎没起就拉起 Docker Desktop 并等它就绪；② 幂等执行
# compose up -d；③ 等三个端口真正可用后才启动后端，避免「后端起来了但登录全 500」。
$dockerCmd = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (-not $dockerCmd) {
    Write-Host "  [ERR] 未找到 docker 命令，请安装 Docker Desktop 并确保在 PATH 中" -ForegroundColor Red
    exit 1
}

function Test-DockerEngine {
    docker info *> $null
    return ($LASTEXITCODE -eq 0)
}

if (-not (Test-DockerEngine)) {
    $desktopExe = "C://Program Files//Docker//Docker//Docker Desktop.exe"
    if (-not (Test-Path $desktopExe)) {
        Write-Host "  [ERR] Docker 引擎未运行，且未找到 Docker Desktop.exe" -ForegroundColor Red
        Write-Host "        请手动启动 Docker Desktop 后重试" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "  [..] Docker 引擎未运行，正在拉起 Docker Desktop（首次约 30-60 秒）..." -ForegroundColor Yellow
    Start-Process -FilePath $desktopExe | Out-Null
    $engineDeadline = (Get-Date).AddSeconds(240)
    $engineReady = $false
    while ((Get-Date) -lt $engineDeadline) {
        Start-Sleep -Seconds 3
        if (Test-DockerEngine) { $engineReady = $true; break }
        Write-Host "     等待 Docker 引擎就绪..." -ForegroundColor DarkGray
    }
    if (-not $engineReady) {
        Write-Host "  [ERR] Docker 引擎 240 秒内未就绪" -ForegroundColor Red
        Write-Host "        请手动打开 Docker Desktop，确认：" -ForegroundColor Yellow
        Write-Host "          ① 左下角显示 Engine running（鲸鱼图标不再转圈）" -ForegroundColor Yellow
        Write-Host "          ② 使用 Linux containers 模式" -ForegroundColor Yellow
        Write-Host "          ③ 若是首次启动，需管理员权限完成 WSL 初始化" -ForegroundColor Yellow
        Write-Host "        就绪后重跑本脚本即可。" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "  [OK] Docker 引擎已就绪" -ForegroundColor Green
}

Write-Host "  [..] 启动中间件容器（MySQL / Redis / Milvus / MinIO / etcd）..." -ForegroundColor Yellow
docker compose up -d | Out-Host
if ($LASTEXITCODE -ne 0) {
    Write-Host "  [ERR] docker compose up 失败，请查看上方输出" -ForegroundColor Red
    exit 1
}

# ---------- 2.5 中间件就绪等待 ----------
# Milvus 冷启动要 60-90 秒（依赖 etcd/minio），这里等端口而不是等容器状态，
# 因为端口可连才是后端真正能用的信号。
function Test-RemotePort([string]$targetHost, [int]$targetPort, [int]$timeoutMs = 1500) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync($targetHost, $targetPort)
        if (-not $task.Wait($timeoutMs)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

$mwCfg = @{}
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    Get-Content -Path $envFile -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') { $mwCfg[$matches[1]] = $matches[2].Trim() }
    }
}

$myHost = "127.0.0.1"; if ($mwCfg['MYSQL__HOST']) { $myHost = $mwCfg['MYSQL__HOST'] }
$myPort = 3306;         if ($mwCfg['MYSQL__PORT']) { $myPort = [int]$mwCfg['MYSQL__PORT'] }
$rdHost = "127.0.0.1"; if ($mwCfg['REDIS__HOST']) { $rdHost = $mwCfg['REDIS__HOST'] }
$rdPort = 6379;         if ($mwCfg['REDIS__PORT']) { $rdPort = [int]$mwCfg['REDIS__PORT'] }
$mvHost = "127.0.0.1"; if ($mwCfg['MILVUS__HOST']) { $mvHost = $mwCfg['MILVUS__HOST'] }
$mvPort = 19530;        if ($mwCfg['MILVUS__PORT']) { $mvPort = [int]$mwCfg['MILVUS__PORT'] }

$deps = @(
    @{ Name = "MySQL "; DepHost = $myHost; DepPort = $myPort },
    @{ Name = "Redis "; DepHost = $rdHost; DepPort = $rdPort },
    @{ Name = "Milvus"; DepHost = $mvHost; DepPort = $mvPort }
)

$readyDeadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $readyDeadline) {
    $downDeps = @()
    foreach ($dep in $deps) {
        if (-not (Test-RemotePort $dep.DepHost $dep.DepPort)) { $downDeps += $dep.Name }
    }
    if ($downDeps.Count -eq 0) { break }
    Write-Host ("     等待中间件：{0}（Milvus 冷启动较慢）" -f ($downDeps -join "、")) -ForegroundColor DarkGray
    Start-Sleep -Seconds 5
}

$downDeps = @()
foreach ($dep in $deps) {
    if (Test-RemotePort $dep.DepHost $dep.DepPort) {
        Write-Host ("  [OK] {0} {1}:{2}" -f $dep.Name, $dep.DepHost, $dep.DepPort) -ForegroundColor Green
    } else {
        Write-Host ("  [ERR] {0} {1}:{2} 不可达" -f $dep.Name, $dep.DepHost, $dep.DepPort) -ForegroundColor Red
        $downDeps += $dep.Name
    }
}

if ($downDeps.Count -gt 0) {
    Write-Host ""
    Write-Host "  中间件 180 秒内未全部就绪，后端即使起来也会 500（登录页验证码会一直「加载中」）。" -ForegroundColor Yellow
    Write-Host "  排查顺序：" -ForegroundColor Yellow
    Write-Host "      1) docker compose ps              # 看容器是否 healthy / 是否反复重启" -ForegroundColor Yellow
    Write-Host "      2) docker compose logs mysql      # 常见：数据卷是旧密码初始化的" -ForegroundColor Yellow
    Write-Host "      3) docker compose logs milvus     # 常见：etcd / minio 未就绪" -ForegroundColor Yellow
    Write-Host "  如改用外部机器，把 .env 的 MYSQL__HOST / REDIS__HOST / MILVUS__HOST 改过去即可。" -ForegroundColor Yellow
    Write-Host ""
    exit 1
}


# ---------- 3. start backend ----------
if (Test-Port 8002) {
    # 8000 上有进程不一定是「可用」的：如果是改 .env 之前启动的旧进程，
    # 它仍然连着老地址，登录页会 500。这里用验证码接口做一次真实性探测。
    $backendOk = $false
    try {
        $probe = Invoke-WebRequest -Uri "http://127.0.0.1:8002/api/v1/auth/captcha" -UseBasicParsing -TimeoutSec 8
        $backendOk = ($probe.StatusCode -eq 200)
    } catch {
        $backendOk = $false
    }
    if ($backendOk) {
        Write-Host "  [OK] Backend already running on :8002（验证码接口正常）" -ForegroundColor Green
    } else {
        Write-Host "  [WARN] :8002 上有进程，但验证码接口异常" -ForegroundColor Yellow
        Write-Host "         多半是改 .env 之前启动的旧后端，仍连着旧地址。请先结束它再重跑本脚本：" -ForegroundColor Yellow
        Write-Host '           Get-NetTCPConnection -LocalPort 8002 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }' -ForegroundColor Yellow
        Write-Host ""
        exit 1
    }
} elseif ($uv) {
    Write-Host "  [..] Starting backend on :8002..." -ForegroundColor Yellow
    # 2026-10-21 修复：uv trampoline 在含中文的用户路径下报
    # "uv trampoline failed to canonicalize script path"，改用项目 .venv 直接启动
    $venvPython = Join-Path $root ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        $bkCmd = ".venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8002 --app-dir backend > logs\uvicorn.log 2>&1"
    } else {
        $bkCmd = "uv run uvicorn app.main:app --host 0.0.0.0 --port 8002 --app-dir backend > logs\uvicorn.log 2>&1"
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
$bkOk = Wait-Http "http://127.0.0.1:8002/health" 120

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
