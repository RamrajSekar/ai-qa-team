$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()

$installer = Join-Path $PSScriptRoot 'Install-AIQAWorker.ps1'
$form = New-Object Windows.Forms.Form
$form.Text = 'AIQA Worker Setup'
$form.ClientSize = New-Object Drawing.Size(510, 218)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false

$instructions = New-Object Windows.Forms.Label
$instructions.Text = 'In AIQA, open Environment Setup, choose Execution, then click Connect worker and Copy worker setup. Paste the setup below.'
$instructions.SetBounds(18, 16, 474, 46)
$form.Controls.Add($instructions)

$setup = New-Object Windows.Forms.TextBox
$setup.AccessibleName = 'Worker setup from AIQA'
$setup.UseSystemPasswordChar = $true
$setup.MaxLength = 4096
$setup.SetBounds(18, 68, 474, 28)
$form.Controls.Add($setup)

$status = New-Object Windows.Forms.Label
$status.SetBounds(18, 106, 474, 55)
$form.Controls.Add($status)

$installButton = New-Object Windows.Forms.Button
$installButton.Text = 'Install and connect'
$installButton.Enabled = $false
$installButton.SetBounds(228, 169, 148, 32)
$form.Controls.Add($installButton)
$form.AcceptButton = $installButton

$closeButton = New-Object Windows.Forms.Button
$closeButton.Text = 'Close'
$closeButton.SetBounds(386, 169, 106, 32)
$form.Controls.Add($closeButton)

$script:installation = $null
$script:invocation = $null
$script:finished = $false
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 250

$setup.Add_TextChanged({ $installButton.Enabled = -not $finished -and -not $invocation -and $setup.TextLength -gt 0 })
$closeButton.Add_Click({ $form.Close() })
$form.Add_FormClosing({ param($sender, $event) if ($invocation) { $event.Cancel = $true } })

$installButton.Add_Click({
    try {
        $secret = ConvertTo-SecureString $setup.Text.Trim() -AsPlainText -Force
        $setup.Clear()
        $setup.Enabled = $false
        $closeButton.Enabled = $false
        $status.Text = 'Installing and checking your connection. Setup uses installed Chrome when available and downloads any missing components.'
        $script:installation = [PowerShell]::Create()
        [void]$installation.AddCommand($installer).AddParameter('PairingSetup', $secret)
        $script:invocation = $installation.BeginInvoke()
        $timer.Start()
    } catch {
        if ($installation) { $installation.Dispose(); $script:installation = $null }
        $setup.Enabled = $true
        $closeButton.Enabled = $true
        $status.Text = 'Setup could not start. Paste your worker setup again and retry.'
    }
})

$timer.Add_Tick({
    if (-not $invocation.IsCompleted) { return }
    $timer.Stop()
    try {
        [void]$installation.EndInvoke($invocation)
        if ($installation.HadErrors) { throw 'Installation did not finish.' }
        $script:finished = $true
        $status.Text = 'Worker installed and connected. Refresh its status in AIQA, then choose AIQA Worker in Test Execution.'
    } catch {
        $status.Text = 'Setup did not finish. Check your internet connection and copy the worker setup from the correct AIQA environment, then retry.'
    } finally {
        $installation.Dispose()
        $script:installation = $null
        $script:invocation = $null
        $closeButton.Enabled = $true
        $setup.Enabled = -not $finished
    }
})

try { [void]$form.ShowDialog() }
finally { $timer.Dispose(); $form.Dispose() }
