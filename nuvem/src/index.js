// Painel L'MARK — Cloudflare Worker.
// A VM da L'MARK envia os números a cada ~30 s (POST /api/push com a chave PUSH_TOKEN);
// a tela (arquivos em public/) lê /api/vendas. Nada aqui acessa o banco do Manager.
import { DurableObject } from "cloudflare:workers";

const SEM_ENVIO_MS = 150 * 1000;     // sem envio há 2,5 min = "Sem conexão com o Manager"
const MAX_BYTES = 256 * 1024;
const SESSAO_DIAS = 90;              // a TV fica logada; trocar a senha derruba todas as sessões
const FALHAS_MAX = 5;                // erros de senha por IP...
const FALHAS_JANELA_MS = 15 * 60 * 1000;   // ...em 15 min = bloqueado por 15 min

export class Estado extends DurableObject {
  async salvar(txt, quando) {
    await this.ctx.storage.put("vendas", { txt, quando });
  }
  async ler() {
    return (await this.ctx.storage.get("vendas")) || null;
  }
  // controle de tentativas de login por IP
  async bloqueado(ip) {
    const f = await this.ctx.storage.get("falha:" + ip);
    return !!f && f.n >= FALHAS_MAX && Date.now() - f.desde < FALHAS_JANELA_MS;
  }
  async falhou(ip) {
    const k = "falha:" + ip;
    let f = await this.ctx.storage.get(k);
    if (!f || Date.now() - f.desde >= FALHAS_JANELA_MS) f = { n: 0, desde: Date.now() };
    f.n += 1;
    await this.ctx.storage.put(k, f);
  }
  async acertou(ip) {
    await this.ctx.storage.delete("falha:" + ip);
  }
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

async function mesmaChave(recebida, certa) {
  // compara os hashes em tempo constante (não revela a chave pelo tempo de resposta)
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(recebida)),
    crypto.subtle.digest("SHA-256", enc.encode(certa)),
  ]);
  return crypto.subtle.timingSafeEqual(a, b);
}

function estado(env) {
  return env.ESTADO.get(env.ESTADO.idFromName("vendas"));
}

// ── Sessão: cookie "sessao=<expira>.<assinatura>" (HMAC). A chave inclui login e senha:
// trocar a senha (secret PAINEL_SENHA) invalida todas as sessões abertas.
const b64 = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

async function assinar(env, texto) {
  const enc = new TextEncoder();
  const chave = await crypto.subtle.importKey("raw",
    enc.encode(env.SESSAO_CHAVE + "|" + env.PAINEL_LOGIN + "|" + env.PAINEL_SENHA),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return b64(await crypto.subtle.sign("HMAC", chave, enc.encode(texto)));
}

function configurado(env) {
  return !!(env.SESSAO_CHAVE && env.SESSAO_CHAVE.length >= 32 && env.PAINEL_LOGIN && env.PAINEL_SENHA);
}

async function sessaoValida(req, env) {
  if (!configurado(env)) return false;
  const m = (req.headers.get("Cookie") || "").match(/(?:^|;\s*)sessao=([0-9]+)\.([A-Za-z0-9_-]+)/);
  if (!m || Number(m[1]) < Date.now()) return false;
  return mesmaChave(m[2], await assinar(env, m[1]));
}

function cookie(valor, maxAge) {
  return `sessao=${valor}; Path=/; Max-Age=${maxAge}; HttpOnly; Secure; SameSite=Lax`;
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);

    if (url.pathname === "/api/push") {
      if (req.method !== "POST") return json({ ok: false }, 405);
      const auth = req.headers.get("Authorization") || "";
      if (!env.PUSH_TOKEN || env.PUSH_TOKEN.length < 32 || !(await mesmaChave(auth, "Bearer " + env.PUSH_TOKEN)))
        return json({ ok: false }, 401);
      const tam = Number(req.headers.get("Content-Length") || 0);
      if (tam > MAX_BYTES) return json({ ok: false }, 413);
      const txt = await req.text();
      if (txt.length > MAX_BYTES) return json({ ok: false }, 413);
      let d;
      try { d = JSON.parse(txt); } catch { return json({ ok: false }, 400); }
      if (!d || typeof d !== "object" || Array.isArray(d) || !("ok" in d)) return json({ ok: false }, 400);
      await estado(env).salvar(txt, Date.now());
      return json({ ok: true });
    }

    if (url.pathname === "/api/login") {
      if (req.method !== "POST") return json({ ok: false }, 405);
      if (!configurado(env)) return json({ ok: false, erro: "Login não configurado." }, 503);
      const ip = req.headers.get("CF-Connecting-IP") || "?";
      const st = estado(env);
      if (await st.bloqueado(ip))
        return json({ ok: false, erro: "Muitas tentativas. Aguarde 15 minutos." }, 429);
      let d = {};
      try { d = JSON.parse((await req.text()).slice(0, 2000)); } catch { /* corpo inválido = senha errada */ }
      const okLogin = await mesmaChave(String(d.login ?? ""), env.PAINEL_LOGIN);
      const okSenha = await mesmaChave(String(d.senha ?? ""), env.PAINEL_SENHA);
      if (!(okLogin && okSenha)) {
        await st.falhou(ip);
        return json({ ok: false, erro: "Login ou senha incorretos." }, 401);
      }
      await st.acertou(ip);
      const expira = String(Date.now() + SESSAO_DIAS * 86400 * 1000);
      const r = json({ ok: true });
      r.headers.append("Set-Cookie", cookie(expira + "." + (await assinar(env, expira)), SESSAO_DIAS * 86400));
      return r;
    }

    if (url.pathname === "/api/sair") {
      if (req.method !== "POST") return json({ ok: false }, 405);
      const r = json({ ok: true });
      r.headers.append("Set-Cookie", cookie("", 0));
      return r;
    }

    if (url.pathname === "/api/vendas") {
      if (req.method !== "GET") return json({ ok: false }, 405);
      if (!(await sessaoValida(req, env))) return json({ ok: false, login: true }, 401);
      const v = await estado(env).ler();
      if (!v) return json({ ok: false, sessao: true, erro: "Aguardando o primeiro envio do servidor" });
      const d = JSON.parse(v.txt);
      d.sessao = true;
      if (Date.now() - v.quando > SEM_ENVIO_MS) {
        d.ok = false;
        d.erro = "Sem conexão com o Manager";
      }
      return json(d);
    }

    if (url.pathname === "/api/saude") return json({ ok: true });
    if (url.pathname.startsWith("/api/")) return json({ ok: false }, 404);
    return env.ASSETS.fetch(req);
  },
};
