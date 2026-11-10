@echo off
rem 极简入口：调用 PowerShell 执行 start.ps1（真正逻辑在 ps1 里，更稳健）
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
