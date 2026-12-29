param([string]$ProjectRoot, [switch]$GuiConfirmed)

$ErrorActionPreference = "Stop"

# ========================================
# 基本設定
# ========================================

$HostName = "com.gamevideocontroller.host"

$RootPath = if ($ProjectRoot) { [System.IO.Path]::GetFullPath($ProjectRoot) } else { Split-Path -Parent $PSScriptRoot }
if ($ProjectRoot) { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) }

$ExePath = Join-Path $RootPath "Build\native_host.exe"

$NativeHostPath = Join-Path $RootPath "NativeHost"

$ManifestPath = Join-Path $NativeHostPath "$HostName.json"

$RegistryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName"


# ========================================
# 訊息顯示
# ========================================

function Write-Step {
    param([string]$Message)

    Write-Host "[INFO] $Message" -ForegroundColor Cyan
}

function Write-Success {
    param([string]$Message)

    Write-Host "[ OK ] $Message" -ForegroundColor Green
}

function Write-WarningMessage {
    param([string]$Message)

    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Write-ErrorMessage {
    param([string]$Message)

    Write-Host "[FAIL] $Message" -ForegroundColor Red
}


# ========================================
# 正規化路徑
# ========================================

function Normalize-Path {
    param([string]$Path)

    return [System.IO.Path]::GetFullPath(
        $Path
    ).TrimEnd('\', '/')
}


# ========================================
# 檢查 Registry 所屬位置
# ========================================

function Test-RegistryOwnership {

    if (-not (Test-Path -LiteralPath $RegistryPath)) {
        return $false
    }

    $RegistryKey = Get-Item -LiteralPath $RegistryPath

    $RegisteredPath = $RegistryKey.GetValue("")

    if ([string]::IsNullOrWhiteSpace($RegisteredPath)) {

        throw "Registry 缺少有效的 Manifest 路徑"
    }

    $ActualPath = Normalize-Path $RegisteredPath

    $ExpectedPath = Normalize-Path $ManifestPath

    if ($ActualPath -ine $ExpectedPath) {

        throw "目前註冊的是其他安裝位置：$RegisteredPath"
    }

    return $true
}


# ========================================
# 檢查 Native Host JSON
# ========================================

function Test-ManifestOwnership {

    if (-not (Test-Path -LiteralPath $ManifestPath)) {
        return $false
    }

    $Manifest = Get-Content `
        -LiteralPath $ManifestPath `
        -Raw `
        -Encoding UTF8 |
        ConvertFrom-Json

    if ($Manifest.name -ne $HostName) {

        throw "Native Host JSON 名稱不符"
    }

    if ([string]::IsNullOrWhiteSpace($Manifest.path)) {

        throw "Native Host JSON 缺少 EXE 路徑"
    }

    $ActualPath = Normalize-Path $Manifest.path

    $ExpectedPath = Normalize-Path $ExePath

    if ($ActualPath -ine $ExpectedPath) {

        throw "Native Host JSON 指向其他安裝位置"
    }

    return $true
}


# ========================================
# 結束本工具的 Native Host 程序
# ========================================

function Stop-NativeHostProcesses {

    Write-Step "正在檢查 Native Host 程序..."

    $ExpectedPath = Normalize-Path $ExePath

    $Processes = @(
        Get-Process `
            -Name "native_host" `
            -ErrorAction SilentlyContinue
    )

    $StoppedCount = 0

    foreach ($Process in $Processes) {

        try {

            $ProcessPath = $Process.Path

            if (-not $ProcessPath) {
                continue
            }

            $ActualPath = Normalize-Path $ProcessPath

            # 只結束目前安裝位置的程序
            if ($ActualPath -ieq $ExpectedPath) {

                Stop-Process `
                    -Id $Process.Id `
                    -Force `
                    -ErrorAction Stop

                $StoppedCount++
            }

        } catch {

            Write-WarningMessage "無法結束程序 PID $($Process.Id)：$($_.Exception.Message)"
        }
    }

    if ($StoppedCount -gt 0) {

        Write-Success "已結束 $StoppedCount 個 Native Host 程序"

    } else {

        Write-Step "沒有需要結束的 Native Host 程序"
    }
}


# ========================================
# 解除安裝 Native Host
# ========================================

function Uninstall-NativeHost {

    Write-Step "正在檢查目前安裝狀態..."

    $RegistryExists = Test-RegistryOwnership

    $ManifestExists = Test-ManifestOwnership

    if (-not $RegistryExists -and -not $ManifestExists) {

        Stop-NativeHostProcesses

        Write-Success "目前沒有需要移除的安裝設定"

        return
    }

    # 備份原有設定
    $OldManifest = $null

    $OldRegistryValue = $null

    $OldRegistryKind = $null

    if ($ManifestExists) {

        $OldManifest = [System.IO.File]::ReadAllBytes(
            $ManifestPath
        )
    }

    if ($RegistryExists) {

        $RegistryKey = Get-Item -LiteralPath $RegistryPath

        $OldRegistryValue = $RegistryKey.GetValue("")

        $OldRegistryKind = $RegistryKey.GetValueKind("")
    }

    try {

        # 先移除 Registry，避免 Chrome 自動重連
        if ($RegistryExists) {

            Write-Step "正在移除 Native Host Registry..."

            Remove-Item `
                -LiteralPath $RegistryPath `
                -Force

            Write-Success "Registry 已移除"

        } else {

            Write-Step "Registry 不存在，略過"
        }

        # 再結束目前安裝位置的程序
        Stop-NativeHostProcesses

        # 移除自動產生的 JSON
        if ($ManifestExists) {

            Write-Step "正在移除 Native Host JSON..."

            Remove-Item `
                -LiteralPath $ManifestPath `
                -Force

            Write-Success "Native Host JSON 已移除"

        } else {

            Write-Step "Native Host JSON 不存在，略過"
        }

        # 驗證解除安裝結果
        Write-Step "正在驗證解除安裝結果..."

        if (Test-Path -LiteralPath $RegistryPath) {

            throw "Registry 尚未成功移除"
        }

        if (Test-Path -LiteralPath $ManifestPath) {

            throw "Native Host JSON 尚未成功移除"
        }

        Write-Success "解除安裝結果驗證成功"

    } catch {

        $UninstallError = $_.Exception.Message

        Write-WarningMessage "解除安裝失敗，正在嘗試回復原設定..."

        try {

            # 回復 JSON
            if ($ManifestExists) {

                [System.IO.File]::WriteAllBytes(
                    $ManifestPath,
                    $OldManifest
                )
            }

            # 回復 Registry
            if ($RegistryExists) {

                New-Item `
                    -Path $RegistryPath `
                    -Force | Out-Null

                $RegistryKey = Get-Item -LiteralPath $RegistryPath

                $RegistryKey.SetValue(
                    "",
                    $OldRegistryValue,
                    $OldRegistryKind
                )
            }

            Write-Success "已回復原安裝設定"

        } catch {

            Write-ErrorMessage "回復原設定失敗：$($_.Exception.Message)"
        }

        throw $UninstallError
    }
}


# ========================================
# 主程式
# ========================================

if (-not $ProjectRoot) { Clear-Host }

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Game Video Controller - Uninstaller" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

try {

    if (-not $GuiConfirmed) { Write-Host "安裝位置：$RootPath" }

    Write-Host ""

    Write-Host "解除安裝將移除："
    Write-Host " - Native Host Registry"
    Write-Host " - 自動產生的 Native Host JSON"
    Write-Host " - 目前執行中的 Native Host 程序"

    Write-Host ""

    Write-Host "以下項目將保留："
    Write-Host " - Chrome 擴充功能"
    Write-Host " - 使用者設定"
    Write-Host " - EXE 與專案原始碼"

    Write-Host ""

    $Confirm = if ($GuiConfirmed) { "Y" } elseif ($ProjectRoot) { "N" } else { (Read-Host "確定解除安裝？(Y/N)").Trim() }

    if ($Confirm -ine "Y") {

        Write-WarningMessage "已取消解除安裝"

        exit 0
    }

    Write-Host ""

    Uninstall-NativeHost

    Write-Host ""

    Write-Host "========================================" -ForegroundColor Green
    Write-Host " 解除安裝成功！" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green

    Write-Host ""

    Write-Host "使用者設定與專案檔案均已保留。"

    Write-Host "建議停用 Chrome 擴充功能，避免持續嘗試重新連線。"

    exit 0

} catch {

    Write-Host ""

    Write-ErrorMessage $_.Exception.Message

    Write-Host ""

    Write-Host "解除安裝未完成。" -ForegroundColor Red

    exit 1
}
