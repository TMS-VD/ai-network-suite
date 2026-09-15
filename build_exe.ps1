# 打包脚本：一键生成整合版单文件 exe（NetConfigSuite.exe）
# 用法：powershell -File build_exe.ps1
# 产物：dist\NetConfigSuite.exe（单文件，目标机无需 Python）

# 注意：原生命令（pip/pyinstaller）会向 stderr 写日志，EAP=Stop 在部分 PS 版本会
# 把 stderr 误判为致命错误（NativeCommandError）中断脚本；改为 Continue，错误由 $LASTEXITCODE 显式检查。
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "==> 未找到 .venv，自动创建虚拟环境 ..." -ForegroundColor Cyan
    $sysPython = (Get-Command python -ErrorAction SilentlyContinue)
    if (-not $sysPython) {
        Write-Host "[错误] 系统中找不到 python。请先安装 Python 3.10+ 并勾选 Add python.exe to PATH。" -ForegroundColor Red
        exit 1
    }
    & python -m venv .venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path ".venv\Scripts\python.exe")) {
        Write-Host "[错误] 创建虚拟环境失败。请手动执行: python -m venv .venv" -ForegroundColor Red
        exit 1
    }
    Write-Host "    已创建 .venv（$(& .\.venv\Scripts\python --version)）" -ForegroundColor Green
}

Write-Host "==> 安装/更新依赖与 pyinstaller ..." -ForegroundColor Cyan
& .\.venv\Scripts\python -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> PyInstaller 打包（onefile / windowed）..." -ForegroundColor Cyan
& .\.venv\Scripts\pyinstaller --noconfirm --onefile --windowed `
    --name NetConfigSuite `
    --paths tools/unpacket `
    --hidden-import Decipher.pt_crypto `
    --hidden-import Decipher.eax `
    --hidden-import Decipher.twofish `
    --hidden-import Decipher.cmac `
    --hidden-import Decipher.ctr `
    --collect-data ttkbootstrap `
    --add-data "tests/fixtures/sample_topology.pkt;fixtures" `
    --add-data "data/skeleton_82.pkt;data" `
    --add-data "data/templates;data/templates" `
    gui_app.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 清掉上一次构建的报告，避免把陈旧报告误读成本次结果
Remove-Item ".\dist\selftest.txt",".\dist\gui_smoke.txt" -Force -ErrorAction SilentlyContinue

Write-Host "==> 自检（无界面验证核心链路）..." -ForegroundColor Cyan
$p = Start-Process -FilePath ".\dist\NetConfigSuite.exe" -ArgumentList "--selftest" -PassThru -Wait
if (Test-Path ".\dist\selftest.txt") { Get-Content ".\dist\selftest.txt" }
else { Write-Host "[错误] 自检未生成报告（进程可能已崩溃）" -ForegroundColor Red }
# 退出码无条件校验：报告缺失、或 RESULT=FAIL 都会让 exe 以非零码退出
if ($p.ExitCode -ne 0) {
    Write-Host "[错误] 自检失败（exit=$($p.ExitCode)），构建中止，产物不可交付。" -ForegroundColor Red
    exit 1
}

Write-Host "==> GUI 冒烟（验证窗口与主题资源）..." -ForegroundColor Cyan
$p2 = Start-Process -FilePath ".\dist\NetConfigSuite.exe" -ArgumentList "--gui-smoke" -PassThru -Wait
if (Test-Path ".\dist\gui_smoke.txt") { Get-Content ".\dist\gui_smoke.txt" }
else { Write-Host "[错误] GUI 冒烟未生成报告" -ForegroundColor Red }
if ($p2.ExitCode -ne 0) {
    Write-Host "[错误] GUI 冒烟失败（exit=$($p2.ExitCode)）：检查 --collect-data ttkbootstrap" -ForegroundColor Red
    exit 1
}

Write-Host "==> 完成！产物: dist\NetConfigSuite.exe" -ForegroundColor Green
