@echo off
rem FaceID tek tik kurulum. Cift tiklayin, yonetici onayina "Evet" deyin.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0dosyalar\kur.ps1"
if errorlevel 1 pause
