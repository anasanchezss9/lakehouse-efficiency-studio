// QA do LES: varredura da tela visível. Cole a função inteira no evaluate_script do chrome-devtools depois de abrir
// cada aba (ou drawer). Devolve o que um cliente veria de errado: texto quebrado, chave de tradução crua, número
// inválido, imagem quebrada, tabela vazia sem mensagem e botões sem rótulo.
() => {
  const visivel = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden' }
  const txt = (el) => el.innerText ?? el.textContent ?? ''   // SVG não tem innerText
  const texto = document.body.innerText
  const problemas = []
  const ruins = [/\bundefined\b/g, /\bNaN\b/g, /\[object Object\]/g, /\bnull\b/g, /\bInfinity\b/g, /R\$\s?-\d/g, /\{[a-z_]+\}/g]
  for (const rx of ruins) {
    for (const m of texto.matchAll(rx)) {
      problemas.push({ tipo: 'texto', achado: m[0], trecho: texto.slice(Math.max(0, m.index - 60), m.index + 60).replace(/\s+/g, ' ') })
      if (problemas.length > 40) break
    }
  }
  const prefixos = 'fr|tb|mx|ov|fd|exp|ev|kpi|prog|est|imp|conf|effort|cat|prop|empty|adm|inv|aud|arch|cost|hl|bt'
  const chave = new RegExp(`(^|[\\s(])((?:${prefixos})\\.[a-z][a-z0-9_]*(?:\\.[a-z0-9_]+)*)(?=$|[\\s),.:])`, 'g')
  for (const m of texto.matchAll(chave)) problemas.push({ tipo: 'chave_i18n_crua', achado: m[2] })
  for (const img of document.querySelectorAll('img')) if (visivel(img) && img.complete && img.naturalWidth === 0) problemas.push({ tipo: 'imagem_quebrada', src: img.src })
  for (const t of document.querySelectorAll('table')) {
    if (visivel(t) && t.querySelectorAll('tbody tr').length === 0 && !txt(t.parentElement).match(/nenhum|sem |no |empty|vazio/i)) {
      problemas.push({ tipo: 'tabela_vazia_sem_mensagem', id: t.id || t.className })
    }
  }
  for (const b of document.querySelectorAll('button, a[href]')) {
    if (visivel(b) && !txt(b).trim() && !b.getAttribute('aria-label') && !b.getAttribute('title')) {
      problemas.push({ tipo: 'botao_sem_rotulo', html: b.outerHTML.slice(0, 120) })
    }
  }
  const largos = [...document.querySelectorAll('main *')].filter((el) => visivel(el) && el.scrollWidth > el.clientWidth + 40
    && getComputedStyle(el).overflowX === 'visible' && el.children.length === 0).slice(0, 5)
  for (const el of largos) problemas.push({ tipo: 'texto_estourando', trecho: txt(el).slice(0, 80) })
  return { aba: document.querySelector('#tabs button.on')?.dataset.tab, problemas: problemas.slice(0, 60), total: problemas.length }
}
