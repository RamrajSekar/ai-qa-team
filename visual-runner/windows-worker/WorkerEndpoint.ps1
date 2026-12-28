function Get-AIQAWorkerEndpoint([string]$Value) {
    $endpoint = $null
    if ($Value -notmatch '^[A-Za-z0-9._:/\[\]-]+$' -or
        ($Value -split '/') -contains '..' -or ($Value -split '/') -contains '.' -or
        -not [Uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$endpoint) -or
        ($endpoint.Scheme -ne 'https' -and ($endpoint.Scheme -ne 'http' -or
            $endpoint.DnsSafeHost -notin @('127.0.0.1', '::1', 'localhost')))) {
        throw 'Use the HTTPS API address from the AIQA portal, or a loopback address for local development.'
    }
    return $endpoint.AbsoluteUri.TrimEnd('/')
}
