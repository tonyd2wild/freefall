$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PATH = "$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\uv;$env:PATH"
Set-Location (Join-Path $Root "app")
npm start
