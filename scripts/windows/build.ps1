param([switch]$CompileOnly)
$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "../..")
try {
    $python = ".venv/Scripts/python.exe"
    & $python .github/release.py stamp
    if ($LASTEXITCODE) { throw "Version stamp failed" }
    if (!(Test-Path desktop/node_modules)) {
        npm.cmd --prefix desktop ci
        if ($LASTEXITCODE) { throw "npm ci failed" }
    }
    npm.cmd --prefix desktop run build
    if ($LASTEXITCODE) { throw "Desktop build failed" }
    npm.cmd --prefix desktop run build -- --mode browser --outDir web
    if ($LASTEXITCODE) { throw "Browser build failed" }
    cargo +1.100.1 build --manifest-path desktop/src-tauri/Cargo.toml --release --locked -j 4
    if ($LASTEXITCODE) { throw "Tauri build failed" }
    if (!$CompileOnly) {
        & $python desktop/package_ci.py
        if ($LASTEXITCODE) { throw "Packaging failed" }
    }
} finally { Pop-Location }
