@echo off
rem 탐색기에서 더블클릭하면 서버가 켜진다. 처음이면 가상환경을 만들고 패키지를 설치한다.
rem 다른 포트로 켜기: start.bat --port 5050   브라우저 안 열기: start.bat --no-browser
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo 가상환경이 없어서 만듭니다. 처음 한 번만 1~2분 걸립니다.
    py -3.12 -m venv .venv || goto :no_python
    ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || goto :failed
)

rem requirements.txt가 바뀌었으면(예: git pull 뒤) 패키지를 다시 맞춘다.
".venv\Scripts\python.exe" -c "import hashlib,pathlib,sys; h=hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); m=pathlib.Path('.venv/requirements.sha256'); sys.exit(0 if m.exists() and m.read_text()==h else 1)"
if errorlevel 1 (
    echo 패키지를 requirements.txt에 맞춥니다.
    ".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || goto :failed
    ".venv\Scripts\python.exe" -c "import hashlib,pathlib; pathlib.Path('.venv/requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest())"
)

".venv\Scripts\python.exe" run.py %*
if errorlevel 1 goto :failed
goto :eof

:no_python
echo Python 3.12를 찾지 못했습니다. https://www.python.org/downloads/ 에서 설치한 뒤 다시 실행하세요.
:failed
echo.
pause
