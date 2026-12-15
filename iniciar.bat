@echo off
REM Sobe o painel manualmente (a instalacao ja deixa rodando como tarefa agendada)
cd /d "%~dp0"
python server.py
pause
