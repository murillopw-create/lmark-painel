# Instala o Painel de TV L'MARK neste computador (de preferencia o servidor do Manager).
# Rodar como administrador:  clique direito em Instalar.bat > Executar como administrador
$ErrorActionPreference = 'Stop'
$Origem  = Split-Path -Parent $MyInvocation.MyCommand.Path
$Destino = 'C:\LMARK-Painel'
$Tarefa  = 'LMARK-Painel'

Write-Host "== Painel de TV L'MARK ==" -ForegroundColor Green

# 1. Python
$py = $null
foreach ($c in @('py', 'python')) {
    try { & $c -c "import sys; assert sys.version_info >= (3, 9)" 2>$null; if ($LASTEXITCODE -eq 0) { $py = (Get-Command $c).Source; break } } catch {}
}
if (-not $py) {
    Write-Host "Python 3.9+ nao encontrado. Instalando pelo winget..." -ForegroundColor Yellow
    winget install --id Python.Python.3.12 -e --scope machine --accept-package-agreements --accept-source-agreements
    $py = 'C:\Program Files\Python312\python.exe'
    if (-not (Test-Path $py)) { throw "Instale o Python 3.12 (python.org) e rode de novo." }
}
if ((Split-Path -Leaf $py) -eq 'py.exe') { $py = (& $py -c "import sys; print(sys.executable)").Trim() }
Write-Host "Python: $py"
& $py -m pip install --quiet --disable-pip-version-check pyodbc
if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar o pyodbc" }

# 2. Arquivos (o config.ini de uma instalacao anterior e preservado)
New-Item -ItemType Directory -Force $Destino | Out-Null
$cfgAntigo = Join-Path $Destino 'config.ini'
$tinhaCfg = Test-Path $cfgAntigo
Copy-Item (Join-Path $Origem 'server.py') $Destino -Force
Copy-Item (Join-Path $Origem 'iniciar.bat') $Destino -Force
Copy-Item (Join-Path $Origem 'static') $Destino -Recurse -Force
if (-not $tinhaCfg) {
    Copy-Item (Join-Path $Origem 'config.ini') $Destino
    $senha = Read-Host "Senha do usuario 'sa' do SQL Server do Manager"
    $txt = Get-Content $cfgAntigo -Raw -Encoding UTF8
    $txt = $txt -replace '(?m)^senha\s*=.*$', ("senha    = " + $senha)
    [IO.File]::WriteAllText($cfgAntigo, $txt, (New-Object Text.UTF8Encoding($false)))
} else {
    Write-Host "config.ini existente mantido."
}

# 3. Porta do config
$porta = 8980
$m = Select-String -Path $cfgAntigo -Pattern '^\s*porta\s*=\s*(\d+)' | Select-Object -Last 1
if ($m) { $porta = [int]$m.Matches[0].Groups[1].Value }

# 4. Tarefa agendada: sobe com o Windows e reinicia se cair
$acao = New-ScheduledTaskAction -Execute $py -Argument "`"$Destino\server.py`"" -WorkingDirectory $Destino
$gat  = New-ScheduledTaskTrigger -AtStartup
$conf = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
$prin = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
Unregister-ScheduledTask -TaskName $Tarefa -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $Tarefa -Action $acao -Trigger $gat -Settings $conf -Principal $prin | Out-Null
Start-ScheduledTask -TaskName $Tarefa

# 5. Firewall (TVs da rede abrem o painel)
Remove-NetFirewallRule -DisplayName 'LMARK Painel TV' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName 'LMARK Painel TV' -Direction Inbound -Protocol TCP -LocalPort $porta -Action Allow | Out-Null

Start-Sleep -Seconds 4
try {
    $r = Invoke-RestMethod "http://127.0.0.1:$porta/api/vendas" -TimeoutSec 20
    if ($r.ok) { Write-Host ("OK: mes R$ {0:N2} em {1} pedidos" -f $r.mes.valor, $r.mes.pedidos) -ForegroundColor Green }
    else { Write-Host "Painel no ar, mas sem conexao com o banco: confira servidor/banco/senha em $cfgAntigo" -ForegroundColor Yellow }
} catch { Write-Host "Painel nao respondeu ainda. Veja $Destino\painel.log" -ForegroundColor Yellow }

$ips = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' }).IPAddress
Write-Host ""
Write-Host "Na TV, abra no navegador:" -ForegroundColor Green
foreach ($ip in $ips) { Write-Host "  http://${ip}:$porta/?alternar=60" }
