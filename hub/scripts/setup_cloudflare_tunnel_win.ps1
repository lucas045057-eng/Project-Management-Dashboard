<#
.SYNOPSIS
    Windows 一键配置并启动 Cloudflare Tunnel（将本机 127.0.0.1:8765 手机中控台安全映射至公网域名）
.EXAMPLE
    .\setup_cloudflare_tunnel_win.ps1 -Token "eyJh..."
    .\setup_cloudflare_tunnel_win.ps1 -FromClipboard
#>
param(
    [string]$Token = "",
    [switch]$FromClipboard,
    [switch]$InstallService
)

$ErrorActionPreference = "Stop"

if ($FromClipboard) {
    $raw = Get-Clipboard -Raw
} else {
    $raw = $Token
}

if (-not $raw) {
    Write-Host "用法 1（从剪贴板自动提取 Token）:" -ForegroundColor Cyan
    Write-Host "  .\setup_cloudflare_tunnel_win.ps1 -FromClipboard"
    Write-Host "用法 2（手动传入 Token）:" -ForegroundColor Cyan
    Write-Host '  .\setup_cloudflare_tunnel_win.ps1 -Token "eyJh..."'
    Write-Host "可选参数：-InstallService （需管理员权限，注册为 Windows 系统开机自启服务）"
    exit 1
}

$m = [regex]::Match($raw, 'eyJ[A-Za-z0-9_=-]+')
if (-not $m.Success) {
    Write-Error "未检测到有效的 Cloudflare Tunnel Token（应以 eyJ 开头）。请从 Cloudflare Zero Trust -> Tunnels 页面复制。"
    exit 1
}
$cleanToken = $m.Value

$cf = Get-Command cloudflared -ErrorAction SilentlyContinue
if (-not $cf) {
    Write-Host "未检测到 cloudflared，请先用以下命令安装（任选其一）：" -ForegroundColor Yellow
    Write-Host "  winget install --id Cloudflare.cloudflared"
    Write-Host "  或从 https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/ 下载"
    exit 1
}

$confDir = Join-Path $env:USERPROFILE ".config\cloudflared"
New-Item -ItemType Directory -Force -Path $confDir | Out-Null
$tokenFile = Join-Path $confDir "autofactory-hub.token"
Set-Content -Path $tokenFile -Value $cleanToken -NoNewline -Encoding Ascii

if ($InstallService) {
    Write-Host "正在注册 cloudflared Windows 系统服务（需管理员权限）..." -ForegroundColor Green
    & $cf.Source service install $cleanToken
    Write-Host "✅ 已安装为 Windows 开机自启服务！" -ForegroundColor Green
    exit 0
}

Write-Host "✅ Token 已保存至：$tokenFile" -ForegroundColor Green
Write-Host "正在前台启动 Cloudflare Tunnel (HTTP/2)..." -ForegroundColor Cyan
Write-Host "如需开机自启，请以管理员身份运行：.\setup_cloudflare_tunnel_win.ps1 -FromClipboard -InstallService" -ForegroundColor DarkGray
& $cf.Source tunnel --no-autoupdate --protocol http2 run --token-file $tokenFile
