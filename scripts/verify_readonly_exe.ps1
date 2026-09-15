# ============================================================================
# 只读目录端到端验证（打包产物）
# ============================================================================
# 验证什么（对应第二轮对抗式复核 D-1 / D-2）：
#   exe 放在**不可写**目录时，`--gui-smoke` 曾弹模态错误框并永久挂死，
#   而 build_exe.ps1 用 `Start-Process -Wait` 等待 → 构建脚本无限挂起。
#   本脚本用真实 ACL 复现该场景，确认产物现在会及时退出：
#     * --gui-smoke  → 非零退出码（报告写不出去 = 门禁失效，必须判失败）
#     * --selftest   → 退出码仍以检查结论为准（全 PASS → 0），但**不产报告**，
#                       由 build_exe.ps1 的"报告缺失即中止"拦截
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File scripts/verify_readonly_exe.ps1
# 前置：先跑一次 build_exe.ps1 生成 dist\NetConfigSuite.exe
# ============================================================================
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

$exe = "dist\NetConfigSuite.exe"
if (-not (Test-Path $exe)) {
    Write-Host "[错误] 未找到 $exe，请先运行 build_exe.ps1" -ForegroundColor Red
    exit 1
}

$ro = "out\dist_ro"
Remove-Item $ro -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $ro | Out-Null
Copy-Item $exe $ro -Force

# 只拒绝"写数据/追加数据"。**不能**用简写 (W)：FILE_GENERIC_WRITE 含 SYNCHRONIZE，
# 而 CreateProcess 需要它，deny (W) 会让 exe 根本启动不起来（Access is denied）。
& icacls $ro /deny "$($env:USERNAME):(OI)(CI)(WD,AD)" | Out-Null

$failed = $false
try {
    Set-Content -Path "$ro\probe.txt" -Value "x" -ErrorAction Stop
    Write-Host "  [错误] 只读设置未生效（仍能写入），本次验证无效" -ForegroundColor Red
    $failed = $true
} catch {
    Write-Host "  写入被拒绝（只读设置生效）" -ForegroundColor DarkGray
}

foreach ($mode in @("--selftest", "--gui-smoke")) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $p = Start-Process -FilePath "$ro\NetConfigSuite.exe" -ArgumentList $mode -PassThru -ErrorAction SilentlyContinue
    if ($null -eq $p) {
        Write-Host ("  [错误] {0}: 进程未能启动" -f $mode) -ForegroundColor Red
        $failed = $true
        continue
    }
    $exited = $p.WaitForExit(180000)
    $sw.Stop()
    if (-not $exited) {
        Write-Host ("  [错误] {0}: 超过 180s 未退出（挂死）-> 强制结束" -f $mode) -ForegroundColor Red
        try { $p.Kill() } catch { }
        $failed = $true
        continue
    }
    Write-Host ("  {0}: exit={1} 用时 {2:N1}s" -f $mode, $p.ExitCode, $sw.Elapsed.TotalSeconds)
    if ($mode -eq "--gui-smoke" -and $p.ExitCode -eq 0) {
        Write-Host "  [错误] --gui-smoke 在只读目录竟然 exit 0：门禁会被绕过" -ForegroundColor Red
        $failed = $true
    }
}
Write-Host "  报告文件：selftest.txt=$(Test-Path "$ro\selftest.txt")  gui_smoke.txt=$(Test-Path "$ro\gui_smoke.txt")"

Get-Process NetConfigSuite -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
& icacls $ro /remove:d "$($env:USERNAME)" | Out-Null
Start-Sleep -Milliseconds 300
Remove-Item $ro -Recurse -Force -ErrorAction SilentlyContinue

if ($failed) {
    Write-Host "只读目录验证：失败" -ForegroundColor Red
    exit 1
}
Write-Host "只读目录验证：通过（产物未挂死，且只读时不会误判为成功）" -ForegroundColor Green
exit 0
