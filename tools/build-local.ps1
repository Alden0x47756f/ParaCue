# Build just the desktop executable against the current development tree.
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    . "$PSScriptRoot/dev-env.ps1"
    pnpm --dir desktop run build
    if ($LASTEXITCODE) { throw 'Desktop frontend build failed.' }
    cargo build --release --locked --manifest-path desktop/src-tauri/Cargo.toml --bin EmotionScope
    if ($LASTEXITCODE) { throw 'Desktop host build failed.' }
    Copy-Item -LiteralPath desktop/src-tauri/target/release/EmotionScope.exe -Destination .\EmotionScope.exe
    Get-Item -LiteralPath .\EmotionScope.exe
} finally {
    Pop-Location
}
