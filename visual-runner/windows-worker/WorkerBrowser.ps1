function Initialize-AIQAWorkerBrowser([string]$Destination) {
    $browser = Join-Path $Destination 'browser'
    if (Test-Path -LiteralPath $browser) { return }
    $manifest = Get-Content -LiteralPath (Join-Path $Destination 'chrome-for-testing.json') -Raw | ConvertFrom-Json
    if ($manifest.version -notmatch '^\d+\.\d+\.\d+\.\d+$') { throw 'Invalid Chrome package version.' }
    $stage = Join-Path $Destination ([guid]::NewGuid().ToString('N'))
    $extracted = Join-Path $stage 'browser'
    New-Item -ItemType Directory -Path $extracted -Force | Out-Null
    try {
        foreach ($component in @('chrome', 'chromedriver')) {
            $hash = $manifest.("${component}_sha256")
            if ($hash -notmatch '^[0-9a-f]{64}$') { throw 'Invalid Chrome package checksum.' }
            $name = "$component-win64.zip"
            $file = Join-Path $stage $name
            Write-Host "Downloading $component for the AIQA Worker (first setup only)."
            Invoke-WebRequest -UseBasicParsing -TimeoutSec 180 -Uri "https://storage.googleapis.com/chrome-for-testing-public/$($manifest.version)/win64/$name" -OutFile $file
            if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $hash) {
                throw "Could not verify the downloaded $component package."
            }
            Expand-Archive -LiteralPath $file -DestinationPath $extracted
        }
        Move-Item -LiteralPath $extracted -Destination $browser
    } finally {
        $resolvedStage = (Resolve-Path -LiteralPath $stage).Path
        $resolvedRoot = (Resolve-Path -LiteralPath $Destination).Path.TrimEnd('\') + '\'
        if ($resolvedStage.StartsWith($resolvedRoot, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedStage -Recurse -Force
        }
    }
}
