@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul || (echo Khong tim thay Python Launcher. Cai Python 3.11+ truoc. & exit /b 1)
py -3 -m venv .venv || exit /b 1
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip || exit /b 1
python -m pip install pyinstaller || exit /b 1
python -m unittest discover -s tests -v || exit /b 1
python -m py_compile *.py || exit /b 1
pyinstaller --noconfirm --clean --onefile --windowed --name CyanDealScanner desktop_app.py || exit /b 1
if not exist "%LOCALAPPDATA%\CyanDealScanner" mkdir "%LOCALAPPDATA%\CyanDealScanner"
echo.
echo Build xong: dist\CyanDealScanner.exe
echo Cau hinh va du lieu luu trong %%LOCALAPPDATA%%\CyanDealScanner
echo Mo EXE va nhap Bot Token, Chat ID, TinyFish API key tren may cua anh.
endlocal
