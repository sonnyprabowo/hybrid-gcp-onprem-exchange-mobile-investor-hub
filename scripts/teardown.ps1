Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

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

function Test-ScopedLabels {
    param(
        [string]$TargetEnv,
        [string]$RawLabels
    )
    $expectedEnv = ("env={0}" -f $TargetEnv)
    $expectedApp = ("app={0}" -f $AppName)
    $hasEnv = $false
    $hasApp = $false
    foreach ($part in ($RawLabels -split ',')) {
        $tok = $part.Trim()
        if ($tok -eq $expectedEnv) {
            $hasEnv = $true
        }
        elseif ($tok -eq $expectedApp) {
            $hasApp = $true
        }
        else {
            return $false
        }
    }
    return ($hasEnv -and $hasApp)
}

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
            script              = "teardown"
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
        [Console]::Out.WriteLine(("teardown verb={0} env={1} plane={2} mode={3} status={4} leftover_count={5}" -f $Verb, $EnvName, $Plane, $mode, $Status, $lcStr))
    }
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
    [Console]::Out.WriteLine('Usage: teardown.ps1 [--verb preview|create|change|destroy] [--env offline|sandbox|prod] [--plane all|gcp|ecosystem|onprem] [--confirm-live] [--mock-query-fail] [--mock-leftover-count N] [--resource-labels k=v,...] [--json]')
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

if (($Verb -eq "create") -or ($Verb -eq "change")) {
    $ErrorCode = "ERR_UNSUPPORTED_VERB"
    $Status = "unsupported_verb"
    $ErrMsg = "ERR_UNSUPPORTED_VERB: teardown only supports preview and destroy"
    $ExitCode = 2
    Write-LifecycleResult
    exit $ExitCode
}

if (($Verb -eq "destroy") -and ($EnvName -eq "prod")) {
    $ErrorCode = "ERR_PROD_DELETION_PROTECTED"
    $Status = "blocked"
    $ErrMsg = "ERR_PROD_DELETION_PROTECTED: prod teardown destroy is blocked by deletion_protection"
    $ExitCode = 1
    Write-LifecycleResult
    exit $ExitCode
}

if ($ResourceLabelsSet) {
    if (-not (Test-ScopedLabels -TargetEnv $EnvName -RawLabels $ResourceLabels)) {
        $ErrorCode = "ERR_FOREIGN_OR_UNLABELED_RESOURCE"
        $Status = "blocked"
        $ErrMsg = ("ERR_FOREIGN_OR_UNLABELED_RESOURCE: target labels must strictly match labels.env={0} AND labels.app={1}" -f $EnvName, $AppName)
        $ExitCode = 1
        Write-LifecycleResult
        exit $ExitCode
    }
}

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

if ($Verb -eq "destroy") {
    if ($EnvName -eq "sandbox") {
        $wifEnabled = [Environment]::GetEnvironmentVariable("ENABLE_WIF_DEPLOY")
        if ((-not $ConfirmLive) -or ($wifEnabled -ne "true")) {
            $ErrorCode = "ERR_LIVE_GUARD_REQUIRED"
            $Status = "blocked"
            $ErrMsg = "ERR_LIVE_GUARD_REQUIRED: live destroy in sandbox requires --confirm-live, ENABLE_WIF_DEPLOY=true, and ENABLE_LIVE_INFRA=1"
            $ExitCode = 1
            Write-LifecycleResult
            exit $ExitCode
        }
        $tfCmd = Get-Command terraform -ErrorAction SilentlyContinue
        if ($null -eq $tfCmd) {
            $ErrorCode = "ERR_LIVE_TOOLCHAIN_MISSING"
            $Status = "blocked"
            $ErrMsg = "ERR_LIVE_TOOLCHAIN_MISSING: live destroy requires terraform on PATH"
            $ExitCode = 1
            Write-LifecycleResult
            exit $ExitCode
        }
        $stacks = @()
        if ($Plane -eq "all") { $stacks = @("infra/gcp", "infra/ecosystem", "infra/onprem") }
        elseif ($Plane -eq "gcp") { $stacks = @("infra/gcp") }
        elseif ($Plane -eq "ecosystem") { $stacks = @("infra/ecosystem") }
        elseif ($Plane -eq "onprem") { $stacks = @("infra/onprem") }

        foreach ($stack in $stacks) {
            if (-not (Test-Path -Path (Join-Path $stack ".terraform") -PathType Container)) {
                $prevPref = $ErrorActionPreference
                $ErrorActionPreference = "Continue"
                try {
                    & $tfCmd.Source ("-chdir={0}" -f $stack) init -input=false | Out-Null
                    $initRc = $LASTEXITCODE
                }
                finally {
                    $ErrorActionPreference = $prevPref
                }
                if ($initRc -ne 0) {
                    $ErrorCode = "ERR_LIVE_EXECUTION_FAILED"
                    $Status = "failed"
                    $ErrMsg = ("ERR_LIVE_EXECUTION_FAILED: terraform init failed for {0}" -f $stack)
                    $ExitCode = 1
                    Write-LifecycleResult
                    exit $ExitCode
                }
            }
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                & $tfCmd.Source ("-chdir={0}" -f $stack) destroy -auto-approve -input=false ("-var=environment={0}" -f $EnvName) | Out-Null
                $tfRc = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $prevPref
            }
            if ($tfRc -ne 0) {
                $ErrorCode = "ERR_LIVE_EXECUTION_FAILED"
                $Status = "failed"
                $ErrMsg = ("ERR_LIVE_EXECUTION_FAILED: terraform destroy failed for {0}" -f $stack)
                $ExitCode = 1
                Write-LifecycleResult
                exit $ExitCode
            }
        }

        $gcloudCmd = Get-Command gcloud -ErrorAction SilentlyContinue
        if ($null -ne $gcloudCmd) {
            $filterExpr = ("labels.env={0} AND labels.app={1}" -f $EnvName, $AppName)
            $projectId = [Environment]::GetEnvironmentVariable("GCP_PROJECT_ID")
            if ([string]::IsNullOrWhiteSpace($projectId)) {
                $projectId = [Environment]::GetEnvironmentVariable("TF_VAR_project_id")
            }
            $gcloudArgs = @("asset", "search-all-resources", ("--query={0}" -f $filterExpr), "--format=value(name)")
            if (-not [string]::IsNullOrWhiteSpace($projectId)) {
                $gcloudArgs += ("--scope=projects/{0}" -f $projectId.Trim())
            }
            $prevPref = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                $assetOut = & $gcloudCmd.Source @gcloudArgs 2>$null
                $gcRc = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $prevPref
            }
            if ($gcRc -ne 0) {
                $QueryOk = $false
                $LeftoverCountJson = $null
                $ErrorCode = "ERR_RESOURCE_QUERY_FAILED"
                $Status = "failed"
                $ErrMsg = ("ERR_RESOURCE_QUERY_FAILED: live gcloud resource query failed for {0}" -f $filterExpr)
                $ExitCode = 1
                Write-LifecycleResult
                exit $ExitCode
            }
            $nonEmpty = @($assetOut | Where-Object { $_ -and ($_.Trim() -ne "") })
            if ($nonEmpty.Count -gt 0) {
                $QueryOk = $true
                $LeftoverCountJson = $nonEmpty.Count
                $ErrorCode = "ERR_LEFTOVER_RESOURCES"
                $Status = "failed"
                $ErrMsg = ("ERR_LEFTOVER_RESOURCES: {0} live leftover resource(s) remain matching {1}" -f $nonEmpty.Count, $filterExpr)
                $ExitCode = 1
                Write-LifecycleResult
                exit $ExitCode
            }
        }

        $Status = "destroyed_live"
    }
    else {
        $Status = "destroyed_offline"
    }
}
else {
    $Status = "planned"
}

Write-LifecycleResult
exit $ExitCode
