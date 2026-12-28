$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path $PSScriptRoot 'WorkerEndpoint.ps1')
. (Join-Path $PSScriptRoot 'WorkerBrowser.ps1')
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$install = Join-Path $env:LOCALAPPDATA 'AIQA\Worker'
$profiles = Join-Path $install 'profiles'
$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'worker-build.json') -Raw | ConvertFrom-Json
if ($manifest.build -notmatch '^[A-Za-z0-9_-]{1,80}$' -or $manifest.chrome_version -notmatch '^\d+\.\d+\.\d+\.\d+$') {
    throw 'Invalid AIQA Worker package.'
}
$destination = Join-Path $install $manifest.build
New-Item -ItemType Directory -Path $profiles -Force | Out-Null
if (-not (Test-Path -LiteralPath $destination)) {
    $stage = Join-Path $install ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    foreach ($entry in @('python', 'worker', 'Install-AIQAWorker.ps1', 'Start-AIQAWorker.ps1',
            'WorkerEndpoint.ps1', 'WorkerBrowser.ps1', 'WorkerManager.ps1', 'worker-build.json', 'chrome-for-testing.json')) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $entry) -Destination $stage -Recurse
    }
    $packagedBrowser = Join-Path $PSScriptRoot 'browser'
    if (Test-Path -LiteralPath $packagedBrowser) {
        Copy-Item -LiteralPath $packagedBrowser -Destination $stage -Recurse
    }
    Move-Item -LiteralPath $stage -Destination $destination
}
Initialize-AIQAWorkerBrowser $destination
$browserPath = Join-Path $destination 'browser\chrome-win64'
$chrome = Join-Path $browserPath 'chrome.exe'
$driver = Join-Path $destination 'browser\chromedriver-win64\chromedriver.exe'
if ((Get-Item -LiteralPath $chrome).VersionInfo.ProductVersion -ne $manifest.chrome_version -or
    (& $driver --version) -notmatch ('^ChromeDriver ' + [regex]::Escape($manifest.chrome_version) + ' ')) {
    throw 'The packaged Chrome and ChromeDriver versions do not match.'
}
$sandbox = Start-Process -FilePath (Join-Path $browserPath 'setup.exe') -ArgumentList ('"--configure-browser-in-directory=' + $browserPath + '"') -WindowStyle Hidden -Wait -PassThru
if ($sandbox.ExitCode -notin @(0, 78)) { throw 'Could not prepare the packaged Chrome sandbox.' }

$startScript = Join-Path $destination 'Start-AIQAWorker.ps1'
$windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$pendingConfig = $null
try {
    $inputSecret = Read-Host 'Paste Worker setup from AIQA Environment Setup' -AsSecureString
    $address = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($inputSecret)
    try { $pairing = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($address) | ConvertFrom-Json }
    catch { throw 'Use Copy worker setup in the AIQA portal and paste the complete value.' }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($address); $inputSecret.Dispose() }
    if ($pairing.project_id -notmatch '^[A-Za-z0-9_-]{1,80}$' -or
        $pairing.environment_id -notmatch '^[A-Za-z0-9_-]{1,80}$' -or
        $pairing.token -notmatch '^[a-f0-9]{32}\.[A-Za-z0-9_-]{43}$') {
        throw 'The AIQA Worker setup is invalid.'
    }
    $apiUrl = Get-AIQAWorkerEndpoint $pairing.api_url
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $binding = [Text.Encoding]::UTF8.GetBytes("$apiUrl|$($pairing.project_id)|$($pairing.environment_id)")
        $profile = ([BitConverter]::ToString($sha.ComputeHash($binding))).Replace('-', '').Substring(0, 24)
    } finally { $sha.Dispose() }
    $taskName = 'AIQA Worker ' + $identity.User.Value + ' ' + $profile
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing -and $existing.State -eq 'Running') {
        throw 'Finish any active execution and disconnect the old worker for this environment before replacing its pairing.'
    }
    $configPath = Join-Path $profiles ($profile + '.json')
    $pairingKey = ConvertTo-SecureString $pairing.token -AsPlainText -Force
    try {
        $pendingConfig = Join-Path $profiles ([guid]::NewGuid().ToString('N') + '.json')
        @{
            api_url = $apiUrl
            project_id = $pairing.project_id
            environment_id = $pairing.environment_id
            protected_token = ConvertFrom-SecureString $pairingKey
        } | ConvertTo-Json | Set-Content -LiteralPath $pendingConfig -Encoding UTF8
    } finally { $pairingKey.Dispose(); $pairing = $null }
    Write-Host "Checking pairing with $apiUrl"
    & $startScript -Check -ConfigPath $pendingConfig
    if (Test-Path -LiteralPath $configPath) { [IO.File]::Replace($pendingConfig, $configPath, $null) }
    else { Move-Item -LiteralPath $pendingConfig -Destination $configPath }
    $pendingConfig = $null

    $action = New-ScheduledTaskAction -Execute $windowsPowerShell -Argument ('-NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $startScript + '" -ConfigPath "' + $configPath + '"')
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.User.Value -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName $taskName
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'AIQA Worker.lnk'))
    $shortcut.TargetPath = $windowsPowerShell
    $shortcut.Arguments = '-NoLogo -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $destination 'WorkerManager.ps1') + '"'
    $shortcut.Save()
    Write-Host 'AIQA Worker installed. Refresh the worker status in Environment Setup, then select AIQA Worker in Test Execution.'
} finally {
    if ($pendingConfig -and (Test-Path -LiteralPath $pendingConfig)) {
        Remove-Item -LiteralPath $pendingConfig
    }
}
