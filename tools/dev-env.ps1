# Optional private Windows toolchain. No changes outside the current process.
$root = Split-Path -Parent $PSScriptRoot
$vc = Join-Path $root '.dev\vc\VC\Tools\MSVC\14.44.35207'
$sdk = Join-Path $root '.dev\sdk\c'
$libs = Join-Path $root '.dev\sdk64\c'
if (Test-Path "$vc\bin\Hostx64\x64\link.exe") {
    $env:VCToolsInstallDir = "$vc\"
    $env:WindowsSdkDir = "$sdk\"
    $env:WindowsSDKVersion = '10.0.26100.0\'
    $inc = Join-Path $sdk 'Include\10.0.26100.0'
    $env:Path = "$vc\bin\Hostx64\x64;$sdk\bin\10.0.26100.0\x64;$env:Path"
    $env:LIB = "$vc\lib\x64;$libs\um\x64;$libs\ucrt\x64"
    $env:INCLUDE = "$vc\include;$inc\um;$inc\ucrt;$inc\shared;$inc\winrt;$inc\cppwinrt"
    $env:CC = 'cl.exe'
    $env:CXX = 'cl.exe'
    $env:RC = "$sdk\bin\10.0.26100.0\x64\rc.exe"
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER = "$vc\bin\Hostx64\x64\link.exe"
}
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH = "$root\engine\src;$root\engine\vendor"
$env:EMOTIONSCOPE_ROOT = $root
$env:CARGO_BUILD_JOBS = '7'
