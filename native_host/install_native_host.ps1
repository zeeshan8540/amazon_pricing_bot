$ErrorActionPreference = "Stop"

$HostName = "com.mega.seller_bridge"
$NativeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Manifest = Join-Path $NativeDir "$HostName.json"
$Executable = Join-Path $NativeDir "bin\seller_native_host.exe"

if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw "Native host executable is missing: $Executable"
}
if (-not (Test-Path -LiteralPath $Manifest -PathType Leaf)) {
    throw "Native host manifest is missing: $Manifest"
}

$InteractiveUser = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $InteractiveUser) {
    throw "Could not determine the interactive Windows user."
}
$Account = New-Object System.Security.Principal.NTAccount($InteractiveUser)
$TargetSid = $Account.Translate([System.Security.Principal.SecurityIdentifier]).Value
$RegistryRoot = "Registry::HKEY_USERS\$TargetSid\Software"
$RegistryPaths = @(
    "$RegistryRoot\Google\Chrome\NativeMessagingHosts\$HostName",
    "$RegistryRoot\Chromium\NativeMessagingHosts\$HostName"
)

foreach ($RegistryPath in $RegistryPaths) {
    New-Item -Path $RegistryPath -Force | Out-Null
    Set-Item -Path $RegistryPath -Value $Manifest
}

Write-Output "Installed $HostName for $InteractiveUser ($TargetSid)."
Write-Output "Manifest: $Manifest"
Write-Output "This installer does not read or modify any browser proxy setting."
