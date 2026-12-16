[CmdletBinding()]
param(
    [string]$ApiBase = 'https://tbzm339co3.execute-api.us-east-1.amazonaws.com',

    [string]$OutputPath = (Join-Path ([Environment]::GetFolderPath('Desktop')) ('car-doctor-amplify-{0:yyyyMMdd-HHmmss}.zip' -f (Get-Date)))
)

$ErrorActionPreference = 'Stop'
$ApiBase = $ApiBase.TrimEnd('/')
if ($ApiBase -cnotmatch '^https://[a-z0-9]+\.execute-api\.us-east-1\.amazonaws\.com(?:/[\w-]+)?$') {
    throw 'ApiBase must be the API Gateway invoke URL, including the stage if needed.'
}

$distPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'dist'
$output = [IO.Path]::GetFullPath($OutputPath)
$config = @{ apiBase = $ApiBase } | ConvertTo-Json -Compress
$configBytes = [Text.Encoding]::UTF8.GetBytes("window.CAR_DOCTOR_CONFIG = $config;`n")

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$file = [IO.File]::Open($output, [IO.FileMode]::CreateNew)
try {
    $zip = [IO.Compression.ZipArchive]::new($file, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($name in @('index.html', 'style.css', 'appearance.js', 'auth.js', 'app.js')) {
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $distPath $name), $name) | Out-Null
        }
        $entry = $zip.CreateEntry('deployment-config.js').Open()
        try {
            $entry.Write($configBytes, 0, $configBytes.Length)
        } finally {
            $entry.Dispose()
        }
    } finally {
        $zip.Dispose()
    }
} finally {
    $file.Dispose()
}

Write-Output $output
