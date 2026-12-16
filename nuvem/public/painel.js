// Painel: busca os dados no servidor, relógio e aviso de conexão.
const brl = v => (v || 0).toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
const int = v => Math.round(v || 0).toLocaleString('pt-BR');
const qtdFmt = v => (v || 0).toLocaleString('pt-BR', {maximumFractionDigits: 3});
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const $ = id => document.getElementById(id);

const PARAMS = new URLSearchParams(location.search);
const ATUALIZAR_MS = Math.max(10, +(PARAMS.get('atualizar') || 30)) * 1000;

function hojeTexto() {
  $('hoje').textContent = new Date().toLocaleDateString('pt-BR', {weekday: 'long', day: '2-digit', month: 'long'});
}

function flash(id, cls) {
  const el = $(id); if (!el) return;
  el.classList.add(cls); setTimeout(() => el.classList.remove(cls), 900);
}

// Ranking: itens [{nome, valor, qtd}], medida = 'valor' | 'qtd'
function rankHtml(itens, {medida = 'valor', rotulo, sub, vazio = 'Nenhum registro ainda'} = {}) {
  if (!itens || !itens.length) return `<div class="vazio">${esc(vazio)}</div>`;
  const max = Math.max(...itens.map(x => x[medida] || 0), 1);
  return itens.map((x, i) => {
    const lab = rotulo ? rotulo(x) : brl(x.valor);
    const s = sub ? sub(x) : '';
    return `<div class="row" data-tip="${esc(x.nome)} · ${esc(lab)}${s ? ' · ' + esc(s) : ''}">` +
      `<span class="p">${i + 1}</span><span class="n">${esc(x.nome)}</span>` +
      `<span class="b"><i style="width:${((x[medida] || 0) / max * 100).toFixed(1)}%"></i></span>` +
      `<span class="v">${esc(lab)}${s ? `<small>${esc(s)}</small>` : ''}</span></div>`;
  }).join('');
}

function estadoConexao(ok, quando) {
  const live = document.querySelector('.live');
  live.classList.toggle('off', !ok);
  $('rotLive').textContent = ok ? 'Ao vivo' : 'Sem conexão com o Manager';
  if (quando) $('upd').textContent = new Date(quando).toLocaleTimeString('pt-BR', {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

// Login (só na versão da internet: o servidor responde 401 quando falta entrar)
function pedirLogin(continuar) {
  const tela = $('login'), f = $('fLogin'), erro = $('lErro'), btn = $('lBtn');
  tela.classList.add('on');
  setTimeout(() => $('lUsu').focus(), 50);
  f.onsubmit = async e => {
    e.preventDefault();
    erro.textContent = ''; btn.disabled = true;
    try {
      const r = await fetch('/api/login', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({login: $('lUsu').value.trim(), senha: $('lSenha').value})});
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) { $('lSenha').value = ''; tela.classList.remove('on'); continuar(); }
      else erro.textContent = d.erro || 'Login ou senha incorretos.';
    } catch (_) { erro.textContent = 'Sem conexão. Tente de novo.'; }
    btn.disabled = false;
  };
}

function iniciarPainel(url, render) {
  let anterior = null, timer = null;
  async function ciclo() {
    clearTimeout(timer);
    hojeTexto();
    try {
      const r = await fetch(url, {cache: 'no-store'});
      if (r.status === 401) { pedirLogin(ciclo); return; }
      const d = await r.json();
      $('sair').hidden = !d.sessao;
      if (d.ok !== false || d.hoje || d.dev_mes) { render(d, anterior); anterior = d; }
      estadoConexao(d.ok !== false, d.atualizado_em);
    } catch (e) {
      estadoConexao(false);
    }
    timer = setTimeout(ciclo, ATUALIZAR_MS);
  }
  ciclo();
  $('sair').onclick = async e => {
    e.preventDefault();
    await fetch('/api/sair', {method: 'POST'}).catch(() => {});
    clearTimeout(timer); pedirLogin(ciclo);
  };

  const tip = $('tip');
  document.addEventListener('mousemove', e => {
    const t = e.target.closest('[data-tip]');
    if (t) { tip.textContent = t.dataset.tip; tip.style.left = (e.clientX + 12) + 'px'; tip.style.top = (e.clientY + 12) + 'px'; tip.style.opacity = 1; }
    else tip.style.opacity = 0;
  });
}

// App instalável (PWA). O navegador só aceita service worker em HTTPS ou localhost.
if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}
