// Comum aos dois painéis: busca os dados no servidor, relógio, aviso de
// conexão e alternância entre as telas (?alternar=60).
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

function iniciarPainel(url, render) {
  let anterior = null;
  async function ciclo() {
    hojeTexto();
    try {
      const r = await fetch(url, {cache: 'no-store'});
      const d = await r.json();
      if (d.ok !== false || d.hoje || d.dev_mes) { render(d, anterior); anterior = d; }
      estadoConexao(d.ok !== false, d.atualizado_em);
    } catch (e) {
      estadoConexao(false);
    }
    setTimeout(ciclo, ATUALIZAR_MS);
  }
  ciclo();

  // TV com uma tela só: alterna entre vendas e devoluções
  const alt = +(PARAMS.get('alternar') || 0);
  if (alt >= 10) {
    const outra = location.pathname.endsWith('devolucoes.html') ? '/' : '/devolucoes.html';
    setTimeout(() => { location.href = outra + location.search; }, alt * 1000);
  }

  const tip = $('tip');
  document.addEventListener('mousemove', e => {
    const t = e.target.closest('[data-tip]');
    if (t) { tip.textContent = t.dataset.tip; tip.style.left = (e.clientX + 12) + 'px'; tip.style.top = (e.clientY + 12) + 'px'; tip.style.opacity = 1; }
    else tip.style.opacity = 0;
  });
}
