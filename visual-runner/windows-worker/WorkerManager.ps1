$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$profileRoot = Join-Path $env:LOCALAPPDATA 'AIQA\Worker\profiles'
$powerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$installer = Join-Path $PSScriptRoot 'Install-AIQAWorker.ps1'
$connections = @()

$form = New-Object Windows.Forms.Form
$form.Text = 'AIQA Worker'
$form.ClientSize = New-Object Drawing.Size(520, 178)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false

$title = New-Object Windows.Forms.Label
$title.Text = 'Paired environment'
$title.SetBounds(16, 15, 480, 20)
$form.Controls.Add($title)
$selector = New-Object Windows.Forms.ComboBox
$selector.DropDownStyle = 'DropDownList'
$selector.AccessibleName = 'Paired environment'
$selector.SetBounds(16, 37, 488, 28)
$form.Controls.Add($selector)

$status = New-Object Windows.Forms.Label
$status.SetBounds(16, 75, 488, 36)
$form.Controls.Add($status)
$connect = New-Object Windows.Forms.Button
$connect.Text = 'Connect environment'
$connect.SetBounds(16, 126, 150, 30)
$form.Controls.Add($connect)
$start = New-Object Windows.Forms.Button
$start.Text = 'Start selected worker'
$start.SetBounds(177, 126, 150, 30)
$form.Controls.Add($start)
$refresh = New-Object Windows.Forms.Button
$refresh.Text = 'Refresh'
$refresh.SetBounds(339, 126, 100, 30)
$form.Controls.Add($refresh)

function Update-WorkerStatus {
    $start.Enabled = $false
    if ($selector.SelectedIndex -lt 0) {
        $status.Text = 'No paired environments. Connect using setup from the AIQA portal.'
        return
    }
    $connection = $connections[$selector.SelectedIndex]
    $task = Get-ScheduledTask -TaskName $connection.Task -ErrorAction SilentlyContinue
    if (-not $task) {
        $status.Text = 'Worker setup is incomplete. Connect this environment again.'
    } elseif ($task.State -eq 'Running') {
        $status.Text = 'Worker started on this PC. Check its online status in the portal.'
    } else {
        $status.Text = 'Worker is stopped.'
        $start.Enabled = $task.State -eq 'Ready'
    }
}

function Update-WorkerConnections {
    $previous = if ($selector.SelectedIndex -ge 0) { $connections[$selector.SelectedIndex].Task } else { $null }
    $script:connections = @(Get-ChildItem -LiteralPath $profileRoot -Filter '*.json' -File -ErrorAction SilentlyContinue |
        Where-Object { $_.BaseName -match '^[A-F0-9]{24}$' } |
        ForEach-Object {
            try {
                $profile = Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json
                [pscustomobject]@{
                    Label = "$($profile.project_id) / $($profile.environment_id) - $($profile.api_url)"
                    Task = 'AIQA Worker ' + $identity.User.Value + ' ' + $_.BaseName
                }
            } catch { return }
        })
    $selector.Items.Clear()
    foreach ($connection in $connections) { $null = $selector.Items.Add($connection.Label) }
    if ($selector.Items.Count -gt 0) {
        $index = 0
        for ($position = 0; $position -lt $connections.Count; $position++) {
            if ($connections[$position].Task -eq $previous) { $index = $position }
        }
        $selector.SelectedIndex = $index
    }
    Update-WorkerStatus
}

$selector.Add_SelectedIndexChanged({ Update-WorkerStatus })
$refresh.Add_Click({ Update-WorkerConnections })
$start.Add_Click({
    try {
        Start-ScheduledTask -TaskName $connections[$selector.SelectedIndex].Task
        Update-WorkerStatus
    } catch { $status.Text = 'Could not start this worker. Check Windows Task Scheduler.' }
})
$connect.Add_Click({
    $arguments = '-NoLogo -NoProfile -NoExit -ExecutionPolicy Bypass -File "' + $installer + '"'
    Start-Process -FilePath $powerShell -ArgumentList $arguments -WindowStyle Normal
    $status.Text = 'Paste the portal setup into the private prompt, then refresh.'
})
Update-WorkerConnections
$null = $form.ShowDialog()
