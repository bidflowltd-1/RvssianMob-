param(
    [ValidateSet('Menu', 'Enable', 'Start', 'Status', 'Disable', 'Restart')]
    [string]$Action = 'Menu',
    [ValidateSet('XAUUSDm', 'BTCUSDm')]
    [string]$Symbol = 'XAUUSDm'
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$Hasher = [Security.Cryptography.SHA256]::Create()
try {
    $Digest = $Hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($ProjectRoot.ToLowerInvariant()))
    $Name = 'AurumBot-' + ([BitConverter]::ToString($Digest).Replace('-', '').Substring(0, 12))
} finally {
    $Hasher.Dispose()
}
$Python = Join-Path $ProjectRoot '.venv-mt5\Scripts\python.exe'
$PythonWindowless = Join-Path $ProjectRoot '.venv-mt5\Scripts\pythonw.exe'
$Launcher = Join-Path $ProjectRoot 'run_background.pyw'
$StartupFolder = [Environment]::GetFolderPath('Startup')
$ShortcutPath = Join-Path $StartupFolder ($Name + '.lnk')
$LogFile = Join-Path $ProjectRoot 'private\background.log'

function Test-AurumPort {
    $Client = New-Object Net.Sockets.TcpClient
    try {
        $Connection = $Client.BeginConnect('127.0.0.1', 8765, $null, $null)
        if (-not $Connection.AsyncWaitHandle.WaitOne(400)) { return $false }
        $Client.EndConnect($Connection)
        return $Client.Connected
    } catch {
        return $false
    } finally {
        $Client.Dispose()
    }
}

function Test-AurumEnvironment {
    if (-not (Test-Path $Python) -or -not (Test-Path $PythonWindowless) -or -not (Test-Path $Launcher)) {
        throw 'Run start-windows.bat once to install the Python environment, then try again.'
    }
    if (-not (Test-Path (Join-Path $ProjectRoot 'private\admin_token.txt'))) {
        throw 'Run start-windows.bat once to create your admin token before enabling startup.'
    }
    & $Python -c 'import MetaTrader5'
    if ($LASTEXITCODE -ne 0) { throw 'The MT5 package is unavailable. Run start-windows.bat to repair it.' }
}

function Start-AurumBackground {
    if (Test-AurumPort) {
        Write-Host 'Port 8765 is already in use. The current Aurum instance can keep running.'
        Write-Host 'To switch now, disarm in Aurum, close the old command window with Ctrl+C,'
        Write-Host 'then open background-control.bat and choose Start.'
        return
    }
    Test-AurumEnvironment
    $StartParameters = @{
        FilePath = $PythonWindowless
        ArgumentList = ('"{0}" --symbol {1}' -f $Launcher, $Symbol)
        WorkingDirectory = $ProjectRoot
    }
    Start-Process @StartParameters
    Write-Host 'Background start requested. Open Aurum on your phone to check the connection.'
    Write-Host 'Trading starts disarmed. Review the account and arm it from the app.'
}

function Restart-AurumBackground {
    $AllProcesses = @(Get-CimInstance Win32_Process)
    $LauncherPattern = '(?i)(?:^|\s)"?' + [regex]::Escape($Launcher) + '"?(?=\s|$)'
    $Parents = @($AllProcesses | Where-Object {
        $_.Name -in @('pythonw.exe', 'python.exe') -and $_.CommandLine -match $LauncherPattern
    })
    foreach ($Parent in $Parents) {
        # Only stop this project's exact launcher and its Python child processes.
        $Children = @($AllProcesses | Where-Object {
            $_.ParentProcessId -eq $Parent.ProcessId -and $_.Name -in @('pythonw.exe', 'python.exe')
        })
        Stop-Process -Id $Parent.ProcessId -ErrorAction SilentlyContinue
        foreach ($Child in $Children) {
            Stop-Process -Id $Child.ProcessId -ErrorAction SilentlyContinue
        }
    }
    for ($Attempt = 0; $Attempt -lt 15 -and (Test-AurumPort); $Attempt++) {
        Start-Sleep -Milliseconds 200
    }
    Start-AurumBackground
}

if ($Action -eq 'Menu') {
    Write-Host 'Aurum background controls'
    Write-Host '1  Enable startup at Windows sign-in'
    Write-Host '2  Start in the background now'
    Write-Host '3  Show status'
    Write-Host '4  Disable automatic startup'
    Write-Host '5  Restart this background run (starts trading disarmed)'
    Write-Host '6  Exit'
    $Choice = Read-Host 'Choose an option'
    $Choices = @{ '1' = 'Enable'; '2' = 'Start'; '3' = 'Status'; '4' = 'Disable'; '5' = 'Restart' }
    if (-not $Choices.ContainsKey($Choice)) { return }
    $Action = $Choices[$Choice]
}

try {
    switch ($Action) {
        'Enable' {
            Test-AurumEnvironment
            $Shell = New-Object -ComObject WScript.Shell
            $Shortcut = $Shell.CreateShortcut($ShortcutPath)
            $Shortcut.TargetPath = $PythonWindowless
            $Shortcut.Arguments = ('"{0}" --symbol {1}' -f $Launcher, $Symbol)
            $Shortcut.WorkingDirectory = $ProjectRoot
            $Shortcut.Description = 'Aurum MT5 bot. Starts disarmed when this Windows user signs in.'
            $Shortcut.Save()
            Write-Host 'Background startup enabled for your Windows sign-in.'
            Write-Host 'Keep Windows awake, signed in, and MT5 logged into your chosen account.'
            Start-AurumBackground
        }
        'Start' { Start-AurumBackground }
        'Restart' { Restart-AurumBackground }
        'Status' {
            Write-Host ('Automatic startup enabled: {0}' -f (Test-Path $ShortcutPath))
            Write-Host ('Local dashboard port reachable: {0}' -f (Test-AurumPort))
            Write-Host ('Startup shortcut: {0}' -f $ShortcutPath)
            Write-Host ('Background log: {0}' -f $LogFile)
        }
        'Disable' {
            if (Test-Path $ShortcutPath) { Remove-Item -LiteralPath $ShortcutPath }
            Write-Host 'Automatic startup disabled. The current run continues until Windows or Aurum is stopped.'
        }
    }
} catch {
    Write-Host ('Background setup failed: {0}' -f $_.Exception.Message)
    exit 1
}
