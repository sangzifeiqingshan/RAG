@echo off
chcp 65001 >nul
title StarLan RAG - Docker 容器一键启动
setlocal
cd /d "D:\A_Project\rag"

echo ============================================
echo   StarLan RAG - Docker 容器一键启动
echo   MySQL:3306  Redis:6380  Milvus:19530  MinIO:9000/9001
echo ============================================
echo.

echo [1/3] 检查 Docker 引擎...
docker info >nul 2>&1
if not errorlevel 1 goto engineready

echo       Docker 未运行，正在启动 Docker Desktop（首次约 30-60 秒）...
start "" "C:\Program Files\Docker\Docker\Docker Desktop.exe"

set /a tries=0
set /a wsl_done=0
:waitloop
timeout /t 5 /nobreak >nul
docker info >nul 2>&1
if not errorlevel 1 goto engineready
set /a tries+=1
if %tries% GEQ 60 goto enginefail
if %tries% EQU 12 if %wsl_done% EQU 0 (
    set /a wsl_done=1
    echo       引擎迟迟未就绪，自动执行修复：关闭 Docker Desktop + wsl --shutdown 重置 WSL...
    taskkill /F /IM "Docker Desktop.exe" >nul 2>&1
    wsl --shutdown
    timeout /t 8 /nobreak >nul
    start "" "C://Program Files//Docker//Docker//Docker Desktop.exe"
    echo       已重启 Docker Desktop，继续等待...
)
echo       等待 Docker 引擎就绪...（第 %tries% 次，最长 5 分钟）
goto waitloop

:enginefail
echo [失败] 5 分钟内 Docker 引擎未就绪。请手动打开 Docker Desktop，确认左下角
echo        显示 Engine running 后，重新双击本文件。
pause
exit /b 1

:engineready
echo       Docker 引擎已就绪。

echo [2/3] 启动容器（MySQL / Redis / Milvus / MinIO / etcd）...
docker compose up -d
if errorlevel 1 (
    echo [失败] docker compose up 失败，请查看上方输出。
    pause
    exit /b 1
)

echo [3/3] 容器状态：
docker compose ps
echo.
echo ============================================
echo   完成！rag 容器已全部启动。
echo   MySQL : 127.0.0.1:3306
echo   Redis : 127.0.0.1:6380  （6379 被其它项目占用）
echo   Milvus: 127.0.0.1:19530
echo   MinIO : 127.0.0.1:9000 / 9001
echo   应用层（后端8000+前端5173）请双击 start.bat
echo ============================================
pause
