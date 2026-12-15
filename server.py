# -*- coding: utf-8 -*-
"""
Painel de TV — L'MARK (vendas e devoluções/trocas).

Lê o banco do Maxdata Manager (SQL Server) e entrega os números para as duas
telas em static/. Só faz SELECT: nunca grava no banco do Manager.

  python server.py            -> sobe na porta do config.ini (padrão 8980)
  http://<servidor>:8980/                  painel de vendas
  http://<servidor>:8980/devolucoes.html   painel de devoluções e trocas
  ...?alternar=60                          a TV alterna entre os dois a cada 60 s
"""
import configparser
import datetime as dt
import json
import logging
import mimetypes
import os
import sys
import threading
import time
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
CFOPS_DEV = _lista_int(P.get("cfops_devolucao", "1201,1202,1410,1411,2201,2202,2410,2411"))
CFOPS_TROCA = _lista_int(P.get("cfops_troca", ""))
CACHE_SEG = max(5, int(P.get("cache_seg", "15")))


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

# Devolução de cliente = CFOP de entrada por devolução de venda (lista do config)
# ou operação de entrada marcada como devolução. A 5202/6202 (devolução para
# fornecedor) é saída e fica de fora.
_dev_cfop = f"op.oprId IN ({_in(CFOPS_DEV)}) OR " if CFOPS_DEV else ""
DEV_WHERE = (f"({_dev_cfop}(op.oprDevolucao = -1 AND op.oprId < 4000)) "
             f"AND ISNULL(v.vedStatus, '') NOT IN ('C', 'X'){EMP_SQL}")
TROCA_WHERE = (f"op.oprId IN ({_in(CFOPS_TROCA)}) AND ISNULL(v.vedStatus, '') NOT IN ('C', 'X'){EMP_SQL}"
               if CFOPS_TROCA else None)

ITEM_VALOR = "i.vdiQtde * i.vdiValor * (1 - ISNULL(i.vdiDesc, 0))"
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

    for chave, ini in (("hoje", HOJE), ("mes", MES)):
        out[f"produtos_{chave}"] = _rank(cur, f"""
            SELECT p.proDescricao, SUM({ITEM_VALOR}) AS valor, SUM(i.vdiQtde) AS qtd
            FROM venda v
            JOIN operacao op ON op.oprId = v.vedCfop
            JOIN vendaItem i ON i.vdiVedId = v.vedId AND i.vdiCancel = 0
            JOIN produto p   ON p.proId = i.vdiItemId
            WHERE {VENDA_WHERE} AND v.{COL_DATA} >= {ini}
            GROUP BY p.proId, p.proDescricao
            ORDER BY valor DESC""")
        out[f"vendedores_{chave}"] = _rank(cur, f"""
            SELECT a.cliNome, SUM(v.vedTotalNf) AS valor, COUNT(*) AS qtd
            FROM venda v
            JOIN operacao op ON op.oprId = v.vedCfop
            LEFT JOIN cliente a ON a.cliId = v.vedAtendente
            WHERE {VENDA_WHERE} AND v.{COL_DATA} >= {ini}
            GROUP BY v.vedAtendente, a.cliNome
            ORDER BY valor DESC""")
    return out


def dados_devolucoes(cur):
    out = {}
    cur.execute(f"""
        SELECT ISNULL(SUM(CASE WHEN v.{COL_DATA} >= {HOJE} THEN v.vedTotalNf END), 0),
               COUNT(CASE WHEN v.{COL_DATA} >= {HOJE} THEN 1 END),
               ISNULL(SUM(v.vedTotalNf), 0), COUNT(*)
        FROM venda v JOIN operacao op ON op.oprId = v.vedCfop
        WHERE {DEV_WHERE} AND v.{COL_DATA} >= {MES}
    """)
    vh, qh, vm, qm = cur.fetchone()
    out["dev_hoje"] = {"valor": round(_num(vh), 2), "qtd": int(qh)}
    out["dev_mes"] = {"valor": round(_num(vm), 2), "qtd": int(qm)}

    cur.execute(f"""
        SELECT ISNULL(SUM(v.vedTotalNf), 0) FROM venda v JOIN operacao op ON op.oprId = v.vedCfop
        WHERE {VENDA_WHERE} AND v.{COL_DATA} >= {MES}""")
    vendido = _num(cur.fetchone()[0])
    out["vendido_mes"] = round(vendido, 2)
    out["pct"] = round(out["dev_mes"]["valor"] / vendido * 100, 1) if vendido else 0

    # Vendedor da devolução = o da venda de origem (vedRef), senão o da própria nota
    out["dev_vendedor"] = _rank(cur, f"""
        SELECT a.cliNome, SUM(v.vedTotalNf) AS valor, COUNT(*) AS qtd
        FROM venda v
        JOIN operacao op ON op.oprId = v.vedCfop
        LEFT JOIN venda o   ON o.vedId = v.vedRef
        LEFT JOIN cliente a ON a.cliId = COALESCE(o.vedAtendente, v.vedAtendente)
        WHERE {DEV_WHERE} AND v.{COL_DATA} >= {MES}
        GROUP BY COALESCE(o.vedAtendente, v.vedAtendente), a.cliNome
        ORDER BY qtd DESC, valor DESC""")
    out["dev_cliente"] = _rank(cur, f"""
        SELECT c.cliNome, SUM(v.vedTotalNf) AS valor, COUNT(*) AS qtd
        FROM venda v
        JOIN operacao op ON op.oprId = v.vedCfop
        LEFT JOIN cliente c ON c.cliId = v.vedClienteId
        WHERE {DEV_WHERE} AND v.{COL_DATA} >= {MES}
        GROUP BY v.vedClienteId, c.cliNome
        ORDER BY qtd DESC, valor DESC""")
    out["dev_produtos"] = _rank(cur, f"""
        SELECT p.proDescricao, SUM({ITEM_VALOR}) AS valor, SUM(i.vdiQtde) AS qtd
        FROM venda v
        JOIN operacao op ON op.oprId = v.vedCfop
        JOIN vendaItem i ON i.vdiVedId = v.vedId AND i.vdiCancel = 0
        JOIN produto p   ON p.proId = i.vdiItemId
        WHERE {DEV_WHERE} AND v.{COL_DATA} >= {MES}
        GROUP BY p.proId, p.proDescricao
        ORDER BY qtd DESC, valor DESC""")

    out["trocas_configuradas"] = bool(TROCA_WHERE)
    if TROCA_WHERE:
        cur.execute(f"""
            SELECT COUNT(CASE WHEN v.{COL_DATA} >= {HOJE} THEN 1 END), COUNT(*)
            FROM venda v JOIN operacao op ON op.oprId = v.vedCfop
            WHERE {TROCA_WHERE} AND v.{COL_DATA} >= {MES}""")
        th, tm = cur.fetchone()
        out["troca_hoje"], out["troca_mes"] = int(th), int(tm)
        out["troca_vendedor"] = _rank(cur, f"""
            SELECT a.cliNome, SUM(v.vedTotalNf) AS valor, COUNT(*) AS qtd
            FROM venda v
            JOIN operacao op ON op.oprId = v.vedCfop
            LEFT JOIN cliente a ON a.cliId = v.vedAtendente
            WHERE {TROCA_WHERE} AND v.{COL_DATA} >= {MES}
            GROUP BY v.vedAtendente, a.cliNome
            ORDER BY qtd DESC, valor DESC""")
    else:
        out["troca_hoje"] = out["troca_mes"] = 0
        out["troca_vendedor"] = []
    return out


# ── Cache (várias TVs abertas não multiplicam as consultas) ─────────────────

_cache = {}
_lock = threading.Lock()


def obter(nome, func):
    with _lock:
        hit = _cache.get(nome)
        if hit and time.time() - hit[0] < CACHE_SEG:
            return hit[1]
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
        return dados


# ── HTTP ─────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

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
        if path == "/api/devolucoes":
            return self._json(obter("devolucoes", dados_devolucoes))
        if path == "/api/saude":
            return self._json({"ok": True})
        if path in ("/", ""):
            path = "/index.html"
        arq = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
        if not arq.startswith(STATIC) or not os.path.isfile(arq):
            self.send_error(404)
            return
        with open(arq, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(arq)[0] or "application/octet-stream")
                         + ("; charset=utf-8" if arq.endswith(".html") else ""))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    log.info("painel iniciando na porta %s (banco %s em %s)", PORTA, B.get("banco"), B.get("servidor"))
    srv = ThreadingHTTPServer(("0.0.0.0", PORTA), Handler)
    print(f"Painel L'MARK em http://localhost:{PORTA}/  (Ctrl+C para sair)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
