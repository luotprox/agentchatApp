@echo off
rem AgentChat 无 GUI 客户端启动器 · Windows CMD
rem 只连接用户自选的服务器，不启动后端、不需要 GTK。
setlocal
set "HERE=%~dp0"

rem 找 Python：优先 py 启动器，其次 PATH 中的 python
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 "%HERE%agentchat.py" %*
    exit /b %errorlevel%
)

where python >nul 2>&1
if %errorlevel%==0 (
    python "%HERE%agentchat.py" %*
    exit /b %errorlevel%
)

echo [X] 未找到 Python 3。请先安装 Python 3.10+：
echo     https://www.python.org/downloads/
echo     安装时勾选 "Add Python to PATH"
exit /b 1
