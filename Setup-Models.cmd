@echo off
setlocal
pushd "%~dp0" || exit /b 1
echo ParaCue - Model setup
echo Check models\manifest.json and models\py-feat.LICENSE before downloading.
echo Py-Feat weights are for noncommercial research. About 1.5 GB of downloads.
choice /C YN /M "Download missing models from the original sources"
if not "%errorlevel%"=="1" goto cancel
"runtime\python\python.exe" -I -B -X utf8 -u "tools\weights.py" --fetch-missing
if errorlevel 1 goto failed
echo All models verified. Open ParaCue.exe.
popd
pause
exit /b 0
:failed
echo Setup failed. Check the message above and run this file again to retry.
popd
pause
exit /b 1
:cancel
popd
exit /b 0
