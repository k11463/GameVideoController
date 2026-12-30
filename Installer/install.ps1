param([string]$ProjectRoot, [string]$GuiExtensionId)

$ErrorActionPreference = "Stop"

# ========================================
# 基本設定
# ========================================

$HostName = "com.gamevideocontroller.host"

$RootPath = if ($ProjectRoot) { [System.IO.Path]::GetFullPath($ProjectRoot) } else { Split-Path -Parent $PSScriptRoot }
if ($ProjectRoot) { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) }

$ExtensionPath = Join-Path $RootPath "ChromeExtension"

$ExePath = Join-Path $RootPath "Build\native_host.exe"

$NativeHostPath = Join-Path $RootPath "NativeHost"

$ManifestPath = Join-Path $NativeHostPath "$HostName.json"

$RegistryPath = "HKCU:\Software\Google\Chrome\NativeMessagingHosts\$HostName"

$ChromeUserData = Join-Path $env:LOCALAPPDATA "Google\Chrome\User Data"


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
# 驗證 Chrome 擴充功能 ID
# ========================================

function Test-ExtensionId {
    param([string]$Id)

    return $Id -cmatch '^[a-p]{32}$'
}


# ========================================
# 檢查必要檔案
# ========================================

function Test-RequiredFiles {

    Write-Step "正在檢查必要檔案..."

    $RequiredFiles = @(
        $ExePath,
        (Join-Path $RootPath "Build\hotkey_worker.exe"),
        (Join-Path $ExtensionPath "manifest.json"),
        (Join-Path $ExtensionPath "background.js"),
        (Join-Path $ExtensionPath "popup.html"),
        (Join-Path $ExtensionPath "popup.css"),
        (Join-Path $ExtensionPath "popup.js")
    )

    foreach ($File in $RequiredFiles) {

        if (-not (Test-Path -LiteralPath $File -PathType Leaf)) {
            throw "找不到必要檔案：$File"
        }
    }

    Write-Success "必要檔案檢查完成"
}


# ========================================
# 自動偵測 Chrome 擴充功能 ID
# ========================================

function Find-ExtensionIds {

    $Found = @()

    if (-not (Test-Path -LiteralPath $ChromeUserData)) {

        Write-WarningMessage "找不到 Chrome 使用者資料夾"

        return @()
    }

    $ExpectedPath = Normalize-Path $ExtensionPath

    $Profiles = Get-ChildItem `
        -LiteralPath $ChromeUserData `
        -Directory

    foreach ($Profile in $Profiles) {

        $PreferenceFiles = @(
            (Join-Path $Profile.FullName "Preferences"),
            (Join-Path $Profile.FullName "Secure Preferences")
        )

        foreach ($PreferenceFile in $PreferenceFiles) {

            if (-not (Test-Path -LiteralPath $PreferenceFile)) {
                continue
            }

            try {

                $Json = Get-Content `
                    -LiteralPath $PreferenceFile `
                    -Raw `
                    -Encoding UTF8 |
                    ConvertFrom-Json

                if (-not $Json.extensions.settings) {
                    continue
                }

                $Extensions = $Json.extensions.settings.PSObject.Properties

                foreach ($Extension in $Extensions) {

                    $Id = $Extension.Name
                    $Info = $Extension.Value

                    if (-not (Test-ExtensionId $Id)) {
                        continue
                    }

                    if (-not $Info.path) {
                        continue
                    }

                    if (-not [System.IO.Path]::IsPathRooted(
                        [string]$Info.path
                    )) {
                        continue
                    }

                    try {

                        $ActualPath = Normalize-Path $Info.path

                    } catch {

                        continue
                    }

                    if ($ActualPath -ieq $ExpectedPath) {

                        $Found += [PSCustomObject]@{
                            Id      = $Id
                            Profile = $Profile.Name
                            Path    = $ActualPath
                        }
                    }
                }

            } catch {

                Write-WarningMessage "無法讀取 $($Profile.Name) 的設定檔"
            }
        }
    }

    return @(
        $Found |
        Sort-Object Id, Profile -Unique
    )
}


# ========================================
# 取得擴充功能 ID
# ========================================

function Get-ExtensionId {

    Write-Step "正在自動偵測 Chrome 擴充功能 ID..."

    $MatchesFound = @(Find-ExtensionIds)

    $UniqueIds = @(
        $MatchesFound |
        Select-Object -ExpandProperty Id -Unique
    )

    # 只找到一個 ID
    if ($UniqueIds.Count -eq 1) {

        Write-Success "已自動找到擴充功能 ID"

        Write-Host "ID: $($UniqueIds[0])"

        return $UniqueIds[0]
    }

    # 找到多個不同 ID
    if ($UniqueIds.Count -gt 1) {

        Write-WarningMessage "找到多個符合的擴充功能 ID"

        for ($i = 0; $i -lt $UniqueIds.Count; $i++) {

            $Id = $UniqueIds[$i]

            $ProfileNames = @(
                $MatchesFound |
                Where-Object { $_.Id -eq $Id } |
                Select-Object -ExpandProperty Profile -Unique
            )

            Write-Host "[$($i + 1)] $Id"

            Write-Host "    Profile: $($ProfileNames -join ', ')"
        }

        while ($true) {

            $Choice = Read-Host "請選擇編號"

            $Index = 0

            if (
                [int]::TryParse($Choice, [ref]$Index) -and
                $Index -ge 1 -and
                $Index -le $UniqueIds.Count
            ) {

                return $UniqueIds[$Index - 1]
            }

            Write-WarningMessage "請輸入有效編號"
        }
    }

    # 自動偵測失敗
    Write-WarningMessage "無法自動找到擴充功能 ID"

    Write-Host ""
    Write-Host "請確認已完成以下操作："
    Write-Host "1. 開啟 chrome://extensions/"
    Write-Host "2. 啟用開發人員模式"
    Write-Host "3. 載入未封裝的 ChromeExtension 資料夾"
    Write-Host ""
    Write-Host "如果剛完成載入，可關閉 Chrome 後重新執行安裝。"
    Write-Host "也可以直接手動輸入擴充功能 ID。"
    Write-Host ""

    while ($true) {

        $Id = (Read-Host "擴充功能 ID（輸入 Q 取消）").Trim()

        if ($Id -ieq "Q") {
            throw "使用者已取消安裝"
        }

        if (Test-ExtensionId $Id) {
            return $Id
        }

        Write-WarningMessage "ID 格式錯誤，必須為 32 個 a-p 小寫字母"
    }
}


# ========================================
# 安裝 Native Host
# ========================================

function Install-NativeHost {

    param([string]$ExtensionId)

    if ($ProjectRoot -and (Test-Path -LiteralPath $RegistryPath)) {
        $ExistingPath = (Get-Item -LiteralPath $RegistryPath).GetValue("")
        if ($ExistingPath -and (Normalize-Path $ExistingPath) -ine (Normalize-Path $ManifestPath)) {
            throw "其他位置已有安裝：$ExistingPath"
        }
    }
    $ManifestExisted = Test-Path -LiteralPath $ManifestPath

    $RegistryExisted = Test-Path -LiteralPath $RegistryPath

    $OldManifest = $null
    $OldRegistryValue = $null
    $OldRegistryKind = $null
    $HadRegistryValue = $false

    # 備份原有 JSON
    if ($ManifestExisted) {

        $OldManifest = [System.IO.File]::ReadAllBytes(
            $ManifestPath
        )
    }

    # 備份原有 Registry
    if ($RegistryExisted) {

        $RegistryKey = Get-Item -LiteralPath $RegistryPath

        $HadRegistryValue = $RegistryKey.GetValueNames() -contains ""

        if ($HadRegistryValue) {

            $OldRegistryValue = $RegistryKey.GetValue("")

            $OldRegistryKind = $RegistryKey.GetValueKind("")
        }
    }

    try {

        # 建立 NativeHost 資料夾
        New-Item `
            -ItemType Directory `
            -Path $NativeHostPath `
            -Force | Out-Null

        # 產生 Native Host Manifest
        Write-Step "正在產生 Native Host JSON..."

        $Manifest = [ordered]@{
            name = $HostName
            description = "Game Video Controller Native Host"
            path = $ExePath
            type = "stdio"
            allowed_origins = @(
                "chrome-extension://$ExtensionId/"
            )
        }

        $Json = $Manifest | ConvertTo-Json -Depth 5

        # 使用 UTF-8 無 BOM
        $Utf8 = New-Object System.Text.UTF8Encoding($false)

        [System.IO.File]::WriteAllText(
            $ManifestPath,
            $Json,
            $Utf8
        )

        Write-Success "Native Host JSON 已建立"

        # 註冊 Registry
        Write-Step "正在註冊 Windows Registry..."

        if (-not (Test-Path -LiteralPath $RegistryPath)) { New-Item -Path $RegistryPath -Force | Out-Null }

        Set-Item `
            -LiteralPath $RegistryPath `
            -Value $ManifestPath

        Write-Success "Registry 註冊完成"

        # 驗證安裝結果
        Write-Step "正在驗證安裝結果..."

        $RegistryKey = Get-Item -LiteralPath $RegistryPath

        $RegisteredPath = $RegistryKey.GetValue("")

        if ($RegisteredPath -ne $ManifestPath) {
            throw "Registry 路徑驗證失敗"
        }

        $SavedManifest = Get-Content `
            -LiteralPath $ManifestPath `
            -Raw `
            -Encoding UTF8 |
            ConvertFrom-Json

        if ($SavedManifest.name -ne $HostName) {
            throw "Native Host 名稱驗證失敗"
        }

        if ($SavedManifest.type -ne "stdio") {
            throw "Native Host 類型驗證失敗"
        }

        if ($SavedManifest.path -ne $ExePath) {
            throw "EXE 路徑驗證失敗"
        }

        if (
            $SavedManifest.allowed_origins -notcontains
            "chrome-extension://$ExtensionId/"
        ) {
            throw "擴充功能 ID 驗證失敗"
        }

        Write-Success "安裝結果驗證成功"

    } catch {

        $InstallError = $_.Exception.Message

        Write-WarningMessage "安裝失敗，正在嘗試回復原設定..."

        try {

            # 回復 JSON
            if ($ManifestExisted) {

                [System.IO.File]::WriteAllBytes(
                    $ManifestPath,
                    $OldManifest
                )

            } elseif (Test-Path -LiteralPath $ManifestPath) {

                Remove-Item `
                    -LiteralPath $ManifestPath `
                    -Force
            }

            # 回復 Registry
            if ($RegistryExisted) {

                if (-not (Test-Path -LiteralPath $RegistryPath)) { New-Item -Path $RegistryPath -Force | Out-Null }

                $RegistryKey = Get-Item -LiteralPath $RegistryPath

                if ($HadRegistryValue) {

                    $RegistryKey.SetValue(
                        "",
                        $OldRegistryValue,
                        $OldRegistryKind
                    )

                } else {

                    $RegistryKey.DeleteValue("", $false)
                }

            } elseif (Test-Path -LiteralPath $RegistryPath) {

                Remove-Item `
                    -LiteralPath $RegistryPath `
                    -Force
            }

            Write-Success "已回復原設定"

        } catch {

            Write-ErrorMessage "回復原設定失敗：$($_.Exception.Message)"
        }

        throw $InstallError
    }
}


# ========================================
# 主程式
# ========================================

if (-not $ProjectRoot) { Clear-Host }

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " Game Video Controller - Installer" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

try {

    Write-Host "安裝位置：$RootPath"
    Write-Host ""

    Test-RequiredFiles

    if ($GuiExtensionId) {
        if (-not (Test-ExtensionId $GuiExtensionId)) { throw "擴充功能 ID 格式錯誤" }
        $ExtensionId = $GuiExtensionId
    } elseif ($ProjectRoot) { throw "GUI 未提供擴充功能 ID" }
    else { $ExtensionId = Get-ExtensionId }

    Install-NativeHost -ExtensionId $ExtensionId

    Write-Host ""
    Write-Host "========================================" -ForegroundColor Green
    Write-Host " 安裝成功！" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green
    Write-Host ""

    Write-Host "Extension ID : $ExtensionId"
    Write-Host "Native Host  : $HostName"
    Write-Host "EXE          : $ExePath"
    Write-Host "Manifest     : $ManifestPath"

    Write-Host ""
    Write-Host "請重新載入 Chrome 擴充功能。"

    exit 0

} catch {

    Write-Host ""

    Write-ErrorMessage $_.Exception.Message

    Write-Host ""
    Write-Host "安裝未完成。" -ForegroundColor Red

    exit 1
}
