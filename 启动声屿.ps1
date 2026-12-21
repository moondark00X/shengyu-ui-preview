param(
    [ValidateSet('preview', 'demo')]
    [string]$Mode = 'preview',
    [ValidateRange(1024, 65535)]
    [int]$Port = 8000
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
python start.py --mode $Mode --port $Port
exit $LASTEXITCODE