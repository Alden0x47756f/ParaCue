# Build the desktop app and CLI against the current development tree.
$ErrorActionPreference = 'Stop'
$previousFlags = $env:CARGO_ENCODED_RUSTFLAGS
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    . "$PSScriptRoot/dev-env.ps1"
    pnpm --dir desktop run build
    if ($LASTEXITCODE) { throw 'Desktop frontend build failed.' }
    # Avoid embedding developer-specific paths in Rust diagnostics.
    $env:CARGO_ENCODED_RUSTFLAGS = @(
        "--remap-path-prefix=$env:USERPROFILE=/user"
        "--remap-path-prefix=$((Get-Location).Path)=/paracue"
    ) -join [char]31
    cargo build --release --locked --manifest-path desktop/src-tauri/Cargo.toml --bins
    if ($LASTEXITCODE) { throw 'Desktop host build failed.' }
    Copy-Item -LiteralPath desktop/src-tauri/target/release/ParaCue.exe -Destination .\ParaCue.exe
    Copy-Item -LiteralPath desktop/src-tauri/target/release/paracue-cli.exe -Destination .\paracue-cli.exe
    Get-Item -LiteralPath .\ParaCue.exe
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS = $previousFlags
    Pop-Location
}
