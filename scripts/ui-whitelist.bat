@echo off
cd /d "%~dp0.."
call conda activate open_manus
python -m admin.ui_whitelist_cli %*
