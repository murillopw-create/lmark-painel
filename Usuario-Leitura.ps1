# Troca o usuario do painel no banco: sai o 'sa', entra 'painel_leitura' (so leitura).
# Usa a senha do sa que ja esta no config.ini do painel (nao pede nada).
# Permissoes: SELECT em venda e operacao; em cliente so as colunas cliId e cliNome.
# Se o painel nao funcionar com o usuario novo, volta o config.ini como estava.
# Rodar como administrador: clique direito em Usuario-Leitura.bat > Executar como administrador
param([string]$Destino = 'C:\LMARK-Painel', [string]$Tarefa = 'LMARK-Painel')
$ErrorActionPreference = 'Stop'
$Login   = 'painel_leitura'
$cfg     = Join-Path $Destino 'config.ini'
$utf8    = New-Object Text.UTF8Encoding($false)

function Ler-Chave($txt, $chave, $padrao) {
    $m = [regex]::Match($txt, '(?m)^\s*' + $chave + '\s*=\s*(.*?)\s*$')
    if ($m.Success -and $m.Groups[1].Value) { return $m.Groups[1].Value } else { return $padrao }
}

function Reiniciar-Painel {
    Stop-ScheduledTask -TaskName $Tarefa -ErrorAction SilentlyContinue
    Get-Process PainelLMARK -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Start-ScheduledTask -TaskName $Tarefa
}

function Testar-Painel($porta) {
    for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep -Seconds 2
        try {
            $r = Invoke-RestMethod "http://127.0.0.1:$porta/api/vendas" -TimeoutSec 20
            return [bool]$r.ok
        } catch {}
    }
    return $false
}

Write-Host "== Painel L'MARK: usuario so leitura no banco ==" -ForegroundColor Green
if (-not (Test-Path $cfg)) { throw "Nao achei $cfg. O painel esta instalado?" }

$txt = [IO.File]::ReadAllText($cfg)
# secao [banco] (para nao confundir com a porta do painel)
$ini = $txt.IndexOf('[banco]'); $fim = $txt.IndexOf('[painel]')
if ($ini -lt 0) { throw "config.ini sem a secao [banco]" }
$banco_txt = if ($fim -gt $ini) { $txt.Substring($ini, $fim - $ini) } else { $txt.Substring($ini) }

$servidor = Ler-Chave $banco_txt 'servidor' '127.0.0.1'
$portaSql = Ler-Chave $banco_txt 'porta' '1433'
$banco    = Ler-Chave $banco_txt 'banco' 'LMARK'
$usuario  = Ler-Chave $banco_txt 'usuario' 'sa'
$senhaSa  = Ler-Chave $banco_txt 'senha' ''

if ($usuario -eq $Login) { Write-Host "O painel ja usa o usuario $Login. Nada a fazer." -ForegroundColor Green; exit 0 }
if (-not $senhaSa) { throw "config.ini sem senha do usuario $usuario" }
if ($banco -notmatch '^[A-Za-z0-9_]+$') { throw "Nome de banco inesperado: $banco" }

$portaPainel = 8980
$p = $txt.Substring([Math]::Max($fim, 0))
$m = [regex]::Match($p, '(?m)^\s*porta\s*=\s*(\d+)')
if ($fim -ge 0 -and $m.Success) { $portaPainel = [int]$m.Groups[1].Value }

# Senha nova: 28 letras/numeros (sem simbolos: nao quebra o config.ini nem a conexao ODBC)
$letras = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object byte[] 28; $rng.GetBytes($bytes)
$senhaNova = 'Pl7' + (-join ($bytes | ForEach-Object { $letras[$_ % $letras.Length] }))

# 1. Cria/atualiza o login e as permissoes (conectado como o usuario atual do config)
$sb = New-Object System.Data.SqlClient.SqlConnectionStringBuilder
$sb['Data Source'] = "$servidor,$portaSql"
$sb['Initial Catalog'] = 'master'
$sb['User ID'] = $usuario
$sb['Password'] = $senhaSa
$sb['Connect Timeout'] = 15
$cn = New-Object System.Data.SqlClient.SqlConnection($sb.ConnectionString)
$cn.Open()
try {
    $sql = @"
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'$Login')
    CREATE LOGIN [$Login] WITH PASSWORD = N'$senhaNova', DEFAULT_DATABASE = [$banco], CHECK_POLICY = ON, CHECK_EXPIRATION = OFF;
ELSE
    ALTER LOGIN [$Login] WITH PASSWORD = N'$senhaNova', DEFAULT_DATABASE = [$banco], CHECK_POLICY = ON, CHECK_EXPIRATION = OFF;
ALTER LOGIN [$Login] ENABLE;
"@
    $cmd = $cn.CreateCommand(); $cmd.CommandText = $sql; [void]$cmd.ExecuteNonQuery()

    $sql = @"
USE [$banco];
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'$Login')
    CREATE USER [$Login] FOR LOGIN [$Login];
GRANT SELECT ON dbo.venda TO [$Login];
GRANT SELECT ON dbo.operacao TO [$Login];
GRANT SELECT ON dbo.cliente (cliId, cliNome) TO [$Login];
"@
    $cmd = $cn.CreateCommand(); $cmd.CommandText = $sql; [void]$cmd.ExecuteNonQuery()

    # papeis que dariam mais poder do que o necessario: confere e avisa
    $cmd = $cn.CreateCommand()
    $cmd.CommandText = "SELECT COUNT(*) FROM sys.server_role_members rm JOIN sys.server_principals p ON p.principal_id = rm.member_principal_id WHERE p.name = N'$Login'"
    if ([int]$cmd.ExecuteScalar() -gt 0) { Write-Host "ATENCAO: $Login esta em algum papel do servidor (sysadmin etc.). Retire no SQL." -ForegroundColor Yellow }
} finally { $cn.Close() }
Write-Host "Usuario $Login criado com permissao so de leitura." -ForegroundColor Green

# 2. Troca o config.ini (com copia) e reinicia o painel
$bkp = "$cfg.bkp-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
Copy-Item $cfg $bkp
$novo = [regex]::Replace($txt, '(?m)^(\s*usuario\s*=\s*).*$', '${1}' + $Login)
$novo = [regex]::Replace($novo, '(?m)^(\s*senha\s*=\s*).*$', '${1}' + $senhaNova)
[IO.File]::WriteAllText($cfg, $novo, $utf8)
Reiniciar-Painel

# 3. Testa; se falhar, volta como estava
if (Testar-Painel $portaPainel) {
    Remove-Item $bkp -Force   # a copia tinha a senha do sa: nao deixa ela no disco
    Write-Host ""
    Write-Host "OK: o painel agora le o banco com '$Login' (so leitura)." -ForegroundColor Green
    Write-Host "A senha do sa saiu do config.ini."
} else {
    Copy-Item $bkp $cfg -Force
    Remove-Item $bkp -Force
    Reiniciar-Painel
    Write-Host ""
    Write-Host "O painel nao respondeu com o usuario novo. config.ini voltou como estava (sa)." -ForegroundColor Yellow
    Write-Host "Veja $Destino\painel.log e mande o erro."
    exit 1
}
