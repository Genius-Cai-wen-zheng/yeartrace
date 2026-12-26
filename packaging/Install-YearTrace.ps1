#requires -Version 5.1
<#
.SYNOPSIS
用独立渠道提供的 SHA-256 校验年迹 Windows 安装包，并按当前账户安装。
.DESCRIPTION
从已审核的本地文件或 HTTPS 地址取得 EXE。不会执行远程脚本或修改系统安全策略。
-VerifyOnly 只做完整性和 PE 架构校验。安装时默认启用本地 Skill 与 MCP，不下载模型。
#>
[CmdletBinding(DefaultParameterSetName='Local')]
param(
    [Parameter(Mandatory, ParameterSetName='Local')]
    [string] $PackagePath,
    [Parameter(Mandatory, ParameterSetName='Download')]
    [uri] $PackageUrl,
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-fA-F0-9]{64}$')]
    [string] $Sha256,
    [ValidateSet('auto','all','asr','ocr','audio','cuda','whisper')]
    [string] $Models,
    [switch] $SkipMcp,
    [switch] $SkipSkill,
    [switch] $SkipShortcuts,
    [switch] $VerifyOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$maxSize = 64MB

function Test-YearTraceHttpsUri {
    param([uri] $Address)
    return ($Address.IsAbsoluteUri -and $Address.Scheme -eq 'https' -and
            -not $Address.UserInfo -and -not $Address.IsLoopback)
}

function Save-YearTraceInstaller {
    param([uri] $Address, [string] $Destination)

    Add-Type -AssemblyName System.Net.Http
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $handler.UseDefaultCredentials = $false
    $handler.UseCookies = $false
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(120)
    $client.DefaultRequestHeaders.UserAgent.ParseAdd('YearTrace-Installer/1.0')
    try {
        for ($hop = 0; $hop -le 5; $hop++) {
            if (-not (Test-YearTraceHttpsUri $Address)) {
                throw '仅允许无内嵌凭据的 HTTPS 发布地址。'
            }
            $mode = [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead
            $reply = $client.GetAsync($Address, $mode).GetAwaiter().GetResult()
            try {
                if ([int] $reply.StatusCode -in 301,302,303,307,308) {
                    if (-not $reply.Headers.Location) { throw '缺少重定向地址。' }
                    $Address = New-Object System.Uri($Address, $reply.Headers.Location)
                    continue
                }
                if ([int] $reply.StatusCode -ne 200 -or $reply.Content.Headers.ContentLength -gt $maxSize) {
                    throw '下载失败或安装包超过 64 MiB。'
                }
                $stream = $reply.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
                $output = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
                try {
                    $buffer = New-Object byte[] 65536
                    $timeout = [DateTime]::UtcNow.AddMinutes(3)
                    while ($true) {
                        $remaining = [int] ($timeout - [DateTime]::UtcNow).TotalMilliseconds
                        if ($remaining -le 0) { throw '下载超时。' }
                        $read = $stream.ReadAsync($buffer, 0, $buffer.Length)
                        if (-not $read.Wait($remaining)) { throw '下载超时。' }
                        if ($read.Result -eq 0) { break }
                        if ($output.Length + $read.Result -gt $maxSize) { throw '安装包过大。' }
                        $output.Write($buffer, 0, $read.Result)
                    }
                } finally {
                    $output.Dispose()
                    $stream.Dispose()
                }
                return
            } finally {
                $reply.Dispose()
            }
        }
        throw '重定向次数超限。'
    } finally {
        $client.Dispose()
        $handler.Dispose()
    }
}

function Assert-YearTraceInstaller {
    param([string] $Path, [string] $Expected, [IO.FileStream] $File)
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -lt 128 -or $item.Length -gt $maxSize -or $item.Extension -ne '.exe') {
        throw '需要本机普通 EXE 文件。'
    }
    # A minimal Windows PowerShell host may not load the optional Get-FileHash module.
    $hasher = [Security.Cryptography.SHA256]::Create()
    try {
        $actual = [BitConverter]::ToString($hasher.ComputeHash($File)).Replace('-', '')
    } finally {
        $hasher.Dispose()
    }
    if ($actual -ne $Expected) { throw 'SHA-256 与指定摘要不符，已停止。' }
    $File.Position = 0
    $reader = [IO.BinaryReader]::new($File, [Text.Encoding]::UTF8, $true)
    try {
        if ($reader.ReadUInt16() -ne 0x5a4d) { throw '不是 Windows 可执行文件。' }
        $reader.BaseStream.Position = 60
        $reader.BaseStream.Position = $reader.ReadUInt32()
        if ($reader.ReadUInt32() -ne 0x4550 -or $reader.ReadUInt16() -ne 0x8664) {
            throw '需要 x64 Windows 可执行文件。'
        }
    } finally {
        $reader.Dispose()
    }
}

$windows = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
$folder = $null
$installer = $null
$guard = $null
try {
    if (-not $VerifyOnly -and (-not $windows -or -not [Environment]::Is64BitOperatingSystem)) {
        throw '请在 Windows 10/11 x64 上安装。'
    }
    if ($PSCmdlet.ParameterSetName -eq 'Download') {
        if (-not (Test-YearTraceHttpsUri $PackageUrl)) { throw '请提供可信的 HTTPS 发布地址。' }
        $name = 'YearTrace-download-' + [Guid]::NewGuid().ToString('N')
        $temp = Join-Path ([IO.Path]::GetTempPath()) $name
        $folder = (New-Item -ItemType Directory -Path $temp).FullName
        $installer = Join-Path $folder 'YearTrace-Setup-x64.exe'
        try {
            Save-YearTraceInstaller -Address $PackageUrl -Destination $installer
        } catch {
            throw '安装包下载失败。请检查网络、发布地址与设备策略，可改用已核验的本地 EXE。'
        }
        if ($windows) {
            # Preserve Internet-zone handling and the local Windows attachment policy.
            [IO.File]::WriteAllText($installer + ':Zone.Identifier', "[ZoneTransfer]`r`nZoneId=3`r`n",
                                    [Text.Encoding]::ASCII)
        }
    } else {
        if ($PackagePath.StartsWith('\\') -or $PackagePath.StartsWith('//')) {
            throw '请先将安装包保存到本机。'
        }
        $installer = (Resolve-Path -LiteralPath $PackagePath).ProviderPath
        if ($installer.StartsWith('\\')) { throw '请先将安装包保存到本机。' }
    }
    # Hold the file read-only across verification and launch. Do not permit replacement in between.
    $guard = [IO.File]::Open($installer, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    Assert-YearTraceInstaller -Path $installer -Expected $Sha256 -File $guard
    Write-Output '年迹安装包 SHA-256 和 Windows x64 格式检查通过。'
    if ($VerifyOnly) { return }
    $options = @('--quiet')
    if ($SkipMcp) { $options += '--skip-mcp' }
    if ($SkipSkill) { $options += '--skip-skill' }
    if ($SkipShortcuts) { $options += '--skip-shortcuts' }
    if ($Models) { $options += @('--models', $Models) }
    $start = [Diagnostics.ProcessStartInfo]::new($installer, ($options -join ' '))
    $start.UseShellExecute = $true
    $process = [Diagnostics.Process]::Start($start)
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) {
        Write-Warning '安装存在需要处理的问题。请检查控制台提示、同名配置及设备策略。'
        exit $process.ExitCode
    }
    $diagnose = Join-Path $env:LOCALAPPDATA 'YearTrace\Diagnose.cmd'
    & $diagnose --quiet
    if ($LASTEXITCODE -ne 0) { throw '安装后的本地诊断未通过。' }
    Write-Output '请重启 WorkBuddy 并核对年迹技能和 MCP 连接器。请由本人在本地网页完成资料授权。'
} finally {
    if ($guard) { $guard.Dispose() }
    if ($folder) {
        if ($installer -and [IO.File]::Exists($installer)) { [IO.File]::Delete($installer) }
        [IO.Directory]::Delete($folder)
    }
}
