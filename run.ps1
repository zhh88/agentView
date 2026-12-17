$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python server.py --port 8777 --open
