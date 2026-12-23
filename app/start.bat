@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv
.venv\Scripts\python -m pip install -q --upgrade pip
.venv\Scripts\python -m pip install -q fastapi uvicorn python-multipart requests imageio-ffmpeg opencv-python-headless google-api-python-client google-auth-oauthlib
if errorlevel 1 goto failed
if not exist bin mkdir bin
.venv\Scripts\python -c "import imageio_ffmpeg,shutil;shutil.copy(imageio_ffmpeg.get_ffmpeg_exe(),'bin/ffmpeg.exe')"
if not exist bin\yt-dlp.exe curl -L -f -o bin\yt-dlp.exe https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe
if not exist bin\deno.exe curl -L -f -o bin\deno.zip https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip && tar -xf bin\deno.zip -C bin
set "PATH=%CD%\bin;%PATH%"
.venv\Scripts\python run.py
pause
exit /b
:failed
echo Install failed. Send a screenshot of the error above.
pause
