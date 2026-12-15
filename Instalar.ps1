# Instala o Painel de TV L'MARK neste computador (de preferencia o servidor do Manager).
# Nao precisa de Python: o PainelLMARK.exe ja leva tudo dentro.
# Rodar como administrador:  clique direito em Instalar.bat > Executar como administrador
$ErrorActionPreference = 'Stop'
$Origem  = Split-Path -Parent $MyInvocation.MyCommand.Path
$Destino = 'C:\LMARK-Painel'
$Tarefa  = 'LMARK-Painel'
$Exe     = Join-Path $Destino 'PainelLMARK.exe'

Write-Host "== Painel de TV L'MARK ==" -ForegroundColor Green

# 1. Para a versao anterior (se houver) para poder substituir o .exe
Stop-ScheduledTask -TaskName $Tarefa -ErrorAction SilentlyContinue
Get-Process PainelLMARK -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1

# 2. Arquivos (o config.ini de uma instalacao anterior e preservado)
New-Item -ItemType Directory -Force $Destino | Out-Null
$cfg = Join-Path $Destino 'config.ini'
$tinhaCfg = Test-Path $cfg
Copy-Item (Join-Path $Origem 'PainelLMARK.exe') $Destino -Force
Copy-Item (Join-Path $Origem 'iniciar.bat') $Destino -Force
Copy-Item (Join-Path $Origem 'static') $Destino -Recurse -Force
Remove-Item (Join-Path $Destino 'static\devolucoes.html') -Force -ErrorAction SilentlyContinue   # painel de devolucoes retirado em 15/12
if (-not $tinhaCfg) {
    Copy-Item (Join-Path $Origem 'config.ini') $Destino
    $senha = Read-Host "Senha do usuario 'sa' do SQL Server do Manager"
    $txt = [IO.File]::ReadAllText($cfg)
    $txt = [regex]::Replace($txt, '(?m)^senha\s*=.*$', ('senha    = ' + $senha))
    [IO.File]::WriteAllText($cfg, $txt, (New-Object Text.UTF8Encoding($false)))
} else {
    Write-Host "config.ini existente mantido."
    # Regra corrigida em 15/12: venda = so faturado (F), pela data de faturamento.
    # Troca apenas os valores padrao antigos; valor personalizado fica como esta.
    $txt = [IO.File]::ReadAllText($cfg)
    $novo = [regex]::Replace($txt, '(?m)^(\s*status_venda\s*=\s*)S,F\s*$', '${1}F')
    $novo = [regex]::Replace($novo, '(?m)^(\s*data_venda\s*=\s*)abertura\s*$', '${1}fechamento')
    if ($novo -ne $txt) {
        [IO.File]::WriteAllText($cfg, $novo, (New-Object Text.UTF8Encoding($false)))
        Write-Host "config.ini: vendas agora contam so faturado (F), pela data de faturamento."
    }
}

# 3. Porta do config (a da secao [painel], nao a 1433 do banco)
$porta = 8980
$m = Select-String -Path $cfg -Pattern '^\s*porta\s*=\s*(\d+)' | Select-Object -Last 1
if ($m) { $porta = [int]$m.Matches[0].Groups[1].Value }

# 4. Tarefa agendada: sobe com o Windows e reinicia se cair
$acao = New-ScheduledTaskAction -Execute $Exe -WorkingDirectory $Destino
$gat  = New-ScheduledTaskTrigger -AtStartup
$conf = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
$prin = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
Unregister-ScheduledTask -TaskName $Tarefa -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName $Tarefa -Action $acao -Trigger $gat -Settings $conf -Principal $prin | Out-Null
Start-ScheduledTask -TaskName $Tarefa

# 5. Firewall (TVs da rede abrem o painel)
Remove-NetFirewallRule -DisplayName 'LMARK Painel TV' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName 'LMARK Painel TV' -Direction Inbound -Protocol TCP -LocalPort $porta -Action Allow | Out-Null

# 6. Teste
$ok = $false
for ($i = 0; $i -lt 15 -and -not $ok; $i++) {
    Start-Sleep -Seconds 2
    try {
        $r = Invoke-RestMethod "http://127.0.0.1:$porta/api/vendas" -TimeoutSec 20
        $ok = $true
        if ($r.ok) { Write-Host ("OK: mes R$ {0:N2} em {1} pedidos" -f $r.mes.valor, $r.mes.pedidos) -ForegroundColor Green }
        else { Write-Host "Painel no ar, mas sem conexao com o banco: confira servidor/banco/senha em $cfg e veja $Destino\painel.log" -ForegroundColor Yellow }
    } catch {}
}
if (-not $ok) { Write-Host "Painel nao respondeu. Veja $Destino\painel.log" -ForegroundColor Yellow }

$ips = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' }).IPAddress
Write-Host ""
Write-Host "Na TV, abra no navegador:" -ForegroundColor Green
foreach ($ip in $ips) { Write-Host "  http://${ip}:$porta/" }
