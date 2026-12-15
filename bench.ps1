# rbench wrapper for Windows PowerShell 5.1: python -I bench.py <arguments>
# Run it from an elevated PowerShell; the exit code is the command's.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
& python -I (Join-Path $here 'bench.py') @args
exit $LASTEXITCODE
