@echo off
rem Abre o Offscreen (duplo clique). Feche esta janela para encerrar o app.
rem Com o agente sempre ligado no ar (scripts\agente-sempre-ligado.ps1), so abre o navegador e a janela fecha.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
