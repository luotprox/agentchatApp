# AgentChat 无 GUI 客户端启动器 · Windows PowerShell
# 只连接用户自选的服务器，不启动后端、不需要 GTK。
$ErrorActionPreference = "Stop"
$HERE = Split-Path -Parent $MyInvocation.MyCommand.Path
$ENTRY = Join-Path $HERE "agentchat.py"

$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $py = "py"
    & py -3 $ENTRY @args
    exit $LASTEXITCODE
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $py = "python"
    & python $ENTRY @args
    exit $LASTEXITCODE
}

Write-Host "[X] 未找到 Python 3。请先安装 Python 3.10+：" -ForegroundColor Red
Write-Host "    https://www.python.org/downloads/"
Write-Host "    安装时勾选 'Add Python to PATH'"
exit 1
