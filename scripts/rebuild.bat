@echo off
setlocal
set "bash="
for %%i in (git.exe) do if not "%%~$PATH:i"=="" for %%j in (
    "%%~dp$PATH:i..\bin\bash.exe"
    "%%~dp$PATH:i..\..\bin\bash.exe"
) do if not defined bash if exist "%%~fj" set "bash=%%~fj"
for %%i in (
    "%ProgramFiles%\Git\bin\bash.exe"
    "%LocalAppData%\Programs\Git\bin\bash.exe"
) do if not defined bash if exist "%%~i" set "bash=%%~i"
if not defined bash (
    echo Git Bash was not found. Install it with: winget install Git.Git
    exit /b 1
)

set "iscc="
for %%i in (
    "C:\Inno Setup 7\ISCC.exe"
    "%ProgramFiles%\Inno Setup 7\ISCC.exe"
    "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
    "%LocalAppData%\Programs\Inno Setup 7\ISCC.exe"
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
) do if not defined iscc if exist "%%~i" set "iscc=%%~i"
if not defined iscc for %%i in (ISCC.exe) do set "iscc=%%~$PATH:i"
if not defined iscc (
    echo Inno Setup was not found. Install it with: winget install JRSoftware.InnoSetup
    exit /b 1
)

rem The installer must be made from the folder build-exe.sh writes to.
set "output=%MORGAN_BUILD_OUTPUT%"
if not defined output set "output=C:"
set "source=%MORGAN%"
if not defined source set "source=%output%\Morgan"
for %%i in ("%source%\.") do set "source=%%~fi"

"%bash%" "%~dp0build-exe.sh"
if errorlevel 1 exit /b %errorlevel%
"%iscc%" "/DMorganSourceDir=%source%" "%~dp0..\MorganSetup.iss"
if errorlevel 1 exit /b %errorlevel%
start "" "%~dp0..\build\installer\MorganSetup.exe"
exit /b %errorlevel%
