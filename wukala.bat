@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
rem the launcher sits at the top of the download; the app is one folder in
if exist "wukala_django\manage.py" cd /d "%~dp0wukala_django"
if not exist "manage.py" (
  echo   الملف ده لازم يكون جوه مجلد المشروع، جنب مجلد wukala_django.
  pause
  exit /b 1
)
title وكالة

echo.
echo   وكالة - تشغيل
echo   ================
echo.

rem --- python -------------------------------------------------------------
set "PYEXE="
py -3 -c "import sys" >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE (
  python -c "import sys" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo   مفيش بايثون على الجهاز.
  echo   هفتحلك صفحة التنزيل: نزّل النسخة اللي مكتوب عليها
  echo   "Windows installer (64-bit)"، وأول شاشة في التنصيب
  echo   علّم على "Add python.exe to PATH" وبعدين Next.
  echo   وبعد ما يخلص، دوس دبل كليك على الملف ده تاني.
  echo.
  start "" "https://www.python.org/downloads/windows/"
  pause
  exit /b 1
)

rem --- the private environment (first run only) ---------------------------
if not exist ".venv\Scripts\python.exe" (
  echo   أول مرة: بجهز مكان البرنامج على الجهاز... (دقيقة تقريبًا)
  %PYEXE% -m venv .venv
  if errorlevel 1 goto fail
)
set "PY=.venv\Scripts\python.exe"

"%PY%" -c "import django" >nul 2>nul
if errorlevel 1 (
  echo   بنزّل Django... (محتاج نت شغال أول مرة بس)
  "%PY%" -m pip install --upgrade pip >nul 2>nul
  "%PY%" -m pip install -r requirements.txt
  if errorlevel 1 goto fail
)

rem --- open the page once the server is up --------------------------------
start "" cmd /c "timeout /t 6 >nul & start "" http://127.0.0.1:8000/"

echo   البرنامج شغال. سيب الشباك ده مفتوح.
echo   الصفحة هتفتح لوحدها على: http://127.0.0.1:8000/
echo.
echo   أول مرة بس: الشباك ده هيطبع اسم مستخدم "admin" وباسورد مرة واحدة.
echo   سجلهم في مكان آمن - مش هيظهروا تاني.
echo.
echo   لو الصفحة قالت مش لاقية السيرفر: استنى ثانيتين واضغط F5.
echo   عشان تقفل البرنامج: اقفل الشباك ده.
echo.
"%PY%" manage.py wukala_serve < nul
echo.
echo   البرنامج وقف.
pause
exit /b 0

:fail
echo.
echo   حصلت مشكلة فوق. لو الرسالة فيها "pip" أو "network" يبقى النت كان قاطع
echo   وقت التنزيل: وصّل النت ودوس دبل كليك على الملف تاني.
echo   لو الرسالة فيها "port" أو "in use" يبقى في نسخة تانية من البرنامج شغالة:
echo   اقفل الشباك التاني الأول.
echo.
pause
exit /b 1
