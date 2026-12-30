function Get-AIQAInstalledChrome {
    foreach ($root in @($env:ProgramW6432, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA)) {
        if (-not $root) { continue }
        $path = Join-Path $root 'Google\Chrome\Application\chrome.exe'
        if (Test-Path -LiteralPath $path -PathType Leaf) { return $path }
    }
}

function Get-AIQAInstalledDriver([string]$Destination, [string]$Build, $Manifest) {
    $cache = Join-Path $Destination 'drivers'
    $cached = Get-ChildItem -LiteralPath $cache -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' -and
                       $_.Name.StartsWith("$Build.", [StringComparison]::Ordinal) -and
                       (Test-Path -LiteralPath (Join-Path $_.FullName 'chromedriver.exe') -PathType Leaf) } |
        Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
    if ($cached) { return Join-Path $cached.FullName 'chromedriver.exe' }

    $driverVersion = [string]$Manifest.version
    if (-not $driverVersion.StartsWith("$Build.", [StringComparison]::Ordinal)) {
        $uri = "https://googlechromelabs.github.io/chrome-for-testing/LATEST_RELEASE_$Build"
        $release = Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 -MaximumRedirection 0 -Uri $uri
        $driverVersion = ([string]$release.Content).Trim()
    }
    if ($driverVersion -notmatch '^\d+\.\d+\.\d+\.\d+$' -or
        -not $driverVersion.StartsWith("$Build.", [StringComparison]::Ordinal)) {
        throw 'Chrome for Testing did not publish a driver for the installed Chrome build.'
    }
    $directory = Join-Path $cache $driverVersion
    $driver = Join-Path $directory 'chromedriver.exe'
    if (Test-Path -LiteralPath $driver -PathType Leaf) { return $driver }

    $stage = Join-Path $cache ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    try {
        $archive = Join-Path $stage 'chromedriver-win64.zip'
        Write-Host 'Downloading ChromeDriver for your installed Chrome.'
        $uri = "https://storage.googleapis.com/chrome-for-testing-public/$driverVersion/win64/chromedriver-win64.zip"
        Invoke-WebRequest -UseBasicParsing -TimeoutSec 90 -MaximumRedirection 0 -OutFile $archive -Uri $uri
        if ($driverVersion -eq $Manifest.version -and
            (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Manifest.chromedriver_sha256) {
            throw 'Could not verify the downloaded ChromeDriver package.'
        }
        Expand-Archive -LiteralPath $archive -DestinationPath $stage
        if (-not (Test-Path -LiteralPath $driver -PathType Leaf)) {
            Move-Item -LiteralPath (Join-Path $stage 'chromedriver-win64') -Destination $directory
        }
        return $driver
    } finally {
        $resolvedStage = (Resolve-Path -LiteralPath $stage).Path
        $resolvedCache = (Resolve-Path -LiteralPath $cache).Path.TrimEnd('\') + '\'
        if ($resolvedStage.StartsWith($resolvedCache, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedStage -Recurse -Force
        }
    }
}

function Get-AIQAWorkerBrowser([string]$Destination) {
    $manifest = Get-Content -LiteralPath (Join-Path $Destination 'chrome-for-testing.json') -Raw | ConvertFrom-Json
    $installed = Get-AIQAInstalledChrome
    if ($installed) {
        $version = (Get-Item -LiteralPath $installed).VersionInfo.ProductVersion
        if ($version -match '^(?<build>\d+\.\d+\.\d+)\.\d+$' -and [version]$version -ge [version]'115.0') {
            try {
                $build = $Matches.build
                $driver = Get-AIQAInstalledDriver $Destination $build $manifest
                if ((& $driver --version) -notmatch ('^ChromeDriver ' + [regex]::Escape($build) + '\.\d+ ')) {
                    throw 'ChromeDriver does not match the installed Chrome build.'
                }
                return @{ chrome = $installed; driver = $driver; installed = $true }
            } catch {
                Write-Host 'No compatible driver could be prepared for installed Chrome. Using Chrome for Testing.'
            }
        }
    }

    Initialize-AIQAWorkerBrowser $Destination
    $browser = Join-Path $Destination 'browser'
    $chromePath = Join-Path $browser 'chrome-win64'
    $chrome = Join-Path $chromePath 'chrome.exe'
    $driver = Join-Path $browser 'chromedriver-win64\chromedriver.exe'
    if ((Get-Item -LiteralPath $chrome).VersionInfo.ProductVersion -ne $manifest.version -or
        (& $driver --version) -notmatch ('^ChromeDriver ' + [regex]::Escape($manifest.version) + ' ')) {
        throw 'The packaged Chrome and ChromeDriver versions do not match.'
    }
    $sandboxArgument = '"--configure-browser-in-directory=' + $chromePath + '"'
    $sandbox = Start-Process -FilePath (Join-Path $chromePath 'setup.exe') -ArgumentList $sandboxArgument -WindowStyle Hidden -Wait -PassThru
    if ($sandbox.ExitCode -notin @(0, 78)) { throw 'Could not prepare the packaged Chrome sandbox.' }
    return @{ chrome = $chrome; driver = $driver; installed = $false }
}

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
