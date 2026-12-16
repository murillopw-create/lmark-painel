# -*- coding: utf-8 -*-
"""
Painel de TV — L'MARK (vendas).

Lê o banco do Maxdata Manager (SQL Server) e entrega os números para as duas
telas em static/. Só faz SELECT: nunca grava no banco do Manager.

  python server.py            -> sobe na porta do config.ini (padrão 8980)
  http://<servidor>:8980/                  painel de vendas
"""
import configparser
import datetime as dt
import json
import logging
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.request
from decimal import Decimal
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

import pyodbc

BASE = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False) else __file__))
STATIC = os.path.join(BASE, "static")

logging.basicConfig(
    filename=os.path.join(BASE, "painel.log"), level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("painel")


# ── Configuração ──────────────────────────────────────────────────────────────

def _lista_int(txt):
    out = []
    for p in (txt or "").replace(";", ",").split(","):
        p = p.strip()
        if p.isdigit():
            out.append(int(p))
    return out


def _lista_txt(txt):
    return [p.strip().upper() for p in (txt or "").replace(";", ",").split(",") if p.strip()]


cfg = configparser.ConfigParser()
cfg.read(os.path.join(BASE, "config.ini"), encoding="utf-8")
B = cfg["banco"] if cfg.has_section("banco") else {}
P = cfg["painel"] if cfg.has_section("painel") else {}

PORTA = int(P.get("porta", "8980"))
EMPRESAS = _lista_int(P.get("empresas", ""))                    # vazio = todas
STATUS_VENDA = [s for s in _lista_txt(P.get("status_venda", "F")) if s.isalpha() and len(s) == 1] or ["F"]
COL_DATA = "vedAbertura" if P.get("data_venda", "fechamento").strip().lower().startswith("abert") else "vedFechamento"
# Pendente de faturamento = pedido da força de vendas ainda não faturado (S)
STATUS_PEND = [s for s in _lista_txt(P.get("status_pendente", "S")) if s.isalpha() and len(s) == 1] or ["S"]
TOP_VENDEDORES = max(1, int(P.get("top_vendedores", "5")))
CACHE_SEG = max(5, int(P.get("cache_seg", "15")))

# Envio para a nuvem (Cloudflare Workers): a VM manda os números para fora; ninguém entra nela.
N = cfg["nuvem"] if cfg.has_section("nuvem") else {}
NUVEM_URL = (N.get("url") or "").strip().rstrip("/")
NUVEM_CHAVE = (N.get("chave") or "").strip()
NUVEM_SEG = max(15, int(N.get("intervalo", "30") or 30))


def _driver():
    pedido = (B.get("driver") or "").strip()
    if pedido:
        return pedido
    disp = pyodbc.drivers()
    for d in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
              "ODBC Driver 13 for SQL Server", "SQL Server Native Client 11.0", "SQL Server"):
        if d in disp:
            return d
    raise RuntimeError("Nenhum driver ODBC do SQL Server instalado")


def conectar():
    servidor = B.get("servidor", "127.0.0.1").strip()
    porta = B.get("porta", "1433").strip()
    s = (f"DRIVER={{{_driver()}}};SERVER={servidor},{porta};DATABASE={B.get('banco', 'LMARK').strip()};"
         f"UID={B.get('usuario', 'sa').strip()};PWD={os.environ.get('PAINEL_SENHA') or B.get('senha', '')};"
         "TrustServerCertificate=yes;Encrypt=no;APP=Painel TV LMARK")
    return pyodbc.connect(s, timeout=15, readonly=True)


# ── Pedaços de SQL (listas vêm do config, só inteiros/letras) ───────────────

def _in(nums):
    return ",".join(str(int(n)) for n in nums)


EMP_SQL = f" AND v.empId IN ({_in(EMPRESAS)})" if EMPRESAS else ""
STATUS_SQL = ",".join(f"'{s}'" for s in STATUS_VENDA)

# Venda = operação de venda (oprVenda = -1) nos status configurados.
# Padrão: só F (faturado), como nos relatórios do Manager. S = pedido ainda não
# faturado (força de vendas); C/X cancelados nunca entram.
VENDA_WHERE = f"""op.oprVenda = -1 AND v.vedStatus IN ({STATUS_SQL}){EMP_SQL}"""

# Pendente: o dia é o do pedido (vedAbertura); a data de fechamento do S muda
# quando o pedido é sincronizado/alterado.
PEND_SQL = ",".join(f"'{s}'" for s in STATUS_PEND)
PEND_WHERE = f"""op.oprVenda = -1 AND v.vedStatus IN ({PEND_SQL}){EMP_SQL}"""

HOJE = "CAST(GETDATE() AS DATE)"
MES = "DATEFROMPARTS(YEAR(GETDATE()), MONTH(GETDATE()), 1)"


def _num(x):
    if x is None:
        return 0
    return float(x) if isinstance(x, Decimal) else x


def _nome(x):
    return " ".join((x or "").split()) or "—"


def _rank(cur, sql, *params, top=5):
    cur.execute(sql, *params)
    return [{"nome": _nome(r[0]), "valor": round(_num(r[1]), 2), "qtd": _num(r[2])}
            for r in cur.fetchmany(top)]


# ── Consultas ─────────────────────────────────────────────────────────────────

def _por_vendedor(cur, where, col_data, ini):
    """Total e ranking por vendedor (valor, nº de pedidos/notas)."""
    cur.execute(f"""
        SELECT a.cliNome, SUM(v.vedTotalNf) AS valor, COUNT(*) AS qtd
        FROM venda v
        JOIN operacao op ON op.oprId = v.vedCfop
        LEFT JOIN cliente a ON a.cliId = v.vedAtendente
        WHERE {where} AND v.{col_data} >= {ini}
        GROUP BY v.vedAtendente, a.cliNome
        ORDER BY valor DESC""")
    linhas = [{"nome": _nome(r[0]), "valor": round(_num(r[1]), 2), "qtd": int(r[2])} for r in cur.fetchall()]
    resto = linhas[TOP_VENDEDORES:]
    return {
        "total": round(sum(x["valor"] for x in linhas), 2),
        "qtd": sum(x["qtd"] for x in linhas),
        "vendedores": linhas[:TOP_VENDEDORES],
        "outros": {"vendedores": len(resto), "valor": round(sum(x["valor"] for x in resto), 2)},
    }


def dados_vendas(cur):
    out = {}
    cur.execute(f"""
        SELECT
          ISNULL(SUM(CASE WHEN v.{COL_DATA} >= {HOJE} THEN v.vedTotalNf END), 0),
          COUNT(CASE WHEN v.{COL_DATA} >= {HOJE} THEN 1 END),
          ISNULL(SUM(v.vedTotalNf), 0),
          COUNT(*)
        FROM venda v JOIN operacao op ON op.oprId = v.vedCfop
        WHERE {VENDA_WHERE} AND v.{COL_DATA} >= {MES}
    """)
    vh, ph, vm, pm = cur.fetchone()
    out["hoje"] = {"valor": round(_num(vh), 2), "pedidos": int(ph)}
    out["mes"] = {"valor": round(_num(vm), 2), "pedidos": int(pm)}

    out["pend_hoje"] = _por_vendedor(cur, PEND_WHERE, "vedAbertura", HOJE)
    out["pend_mes"] = _por_vendedor(cur, PEND_WHERE, "vedAbertura", MES)
    out["vend_hoje"] = _por_vendedor(cur, VENDA_WHERE, COL_DATA, HOJE)
    out["vend_mes"] = _por_vendedor(cur, VENDA_WHERE, COL_DATA, MES)
    return out


# ── Cache (várias TVs abertas não multiplicam as consultas) ─────────────────

_cache = {}
_falha = {}          # nome -> (instante, resposta de erro): banco fora não é consultado a cada acesso
_lock = threading.Lock()


def obter(nome, func):
    with _lock:
        hit = _cache.get(nome)
        if hit and time.time() - hit[0] < CACHE_SEG:
            return hit[1]
        f = _falha.get(nome)
        if f and time.time() - f[0] < CACHE_SEG:
            return f[1]
        try:
            with conectar() as cn:
                dados = func(cn.cursor())
            dados["ok"] = True
        except Exception as e:  # mantém o último dado bom e avisa a tela
            log.error("falha em %s: %s", nome, e)
            dados = dict(hit[1]) if hit else {}
            dados["ok"] = False
            dados["erro"] = "Sem conexão com o banco do Manager"
        dados["atualizado_em"] = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        if dados.get("ok"):
            _cache[nome] = (time.time(), dados)
            _falha.pop(nome, None)
        else:
            _falha[nome] = (time.time(), dados)
        return dados


# ── HTTP ─────────────────────────────────────────────────────────────────────

# Tipos fixos: o registro do Windows às vezes devolve text/plain para .js,
# e aí o celular recusa o service worker (app instalável).
TIPOS = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
}


# Cabeçalhos de segurança em toda resposta (o painel fica na internet pelo túnel)
SEGURANCA = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
                                "connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
                                "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}


def arquivo_estatico(path):
    """Caminho do arquivo dentro de static/, ou None. Só nomes simples (letras, números, - _ .)."""
    partes = [p for p in path.split("/") if p]
    if not partes or len(partes) > 3:
        return None
    for p in partes:
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,80}", p) or ".." in p:
            return None
    arq = os.path.realpath(os.path.join(STATIC, *partes))
    raiz = os.path.realpath(STATIC)
    if os.path.commonpath([arq, raiz]) != raiz or not os.path.isfile(arq):
        return None
    return arq


class Handler(BaseHTTPRequestHandler):
    server_version = "Painel"
    sys_version = ""
    timeout = 20                     # conexão parada (lenta de propósito) é fechada

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        for k, v in SEGURANCA.items():
            self.send_header(k, v)
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        body = b"Nao encontrado" if code == 404 else b"Erro"
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/vendas":
            return self._json(obter("vendas", dados_vendas))
        if path == "/api/saude":
            return self._json({"ok": True})
        if path in ("/", ""):
            path = "/index.html"
        arq = arquivo_estatico(path)
        if not arq:
            self.send_error(404)
            return
        with open(arq, "rb") as f:
            body = f.read()
        self.send_response(200)
        ext = os.path.splitext(arq)[1].lower()
        tipo = TIPOS.get(ext) or mimetypes.guess_type(arq)[0] or "application/octet-stream"
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def enviar_nuvem():
    """Laço: a cada NUVEM_SEG manda o mesmo JSON de /api/vendas para a nuvem (só saída HTTPS)."""
    local = NUVEM_URL.startswith(("http://127.0.0.1", "http://localhost"))   # só para teste
    if not (NUVEM_URL.startswith("https://") or local) or len(NUVEM_CHAVE) < 32:
        log.error("nuvem: url precisa começar com https:// e a chave ter 32+ caracteres; envio desligado")
        return
    destino = NUVEM_URL + "/api/push"
    erros = 0
    while True:
        try:
            corpo = json.dumps(obter("vendas", dados_vendas), ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(destino, data=corpo, method="POST", headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": "Bearer " + NUVEM_CHAVE,
                "User-Agent": "PainelLMARK/1.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                r.read()
            if erros:
                log.info("nuvem: envio voltou a funcionar")
            erros = 0
        except Exception as e:
            erros += 1
            if erros in (1, 5) or erros % 60 == 0:       # não enche o log
                log.error("nuvem: falha no envio (%s seguidas): %s", erros, e)
        time.sleep(NUVEM_SEG)


def main():
    log.info("painel iniciando na porta %s (banco %s em %s)", PORTA, B.get("banco"), B.get("servidor"))
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer(("0.0.0.0", PORTA), Handler)
    if NUVEM_URL:
        threading.Thread(target=enviar_nuvem, daemon=True, name="nuvem").start()
        log.info("nuvem: enviando para %s a cada %s s", NUVEM_URL, NUVEM_SEG)
    print(f"Painel L'MARK em http://localhost:{PORTA}/  (Ctrl+C para sair)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
