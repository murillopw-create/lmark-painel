# Liga o envio do painel para a nuvem (Cloudflare Workers).
# A VM so ENVIA os numeros (saida HTTPS); ninguem entra nela e o banco nao fica exposto.
# Rodar como administrador: clique direito em Ligar-Nuvem.bat > Executar como administrador
param([string]$Destino = 'C:\LMARK-Painel', [string]$Tarefa = 'LMARK-Painel')
$ErrorActionPreference = 'Stop'
$Url   = '__URL__'
$Chave = '__CHAVE__'
$cfg   = Join-Path $Destino 'config.ini'
$utf8  = New-Object Text.UTF8Encoding($false)

Write-Host "== Painel L'MARK: envio para a nuvem ==" -ForegroundColor Green
if ($Chave.StartsWith('__')) { throw "Este script veio sem endereco/chave. Use o do pacote." }
if (-not (Test-Path $cfg)) { throw "Nao achei $cfg. Rode o Instalar.bat antes." }

# 1. A VM alcanca o servico?
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try {
    $r = Invoke-RestMethod "$Url/api/saude" -TimeoutSec 20
    Write-Host "Servico na nuvem respondeu." -ForegroundColor Green
} catch {
    Write-Host "A VM nao conseguiu acessar $Url : $($_.Exception.Message)" -ForegroundColor Yellow
    Write-Host "Provavel bloqueio do firewall da nuvem para *.workers.dev. Nada foi alterado."
    exit 1
}

# 2. Secao [nuvem] no config.ini (substitui se ja existir)
$txt = [IO.File]::ReadAllText($cfg)
$txt = [regex]::Replace($txt, '(?ms)^\[nuvem\].*?(?=^\[|\z)', '')
$txt = $txt.TrimEnd() + "`r`n`r`n[nuvem]`r`n; endereco do painel na internet e chave do envio (nao divulgue a chave)`r`nurl = $Url`r`nchave = $Chave`r`nintervalo = 30`r`n"
[IO.File]::WriteAllText($cfg, $txt, $utf8)
Write-Host "config.ini: envio ligado (a cada 30 s)."

# 3. Reinicia o painel
Stop-ScheduledTask -TaskName $Tarefa -ErrorAction SilentlyContinue
Get-Process PainelLMARK -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
Start-ScheduledTask -TaskName $Tarefa

# 4. Confere se os numeros chegaram la
$ok = $false
for ($i = 0; $i -lt 12 -and -not $ok; $i++) {
    Start-Sleep -Seconds 5
    try {
        $d = Invoke-RestMethod "$Url/api/vendas" -TimeoutSec 20
        if ($d.ok) { $ok = $true; Write-Host ("OK: a nuvem ja mostra o mes R$ {0:N2} em {1} pedidos" -f $d.mes.valor, $d.mes.pedidos) -ForegroundColor Green }
    } catch {}
}
Write-Host ""
if ($ok) {
    Write-Host "Painel na internet: $Url" -ForegroundColor Green
} else {
    Write-Host "Os numeros ainda nao chegaram. Veja as ultimas linhas do log:" -ForegroundColor Yellow
    Get-Content (Join-Path $Destino 'painel.log') -Tail 8 -ErrorAction SilentlyContinue
}
