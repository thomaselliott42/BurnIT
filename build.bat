@echo off
rem Build BurnIT for Windows and pack it up to hand to people.
rem
rem   build.bat
rem
rem Makes dist\BurnIT-<version>-windows-x64.zip, with BurnIT.exe inside a BurnIT folder.
rem People unzip it anywhere and run BurnIT.exe. Windows 10 and 11 already have WebView2.
setlocal
cd /d "%~dp0"

python -m venv .build-venv || goto :error
call .build-venv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt pyinstaller || goto :error

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
python -m PyInstaller --noconfirm BurnIT.spec || goto :error

for /f %%v in ('python -c "import burnit; print(burnit.__version__)"') do set VERSION=%%v
powershell -NoProfile -Command "Compress-Archive -Path dist\BurnIT -DestinationPath dist\BurnIT-%VERSION%-windows-x64.zip -Force" || goto :error
echo Built dist\BurnIT-%VERSION%-windows-x64.zip
exit /b 0

:error
echo Build failed.
exit /b 1
