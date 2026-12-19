# Exercise Windows Graphics Capture on synthetic windows only. No camera, microphone or model.
param([switch]$Fixture)
$ErrorActionPreference = 'Stop'
if (-not $Fixture) {
    . "$PSScriptRoot/dev-env.ps1"
    $manifest = Join-Path $PSScriptRoot '../desktop/src-tauri/Cargo.toml'
    cargo test --locked --manifest-path $manifest --bin EmotionScope --no-run
    if ($LASTEXITCODE) { throw 'Cannot build the capture test' }
    $marker = Join-Path ([IO.Path]::GetTempPath()) ("es-window-" + [guid]::NewGuid())
    $env:ES_FIXTURE_MOVE = $marker
    try {
        $child = Start-Process powershell.exe -WindowStyle Hidden -PassThru -ArgumentList @(
            '-NoProfile','-STA','-ExecutionPolicy','RemoteSigned','-File',('"' + $PSCommandPath + '"'),'-Fixture'
        )
        $env:ES_FIXTURE_PID = [string]$child.Id
        for ($attempt = 0; $attempt -lt 100 -and -not (Test-Path -LiteralPath "$marker.ready"); $attempt++) {
            if ($child.HasExited) { throw 'Window fixture failed to start' }
            Start-Sleep -Milliseconds 60
        }
        if (-not (Test-Path -LiteralPath "$marker.ready")) { throw 'Window fixture timed out' }
        cargo test --locked --manifest-path $manifest --bin EmotionScope anchored_window_fixture -- --ignored
        if ($LASTEXITCODE) { throw 'Window capture failed' }
    } finally {
        if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $marker }
        if (Test-Path -LiteralPath "$marker.ready") { Remove-Item -LiteralPath "$marker.ready" }
        Remove-Item Env:ES_FIXTURE_PID,Env:ES_FIXTURE_MOVE -ErrorAction SilentlyContinue
    }
    return
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
function New-FixtureForm($name,$color) {
  $form=New-Object System.Windows.Forms.Form
  $form.Text=$name
  $form.ShowInTaskbar=$false
  $form.StartPosition='Manual'
  $form.FormBorderStyle='None'
  $form.Bounds=New-Object System.Drawing.Rectangle(-5000,-5000,400,240)
  $form.BackColor=$color
  $form.Opacity=0.99
  return $form
}
$target=New-FixtureForm "ES-Test-Target-$PID" ([Drawing.Color]::Red)
$cover=New-FixtureForm "ES-Test-Cover-$PID" ([Drawing.Color]::Blue)
$target.Show()
$target.Refresh()
Start-Sleep -Milliseconds 250
$cover.Show()
$cover.Activate()
$time=[Diagnostics.Stopwatch]::StartNew()
$marker=$env:ES_FIXTURE_MOVE
Set-Content -LiteralPath "$marker.ready" -Value 'ready'
while($time.Elapsed.TotalSeconds -lt 25){
  [Windows.Forms.Application]::DoEvents()
  if(-not (Test-Path -LiteralPath "$marker.ready")){ break }
  if(Test-Path -LiteralPath $marker){
    $target.Left=-5600
    $target.BackColor=[Drawing.Color]::Lime
    $cover.Left=-5600
    $target.Refresh()
    $cover.Refresh()
  }
  Start-Sleep -Milliseconds 25
}
$cover.Dispose()
$target.Dispose()
