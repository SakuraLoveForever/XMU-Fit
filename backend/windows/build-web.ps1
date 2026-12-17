$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..\..\desktop')
try {
    if (!(Test-Path node_modules)) {
        npm.cmd ci
        if ($LASTEXITCODE) { throw 'npm ci failed' }
    }
    npm.cmd run build -- --mode browser --outDir web
    if ($LASTEXITCODE) { throw 'Browser build failed' }
} finally { Pop-Location }
