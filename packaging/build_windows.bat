@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
title HR-Agent - o'rnatuvchini yig'ish
cd /d "%~dp0.."
rem Versiya yagona manbadan: recruiter\__init__.py (__version__ = "X.Y.Z")
set "VER="
for /f tokens^=2^ delims^=^" %%V in ('findstr /b /c:"__version__" recruiter\__init__.py') do set "VER=%%V"
if not defined VER ( echo   XATO: recruiter\__init__.py dan versiya o'qilmadi. & goto :fail )
echo.
echo  ==========================================================
echo    HR-Agent o'rnatuvchisini yig'ish
echo    Natija: HR-Agent-Setup-%VER%.exe
echo    Internet kerak. Birinchi marta 10-15 daqiqa oladi.
echo  ==========================================================
echo.

rem ---------------------------------------------------------- 1. Python 3.12
echo [1/5] Python 3.12 qidirilmoqda...
call :find_python
if defined PYEXE goto :have_python
echo   Python 3.12 topilmadi. winget orqali o'rnataman...
where winget >nul 2>&1
if errorlevel 1 goto :no_winget_python
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
call :find_python
if defined PYEXE goto :have_python
echo.
echo   XATO: Python 3.12 o'rnatilmadi.
goto :manual_python

:have_python
echo   Topildi: %PYEXE%

rem ---------------------------------------------------------- 2. Mahalliy nusxa
rem Google Drive, OneDrive yoki tarmoq papkasida pip va PyInstaller ishlamaydi,
rem shuning uchun yig'ish doim kompyuterning o'z diskida bo'ladi.
set "PROJ=%CD%"
set "WORK=%LOCALAPPDATA%\HR-Agent-build"
set "SRC=%WORK%\src"
echo.
echo [2/5] Loyiha mahalliy papkaga ko'chirilmoqda: %SRC%
if not exist "%WORK%" mkdir "%WORK%"
robocopy "%PROJ%" "%SRC%" /MIR /XD .venv dist build __pycache__ .git .ruff_cache .pytest_cache /XF .env* *.session /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 ( echo   XATO: fayllar %SRC% ga ko'chirilmadi. & goto :fail )
cd /d "%SRC%"

echo   Kutubxonalar o'rnatilmoqda...
if not exist "%WORK%\venv\Scripts\python.exe" (
  "%PYEXE%" -m venv "%WORK%\venv"
  if errorlevel 1 ( echo   XATO: virtual muhit yaratilmadi. & goto :fail )
)
set "VPY=%WORK%\venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 ( echo   XATO: kutubxonalar o'rnatilmadi. Internetni tekshiring. & goto :fail )
"%VPY%" -m pip install -r requirements-desktop.txt
if errorlevel 1 echo   Ogohlantirish: pywebview o'rnatilmadi, panel brauzerda ochiladi.

rem ---------------------------------------------------------- 3. .exe
echo.
echo [3/5] HR-Agent.exe yig'ilmoqda...
"%VPY%" -m PyInstaller packaging\hr_agent.spec --noconfirm --clean --distpath "%SRC%\dist" --workpath "%WORK%\pyi"
if errorlevel 1 ( echo   XATO: PyInstaller ishlamadi. Yuqoridagi xabarni nusxalab yuboring. & goto :fail )
if not exist "%SRC%\dist\HR-Agent\HR-Agent.exe" ( echo   XATO: HR-Agent.exe chiqmadi. & goto :fail )
echo   Tayyor: %SRC%\dist\HR-Agent\HR-Agent.exe

rem ---------------------------------------------------------- 4. Inno Setup
echo.
echo [4/5] Inno Setup qidirilmoqda...
call :find_iscc
if defined ISCC goto :have_iscc
where winget >nul 2>&1
if errorlevel 1 goto :no_iscc
echo   Topilmadi. winget orqali o'rnataman...
winget install -e --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements
call :find_iscc
if defined ISCC goto :have_iscc
:no_iscc
echo.
echo   Inno Setup topilmadi, shuning uchun Setup.exe yasalmadi.
echo   Portativ ilova baribir tayyor: %SRC%\dist\HR-Agent\HR-Agent.exe
start "" explorer "%SRC%\dist\HR-Agent"
echo   Setup.exe kerak bo'lsa: https://jrsoftware.org/isdl.php dan Inno Setup 6 ni o'rnatib, shu faylni qayta ishga tushiring.
goto :done

:have_iscc
rem ---------------------------------------------------------- 5. Setup.exe
echo.
echo [5/5] O'rnatuvchi yig'ilmoqda...
"%ISCC%" /DAppVer=%VER% packaging\hr_agent.iss
if errorlevel 1 ( echo   XATO: Inno Setup xato berdi. & goto :fail )
set "SETUP=%SRC%\dist\HR-Agent-Setup-%VER%.exe"
if not exist "%SETUP%" ( echo   XATO: Setup.exe chiqmadi. & goto :fail )
if not exist "%PROJ%\dist" mkdir "%PROJ%\dist" 2>nul
copy /y "%SETUP%" "%PROJ%\dist\" >nul 2>&1
echo.
echo  ==========================================================
echo    TAYYOR: %SETUP%
if exist "%PROJ%\dist\HR-Agent-Setup-%VER%.exe" echo    Nusxasi: %PROJ%\dist\HR-Agent-Setup-%VER%.exe
echo  ==========================================================
start "" explorer "%SRC%\dist"
goto :done

rem ============================================================ yordamchilar
:find_python
set "PYEXE="
for /f "delims=" %%P in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
if defined PYEXE exit /b 0
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe") do (
  if exist %%P set "PYEXE=%%~P"
)
exit /b 0

:find_iscc
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
  if exist %%P set "ISCC=%%~P"
)
exit /b 0

:no_winget_python
echo   winget topilmadi.
:manual_python
echo.
echo   Python 3.12 ni qo'lda o'rnating:
echo     https://www.python.org/downloads/windows/  dan "Python 3.12" ni yuklab oling
echo     o'rnatishda "Add python.exe to PATH" belgisini qo'ying
echo   Keyin shu faylni qayta ishga tushiring.
echo   Diqqat: Python 3.13/3.14 emas, aynan 3.12 kerak.
goto :fail

:fail
echo.
echo  Yig'ish to'xtadi. Oyna yopilmaydi: xabarni nusxalab yuborishingiz mumkin.
pause
exit /b 1

:done
echo.
pause
exit /b 0
