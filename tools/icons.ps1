# Generate Windows icons from the same artwork used by the title bar.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$desktop = Join-Path $root 'desktop'
$output = Join-Path $root '.dev/icons'
pnpm --dir $desktop exec tauri icon src/mark.svg --output $output
if ($LASTEXITCODE -ne 0) { throw 'Unable to generate the application icons.' }
foreach ($file in 'icon.ico', '32x32.png', 'icon.png') {
    Copy-Item -LiteralPath (Join-Path $output $file) -Destination (Join-Path $desktop 'src-tauri/icons')
}
