@echo off
rem FaceID: IIS kurulumu (bir kez). Yonetici onayi ister; ilerleme acilan mavi pencerededir.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0iis_kurulum.ps1"
net session >nul 2>&1 && pause
