// Painel L'MARK — Cloudflare Worker.
// A VM da L'MARK envia os números a cada ~30 s (POST /api/push com a chave PUSH_TOKEN);
// a tela (arquivos em public/) lê /api/vendas. Nada aqui acessa o banco do Manager.
import { DurableObject } from "cloudflare:workers";

const SEM_ENVIO_MS = 150 * 1000;     // sem envio há 2,5 min = "Sem conexão com o Manager"
const MAX_BYTES = 256 * 1024;

export class Estado extends DurableObject {
  async salvar(txt, quando) {
    await this.ctx.storage.put("vendas", { txt, quando });
  }
  async ler() {
    return (await this.ctx.storage.get("vendas")) || null;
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

    if (url.pathname === "/api/vendas") {
      if (req.method !== "GET") return json({ ok: false }, 405);
      const v = await estado(env).ler();
      if (!v) return json({ ok: false, erro: "Aguardando o primeiro envio do servidor" });
      const d = JSON.parse(v.txt);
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
