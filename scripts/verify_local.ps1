Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptDir
$AppName = "exchange-mobile-investor-hub"

$Verb = "preview"
$Plane = "all"
$EnvName = "offline"
$ConfirmLive = $false
$AsJson = $false
$ShowHelp = $false
$MockQueryFail = $false
$MockLeftoverRaw = "0"
$MockLeftoverCount = 0
$ResourceLabels = ""
$ResourceLabelsSet = $false
$QueryOk = $true
$LeftoverCountJson = 0
$ErrorCode = $null
$Status = "planned"
$ExitCode = 0
$ErrMsg = ""
$ParseError = $false

function Write-LifecycleResult {
    $deletionProtection = ($EnvName -eq "prod")
    $mode = "offline_zero_cost"
    if (($EnvName -ne "offline") -and ($Verb -ne "preview")) {
        $mode = "live_wif_guarded"
    }
    $labelFilter = ("labels.env={0} AND labels.app={1}" -f $EnvName, $AppName)

    if ($ErrMsg -ne "") {
        [Console]::Error.WriteLine($ErrMsg)
    }

    if ($AsJson) {
        $payload = [ordered]@{
            script              = "verify_local"
            verb                = $Verb
            env                 = $EnvName
            plane               = $Plane
            mode                = $mode
            confirm_live        = $ConfirmLive
            label_filter        = $labelFilter
            deletion_protection = $deletionProtection
            query_ok            = $QueryOk
            leftover_count      = $LeftoverCountJson
            status              = $Status
            error_code          = $ErrorCode
        }
        [Console]::Out.WriteLine(($payload | ConvertTo-Json -Compress))
    }
    else {
        $lcStr = if ($null -eq $LeftoverCountJson) { "null" } else { [string]$LeftoverCountJson }
        [Console]::Out.WriteLine(("verify_local verb={0} env={1} plane={2} mode={3} status={4} leftover_count={5}" -f $Verb, $EnvName, $Plane, $mode, $Status, $lcStr))
    }
}

function Resolve-PythonBinary {
    foreach ($candidate in @("python3", "python")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($null -ne $cmd) {
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                $null = & $cmd.Source -c "import sys; sys.exit(0)" 2>$null
                if ($LASTEXITCODE -eq 0) {
                    return $cmd.Source
                }
            }
            finally {
                $ErrorActionPreference = $prevPref
            }
        }
    }
    return $null
}

$scriptArgs = @($args)
foreach ($a in $scriptArgs) {
    if ([string]$a -eq "--json") {
        $AsJson = $true
    }
}

$i = 0
while ($i -lt $scriptArgs.Count) {
    $arg = [string]$scriptArgs[$i]
    if ($arg -eq "--verb") {
        if (($i + 1) -ge $scriptArgs.Count) {
            $ErrorCode = "ERR_INVALID_ARGUMENT"
            $Status = "invalid_argument"
            $ErrMsg = "ERR_INVALID_ARGUMENT: --verb requires a value"
            $ExitCode = 2
            $ParseError = $true
            break
        }
        $Verb = [string]$scriptArgs[$i + 1]
        $i += 2
    }
    elseif ($arg -like "--verb=*") {
        $Verb = $arg.Substring(7)
        $i += 1
    }
    elseif ($arg -eq "--env") {
        if (($i + 1) -ge $scriptArgs.Count) {
            $ErrorCode = "ERR_INVALID_ARGUMENT"
            $Status = "invalid_argument"
            $ErrMsg = "ERR_INVALID_ARGUMENT: --env requires a value"
            $ExitCode = 2
            $ParseError = $true
            break
        }
        $EnvName = [string]$scriptArgs[$i + 1]
        $i += 2
    }
    elseif ($arg -like "--env=*") {
        $EnvName = $arg.Substring(6)
        $i += 1
    }
    elseif ($arg -eq "--plane") {
        if (($i + 1) -ge $scriptArgs.Count) {
            $ErrorCode = "ERR_INVALID_ARGUMENT"
            $Status = "invalid_argument"
            $ErrMsg = "ERR_INVALID_ARGUMENT: --plane requires a value"
            $ExitCode = 2
            $ParseError = $true
            break
        }
        $Plane = [string]$scriptArgs[$i + 1]
        $i += 2
    }
    elseif ($arg -like "--plane=*") {
        $Plane = $arg.Substring(8)
        $i += 1
    }
    elseif ($arg -eq "--confirm-live") {
        $ConfirmLive = $true
        $i += 1
    }
    elseif ($arg -eq "--json") {
        $AsJson = $true
        $i += 1
    }
    elseif ($arg -eq "--mock-query-fail") {
        $MockQueryFail = $true
        $i += 1
    }
    elseif ($arg -eq "--mock-leftover-count") {
        if (($i + 1) -ge $scriptArgs.Count) {
            $ErrorCode = "ERR_INVALID_ARGUMENT"
            $Status = "invalid_argument"
            $ErrMsg = "ERR_INVALID_ARGUMENT: --mock-leftover-count requires a value"
            $ExitCode = 2
            $ParseError = $true
            break
        }
        $MockLeftoverRaw = [string]$scriptArgs[$i + 1]
        $i += 2
    }
    elseif ($arg -like "--mock-leftover-count=*") {
        $MockLeftoverRaw = $arg.Substring(22)
        $i += 1
    }
    elseif ($arg -eq "--resource-labels") {
        if (($i + 1) -ge $scriptArgs.Count) {
            $ErrorCode = "ERR_INVALID_ARGUMENT"
            $Status = "invalid_argument"
            $ErrMsg = "ERR_INVALID_ARGUMENT: --resource-labels requires a value"
            $ExitCode = 2
            $ParseError = $true
            break
        }
        $ResourceLabels = [string]$scriptArgs[$i + 1]
        $ResourceLabelsSet = $true
        $i += 2
    }
    elseif ($arg -like "--resource-labels=*") {
        $ResourceLabels = $arg.Substring(18)
        $ResourceLabelsSet = $true
        $i += 1
    }
    elseif (($arg -eq "--help") -or ($arg -eq "-h")) {
        $ShowHelp = $true
        break
    }
    else {
        $ErrorCode = "ERR_INVALID_ARGUMENT"
        $Status = "invalid_argument"
        $ErrMsg = ("ERR_INVALID_ARGUMENT: unknown flag '{0}'" -f $arg)
        $ExitCode = 2
        $ParseError = $true
        break
    }
}

if ($ShowHelp) {
    [Console]::Out.WriteLine('Usage: verify_local.ps1 [--verb preview|create|change|destroy] [--env offline|sandbox|prod] [--plane all|gcp|ecosystem|onprem] [--confirm-live] [--mock-query-fail] [--mock-leftover-count N] [--json]')
    exit 0
}

if ($ParseError) {
    Write-LifecycleResult
    exit $ExitCode
}

if (@("preview", "create", "change", "destroy") -notcontains $Verb) {
    $ErrorCode = "ERR_INVALID_ARGUMENT"
    $Status = "invalid_argument"
    $ErrMsg = ("ERR_INVALID_ARGUMENT: invalid --verb '{0}'" -f $Verb)
    $ExitCode = 2
    Write-LifecycleResult
    exit $ExitCode
}

if (@("offline", "sandbox", "prod") -notcontains $EnvName) {
    $ErrorCode = "ERR_INVALID_ARGUMENT"
    $Status = "invalid_argument"
    $ErrMsg = ("ERR_INVALID_ARGUMENT: invalid --env '{0}'" -f $EnvName)
    $ExitCode = 2
    Write-LifecycleResult
    exit $ExitCode
}

if (@("all", "gcp", "ecosystem", "onprem") -notcontains $Plane) {
    $ErrorCode = "ERR_INVALID_ARGUMENT"
    $Status = "invalid_argument"
    $ErrMsg = ("ERR_INVALID_ARGUMENT: invalid --plane '{0}'" -f $Plane)
    $ExitCode = 2
    Write-LifecycleResult
    exit $ExitCode
}

if ($MockLeftoverRaw -notmatch '^[0-9]+$') {
    $ErrorCode = "ERR_INVALID_ARGUMENT"
    $Status = "invalid_argument"
    $ErrMsg = "ERR_INVALID_ARGUMENT: --mock-leftover-count must be a non-negative integer"
    $ExitCode = 2
    Write-LifecycleResult
    exit $ExitCode
}
$MockLeftoverCount = [int]$MockLeftoverRaw

if ($MockQueryFail) {
    $QueryOk = $false
    $LeftoverCountJson = $null
    $ErrorCode = "ERR_RESOURCE_QUERY_FAILED"
    $Status = "failed"
    $ErrMsg = ("ERR_RESOURCE_QUERY_FAILED: resource-listing query failed for filter labels.env={0} AND labels.app={1}" -f $EnvName, $AppName)
    $ExitCode = 1
    Write-LifecycleResult
    exit $ExitCode
}

if ($MockLeftoverCount -gt 0) {
    $QueryOk = $true
    $LeftoverCountJson = $MockLeftoverCount
    $ErrorCode = "ERR_LEFTOVER_RESOURCES"
    $Status = "failed"
    $ErrMsg = ("ERR_LEFTOVER_RESOURCES: {0} leftover resource(s) remain matching labels.env={1} AND labels.app={2}" -f $MockLeftoverCount, $EnvName, $AppName)
    $ExitCode = 1
    Write-LifecycleResult
    exit $ExitCode
}

$liveInfra = [Environment]::GetEnvironmentVariable("ENABLE_LIVE_INFRA")
if ($ConfirmLive -and ($liveInfra -ne "1")) {
    $ErrorCode = "ERR_LIVE_INFRA_DISABLED"
    $Status = "blocked"
    $ErrMsg = "ERR_LIVE_INFRA_DISABLED: --confirm-live requires ENABLE_LIVE_INFRA=1"
    $ExitCode = 1
    Write-LifecycleResult
    exit $ExitCode
}

if ($Verb -eq "preview") {
    $Status = "planned"
}
elseif ($Verb -eq "destroy") {
    $Status = "cleaned_offline"
}
else {
    $verifyActive = [Environment]::GetEnvironmentVariable("VERIFY_LOCAL_ACTIVE")
    if ($verifyActive -eq "1") {
        $Status = "passed"
    }
    else {
        $PythonBin = Resolve-PythonBinary
        if ($null -eq $PythonBin) {
            $ErrorCode = "ERR_PYTHON_NOT_FOUND"
            $Status = "failed"
            $ErrMsg = "ERR_PYTHON_NOT_FOUND: python or python3 3.10+ is required"
            $ExitCode = 1
            Write-LifecycleResult
            exit $ExitCode
        }
        $RunnerPath = Join-Path (Join-Path $RepoRoot "scripts") "run_test_suite.py"
        $prevVerify = [Environment]::GetEnvironmentVariable("VERIFY_LOCAL_ACTIVE")
        [Environment]::SetEnvironmentVariable("VERIFY_LOCAL_ACTIVE", "1")
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $null = & $PythonBin -B -X utf8 $RunnerPath --skip-parity --json 2>$null
            $rc = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $prevPref
            [Environment]::SetEnvironmentVariable("VERIFY_LOCAL_ACTIVE", $prevVerify)
        }
        if ($rc -eq 0) {
            $Status = "passed"
        }
        else {
            $ErrorCode = "ERR_VERIFICATION_FAILED"
            $Status = "failed"
            $ErrMsg = "ERR_VERIFICATION_FAILED: offline verification suite failed"
            $ExitCode = 1
            Write-LifecycleResult
            exit $ExitCode
        }
    }
}

Write-LifecycleResult
exit $ExitCode
