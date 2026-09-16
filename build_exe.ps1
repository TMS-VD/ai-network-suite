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

Write-Host "==> 安装/更新依赖与打包工具 ..." -ForegroundColor Cyan
& .\.venv\Scripts\python -m pip install --disable-pip-version-check -q -e . pyinstaller
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> PyInstaller 打包（配置见 NetConfigSuite.spec，打包参数的单一来源）..." -ForegroundColor Cyan
& .\.venv\Scripts\pyinstaller --noconfirm NetConfigSuite.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 清掉上一次构建的报告，避免把陈旧报告误读成本次结果
Remove-Item ".\dist\selftest.txt",".\dist\gui_smoke.txt" -Force -ErrorAction SilentlyContinue

# 带超时地运行产物。为什么要超时：
#   打包后的 windowed 引导器遇到未处理异常会弹**模态**错误框且永不退出，而
#   `Start-Process -Wait` 会一直等下去 → 构建脚本无限挂起（对抗式复核 D-1 实测）。
#   exe 内部已加兜底（_run_headless / gui_smoke 的 try-finally），这里是第二道防线。
function Invoke-ProductWithTimeout {
    param(
        [Parameter(Mandatory = $true)][string]$ArgumentList,
        [Parameter(Mandatory = $true)][string]$Tag,
        [int]$TimeoutSec = 300
    )
    $proc = Start-Process -FilePath ".\dist\NetConfigSuite.exe" -ArgumentList $ArgumentList -PassThru
    if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
        Write-Host "[错误] $Tag 超过 $TimeoutSec 秒仍未退出（疑似模态错误框挂死），已强制结束进程。" -ForegroundColor Red
        try { $proc.Kill() } catch { }
        return $null
    }
    return $proc
}

Write-Host "==> 自检（无界面验证核心链路）..." -ForegroundColor Cyan
$p = Invoke-ProductWithTimeout -ArgumentList "--selftest" -Tag "自检"
if ($null -eq $p) { exit 1 }
if (Test-Path ".\dist\selftest.txt") {
    Get-Content ".\dist\selftest.txt"
} else {
    # 报告缺失本身就是失败：进程可能崩溃、或无法写入 dist/。
    # 只检查退出码是不够的——报告写不出去时 exe 仍可能以 0 退出。
    Write-Host "[错误] 自检未生成报告（进程可能已崩溃或无法写入 dist/），构建中止。" -ForegroundColor Red
    exit 1
}
if ($p.ExitCode -ne 0) {
    Write-Host "[错误] 自检失败（exit=$($p.ExitCode)），构建中止，产物不可交付。" -ForegroundColor Red
    exit 1
}
if (-not (Select-String -Path ".\dist\selftest.txt" -Pattern "RESULT=PASS" -Quiet)) {
    # 双保险：报告里必须明确写着 RESULT=PASS
    Write-Host "[错误] 自检报告未包含 RESULT=PASS，构建中止。" -ForegroundColor Red
    exit 1
}

Write-Host "==> GUI 冒烟（验证窗口与主题资源）..." -ForegroundColor Cyan
$p2 = Invoke-ProductWithTimeout -ArgumentList "--gui-smoke" -Tag "GUI 冒烟"
if ($null -eq $p2) { exit 1 }
if (Test-Path ".\dist\gui_smoke.txt") {
    Get-Content ".\dist\gui_smoke.txt"
} else {
    Write-Host "[错误] GUI 冒烟未生成报告，构建中止。" -ForegroundColor Red
    exit 1
}
if ($p2.ExitCode -ne 0) {
    Write-Host "[错误] GUI 冒烟失败（exit=$($p2.ExitCode)）：检查 --collect-data ttkbootstrap" -ForegroundColor Red
    exit 1
}
if (-not (Select-String -Path ".\dist\gui_smoke.txt" -Pattern "ok=True" -Quiet)) {
    Write-Host "[错误] GUI 冒烟报告未包含 ok=True，构建中止。" -ForegroundColor Red
    exit 1
}

Write-Host "==> 完成！产物: dist\NetConfigSuite.exe" -ForegroundColor Green

# 显式给出成功退出码（第八轮附带发现）：`powershell -File build_exe.ps1` 的进程退出码
# 取的是脚本结束时残留的 `$LASTEXITCODE`，而 -File 调用方 / CI 会把它当成构建结果——
# 明明"RESULT=PASS + 完成"，外层却可能读到 1（本轮实测）。成功路径显式 `exit 0`。
exit 0
