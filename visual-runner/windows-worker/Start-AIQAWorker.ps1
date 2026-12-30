param([Parameter(Mandatory)][string]$ConfigPath, [switch]$Check)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot 'WorkerEndpoint.ps1')
. (Join-Path $PSScriptRoot 'WorkerBrowser.ps1')
$config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
$apiUrl = Get-AIQAWorkerEndpoint $config.api_url
if ($config.project_id -notmatch '^[A-Za-z0-9_-]{1,80}$' -or
    $config.environment_id -notmatch '^[A-Za-z0-9_-]{1,80}$') {
    throw 'Invalid AIQA pairing configuration.'
}
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$mutex = $null

try {
    if (-not $Check) {
        $profile = [IO.Path]::GetFileNameWithoutExtension($ConfigPath)
        $mutex = New-Object System.Threading.Mutex($false, "Local\AIQA.Worker.$sid.$profile")
        try { $acquired = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $acquired = $true }
        if (-not $acquired) { return }
    }

    $browser = Get-AIQAWorkerBrowser $PSScriptRoot
    $launch = New-Object System.Diagnostics.ProcessStartInfo
    $launch.FileName = Join-Path $PSScriptRoot 'python\python.exe'
    $launch.WorkingDirectory = Join-Path $PSScriptRoot 'worker'
    $launch.Arguments = '-I -B "' + (Join-Path $launch.WorkingDirectory 'project_device_worker.py') + '"' +
        ' --api "' + $apiUrl + '" --project ' + $config.project_id +
        ' --environment ' + $config.environment_id +
        ' --chrome "' + $browser.chrome + '" --driver "' + $browser.driver + '" --token-stdin'
    if ($browser.installed) { $launch.Arguments += ' --installed-chrome' }
    if ($Check) { $launch.Arguments += ' --check' }
    $launch.UseShellExecute = $false
    $launch.CreateNoWindow = $true
    $launch.RedirectStandardInput = $true
    $worker = [System.Diagnostics.Process]::Start($launch)
    try {
        $secret = ConvertTo-SecureString $config.protected_token
        $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
        try {
            $worker.StandardInput.WriteLine([Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer))
        } finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
            $secret.Dispose()
            $worker.StandardInput.Close()
        }
        $worker.WaitForExit()
        if ($worker.ExitCode -ne 0) { throw 'AIQA Worker stopped. Check pairing and Test Execution in the portal.' }
    } finally {
        if (-not $worker.HasExited) { $worker.Kill(); $worker.WaitForExit() }
        $worker.Dispose()
    }
} finally {
    if ($mutex) {
        if ($acquired) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
