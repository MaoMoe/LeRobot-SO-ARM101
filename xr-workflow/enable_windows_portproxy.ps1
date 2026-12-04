param(
    [string]$DistroName = "",
    [string]$ListenAddress = "0.0.0.0",
    [int]$WebPort = 4173,
    [int]$ApiPort = 8002
)

$ErrorActionPreference = "Stop"

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-WslIp {
    if ($DistroName) {
        $raw = & wsl.exe -d $DistroName -- hostname -I
    }
    else {
        $raw = & wsl.exe hostname -I
    }

    if (-not $raw) {
        throw "Unable to get a WSL IP. Make sure WSL is running."
    }

    $rawText = (($raw | Out-String).Trim())
    $ips = ([regex]::Split($rawText, '\s+')) | Where-Object {
        $_ -match '^\d+\.\d+\.\d+\.\d+$' -and
        $_ -ne '127.0.0.1'
    }

    if (-not $ips -or $ips.Count -eq 0) {
        throw "No usable WSL IPv4 address was found."
    }

    return $ips[0]
}

function Set-PortProxy {
    param(
        [int]$Port,
        [string]$TargetAddress
    )

    $ruleName = "XR SO101 Console $Port"

    & netsh interface portproxy delete v4tov4 listenaddress=$ListenAddress listenport=$Port | Out-Null
    & netsh interface portproxy add v4tov4 listenaddress=$ListenAddress listenport=$Port connectaddress=$TargetAddress connectport=$Port | Out-Null

    & netsh advfirewall firewall delete rule name="$ruleName" | Out-Null
    & netsh advfirewall firewall add rule name="$ruleName" dir=in action=allow protocol=TCP localport=$Port | Out-Null
}

if (-not (Test-Administrator)) {
    throw "Run this script from an elevated PowerShell window."
}

$service = Get-Service -Name iphlpsvc -ErrorAction Stop
if ($service.Status -ne 'Running') {
    Start-Service -Name iphlpsvc
}
if ($service.StartType -eq 'Disabled') {
    Set-Service -Name iphlpsvc -StartupType Manual
}

$wslIp = Get-WslIp

Set-PortProxy -Port $WebPort -TargetAddress $wslIp
Set-PortProxy -Port $ApiPort -TargetAddress $wslIp

$hostIps = Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.IPAddress -notmatch '^127\.' -and
    $_.IPAddress -notmatch '^169\.254\.'
} | Select-Object -ExpandProperty IPAddress -Unique

Write-Host ""
Write-Host "Windows -> WSL port forwarding is enabled"
Write-Host "  WSL IP       : $wslIp"
Write-Host "  Listen       : $ListenAddress"
Write-Host "  Web Port     : $WebPort"
Write-Host "  API Port     : $ApiPort"
Write-Host ""
Write-Host "Local access:"
Write-Host "  http://127.0.0.1:$WebPort/"
Write-Host "  http://127.0.0.1:$ApiPort/docs"
Write-Host ""
if ($hostIps) {
    Write-Host "LAN access:"
    foreach ($ip in $hostIps) {
        Write-Host "  http://$($ip):$WebPort/"
        Write-Host "  http://$($ip):$ApiPort/docs"
    }
}
Write-Host ""
Write-Host "If the WSL IP changes, run this script again."
