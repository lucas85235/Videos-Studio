# Deixa o agente do Offscreen sempre ligado (ADR 0006, fase 0): o app sobe sozinho quando você entra no Windows,
# volta se cair ou travar e, na tomada, o notebook não suspende.
#
#   powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1            # instala e liga
#   powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1 -Status    # mostra como está
#   powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1 -Parar     # pausa: o app fecha e não volta sozinho
#   powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1 -Ligar     # tira a pausa
#   powershell -ExecutionPolicy Bypass -File scripts\agente-sempre-ligado.ps1 -Remover   # desinstala e devolve a energia como era
#
# Opções: -DataDir PASTA (pasta de dados fora do padrão), -SemEnergia (instala sem mexer na energia) e -Simular
# (mostra o que faria, sem mudar nada).
#
# A instalação:
# 1. cria a tarefa "Offscreen Agente" no Agendador: ao entrar no Windows, sobe o supervisor (backend\studio\supervisor.py),
#    que mantém o servidor do app no ar, sem janela, e o sobe de novo se ele cair;
# 2. cria a tarefa "Offscreen Vigia": a cada 5 min confere se o supervisor está vivo e se o servidor responde; se o
#    servidor travou, derruba, e o supervisor sobe outro;
# 3. energia, só na tomada (na bateria nada muda): fechar a tampa não faz nada, e o computador não suspende nem
#    hiberna por inatividade. Os valores de antes ficam em <dados>\agente\energia-antes.json e voltam com -Remover.
#
# As tarefas rodam só com você logado (sem senha guardada), como a das rotinas. Logs em <dados>\logs\: agente.log (o
# servidor), supervisor.log e vigia.log.
param(
    [switch]$Status,
    [switch]$Parar,
    [switch]$Ligar,
    [switch]$Remover,
    [switch]$SemEnergia,
    [switch]$Simular,
    [string]$DataDir = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$taskAgent = "Offscreen Agente"
$taskWatch = "Offscreen Vigia"

function Get-DotEnvValue([string]$name) {
    $file = Join-Path $root ".env"
    if (-not (Test-Path $file)) { return "" }
    foreach ($line in Get-Content $file -Encoding UTF8) {
        if ($line -match "^\s*(export\s+)?$name\s*=\s*(.*)$") { return $Matches[2].Trim().Trim('"').Trim("'") }
    }
    return ""
}

# Pasta de dados: a do parâmetro, a da variável VS_DATA_DIR, a do .env ou a padrão (como o app).
if (-not $DataDir) { $DataDir = $env:VS_DATA_DIR }
if (-not $DataDir) { $DataDir = Get-DotEnvValue "VS_DATA_DIR" }
if (-not $DataDir) { $DataDir = Join-Path $env:USERPROFILE "VideosStudioData" }
$DataDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDir).TrimEnd('\')
if ($DataDir.EndsWith(":")) { $DataDir += "\." }  # raiz do disco: sem a barra no fim, que escaparia as aspas
$agentDir = Join-Path $DataDir "agente"
$stopFlag = Join-Path $agentDir "parado"
$energyFile = Join-Path $agentDir "energia-antes.json"

# O ambiente Python do app (o mesmo do start.ps1).
$baseData = if ($env:VS_DATA_DIR) { $env:VS_DATA_DIR } else { Join-Path $env:USERPROFILE "VideosStudioData" }
$venvs = @()
if ($env:UV_PROJECT_ENVIRONMENT) { $venvs += $env:UV_PROJECT_ENVIRONMENT }
$venvs += (Join-Path $DataDir ".venv-backend")
$venvs += (Join-Path $baseData ".venv-backend")
$venv = $venvs | Where-Object { Test-Path (Join-Path $_ "Scripts\pythonw.exe") } | Select-Object -First 1
if (-not $venv) {
    Write-Host "O ambiente do app não foi encontrado. Rode scripts\setup.ps1 (ou abra o app uma vez pelo iniciar.cmd)." -ForegroundColor Red
    exit 1
}
$python = Join-Path $venv "Scripts\python.exe"
$pythonw = Join-Path $venv "Scripts\pythonw.exe"
$env:PYTHONUTF8 = "1"

function Invoke-Supervisor([string]$command) {
    & $python -X utf8 -m studio.supervisor $command --data-dir $DataDir
    if ($LASTEXITCODE -ne 0) { Write-Host "O comando '$command' do supervisor falhou (código $LASTEXITCODE)." -ForegroundColor Red }
}

# ----------------------------------------------------------------------------- energia

$energySettings = @(
    @{ Key = "lid_ac"; Sub = "SUB_BUTTONS"; Setting = "LIDACTION"; Text = "fechar a tampa na tomada não faz nada" },
    @{ Key = "sleep_ac"; Sub = "SUB_SLEEP"; Setting = "STANDBYIDLE"; Text = "na tomada, não suspende por inatividade" },
    @{ Key = "hibernate_ac"; Sub = "SUB_SLEEP"; Setting = "HIBERNATEIDLE"; Text = "na tomada, não hiberna por inatividade" }
)

function Get-PowerAc([string]$sub, [string]$setting) {
    # /qh mostra também as configurações escondidas (a tampa, em alguns notebooks). Os dois últimos números em hexa
    # são os valores atuais: na tomada e na bateria.
    $ErrorActionPreference = "Continue"  # no PowerShell 5.1, o stderr redirecionado de um programa vira erro fatal
    $out = powercfg /qh SCHEME_CURRENT $sub $setting 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    $hex = @([regex]::Matches(($out -join "`n"), "0x[0-9a-fA-F]{8}") | ForEach-Object { $_.Value })
    if ($hex.Count -lt 2) { return $null }
    return [Convert]::ToInt64($hex[$hex.Count - 2], 16)
}

function Get-ActiveScheme {
    $ErrorActionPreference = "Continue"
    $out = powercfg /getactivescheme 2>$null
    $match = [regex]::Match(($out -join " "), "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    if ($match.Success) { return $match.Value }
    return $null
}

function Format-PowerValue([string]$key, $value) {
    if ($null -eq $value) { return "não deu para ler" }
    if ($key -eq "lid_ac") {
        $names = @{ 0 = "não faz nada"; 1 = "suspende"; 2 = "hiberna"; 3 = "desliga" }
        if ($names.ContainsKey([int]$value)) { return $names[[int]$value] }
        return "ação $value"
    }
    if ($value -eq 0) { return "nunca" }
    $minutes = [math]::Round($value / 60)
    if ($minutes -lt 60) { return "depois de $minutes min" }
    if ($minutes -lt 1440) { return "depois de $([math]::Round($minutes / 60)) h" }
    return "depois de $([math]::Round($minutes / 1440)) dias"
}

function Show-Energy {
    Write-Host "  Energia na tomada:"
    foreach ($item in $energySettings) {
        $value = Get-PowerAc $item.Sub $item.Setting
        $label = @{ lid_ac = "tampa fechada"; sleep_ac = "suspender"; hibernate_ac = "hibernar" }[$item.Key]
        Write-Host ("    {0}: {1}" -f $label, (Format-PowerValue $item.Key $value))
    }
}

function Set-Energy {
    $ErrorActionPreference = "Continue"  # falha do powercfg é conferida pelo código de saída
    $scheme = Get-ActiveScheme
    $before = [ordered]@{ scheme = $scheme; saved_at = (Get-Date).ToString("o") }
    foreach ($item in $energySettings) { $before[$item.Key] = Get-PowerAc $item.Sub $item.Setting }
    if (-not (Test-Path $energyFile)) {
        # Só na primeira instalação: reinstalar não apaga os valores de antes.
        if ($Simular) { Write-Host "  [simulação] guardaria os valores de agora em $energyFile" }
        else { $before | ConvertTo-Json | Set-Content -Path $energyFile -Encoding UTF8 }
    }
    $failed = @()
    foreach ($item in $energySettings) {
        if ($before[$item.Key] -eq 0) { Write-Host "  Energia: $($item.Text) (já estava assim)"; continue }
        if ($Simular) { Write-Host "  [simulação] powercfg /setacvalueindex SCHEME_CURRENT $($item.Sub) $($item.Setting) 0 ($($item.Text))"; continue }
        powercfg /setacvalueindex SCHEME_CURRENT $item.Sub $item.Setting 0 | Out-Null
        if ($LASTEXITCODE -eq 0) { Write-Host "  Energia: $($item.Text)" -ForegroundColor Green }
        else { $failed += $item.Text }
    }
    if (-not $Simular) { powercfg /setactive SCHEME_CURRENT | Out-Null }
    foreach ($text in $failed) {
        Write-Host "  Não deu para ajustar a energia ($text). Ajuste em Configurações > Sistema > Energia." -ForegroundColor Yellow
    }
}

function Restore-Energy {
    if (-not (Test-Path $energyFile)) { Write-Host "  Energia: nada a devolver (a instalação não mexeu nela)."; return }
    $before = Get-Content $energyFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $ErrorActionPreference = "Continue"  # falha do powercfg é conferida pelo código de saída
    $scheme = if ($before.scheme) { $before.scheme } else { "SCHEME_CURRENT" }
    $failed = $false
    foreach ($item in $energySettings) {
        $value = $before.($item.Key)
        if ($null -eq $value) { continue }
        if ($Simular) { Write-Host "  [simulação] powercfg /setacvalueindex $scheme $($item.Sub) $($item.Setting) $value"; continue }
        powercfg /setacvalueindex $scheme $item.Sub $item.Setting $value | Out-Null
        if ($LASTEXITCODE -ne 0) { $failed = $true }
    }
    if ($Simular) { return }
    powercfg /setactive SCHEME_CURRENT | Out-Null
    if ($failed) {
        Write-Host "  Não deu para devolver toda a energia como era; os valores de antes estão em $energyFile." -ForegroundColor Yellow
        return
    }
    Remove-Item $energyFile -Force
    Write-Host "  Energia devolvida como era antes da instalação." -ForegroundColor Green
}

# ----------------------------------------------------------------------------- comandos

$stateNames = @{ Ready = "pronta"; Running = "rodando"; Disabled = "desativada"; Queued = "na fila" }

function Format-TaskResult([int64]$code) {
    switch ($code) {
        0 { return "ok" }
        267009 { return "rodando agora" }      # 0x41301
        267014 { return "parada à força" }     # 0x41306
        default { return ("código 0x{0:X}" -f $code) }
    }
}

if ($Status) {
    Invoke-Supervisor "status"
    foreach ($name in @($taskAgent, $taskWatch)) {
        $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        if (-not $task) { Write-Host "  Tarefa '$name': não instalada" -ForegroundColor Yellow; continue }
        $info = $task | Get-ScheduledTaskInfo
        $state = if ($stateNames.ContainsKey("$($task.State)")) { $stateNames["$($task.State)"] } else { "$($task.State)" }
        if ($info.LastTaskResult -eq 267011) { Write-Host ("  Tarefa '{0}': {1}; ainda não rodou" -f $name, $state); continue }  # 0x41303
        Write-Host ("  Tarefa '{0}': {1}; última vez {2} ({3})" -f $name, $state, $info.LastRunTime, (Format-TaskResult $info.LastTaskResult))
    }
    Show-Energy
    exit 0
}

if ($Parar) {
    if ($Simular) { Write-Host "[simulação] pausaria o agente e desligaria o servidor"; exit 0 }
    Invoke-Supervisor "parar"
    Write-Host "Para voltar: scripts\agente-sempre-ligado.ps1 -Ligar"
    exit 0
}

if ($Ligar) {
    if ($Simular) { Write-Host "[simulação] tiraria a pausa e subiria o supervisor"; exit 0 }
    Invoke-Supervisor "ligar"
    exit 0
}

if ($Remover) {
    Write-Host "Removendo o agente sempre ligado..."
    if ($Simular) { Write-Host "  [simulação] pausaria o agente e desligaria o servidor" }
    else { Invoke-Supervisor "parar" }
    foreach ($name in @($taskAgent, $taskWatch)) {
        if (-not (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)) { continue }
        if ($Simular) { Write-Host "  [simulação] tiraria a tarefa '$name'"; continue }
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "  Tarefa '$name' removida." -ForegroundColor Green
    }
    Restore-Energy
    if (-not $Simular) {
        # Espera o supervisor sair (ele sai sozinho ao ver a pausa) antes de tirar a pausa.
        $supFile = Join-Path $agentDir "supervisor.json"
        for ($i = 0; $i -lt 30; $i++) {
            $sup = if (Test-Path $supFile) { Get-Content $supFile -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
            if (-not $sup -or -not $sup.pid -or -not (Get-Process -Id $sup.pid -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 500
        }
        Remove-Item $stopFlag -Force -ErrorAction SilentlyContinue
    }
    if ($Simular) { Write-Host "Simulação: nada foi mudado." -ForegroundColor Yellow; exit 0 }
    Write-Host "Pronto. O app volta a abrir só pelo iniciar.cmd." -ForegroundColor Green
    exit 0
}

# ----------------------------------------------------------------------------- instalação

if ($Simular) { Write-Host "Simulação: nada abaixo é feito de verdade." -ForegroundColor Yellow }
$ErrorActionPreference = "Continue"
& $python -X utf8 -c "import studio.supervisor" 2>$null
$imported = $LASTEXITCODE -eq 0
$ErrorActionPreference = "Stop"
if (-not $imported) {
    Write-Host "O ambiente $venv não tem o app instalado. Rode scripts\setup.ps1." -ForegroundColor Red
    exit 1
}
if (-not $Simular) { New-Item -ItemType Directory -Force -Path $agentDir | Out-Null }

$user = "$env:USERDOMAIN\$env:USERNAME"
$dataArg = "--data-dir `"$DataDir`""
$agentArgs = "-X utf8 -m studio.supervisor run $dataArg"
$watchArgs = "-X utf8 -m studio.supervisor vigia $dataArg"
Write-Host "Pasta de dados: $DataDir"
Write-Host "Python: $pythonw"

if ($Simular) {
    Write-Host "  [simulação] tarefa '$taskAgent': ao entrar no Windows ($user), roda: pythonw $agentArgs"
    Write-Host "  [simulação] tarefa '$taskWatch': a cada 5 min, roda: pythonw $watchArgs"
} else {
    try {
        # Só com você logado (sem senha guardada): as tarefas usam o seu PATH, o seu uv e o seu cofre de chaves.
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        # Sem limite de tempo (o padrão do Agendador derruba a tarefa em 3 dias), na bateria também, e com prioridade
        # normal (o padrão das tarefas é abaixo do normal, e o servidor e os renders herdariam).
        $agentSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 4 `
            -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        $agentAction = New-ScheduledTaskAction -Execute $pythonw -Argument $agentArgs -WorkingDirectory $root
        Register-ScheduledTask -TaskName $taskAgent -Action $agentAction -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
            -Settings $agentSettings -Principal $principal -Force `
            -Description "Offscreen: mantém o app no ar em segundo plano (ADR 0006). Pausar: scripts\agente-sempre-ligado.ps1 -Parar" | Out-Null
        Write-Host "  Tarefa '$taskAgent': ao entrar no Windows" -ForegroundColor Green

        $watchSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -Priority 4 `
            -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
        $watchAction = New-ScheduledTaskAction -Execute $pythonw -Argument $watchArgs -WorkingDirectory $root
        $watchTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
        Register-ScheduledTask -TaskName $taskWatch -Action $watchAction -Trigger $watchTrigger -Settings $watchSettings `
            -Principal $principal -Force -Description "Offscreen: confere o agente a cada 5 min e religa o que caiu (ADR 0006)" | Out-Null
        Write-Host "  Tarefa '$taskWatch': a cada 5 min" -ForegroundColor Green
    } catch {
        Write-Host "Não deu para criar as tarefas no Agendador: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "Rode este script no PowerShell do seu próprio usuário (o mesmo que usa o app) e tente de novo."
        exit 1
    }
}

if ($SemEnergia) { Write-Host "  Energia: sem mudanças (-SemEnergia)." }
else { Set-Energy }

if ($Simular) {
    Write-Host "  [simulação] tiraria a pausa e ligaria a tarefa '$taskAgent' agora"
    exit 0
}
Remove-Item $stopFlag -Force -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $taskAgent
Write-Host ""
Write-Host "Pronto: o agente sobe em alguns segundos e fica ligado. Acompanhe na página Hoje (Agente sempre ligado)." -ForegroundColor Green
Write-Host "Se o app estiver aberto pelo iniciar.cmd, o agente espera você fechar aquela janela e assume em seguida."
Write-Host "Para abrir o app: http://127.0.0.1:<porta>/ no navegador ou o iniciar.cmd (que só abre o navegador)."
Write-Host "Pausar: -Parar. Ligar de novo: -Ligar. Desinstalar: -Remover."
