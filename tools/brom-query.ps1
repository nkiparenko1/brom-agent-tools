#Requires -Version 5.1
<#
.SYNOPSIS
  Launcher for tools/brom-query (pybrom read-only CLI).
.EXAMPLE
  .\tools\brom-query.ps1 ping
  .\tools\brom-query.ps1 query --query-file q.txt --out-csv out.csv
  .\tools\brom-query.ps1 history begin --object Документ.X --key Номер=1 --intent "что меняем" --query-file slice.txt
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $CliArgs
)

$ErrorActionPreference = "Stop"
$scriptDir = Join-Path $PSScriptRoot "brom-query"
$entry = Join-Path $scriptDir "brom_query.py"
if (-not (Test-Path -LiteralPath $entry)) {
    Write-Error "Entrypoint not found: $entry"
    exit 2
}

& python $entry @CliArgs
exit $LASTEXITCODE
