param(
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$workspace = Join-Path ([System.IO.Path]::GetTempPath()) ('pubg-query-package-' + [guid]::NewGuid())
$release = Join-Path $project 'release'
New-Item -ItemType Directory -Path $workspace, $release -Force | Out-Null

Push-Location $project
try {
    & $Python -c 'import platform, sys; sys.exit(0 if sys.platform == "win32" and platform.machine().lower() == "amd64" else 1)'
    if ($LASTEXITCODE -ne 0) { throw 'Use Windows x64 Python to build the desktop package.' }

    $buildArguments = @(
        '--noconfirm', '--onefile', '--windowed', '--noupx', '--name', 'PUBG-Query'
        '--distpath', (Join-Path $workspace 'dist'), '--workpath', (Join-Path $workspace 'work'), '--specpath', $workspace
        '--add-data', ('{0}:static' -f (Join-Path $project 'static'))
        '--add-data', ('{0}:.' -f (Join-Path $project 'CHANGELOG.json'))
        '--hidden-import', 'uvicorn.logging', '--hidden-import', 'uvicorn.loops.auto'
        '--hidden-import', 'uvicorn.protocols.http.auto', '--hidden-import', 'uvicorn.protocols.websockets.auto'
        '--hidden-import', 'uvicorn.lifespan.on', 'run_desktop.py'
    )
    & $Python -m PyInstaller @buildArguments
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

    $exe = Join-Path $release 'PUBG-Query.exe'
    Copy-Item -LiteralPath (Join-Path $workspace 'dist/PUBG-Query.exe') -Destination $exe
    Get-FileHash -LiteralPath $exe -Algorithm SHA256
}
finally {
    Pop-Location
}
