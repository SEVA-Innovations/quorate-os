# Quorate AI worker setup for Windows 10/11 (Windows PowerShell 5.1 or PowerShell 7).
#
# Double-click quorate-ai-worker.cmd (it asks for administrator rights), or in an administrator PowerShell:
#   .\quorate-ai-worker.ps1                    scan, install drivers and AMD Lemonade Server, join the Quorate
#   .\quorate-ai-worker.ps1 scan               what this PC has (changes nothing)
#   .\quorate-ai-worker.ps1 heartbeat          report to the Quorate (a scheduled task runs this every minute)
#   .\quorate-ai-worker.ps1 status | leave
# Options: -Offline <folder> (a Quorate driver pack, e.g. on the USB drive), -Online (Windows Update and the
# vendors' downloads), -CodeFile <file>, -Name <name>, -Yes (no questions), -DryRun (say what it would do only).
#
# What it sets up: the GPU/NPU drivers when Windows has none (from the driver pack with pnputil, or from Windows
# Update), AMD Lemonade Server (llama.cpp on the Radeon or NVIDIA GPU, FastFlowLM on the Ryzen AI NPU) on
# 127.0.0.1:13305, and nginx for Windows on port 8443 in front of it, which lets only the Quorate's AI router in
# (mutual TLS with the workers' certificate authority the Quorate made). The join code is asked for once.
# This file is ASCII with CRLF line ends on purpose (Windows PowerShell 5.1 reads it without a BOM).

param(
    [Parameter(Position = 0)]
    [string]$Command = "setup",
    [string]$Offline = "",
    [string]$CodeFile = "",
    [string]$Name = "",
    [switch]$Online,
    [switch]$Yes,
    [switch]$DryRun
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# BEGIN quorate-join
$QuorateServer = ''
$QuorateJoinHost = ''
$QuorateDomain = ''
$QuorateCaSha256 = ''
$QuorateDod = '0'
$QuorateAllowOnline = '1'
$QuorateFipsRequired = '0'
$QuorateWorkerPort = '8443'
$QuorateHeartbeat = '30'
$QuorateCaPem = @'
'@
# END quorate-join

$script:Version = "2.0.0"
$script:WorkerDir = Join-Path $env:ProgramData "Quorate\ai-worker"
$script:NginxVersion = "1.30.8"
$script:NginxSha256 = "ccd0c03ff665d4534e6595e455624ededc9eeb11a81a6a128920fcc928be1151"
$script:NginxUrl = "https://nginx.org/download/nginx-1.30.8.zip"
$script:LemonadeUrl = "https://github.com/lemonade-sdk/lemonade/releases/download/v11.9.0/lemonade-server-minimal.msi"
$script:LemonadePort = 13305
$script:TaskBeat = "Quorate AI worker heartbeat"
$script:TaskFront = "Quorate AI worker front"
$script:FipsCiphers = "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES256-GCM-SHA384:ECDHE-RSA-AES128-GCM-SHA256"

function Say([string]$Text) { Write-Host "> $Text" }
function Detail([string]$Text) { Write-Host "  - $Text" }
function Warn([string]$Text) { Write-Host "! $Text" -ForegroundColor Yellow }

function Invoke-Step([string]$What, [scriptblock]$Action) {
    # Every change goes through here, so -DryRun can say what would happen and do nothing.
    if ($DryRun) { Detail "(dry run) $What"; return $null }
    return (& $Action)
}

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# ------------------------------------------------------------------------------------------------- scan
function Get-WorkerHardware {
    $hw = [ordered]@{ Cpu = ""; MemoryGB = 0; Gpus = @(); Npu = $null; Profile = "cpu"; Fips = $false; Os = "" }
    try { $hw.Cpu = ("" + (Get-CimInstance -ClassName Win32_Processor | Select-Object -First 1).Name).Trim() } catch { }
    try {
        $sum = (@(Get-CimInstance -ClassName Win32_PhysicalMemory) | Measure-Object -Property Capacity -Sum).Sum
        if ($sum) { $hw.MemoryGB = [math]::Round([double]$sum / 1GB, 0) }
    } catch { }
    try { $hw.Os = ("" + (Get-CimInstance -ClassName Win32_OperatingSystem).Caption).Trim() } catch { }
    $gpus = @()
    try {
        foreach ($vc in @(Get-CimInstance -ClassName Win32_VideoController)) {
            $n = ("" + $vc.Name).Trim()
            $maker = "" + $vc.AdapterCompatibility
            $vendor = ""
            if ($n -match 'Radeon' -or $maker -match 'Advanced Micro Devices') { $vendor = "amd" }
            elseif ($n -match 'NVIDIA' -or $maker -match 'NVIDIA') { $vendor = "nvidia" }
            if ($vendor) {
                $gpus += [pscustomobject]@{ Name = $n; Vendor = $vendor; Driver = ("" + $vc.DriverVersion).Trim();
                                            Ok = ([int]$vc.ConfigManagerErrorCode -eq 0) }
            }
        }
    } catch { }
    $hw.Gpus = $gpus
    # The XDNA NPU by its PCI id (1022:17F0 = XDNA 2), as Lemonade finds it; error code 0 = its driver works.
    try {
        $dev = @(Get-CimInstance -ClassName Win32_PnPEntity -Filter "PNPDeviceID LIKE '%VEN_1022&DEV_17F0%'") | Select-Object -First 1
        if ($dev) { $hw.Npu = [pscustomobject]@{ Name = ("" + $dev.Name).Trim(); Ok = ([int]$dev.ConfigManagerErrorCode -eq 0) } }
    } catch { }
    try {
        $fips = (Get-ItemProperty -LiteralPath "HKLM:\System\CurrentControlSet\Control\Lsa\FipsAlgorithmPolicy" -Name Enabled -ErrorAction Stop).Enabled
        $hw.Fips = ([int]$fips -eq 1)
    } catch { }
    if ($hw.Cpu -match 'Ryzen AI Max') { $hw.Profile = "amd-halo" }
    elseif (@($gpus | Where-Object { $_.Vendor -eq "nvidia" }).Count -gt 0) { $hw.Profile = "nvidia" }
    elseif (@($gpus | Where-Object { $_.Vendor -eq "amd" -and $_.Name -ne "AMD Radeon(TM) Graphics" }).Count -gt 0) { $hw.Profile = "amd" }
    return [pscustomobject]$hw
}

function Write-Hardware($hw) {
    Say "This PC: $($hw.Cpu), $($hw.MemoryGB) GB, $($hw.Os) - profile $($hw.Profile)"
    foreach ($g in $hw.Gpus) {
        $state = "driver $($g.Driver)"
        if (-not $g.Ok) { $state = "DRIVER PROBLEM" }
        Detail "GPU: $($g.Name) ($state)"
    }
    if ($hw.Npu) {
        $state = "driver works"
        if (-not $hw.Npu.Ok) { $state = "NO DRIVER" }
        Detail "NPU: $($hw.Npu.Name) ($state)"
    }
    if ($hw.Fips) { Detail "FIPS mode: on" }
}

# ------------------------------------------------------------------------------------------------- driver packs
function Test-DriverPack([string]$Folder) {
    # The pack's manifest: every file there, with its size and SHA-256 (the same rules as the Quorate's).
    $man = Join-Path $Folder "quorate-driver-pack.json"
    if (-not (Test-Path -LiteralPath $man)) { throw "$Folder is not a Quorate driver pack (no quorate-driver-pack.json)" }
    $data = Get-Content -LiteralPath $man -Raw | ConvertFrom-Json
    $bad = @()
    foreach ($f in @($data.files)) {
        $rel = "" + $f.path
        if (-not $rel -or $rel.StartsWith("/") -or $rel.Contains("..") -or $rel.Contains(":")) { $bad += $rel; continue }
        $p = Join-Path $Folder ($rel -replace '/', '\')
        if (-not (Test-Path -LiteralPath $p)) { $bad += $rel; continue }
        $item = Get-Item -LiteralPath $p
        if ($item.Length -ne [long]$f.size) { $bad += $rel; continue }
        $hash = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($hash -ne ("" + $f.sha256).ToLowerInvariant()) { $bad += $rel }
    }
    if ($bad.Count -gt 0) { throw ("The driver pack is damaged or changed: " + (($bad | Select-Object -First 4) -join ", ")) }
    Detail "Driver pack $($data.id): $(@($data.files).Count) files checked"
    return $data
}

function Find-DriverPack {
    if ($Offline) { return $Offline }
    $here = Split-Path -Parent $PSCommandPath
    foreach ($d in @(Get-ChildItem -LiteralPath $here -Directory -Filter "driver-pack-*" -ErrorAction SilentlyContinue)) {
        if (Test-Path -LiteralPath (Join-Path $d.FullName "quorate-driver-pack.json")) { return $d.FullName }
    }
    return ""
}

# ------------------------------------------------------------------------------------------------- drivers
function Install-WorkerDrivers($hw, [string]$Pack) {
    $problems = @($hw.Gpus | Where-Object { -not $_.Ok })
    $npuMissing = ($hw.Npu -and -not $hw.Npu.Ok)
    if ($problems.Count -eq 0 -and -not $npuMissing) { Detail "Windows has working drivers for the GPU and NPU"; return }
    if ($Pack -and (Test-Path -LiteralPath (Join-Path $Pack "windows\drivers"))) {
        Say "Installing the drivers from the driver pack (pnputil)"
        Invoke-Step "pnputil /add-driver windows\drivers\*.inf /subdirs /install" {
            & "$env:SystemRoot\System32\pnputil.exe" /add-driver (Join-Path $Pack "windows\drivers\*.inf") /subdirs /install | Out-Host
        } | Out-Null
        return
    }
    if (-not (Test-OnlineAllowed)) { Warn "Drivers are missing and this Quorate allows no downloads: use the USB driver pack."; return }
    Say "Looking for the drivers on Windows Update"
    Invoke-Step "Windows Update: search, download and install the missing drivers" {
        $session = New-Object -ComObject Microsoft.Update.Session
        $found = $session.CreateUpdateSearcher().Search("IsInstalled=0 and Type='Driver'").Updates
        if ($found.Count -eq 0) { Warn "Windows Update has no driver for this PC: install AMD Software or the NVIDIA driver from the vendor."; return }
        $list = New-Object -ComObject Microsoft.Update.UpdateColl
        foreach ($u in $found) { Detail $u.Title; [void]$list.Add($u) }
        $dl = $session.CreateUpdateDownloader(); $dl.Updates = $list; [void]$dl.Download()
        $inst = $session.CreateUpdateInstaller(); $inst.Updates = $list
        $r = $inst.Install()
        if ($r.RebootRequired) { Warn "Windows needs a restart for the new drivers; run this setup again afterwards." }
    } | Out-Null
}

function Test-OnlineAllowed {
    if ($Online) { return ($QuorateAllowOnline -eq '1') }
    return ($QuorateAllowOnline -eq '1')
}

# ------------------------------------------------------------------------------------------------- Lemonade
function Get-LemonadeExe {
    $dirs = @()
    foreach ($key in @("HKCU:\Software\AMD\Lemonade Server", "HKLM:\Software\AMD\Lemonade Server")) {
        try { $dirs += (Get-ItemProperty -LiteralPath $key -Name InstallLocation -ErrorAction Stop).InstallLocation } catch { }
    }
    if ($env:LOCALAPPDATA) { $dirs += (Join-Path $env:LOCALAPPDATA "lemonade_server") }
    if ($env:ProgramFiles) { $dirs += (Join-Path $env:ProgramFiles "Lemonade Server") }
    foreach ($d in $dirs) {
        $exe = Join-Path $d "bin\LemonadeServer.exe"
        if (Test-Path -LiteralPath $exe) { return $exe }
    }
    return $null
}

function Install-Lemonade([string]$Pack) {
    if (Get-LemonadeExe) { Detail "AMD Lemonade Server is installed"; return }
    $msi = Join-Path $env:TEMP "quorate-lemonade-server.msi"
    $fromPack = ""
    if ($Pack) { $fromPack = Join-Path $Pack "windows\lemonade-server-minimal.msi" }
    if ($fromPack -and (Test-Path -LiteralPath $fromPack)) {
        Copy-Item -LiteralPath $fromPack -Destination $msi -Force
    } elseif (Test-OnlineAllowed) {
        Say "Downloading AMD Lemonade Server ($script:LemonadeUrl)"
        Invoke-Step "download $script:LemonadeUrl" { Invoke-WebRequest -Uri $script:LemonadeUrl -OutFile $msi -UseBasicParsing } | Out-Null
    } else {
        throw "Lemonade Server is not in the driver pack and this Quorate allows no downloads"
    }
    if (-not $DryRun) {
        $sig = Get-AuthenticodeSignature -FilePath $msi
        if ($sig.Status -ne "Valid") { throw "the Lemonade installer has no valid digital signature ($($sig.Status)), so it was not installed" }
        Detail "Installer signature is valid: $($sig.SignerCertificate.Subject)"
    }
    Say "Installing AMD Lemonade Server"
    Invoke-Step "msiexec /i lemonade-server-minimal.msi /qb ADDTOSTARTUP=1" {
        $p = Start-Process -FilePath (Join-Path $env:SystemRoot "System32\msiexec.exe") -Wait -PassThru `
            -ArgumentList "/i `"$msi`" /qb /norestart ADDDESKTOPSHORTCUT=0 ADDTOSTARTUP=1"
        if ($p.ExitCode -ne 0 -and $p.ExitCode -ne 3010) { throw "the Lemonade installer failed (code $($p.ExitCode))" }
    } | Out-Null
}

function Set-LemonadeQuiet {
    # Lemonade announces itself on the LAN unless told not to; behind nginx it needs no announcement.
    Invoke-Step "Lemonade: broadcast off (POST /internal/set)" {
        try {
            Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$script:LemonadePort/internal/set" `
                -ContentType "application/json" -Body '{"broadcast": false}' -TimeoutSec 10 | Out-Null
        } catch { Warn "Lemonade did not take broadcast=false yet ($($_.Exception.Message)); the next heartbeat tries again." }
    } | Out-Null
}

function Get-LemonadeModels {
    try {
        $r = Invoke-RestMethod -Uri "http://127.0.0.1:$script:LemonadePort/v1/models" -TimeoutSec 5
        return @($r.data | ForEach-Object { "" + $_.id } | Where-Object { $_ })
    } catch { return @() }
}

# ------------------------------------------------------------------------------------------------- TLS to the Quorate
function Get-PemCertificate([string]$Pem) {
    $b64 = ($Pem -replace '-----[A-Z ]+-----', '' -replace '\s', '')
    return New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 (, [Convert]::FromBase64String($b64))
}

function Get-Sha256Hex([byte[]]$Bytes) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    return (($sha.ComputeHash($Bytes) | ForEach-Object { $_.ToString("x2") }) -join "")
}

function Initialize-QuorateTls {
    # Trust only the Quorate's own CA (pinned by its SHA-256) for the join service, and check the host name.
    if (-not $QuorateCaPem -or -not $QuorateCaSha256) { throw "This copy of the setup does not name a Quorate: download it from the Control Center." }
    $ca = Get-PemCertificate $QuorateCaPem
    if ((Get-Sha256Hex $ca.RawData) -ne $QuorateCaSha256.ToLowerInvariant()) { throw "The Quorate certificate in this setup does not match its fingerprint: download it again." }
    if (-not ("QuorateTls" -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class QuorateTls {
    public static X509Certificate2 Ca;
    public static bool Check(object sender, X509Certificate cert, X509Chain chain, SslPolicyErrors errors) {
        if (cert == null || Ca == null) return false;
        if ((errors & SslPolicyErrors.RemoteCertificateNameMismatch) != 0) return false;
        X509Chain c = new X509Chain();
        c.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
        c.ChainPolicy.VerificationFlags = X509VerificationFlags.AllowUnknownCertificateAuthority;
        c.ChainPolicy.ExtraStore.Add(Ca);
        if (!c.Build(new X509Certificate2(cert))) return false;
        X509Certificate2 root = c.ChainElements[c.ChainElements.Count - 1].Certificate;
        return root.Thumbprint == Ca.Thumbprint;
    }
    public static RemoteCertificateValidationCallback Callback = new RemoteCertificateValidationCallback(Check);
}
'@
    }
    [QuorateTls]::Ca = $ca
    [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
    [System.Net.ServicePointManager]::ServerCertificateValidationCallback = [QuorateTls]::Callback
    Set-HostsEntry
}

function Set-HostsEntry {
    # The join host must resolve to the Quorate without its DNS: a hosts line, marked so leave can take it out.
    $hosts = Join-Path $env:SystemRoot "System32\drivers\etc\hosts"
    $line = "$QuorateServer $QuorateJoinHost # quorate-ai-worker"
    $text = ""
    if (Test-Path -LiteralPath $hosts) { $text = [System.IO.File]::ReadAllText($hosts) }
    if ($text -match [regex]::Escape($line)) { return }
    $kept = @($text -split "`r?`n" | Where-Object { $_ -notmatch '# quorate-ai-worker$' -and $_ -ne "" })
    Invoke-Step "hosts: $line" { [System.IO.File]::WriteAllText($hosts, ((@($kept) + $line) -join "`r`n") + "`r`n", (New-Object System.Text.ASCIIEncoding)) } | Out-Null
}

function Invoke-Quorate([string]$Path, $Body, [string]$Token = "") {
    $headers = @{ "User-Agent" = "quorate-ai-worker/$script:Version" }
    if ($Token) { $headers["Authorization"] = "Bearer $Token" }
    $json = $Body | ConvertTo-Json -Depth 8 -Compress
    try {
        $r = Invoke-WebRequest -Uri "https://$QuorateJoinHost$Path" -Method Post -Body $json -ContentType "application/json" `
            -Headers $headers -UseBasicParsing -TimeoutSec 30
        return @{ Status = [int]$r.StatusCode; Data = ($r.Content | ConvertFrom-Json) }
    } catch [System.Net.WebException] {
        $resp = $_.Exception.Response
        if ($null -eq $resp) { throw "Could not reach the Quorate at $QuorateServer ($($_.Exception.Message))" }
        $text = (New-Object System.IO.StreamReader($resp.GetResponseStream())).ReadToEnd()
        $data = $null
        try { $data = $text | ConvertFrom-Json } catch { $data = @{ error = $text } }
        return @{ Status = [int]$resp.StatusCode; Data = $data }
    }
}

# ------------------------------------------------------------------------------------------------- key, join
function New-WorkerKey {
    # ECDSA P-256 key (exportable once, to write nginx's PEM file) and a certificate request. .NET Framework 4.7.2+.
    $p = New-Object System.Security.Cryptography.CngKeyCreationParameters
    $p.ExportPolicy = [System.Security.Cryptography.CngExportPolicies]::AllowPlaintextExport
    $key = [System.Security.Cryptography.CngKey]::Create([System.Security.Cryptography.CngAlgorithm]::ECDsaP256, $null, $p)
    $ec = New-Object System.Security.Cryptography.ECDsaCng($key)
    $req = New-Object System.Security.Cryptography.X509Certificates.CertificateRequest("CN=ai-worker, O=Quorate", $ec,
        [System.Security.Cryptography.HashAlgorithmName]::SHA256)
    $csr = "-----BEGIN CERTIFICATE REQUEST-----`n" + [Convert]::ToBase64String($req.CreateSigningRequest(), "InsertLineBreaks") +
        "`n-----END CERTIFICATE REQUEST-----`n"
    $pkcs8 = $key.Export([System.Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob)
    $label = "PRIVATE " + "KEY"
    $pem = "-----BEGIN $label-----`n" + [Convert]::ToBase64String($pkcs8, "InsertLineBreaks") + "`n-----END $label-----`n"
    return @{ Csr = $csr; KeyPem = $pem }
}

function Protect-Folder([string]$Path) {
    # Only SYSTEM and the Administrators group may read the worker's key and token.
    Invoke-Step "icacls $Path (SYSTEM, Administrators only)" {
        & icacls.exe $Path /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
    } | Out-Null
}

function Read-JoinCode {
    if ($CodeFile) { return (Get-Content -LiteralPath $CodeFile -Raw).Trim() }
    $here = Split-Path -Parent $PSCommandPath
    $file = Join-Path $here "join-code.txt"
    if (Test-Path -LiteralPath $file) { return (Get-Content -LiteralPath $file -Raw).Trim() }
    $secure = Read-Host -Prompt "Join code (Control Center: AI hardware > Add an AI device)" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

function Join-Quorate($hw) {
    if ($QuorateFipsRequired -eq '1' -and -not $hw.Fips) { throw "This Quorate takes AI devices in FIPS mode only." }
    Initialize-QuorateTls
    $code = Read-JoinCode
    New-Item -ItemType Directory -Force -Path $script:WorkerDir | Out-Null
    Protect-Folder $script:WorkerDir
    Say "Making this PC's key (ECDSA P-256) and certificate request"
    $k = New-WorkerKey
    $models = @(Get-LemonadeModels)
    $osInfo = @{ family = "windows"; name = $hw.Os; distro = "windows" }
    $body = @{ code = $code; name = $(if ($Name) { $Name } else { $env:COMPUTERNAME }); csr = $k.Csr; fips = $hw.Fips;
               os = $osInfo; port = [int]$QuorateWorkerPort;
               hardware = @{ profile = $hw.Profile; cpu = $hw.Cpu; memory_gb = $hw.MemoryGB; gpus = @($hw.Gpus | ForEach-Object { $_.Name }) };
               runtime = @{ kind = "lemonade"; port = $script:LemonadePort; models = $models } }
    Say "Joining the Quorate at $QuorateJoinHost ($QuorateServer)"
    if ($DryRun) { Detail "(dry run) POST /v1/join"; return $null }
    $r = Invoke-Quorate "/v1/join" $body
    $code = $null
    if ($r.Status -ne 200) { throw ("The Quorate said no: " + $r.Data.error) }
    $d = $r.Data
    $ascii = New-Object System.Text.ASCIIEncoding
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "worker.key"), $k.KeyPem, $ascii)
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "worker.crt"), $d.certificate, $ascii)
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "workers-ca.crt"), $d.worker_ca, $ascii)
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "quorate-ca.crt"), $QuorateCaPem, $ascii)
    $me = @{ worker_id = $d.worker_id; server_name = $d.server_name; token = $d.token; router_name = $d.router_name;
             heartbeat_url = $d.heartbeat_url; server = $QuorateServer; join_host = $QuorateJoinHost;
             ca_sha256 = $QuorateCaSha256; port = [int]$QuorateWorkerPort; dod = ($QuorateDod -eq '1') }
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "worker.json"), ($me | ConvertTo-Json), $ascii)
    Detail "Joined as $($d.worker_id) ($($d.server_name))"
    return $me
}

# ------------------------------------------------------------------------------------------------- the front (nginx)
function Install-Front($me, [string]$Pack) {
    $dir = Join-Path $script:WorkerDir "nginx"
    $zip = Join-Path $env:TEMP "quorate-nginx.zip"
    $fromPack = ""
    if ($Pack) { $fromPack = Join-Path $Pack "windows\nginx-$script:NginxVersion.zip" }
    if ($fromPack -and (Test-Path -LiteralPath $fromPack)) { Copy-Item -LiteralPath $fromPack -Destination $zip -Force }
    elseif (Test-OnlineAllowed) { Invoke-Step "download $script:NginxUrl" { Invoke-WebRequest -Uri $script:NginxUrl -OutFile $zip -UseBasicParsing } | Out-Null }
    else { throw "nginx is not in the driver pack and this Quorate allows no downloads" }
    if (-not $DryRun) {
        $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($hash -ne $script:NginxSha256) { throw "nginx-$script:NginxVersion.zip does not have the expected SHA-256; not used" }
        Expand-Archive -LiteralPath $zip -DestinationPath $script:WorkerDir -Force
        if (Test-Path -LiteralPath $dir) { Remove-Item -LiteralPath $dir -Recurse -Force }
        Rename-Item -LiteralPath (Join-Path $script:WorkerDir "nginx-$script:NginxVersion") -NewName "nginx"
    }
    $h = ($script:WorkerDir -replace '\\', '/')
    $ciphers = "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384"
    if ($QuorateDod -eq '1') { $ciphers = $script:FipsCiphers }
    $router = [regex]::Escape("" + $me.router_name)
    $conf = @"
# Made by the Quorate AI worker setup: only the Quorate's AI router (its client certificate) gets through.
worker_processes 1;
events { worker_connections 256; }
http {
    map `$ssl_client_s_dn `$quorate_router { default 0; "~CN=$router(,|`$)" 1; }
    server {
        listen $($me.port) ssl;
        server_name $($me.server_name);
        ssl_certificate $h/worker.crt;
        ssl_certificate_key $h/worker.key;
        ssl_client_certificate $h/workers-ca.crt;
        ssl_verify_client on;
        ssl_verify_depth 1;
        ssl_protocols TLSv1.2 TLSv1.3;
        ssl_ciphers $ciphers;
        ssl_prefer_server_ciphers on;
        client_max_body_size 64m;
        if (`$quorate_router = 0) { return 403; }
        location = /quorate/health { default_type application/json; alias $h/health.json; }
        location / { proxy_pass http://127.0.0.1:$script:LemonadePort; proxy_http_version 1.1; proxy_buffering off; proxy_read_timeout 3600s; }
    }
}
"@
    Invoke-Step "nginx.conf with mutual TLS on port $($me.port)" {
        [System.IO.File]::WriteAllText((Join-Path $dir "conf\nginx.conf"), ($conf -replace "`r?`n", "`r`n"), (New-Object System.Text.ASCIIEncoding))
    } | Out-Null
    Invoke-Step "firewall: port $($me.port) from $QuorateServer only" {
        Get-NetFirewallRule -DisplayName "Quorate AI worker" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        New-NetFirewallRule -DisplayName "Quorate AI worker" -Direction Inbound -Protocol TCP -LocalPort $me.port `
            -RemoteAddress $QuorateServer -Action Allow | Out-Null
    } | Out-Null
    Invoke-Step "scheduled task '$script:TaskFront' (nginx at start-up, as SYSTEM)" {
        $exe = Join-Path $dir "nginx.exe"
        $act = New-ScheduledTaskAction -Execute $exe -Argument "-p `"$dir`"" -WorkingDirectory $dir
        $trig = New-ScheduledTaskTrigger -AtStartup
        Register-ScheduledTask -TaskName $script:TaskFront -Action $act -Trigger $trig -User "SYSTEM" -RunLevel Highest -Force | Out-Null
        Start-ScheduledTask -TaskName $script:TaskFront
    } | Out-Null
}

function Register-Heartbeat {
    Invoke-Step "scheduled task '$script:TaskBeat' (every minute, as SYSTEM)" {
        $copy = Join-Path $script:WorkerDir "quorate-ai-worker.ps1"
        Copy-Item -LiteralPath $PSCommandPath -Destination $copy -Force
        $act = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$copy`" heartbeat"
        $trig = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 1)
        Register-ScheduledTask -TaskName $script:TaskBeat -Action $act -Trigger $trig -User "SYSTEM" -RunLevel Highest -Force | Out-Null
    } | Out-Null
}

# ------------------------------------------------------------------------------------------------- heartbeat, leave
function Read-Me {
    $f = Join-Path $script:WorkerDir "worker.json"
    if (-not (Test-Path -LiteralPath $f)) { throw "This PC has not joined a Quorate (run the setup)." }
    return (Get-Content -LiteralPath $f -Raw | ConvertFrom-Json)
}

function Invoke-Heartbeat {
    $me = Read-Me
    Set-Variable -Name QuorateServer -Value $me.server -Scope Script
    Set-Variable -Name QuorateJoinHost -Value $me.join_host -Scope Script
    Set-Variable -Name QuorateCaPem -Value ([System.IO.File]::ReadAllText((Join-Path $script:WorkerDir "quorate-ca.crt"))) -Scope Script
    Set-Variable -Name QuorateCaSha256 -Value $me.ca_sha256 -Scope Script
    Initialize-QuorateTls
    $models = @(Get-LemonadeModels)
    $state = "starting"
    if ($models.Count -gt 0) { $state = "ready" }
    $health = @{ ok = $true; state = $state; worker_id = $me.worker_id; runtime = "lemonade"; models = $models; version = $script:Version }
    [System.IO.File]::WriteAllText((Join-Path $script:WorkerDir "health.json"), ($health | ConvertTo-Json -Compress), (New-Object System.Text.ASCIIEncoding))
    Set-LemonadeQuiet
    $r = Invoke-Quorate $me.heartbeat_url @{ state = $state; runtime = @{ kind = "lemonade"; port = $script:LemonadePort; models = $models } } $me.token
    if ($r.Status -eq 410) { Warn "The Quorate removed this AI device: it stops serving."; Stop-Serving; return }
    if ($r.Status -ne 200) { Warn ("Heartbeat: " + $r.Data.error) }
}

function Stop-Serving {
    foreach ($t in @($script:TaskBeat, $script:TaskFront)) {
        Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
    }
    Get-Process -Name nginx -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-NetFirewallRule -DisplayName "Quorate AI worker" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Remove-Item -LiteralPath (Join-Path $script:WorkerDir "worker.json") -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------------------------------------- main
try {
    if (-not $DryRun -and -not (Test-Admin) -and $Command -ne "scan") { throw "Run it as administrator (double-click quorate-ai-worker.cmd)." }
    if ($Command -eq "scan") { Write-Hardware (Get-WorkerHardware); exit 0 }
    if ($Command -eq "heartbeat") { Invoke-Heartbeat; exit 0 }
    if ($Command -eq "status") { Read-Me | Select-Object worker_id, server_name, server | Format-List; exit 0 }
    if ($Command -eq "leave") {
        $me = Read-Me
        Set-Variable -Name QuorateCaPem -Value ([System.IO.File]::ReadAllText((Join-Path $script:WorkerDir "quorate-ca.crt"))) -Scope Script
        Initialize-QuorateTls
        [void](Invoke-Quorate "/v1/workers/$($me.worker_id)/leave" @{} $me.token)
        Stop-Serving
        Say "This PC left the Quorate."
        exit 0
    }
    if ($Command -ne "setup") { throw "Unknown command $Command (setup, scan, heartbeat, status, leave)" }
    $hw = Get-WorkerHardware
    Write-Hardware $hw
    if ($hw.Profile -eq "cpu") { Warn "No AMD Radeon / Ryzen AI or NVIDIA GPU here: the models run on the processor (slow)." }
    $pack = Find-DriverPack
    if ($pack) { [void](Test-DriverPack $pack) }
    elseif (-not (Test-OnlineAllowed)) { throw "This Quorate allows no downloads and no driver pack is next to this setup (use -Offline <folder>)." }
    Install-WorkerDrivers $hw $pack
    Install-Lemonade $pack
    $me = Join-Quorate $hw
    if ($me) {
        Install-Front $me $pack
        Register-Heartbeat
        Invoke-Heartbeat
    }
    Say "Done: this PC serves AI for the Quorate. Its models show up on the Quorate's AI page."
    exit 0
} catch {
    Warn $_.Exception.Message
    exit 1
}
