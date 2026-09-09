# 打包脚本：一键生成整合版单文件 exe（NetConfigSuite.exe）
# 用法：powershell -File build_exe.ps1
# 产物：dist\NetConfigSuite.exe（单文件，目标机无需 Python）

# 注意：原生命令（pip/pyinstaller）会向 stderr 写日志，EAP=Stop 在部分 PS 版本会
# 把 stderr 误判为致命错误（NativeCommandError）中断脚本；改为 Continue，错误由 $LASTEXITCODE 显式检查。
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "[错误] 未找到 .venv，请先执行: python -m venv .venv; .\.venv\Scripts\python -m pip install -r requirements.txt pyinstaller" -ForegroundColor Red
    exit 1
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

Write-Host "==> 自检（无界面验证核心链路）..." -ForegroundColor Cyan
$p = Start-Process -FilePath ".\dist\NetConfigSuite.exe" -ArgumentList "--selftest" -PassThru -Wait
if (Test-Path ".\dist\selftest.txt") {
    Get-Content ".\dist\selftest.txt"
    if ($p.ExitCode -ne 0) { Write-Host "[错误] 自检失败" -ForegroundColor Red; exit 1 }
}

Write-Host "==> GUI 冒烟（验证窗口与主题资源）..." -ForegroundColor Cyan
$p2 = Start-Process -FilePath ".\dist\NetConfigSuite.exe" -ArgumentList "--gui-smoke" -PassThru -Wait
Write-Host "gui-smoke exit=$($p2.ExitCode)"
if (Test-Path ".\dist\gui_smoke.txt") {
    Get-Content ".\dist\gui_smoke.txt"
    if ($p2.ExitCode -ne 0) {
        Write-Host "[错误] GUI 冒烟失败：检查 --collect-data ttkbootstrap" -ForegroundColor Red
        exit 1
    }
}

Write-Host "==> 完成！产物: dist\NetConfigSuite.exe" -ForegroundColor Green
