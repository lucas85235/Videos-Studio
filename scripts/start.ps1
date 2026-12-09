# Inicia o Offscreen (API + interface) em http://127.0.0.1:8765
param([switch]$NoBrowser, [switch]$Dev)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$data = if ($env:VS_DATA_DIR) { $env:VS_DATA_DIR } else { Join-Path $env:USERPROFILE "VideosStudioData" }
$env:UV_PROJECT_ENVIRONMENT = Join-Path $data ".venv-backend"
$env:PYTHONUTF8 = "1"

# O app já no ar (o agente sempre ligado, ADR 0006, ou outra janela): só abre o navegador. Um segundo servidor não
# subiria (a porta está ocupada) e o uv sync abaixo falharia com os arquivos em uso.
$port = $env:VS_PORT
$dotenv = Join-Path $root ".env"
if (-not $port -and (Test-Path $dotenv)) {
    $found = Select-String -Path $dotenv -Pattern '^\s*VS_PORT\s*=\s*["'']?(\d+)' | Select-Object -First 1
    if ($found) { $port = $found.Matches[0].Groups[1].Value }
}
if (-not $port) { $port = "8765" }
$ProgressPreference = "SilentlyContinue"
$running = $false
try { $running = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "http://127.0.0.1:$port/api/health").StatusCode -eq 200 } catch { }
if ($running) {
    if ($Dev) {
        Write-Host "O Offscreen já está no ar na porta $port. Para desenvolver, pause o agente antes:" -ForegroundColor Yellow
        Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1 -Parar"
        exit 1
    }
    Write-Host "O Offscreen já está no ar: abrindo no navegador." -ForegroundColor Green
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$port/" }
    exit
}

# App atualizado com dependência nova (ex.: Alembic): sincroniza o venv uma vez, quando o uv.lock muda.
# --inexact não remove o que já está instalado (ex.: o Whisper local).
$lock = Join-Path $root "backend\uv.lock"
$stamp = Join-Path $env:UV_PROJECT_ENVIRONMENT ".uv-lock-sincronizado"
if ((Test-Path $lock) -and (Test-Path $env:UV_PROJECT_ENVIRONMENT)) {
    $hash = (Get-FileHash $lock -Algorithm SHA256).Hash
    $last = if (Test-Path $stamp) { (Get-Content $stamp -Raw).Trim() } else { "" }
    if ($hash -ne $last) {
        Write-Host "Atualizando as dependências do backend..." -ForegroundColor Yellow
        uv sync --project backend --extra asr --extra cutout --inexact
        if ($LASTEXITCODE -eq 0) { Set-Content -Path $stamp -Value $hash -Encoding ascii }
        else { Write-Host "Não deu para atualizar as dependências agora; rode scripts\setup.ps1." -ForegroundColor Red }
    }
}

if (-not (Test-Path (Join-Path $root "apps\web\dist\index.html"))) {
    Write-Host "Interface ainda não compilada; compilando..." -ForegroundColor Yellow
    npm run web:build
}

if ($Dev) {
    # Modo desenvolvimento: backend com recarga + Vite em http://127.0.0.1:5173
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; npm run web:dev"
    uv run --no-sync --project backend python -m studio serve --reload
    exit
}

$uvArgs = @("run", "--no-sync", "--project", "backend", "python", "-m", "studio", "serve")
if (-not $NoBrowser) { $uvArgs += "--open" }
uv @uvArgs
