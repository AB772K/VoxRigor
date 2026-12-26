[CmdletBinding()]
param(
    [Parameter()]
    [string]$EvidencePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$checks = New-Object System.Collections.Generic.List[object]

function Add-Check {
    param(
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][bool]$Passed,
        [Parameter()][bool]$Required = $true,
        [Parameter()][string]$Observed = "",
        [Parameter()][string]$Detail = ""
    )

    $checks.Add([pscustomobject][ordered]@{
        id       = $Id
        required = $Required
        passed   = $Passed
        observed = $Observed
        detail   = $Detail
    })
}

$os = Get-CimInstance -ClassName Win32_OperatingSystem
$computer = Get-CimInstance -ClassName Win32_ComputerSystem
$processors = @(Get-CimInstance -ClassName Win32_Processor)
$edition = ""
try {
    $edition = [string](Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" -Name EditionID -ErrorAction Stop).EditionID
}
catch {
    $edition = "unavailable"
}

$productName = [string]$os.Caption
$buildNumber = [int]$os.BuildNumber
$isServer = [int]$os.ProductType -ne 1
$isSupportedClient = $productName -match "Windows (10|11) (Pro|Enterprise)"
$isSupportedServer = $isServer -and $buildNumber -ge 17763
$osSupported = $isSupportedClient -or $isSupportedServer

Add-Check -Id "supported_windows_edition" -Passed $osSupported -Observed "$productName; EditionID=$edition; Build=$buildNumber" -Detail "Supported client editions are Windows 10/11 Pro or Enterprise. Server hosts must be Windows Server 2019 (build 17763) or newer."

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdministrator = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Add-Check -Id "elevated_runner_context" -Passed $isAdministrator -Observed "IsAdministrator=$isAdministrator" -Detail "The POC host setup/provisioning context must be administrator-controlled. Plugin code must never run with this identity."

$virtualizationReady = $processors.Count -gt 0 -and (@($processors | Where-Object { $_.VirtualizationFirmwareEnabled -ne $true }).Count -eq 0)
$slatReady = $processors.Count -gt 0 -and (@($processors | Where-Object { $_.SecondLevelAddressTranslationExtensions -ne $true }).Count -eq 0)
$vmExtensionsReady = $processors.Count -gt 0 -and (@($processors | Where-Object { $_.VMMonitorModeExtensions -ne $true }).Count -eq 0)

Add-Check -Id "firmware_virtualization" -Passed $virtualizationReady -Observed (($processors | ForEach-Object { [string]$_.VirtualizationFirmwareEnabled }) -join ",") -Detail "Every reported processor must expose enabled firmware virtualization."
Add-Check -Id "second_level_address_translation" -Passed $slatReady -Observed (($processors | ForEach-Object { [string]$_.SecondLevelAddressTranslationExtensions }) -join ",") -Detail "Every reported processor must expose SLAT support."
Add-Check -Id "vm_monitor_extensions" -Passed $vmExtensionsReady -Observed (($processors | ForEach-Object { [string]$_.VMMonitorModeExtensions }) -join ",") -Detail "Every reported processor must expose the required VM monitor extensions."

$featureEnabled = $false
$featureState = "unavailable"
if ($isServer) {
    $featureCommand = Get-Command -Name "Get-WindowsFeature" -ErrorAction SilentlyContinue
    if ($null -ne $featureCommand) {
        $feature = Get-WindowsFeature -Name "Hyper-V" -ErrorAction Stop
        $featureState = [string]$feature.InstallState
        $featureEnabled = $feature.InstallState -eq "Installed"
    }
}
else {
    $featureCommand = Get-Command -Name "Get-WindowsOptionalFeature" -ErrorAction SilentlyContinue
    if ($null -ne $featureCommand) {
        $feature = Get-WindowsOptionalFeature -Online -FeatureName "Microsoft-Hyper-V-All" -ErrorAction Stop
        $featureState = [string]$feature.State
        $featureEnabled = $feature.State -eq "Enabled"
    }
}
Add-Check -Id "hyper_v_feature_enabled" -Passed $featureEnabled -Observed $featureState -Detail "The Hyper-V role/feature must be installed and enabled. If it was just enabled, reboot before running this probe again."

$hyperVModule = Get-Module -ListAvailable -Name "Hyper-V" | Select-Object -First 1
$requiredCmdlets = @("Get-VMHost", "Get-VM", "New-VM", "New-VHD", "Get-VHD", "Set-VMMemory", "Set-VMProcessor", "Set-VMFirmware", "Get-VMIntegrationService", "Disable-VMIntegrationService", "Get-VMNetworkAdapter")
$availableCommands = @(Get-Command -Name $requiredCmdlets -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name)
$missingCommands = @($requiredCmdlets | Where-Object { $availableCommands -notcontains $_ })
$moduleReady = $null -ne $hyperVModule -and $missingCommands.Count -eq 0
Add-Check -Id "hyper_v_management_tooling" -Passed $moduleReady -Observed "Module=$($null -ne $hyperVModule); MissingCmdlets=$($missingCommands -join ',')" -Detail "The Hyper-V PowerShell module and the cmdlets required for the POC must be available."

$vmms = Get-Service -Name "vmms" -ErrorAction SilentlyContinue
$vmmsRunning = $null -ne $vmms -and $vmms.Status -eq "Running"
Add-Check -Id "hyper_v_virtual_machine_management_service" -Passed $vmmsRunning -Observed $(if ($null -eq $vmms) { "service-not-found" } else { [string]$vmms.Status }) -Detail "The Hyper-V Virtual Machine Management service (vmms) must be running."

$hypervisorPresent = $null -ne $computer.HypervisorPresent -and $computer.HypervisorPresent -eq $true
Add-Check -Id "hypervisor_loaded" -Passed $hypervisorPresent -Observed "HypervisorPresent=$($computer.HypervisorPresent)" -Detail "A reboot may be required after enabling Hyper-V or firmware virtualization."

$hostQueryPassed = $false
$hostQueryDetail = "Get-VMHost could not be queried."
try {
    $null = Get-VMHost -ErrorAction Stop
    $hostQueryPassed = $true
    $hostQueryDetail = "Get-VMHost returned successfully."
}
catch {
    $hostQueryDetail = "Get-VMHost failed: $($_.Exception.GetType().Name)"
}
Add-Check -Id "hyper_v_host_query" -Passed $hostQueryPassed -Observed "QuerySucceeded=$hostQueryPassed" -Detail $hostQueryDetail

$totalMemoryGiB = [math]::Round(([double]$computer.TotalPhysicalMemory / 1GB), 2)
Add-Check -Id "host_memory_inventory" -Passed ($totalMemoryGiB -gt 0) -Required $false -Observed "TotalPhysicalMemoryGiB=$totalMemoryGiB" -Detail "Informational only. The POC must set an explicit VM memory policy and reserve capacity for the host before any VM is started."

$fixedDisks = @(Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
    [pscustomobject][ordered]@{
        drive = [string]$_.DeviceID
        size_gib = [math]::Round(([double]$_.Size / 1GB), 2)
        free_gib = [math]::Round(([double]$_.FreeSpace / 1GB), 2)
    }
})
Add-Check -Id "host_fixed_volume_inventory" -Passed ($fixedDisks.Count -gt 0) -Required $false -Observed ($fixedDisks | ConvertTo-Json -Compress) -Detail "Informational only. This inventory does not reserve disk capacity or prove that a fixed VHDX can be safely allocated."

$failedRequiredChecks = @($checks | Where-Object { $_.required -and -not $_.passed })
$allRequiredChecksPassed = $failedRequiredChecks.Count -eq 0
$resultName = if ($allRequiredChecksPassed) { "eligible-for-next-poc-step" } else { "blocked" }

$evidence = [pscustomobject][ordered]@{
    schema_version = 1
    probe = "voxrigor.hyperv-host-preflight"
    generated_at_utc = [DateTime]::UtcNow.ToString("o")
    result = $resultName
    required_checks_passed = $allRequiredChecksPassed
    platform = [pscustomobject][ordered]@{
        caption = $productName
        edition_id = $edition
        build_number = $buildNumber
        product_type = [int]$os.ProductType
        processor_count = $processors.Count
        total_memory_gib = $totalMemoryGiB
        hypervisor_present = $hypervisorPresent
    }
    fixed_volumes = $fixedDisks
    checks = @($checks)
    limitations = @(
        "This is a read-only host eligibility probe, not a Hyper-V worker implementation.",
        "It does not create or start VMs, create/attach VHDX files, register Hyper-V sockets, or run plugin code.",
        "It does not verify a Linux guest, guest kernel options, Secure Boot behavior, cgroups, rootless Podman, storage quotas, IPC hardening, or crash recovery.",
        "A passing result is not security acceptance and does not close either open Phase 7 Windows criterion."
    )
}

$json = $evidence | ConvertTo-Json -Depth 8
Write-Output $json

if (-not [string]::IsNullOrWhiteSpace($EvidencePath)) {
    $fullEvidencePath = [System.IO.Path]::GetFullPath($EvidencePath)
    $parent = Split-Path -Parent $fullEvidencePath
    if (-not [string]::IsNullOrWhiteSpace($parent) -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    Set-Content -LiteralPath $fullEvidencePath -Value $json -Encoding UTF8
}

if (-not $allRequiredChecksPassed) {
    exit 1
}
exit 0
