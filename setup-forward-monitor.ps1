param(
    [switch]$Run,
    [string]$Database,
    [string]$Python
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$store = Join-Path $env:LOCALAPPDATA 'Aurum\monitoring'
$configFile = Join-Path $store 'config.json'
$secretFile = Join-Path $store 'github-token.dpapi'
$exporter = Join-Path $root 'export_forward_scorecard.py'
$taskName = 'Aurum forward scorecard export'

function Publish-Scorecard {
    $config = Get-Content -Raw -LiteralPath $configFile | ConvertFrom-Json
    $secure = Get-Content -Raw -LiteralPath $secretFile | ConvertTo-SecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $env:AURUM_MONITOR_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
        $arguments = @($exporter, '--db', $config.database, '--publish')
        if ($config.account -and $config.server) {
            $arguments += @('--account', [string]$config.account, '--server', [string]$config.server)
        }
        & $config.python @arguments
        if ($LASTEXITCODE -ne 0) { throw 'Scorecard export failed; task returned a failure.' }
    } finally {
        Remove-Item Env:AURUM_MONITOR_TOKEN -ErrorAction SilentlyContinue
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
}

if ($Run) {
    Publish-Scorecard
    exit
}

if (-not $Database) {
    $installed = Join-Path $env:LOCALAPPDATA 'Aurum\data\prospective-v1.sqlite'
    $source = Join-Path $root 'private\prospective-v1.sqlite'
    $available = @(@($installed, $source) | Where-Object { Test-Path -LiteralPath $_ })
    if ($available.Count -ne 1) { throw 'Specify -Database with the exact active prospective-v1.sqlite path.' }
    $Database = $available[0]
}
if (-not $Python) {
    $venv = Join-Path $root '.venv-mt5\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { $Python = $venv } else { $Python = (Get-Command python.exe).Source }
}
$Database = (Resolve-Path -LiteralPath $Database).Path
$Python = (Resolve-Path -LiteralPath $Python).Path
$account = Read-Host 'MT5 account ID (leave blank only if database has one account)'
$server = if ($account) { Read-Host 'MT5 server (exact name, stored locally only)' } else { '' }
if ($account -and (-not $server -or $account -notmatch '^\d+$')) { throw 'Account and server must both be valid.' }

Write-Host 'Use a GitHub fine-grained token limited to bidflowltd-1/aurum-monitoring with Contents read/write.'
$token = Read-Host 'GitHub monitoring token' -AsSecureString
New-Item -ItemType Directory -Path $store -Force | Out-Null
$token | ConvertFrom-SecureString | Set-Content -LiteralPath $secretFile
@{database=$Database; python=$Python; account=$account; server=$server} | ConvertTo-Json | Set-Content -LiteralPath $configFile

# Verify actual end-to-end publishing before scheduling.
Publish-Scorecard
$script = $MyInvocation.MyCommand.Path
$arg = '-NoProfile -NonInteractive -File "' + $script + '" -Run'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg -WorkingDirectory $root
$daily = New-ScheduledTaskTrigger -Daily -At 7am
$logon = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger @($daily,$logon) -Settings $settings -Principal $principal -Force | Out-Null
Write-Host 'Daily export and sign-in catch-up scheduled. Keep Windows signed in and awake.'
