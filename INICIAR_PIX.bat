@echo off
chcp 65001 >nul
title Pix CMD Pro
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py pix_cmd.py
  goto fim
)
where python >nul 2>nul
if %errorlevel%==0 (
  python pix_cmd.py
  goto fim
)
echo Nao encontrei o Python neste PC.
echo Instale em https://www.python.org/downloads/ marcando a opcao "Add python.exe to PATH".
echo Depois de instalar, clique neste arquivo de novo.
:fim
echo.
pause
