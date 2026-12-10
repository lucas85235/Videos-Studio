# Inicia o Offscreen (API + interface) em http://127.0.0.1:8765
param([switch]$NoBrowser, [switch]$Dev)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$data = if ($env:VS_DATA_DIR) { $env:VS_DATA_DIR } else { Join-Path $env:USERPROFILE "VideosStudioData" }
$env:UV_PROJECT_ENVIRONMENT = Join-Path $data ".venv-backend"
$env:PYTHONUTF8 = "1"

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

# Interface compilada (apps\web\dist): compila quando falta e, fora do -Dev (lá o Vite serve o código direto), de novo
# quando algo de que ela depende é mais novo que a última compilação. Assim uma atualização do código (git pull,
# merge, troca de ramo) aparece no app na próxima vez que ele abre.
function Test-InterfaceDesatualizada([string]$Root) {
    $index = Join-Path $Root "apps\web\dist\index.html"
    if (-not (Test-Path $index)) { return $true }
    $compilada = (Get-Item $index).LastWriteTimeUtc
    # A web importa o renderer (@vstudio/renderer). As pastas contam também: apagar um arquivo muda a data delas, e
    # essa data é lida na própria pasta (na listagem da pasta-mãe o NTFS só a atualiza depois).
    $pastas = @("apps\web\src", "renderer\src") | ForEach-Object { Join-Path $Root $_ } | Where-Object { Test-Path $_ }
    $arquivos = @("apps\web\index.html", "apps\web\package.json", "apps\web\tsconfig.json", "apps\web\vite.config.ts",
        "renderer\package.json", "package.json", "package-lock.json") |
        ForEach-Object { Join-Path $Root $_ } | Where-Object { Test-Path $_ }
    $itens = @($pastas | Get-Item) + @($pastas | Get-ChildItem -Recurse -Force -ErrorAction SilentlyContinue) +
        @($arquivos | Get-Item)
    $datas = $itens | ForEach-Object {
        if ($_.PSIsContainer) { [IO.Directory]::GetLastWriteTimeUtc($_.FullName) } else { $_.LastWriteTimeUtc }
    }
    return [bool]($datas | Where-Object { $_ -gt $compilada } | Select-Object -First 1)
}

$motivo = $null
if (-not (Test-Path (Join-Path $root "apps\web\dist\index.html"))) {
    $motivo = "Interface ainda não compilada; compilando..."
} elseif (-not $Dev) {
    try {
        if (Test-InterfaceDesatualizada $root) { $motivo = "A interface mudou desde a última compilação; compilando de novo..." }
    } catch { $motivo = $null }  # sem conseguir conferir, abre com a interface que já existe
}
if ($motivo) {
    Write-Host $motivo -ForegroundColor Yellow
    npm run web:build
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Não deu para compilar a interface; se faltar dependência do Node, rode scripts\setup.ps1." -ForegroundColor Red
    }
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
