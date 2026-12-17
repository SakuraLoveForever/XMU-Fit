$ErrorActionPreference = 'Stop'
$old = $env:RUSTUP_TOOLCHAIN
Push-Location (Join-Path $PSScriptRoot '..\..\desktop')
try {
    if (!(Test-Path node_modules)) {
        npm.cmd ci
        if ($LASTEXITCODE) { throw 'npm ci failed' }
    }
    npm.cmd run build
    if ($LASTEXITCODE) { throw 'React build failed' }
    $env:RUSTUP_TOOLCHAIN = '1.100.1'
    cargo build --manifest-path src-tauri/Cargo.toml --release --locked -j 4
    if ($LASTEXITCODE) { throw 'Tauri build failed' }
    Copy-Item -LiteralPath src-tauri/target/release/fitness.exe -Destination Fitness.exe -Force
} finally { $env:RUSTUP_TOOLCHAIN=$old; Pop-Location }
