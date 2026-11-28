<#
.SYNOPSIS
    Minecraft Java Edition (Win10/Win11) Hitreg & System Latency Read-Only Audit Script
.DESCRIPTION
    Strictly READ-ONLY diagnostic tool for academic reproducibility.
    Inspects Windows OS build, VBS/HVCI status, GlobalTimerResolutionRequests,
    BCD timer flags (useplatformclock / disabledynamictick), MMCSS parameters
    (SystemResponsiveness / NetworkThrottlingIndex), TCP/IP stack profiles,
    loopback MTU state, NIC RSC/LSO/InterruptModeration properties, and QoS policies.
    Does NOT modify any system setting or registry key.
#>

$ErrorActionPreference = "SilentlyContinue"

Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host " Minecraft Java Hitreg & OS Latency Environment Audit (READ-ONLY)     " -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan

# 1. OS Version & Build
$os = Get-CimInstance Win32_OperatingSystem
$build = [int]$os.BuildNumber
$osGen = if ($build -ge 22000) { "Windows 11" } else { "Windows 10 / Legacy" }
Write-Host "`n[1] Operating System Baseline" -ForegroundColor Yellow
Write-Host ("    OS Caption       : {0} ({1}, Build {2})" -f $os.Caption, $osGen, $build)

# 2. VBS / HVCI Security Virtualization State
$dg = Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\Microsoft\Windows\DeviceGuard
if ($dg) {
    $vbsStatus = switch ($dg.VirtualizationBasedSecurityStatus) {
        0 { "Not Enabled (Lowest ISR/DPC Latency)" }
        1 { "Enabled but Not Running" }
        2 { "Running (Active Hypervisor Context-Switch Overhead)" }
        default { "Unknown ($($dg.VirtualizationBasedSecurityStatus))" }
    }
    $hvciRunning = ($dg.SecurityServicesRunning -contains 2)
    Write-Host ("    VBS Status       : {0}" -f $vbsStatus)
    Write-Host ("    HVCI (Mem Integ) : {0}" -f $hvciRunning)
}

# 3. Kernel Timer Resolution & Priority Control
Write-Host "`n[2] Kernel Scheduler & Timer Configuration" -ForegroundColor Yellow
$kernelKey = Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\kernel"
$gtrr = $kernelKey.GlobalTimerResolutionRequests
Write-Host ("    GlobalTimerResolutionRequests : {0}" -f $(if ($null -eq $gtrr) { "Not Set (Win11 defaults to 0: Isolated)" } else { $gtrr }))

$prioKey = Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\PriorityControl"
Write-Host ("    Win32PrioritySeparation       : 0x{0:X2} ({0})" -f $prioKey.Win32PrioritySeparation)

# BCD Check (Requires Elevation to read bcdedit)
$bcdOut = bcdedit /enum "{current}" 2>$null
if ($LASTEXITCODE -eq 0 -and $bcdOut) {
    $hasPlatformClock = ($bcdOut | Select-String "useplatformclock") -join "; "
    $hasDynTick = ($bcdOut | Select-String "disabledynamictick") -join "; "
    Write-Host ("    BCD useplatformclock          : {0}" -f $(if ($hasPlatformClock) { "$hasPlatformClock [WARNING if Yes: Degrades JVM nanoTime!]" } else { "Default (Invariant TSC - Optimal)" }))
    Write-Host ("    BCD disabledynamictick        : {0}" -f $(if ($hasDynTick) { $hasDynTick } else { "Default (Dynamic Tick Enabled)" }))
} else {
    Write-Host "    BCD Flags                     : (Run as Administrator to inspect bcdedit flags)"
}

# 4. MMCSS Multimedia SystemProfile
Write-Host "`n[3] MMCSS (Multimedia Class Scheduler Service)" -ForegroundColor Yellow
$mmcss = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
$sysResp = $mmcss.SystemResponsiveness
$netThrottle = $mmcss.NetworkThrottlingIndex
$sysRespNote = if ($sysResp -eq 0) { " [WARNING: 0 is clamped back to 20 by mmcss.sys! Use 10]" } elseif ($sysResp -eq 10) { " [Optimal Minimum]" } else { "" }
$netNote = if ($netThrottle -eq -1 -or $netThrottle -eq 0xFFFFFFFF) { " [Disabled - Optimal for Burst Packets]" } else { " [Default Throttling: $netThrottle pkts/ms]" }
Write-Host ("    SystemResponsiveness          : {0}{1}" -f $sysResp, $sysRespNote)
Write-Host ("    NetworkThrottlingIndex        : 0x{0:X8}{1}" -f $netThrottle, $netNote)

# 5. TCP/IP Stack & Offload Global Settings
Write-Host "`n[4] TCP/IP Stack & Global Offloads" -ForegroundColor Yellow
$tcpInet = Get-NetTCPSetting -SettingName Internet
if ($tcpInet) {
    Write-Host ("    Internet CongestionProvider   : {0}" -f $tcpInet.CongestionProvider)
    Write-Host ("    AutoTuningLevelLocal          : {0}" -f $tcpInet.AutoTuningLevelLocal)
    Write-Host ("    DelayedAckTimeoutMs           : {0} ms (Freq: {1})" -f $tcpInet.DelayedAckTimeoutMs, $tcpInet.DelayedAckFrequency)
    Write-Host ("    InitialRto / MinRto           : {0} ms / {1} ms" -f $tcpInet.InitialRto, $tcpInet.MinRto)
}
$offload = Get-NetOffloadGlobalSetting
if ($offload) {
    Write-Host ("    Global RSC (Recv Coalescing)  : {0}" -f $offload.ReceiveSegmentCoalescing)
    Write-Host ("    Global RSS (Recv Side Scale)  : {0}" -f $offload.ReceiveSideScaling)
}
$ipv4Global = netsh int ipv4 show global 2>$null | Select-String "Loopback Large MTU|回环大型 MTU"
if ($ipv4Global) {
    Write-Host ("    IPv4 Loopback Large MTU       : {0}" -f ($ipv4Global.ToString().Trim()))
}

# 6. Active Physical Network Adapter Properties
Write-Host "`n[5] Active Network Adapters (RSC / Interrupt Moderation / EEE)" -ForegroundColor Yellow
$adapters = Get-NetAdapter | Where-Object { $_.Status -eq "Up" }
foreach ($nic in $adapters) {
    Write-Host ("    Adapter: {0} ({1})" -f $nic.Name, $nic.InterfaceDescription) -ForegroundColor Green
    $rsc = Get-NetAdapterRsc -Name $nic.Name
    if ($rsc) {
        Write-Host ("      - Adapter RSC IPv4/IPv6     : {0} / {1}" -f $rsc.IPv4Enabled, $rsc.IPv6Enabled)
    }
    $adv = Get-NetAdapterAdvancedProperty -Name $nic.Name | Where-Object {
        $_.RegistryKeyword -in @("*InterruptModeration", "*EEE", "*FlowControl", "*LSOv2IPv4", "*PMARPOffload")
    }
    foreach ($p in $adv) {
        Write-Host ("      - {0,-25} : {1} ({2})" -f $p.RegistryKeyword, $p.DisplayValue, $p.RegistryValue)
    }
}

# 7. QoS DSCP Policies for Java / Minecraft
Write-Host "`n[6] Active QoS DSCP Policies (javaw.exe)" -ForegroundColor Yellow
$qos = Get-NetQosPolicy | Where-Object { $_.AppPathNameMatchCondition -match "java" }
if ($qos) {
    foreach ($q in $qos) {
        Write-Host ("    Policy '{0}': App={1}, DSCP={2}" -f $q.Name, $q.AppPathNameMatchCondition, $q.DSCPValue)
    }
} else {
    Write-Host "    No javaw.exe DSCP QoS policy detected (Wi-Fi defaults to WMM Best-Effort AC_BE)."
}

Write-Host "`nAudit Complete. Zero system modifications were performed." -ForegroundColor Cyan
