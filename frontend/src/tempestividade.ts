// Mapa de linhagem da aba Tempestividade (C45), no desenho do mapa do OntologyMap: colunas por CAMADA
// (raw/bronze -> silver/prata -> gold fatos e métricas / gold dimensões -> consumidores finais), os nós são
// tabelas e consumidores, e os jobs e pipelines viram chips no cartão da tabela que escrevem.

export interface FNo {
  id: string; tipo: 'produtor' | 'tabela' | 'consumidor'; subtipo: string; nome: string; workspace_id?: string | null
  // Consumidor de outro workspace que não o do produtor (o filtro da tela não recorta consumidores).
  workspace_externo?: boolean; workspace_nome?: string
  camada?: string; cad_atual_min?: number | null; continuo?: boolean; consumida_min?: number | null; p90_min?: number | null
  necessaria_min?: number | null; sugestao_min?: number | null; status: string; raiz?: boolean; caminho?: boolean; binding?: boolean
  esporadico?: boolean; sessoes?: number; dias?: number; usuarios?: number; exemplos_usuarios?: string[]; ultimas?: string[]
  horas?: Record<string, number>; app?: string | null; objeto_id?: string; leitores?: number; tabelas?: string[]; origem?: string
  // Consumidor que limita: leitura na tabela deste fluxo (as outras métricas somam todas as tabelas que ele lê).
  tabela_binding?: string | null; sessoes_binding?: number; dias_binding?: number | null
  // Escritores da tabela no grafo inteiro (podem não estar desenhados neste fluxo).
  escritores?: { id: string; nome: string; subtipo?: string; cad_atual_min?: number | null; continuo?: boolean }[]
  // Leitores da tabela na linhagem antes do limite de arestas (leitores = os que couberam no grafo).
  leitores_linhagem?: number
}
export interface FAresta { de: string; para: string; tipo: 'escrita' | 'leitura'; caminho: boolean }

export type Camada = 'raw' | 'silver' | 'gold_fato' | 'gold_dim' | 'consumidor'
export const CAMADAS: Camada[] = ['raw', 'silver', 'gold_fato', 'gold_dim', 'consumidor']
export type Estado = 'cam' | 'opp' | 'lim' | 'ok'

export interface Escritor { id: string; nome: string; subtipo: string; cad_atual_min?: number | null; continuo?: boolean
  sugestao_min?: number | null; necessaria_min?: number | null; status: string; raiz: boolean; fora?: boolean }
export interface MNo {
  id: string; kind: 'tabela' | 'consumidor'; nome: string; camada: Camada; status: string; icone: string
  escritores: Escritor[]; raiz: boolean; binding: boolean; caminho: boolean; no: FNo
}
export interface MAresta { de: string; para: string; via: string[]; estado: Estado }

const DIM_RE = /^(dim|dimensao|dimension|d)_/i

function estadoDe(status: string | undefined): Estado {
  return status === 'oportunidade' ? 'opp' : status === 'limitado' ? 'lim' : 'ok'
}

/** Junta os produtores nas arestas: tabela -> job -> tabela vira tabela -> tabela (via job), e o job vira chip. */
export function condensar(nos: FNo[], arestas: FAresta[], caminho: string[] = []) {
  const porId = Object.fromEntries(nos.map((n) => [n.id, n]))
  const sai: Record<string, string[]> = {}
  const ent: Record<string, string[]> = {}
  for (const e of arestas) {
    if (!porId[e.de] || !porId[e.para]) continue
    ;(sai[e.de] ||= []).push(e.para); (ent[e.para] ||= []).push(e.de)
  }
  const ehProd = (id: string) => porId[id]?.tipo === 'produtor'
  const tabelas = nos.filter((n) => n.tipo === 'tabela')
  const consumidores = nos.filter((n) => n.tipo === 'consumidor')
  // Caminho até o limitante só com tabelas e consumidores.
  const cam = caminho.filter((id) => porId[id] && !ehProd(id))
  const pares = new Set(cam.slice(1).map((b, i) => `${cam[i]}>${b}`))
  const raizes = new Set(nos.filter((n) => n.raiz).map((n) => n.id))
  const tEnt: Record<string, string[]> = {}
  const tSai: Record<string, string[]> = {}
  const mar: Record<string, MAresta> = {}
  const liga = (a: string, b: string, via?: string) => {
    const k = `${a}>${b}`
    if (!mar[k]) {
      const alvo = porId[b], fonte = porId[a]
      const estado: Estado = pares.has(k) ? 'cam' : estadoDe(alvo.tipo === 'consumidor' ? fonte.status : alvo.status)
      mar[k] = { de: a, para: b, via: [], estado }
      ;(tSai[a] ||= []).push(b); (tEnt[b] ||= []).push(a)
    }
    if (via && !mar[k].via.includes(via)) mar[k].via.push(via)
  }
  for (const t of tabelas) {
    for (const x of sai[t.id] || []) {
      if (ehProd(x)) for (const t2 of sai[x] || []) { if (porId[t2]?.tipo === 'tabela' && t2 !== t.id) liga(t.id, t2, porId[x].nome) }
      else if (porId[x]?.tipo === 'consumidor') liga(t.id, x)
    }
  }
  const icone = (n: FNo, escr: Escritor[]) => {
    if (n.tipo === 'consumidor') return n.subtipo
    const curto = n.nome.split('.').pop() || n.nome
    if (/^mv_/i.test(curto)) return 'MV'
    return escr.some((e) => e.continuo) ? 'ST' : 'TABELA'
  }
  const mnos: MNo[] = []
  for (const n of tabelas) {
    const desenhados: Escritor[] = (ent[n.id] || []).filter(ehProd).map((p) => ({
      id: p, nome: porId[p].nome, subtipo: porId[p].subtipo, cad_atual_min: porId[p].cad_atual_min, continuo: porId[p].continuo,
      sugestao_min: porId[p].sugestao_min, necessaria_min: porId[p].necessaria_min, status: porId[p].status, raiz: raizes.has(p),
    }))
    const escritores: Escritor[] = desenhados.length ? desenhados : (n.escritores || []).map((e) => ({
      id: e.id, nome: e.nome, subtipo: e.subtipo || '', cad_atual_min: e.cad_atual_min, continuo: e.continuo, status: 'ok', raiz: false, fora: true,
    }))
    mnos.push({ id: n.id, kind: 'tabela', nome: n.nome, camada: camadaTabela(n, tEnt[n.id]?.length || 0, tSai[n.id]?.some((b) => porId[b]?.tipo === 'tabela') || false),
      status: n.status, icone: icone(n, escritores), escritores, raiz: escritores.some((e) => e.raiz), binding: false,
      caminho: cam.includes(n.id), no: n })
  }
  for (const n of consumidores) {
    if (!(tEnt[n.id] || []).length) continue
    mnos.push({ id: n.id, kind: 'consumidor', nome: n.nome, camada: 'consumidor', status: n.status, icone: icone(n, []),
      escritores: [], raiz: false, binding: !!n.binding, caminho: cam.includes(n.id), no: n })
  }
  return { nos: mnos, arestas: Object.values(mar) }
}

/** Camada pelo schema/nome (raw, silver, gold; gold dividido em fatos e dimensões) ou, sem pista, pela posição no grafo. */
export function camadaTabela(n: FNo, entradas: number, saiParaTabela: boolean): Camada {
  const curto = n.nome.split('.').pop() || n.nome
  const c = (n.camada || '').toLowerCase()
  if (c === 'raw') return 'raw'
  if (c === 'silver') return 'silver'
  if (c === 'gold') return DIM_RE.test(curto) ? 'gold_dim' : 'gold_fato'
  if (DIM_RE.test(curto)) return 'gold_dim'
  if (!entradas) return 'raw'
  return saiParaTabela ? 'silver' : 'gold_fato'
}

export const NW = 212, NH = 64, COL_W = 262, GAP_Y = 18, PAD = 22, TOPO = 46

export interface Posto extends MNo { x: number; y: number; col: number }
export interface Coluna { camada: Camada; n: number; schemas: string[] }

/** Colunas por camada, ordem pelos pais e filhos (baricentro, ida e volta) e nós centrados na coluna. */
export function layout(nos: MNo[], arestas: MAresta[], alinhar: 'centro' | 'topo' = 'centro') {
  const cols = CAMADAS.map((c) => nos.filter((n) => n.camada === c)).filter((x) => x.length)
  const ordem: Record<string, number> = {}
  const pais: Record<string, string[]> = {}
  const filhos: Record<string, string[]> = {}
  arestas.forEach((e) => { (pais[e.para] ||= []).push(e.de); (filhos[e.de] ||= []).push(e.para) })
  const media = (ids: string[] | undefined) => {
    const v = (ids || []).map((i) => ordem[i]).filter((x) => x !== undefined)
    return v.length ? v.reduce((s, x) => s + x, 0) / v.length : undefined
  }
  cols.forEach((itens) => { itens.sort((a, b) => Number(b.raiz) - Number(a.raiz) || a.nome.localeCompare(b.nome)); itens.forEach((n, i) => { ordem[n.id] = i }) })
  for (let volta = 0; volta < 3; volta++) {
    const seq = volta % 2 ? [...cols].reverse() : cols
    for (const itens of seq) {
      const chave = (n: MNo) => (volta % 2 ? media(filhos[n.id]) : media(pais[n.id])) ?? ordem[n.id]
      const k = Object.fromEntries(itens.map((n) => [n.id, chave(n)]))
      itens.sort((a, b) => k[a.id] - k[b.id] || a.nome.localeCompare(b.nome))
      itens.forEach((n, i) => { ordem[n.id] = i })
    }
  }
  const maxN = Math.max(1, ...cols.map((c) => c.length))
  const altura = TOPO + PAD * 2 + maxN * (NH + GAP_Y) - GAP_Y
  const postos: Posto[] = []
  cols.forEach((itens, c) => {
    const total = itens.length * (NH + GAP_Y) - GAP_Y
    const y0 = TOPO + PAD + (alinhar === 'topo' ? 0 : ((maxN * (NH + GAP_Y) - GAP_Y) - total) / 2)
    itens.forEach((n, i) => postos.push({ ...n, col: c, x: PAD + c * COL_W, y: y0 + i * (NH + GAP_Y) }))
  })
  const colunas: Coluna[] = cols.map((itens) => ({
    camada: itens[0].camada, n: itens.length,
    schemas: [...new Set(itens.filter((n) => n.kind === 'tabela').map((n) => n.nome.split('.').slice(-2, -1)[0]).filter(Boolean))],
  }))
  return { postos, colunas, largura: PAD * 2 + (cols.length - 1) * COL_W + NW, altura }
}

/** Curva Bézier entre cartões (a mesma do OntologyMap); na mesma coluna, contorna pela direita. */
export function caminhoAresta(a: { x: number; y: number; col: number }, b: { x: number; y: number; col: number }) {
  const ay = a.y + NH / 2, by = b.y + NH / 2
  if (a.col === b.col) {
    const x = a.x + NW, dobra = 60
    return `M ${x} ${ay} C ${x + dobra} ${ay}, ${x + dobra} ${by}, ${x} ${by}`
  }
  const [s, t] = a.x < b.x ? [a, b] : [b, a]
  const sx = s.x + NW, tx = t.x, sy = s === a ? ay : by, ty = s === a ? by : ay
  const dx = (tx - sx) * 0.5
  return `M ${sx} ${sy} C ${sx + dx} ${sy}, ${tx - dx} ${ty}, ${tx} ${ty}`
}

/** Tudo o que está a montante e a jusante de um nó (para destacar os caminhos no hover). */
export function vizinhanca(foco: string, arestas: { de: string; para: string }[]): Set<string> {
  const s = new Set([foco])
  for (const [de, para] of [['de', 'para'], ['para', 'de']] as const) {
    const fila = [foco]
    const vistos = new Set([foco])
    while (fila.length) {
      const n = fila.shift()!
      for (const e of arestas) if (e[de] === n && !vistos.has(e[para])) { vistos.add(e[para]); s.add(e[para]); fila.push(e[para]) }
    }
  }
  return s
}

/** Escala para caber na área visível, sem ampliar além de 1 e sem ficar ilegível. */
export function ajuste(largura: number, altura: number, w: number, h: number, minimo = 0.45) {
  return Math.max(minimo, Math.min(1, w / largura, h / altura))
}

/** Cadência em texto curto: 5 min, 1 h, 2,5 h, diária, contínuo. */
export function fmtCad(m: number | null | undefined, lang: string, continuo = false): string {
  const pt = lang !== 'en'
  if (continuo) return pt ? 'contínuo' : 'continuous'
  if (m === null || m === undefined) return '—'
  if (m < 60) return `${Math.round(m)} min`
  if (m < 1440) {
    const h = m / 60
    const s = Math.abs(h - Math.round(h)) < 0.05 ? String(Math.round(h)) : h.toFixed(1)
    return `${pt ? s.replace('.', ',') : s} h`
  }
  const d = m / 1440
  if (Math.abs(d - 1) < 0.05) return pt ? 'diária' : 'daily'
  return pt ? `${Math.round(d)} dias` : `${Math.round(d)} days`
}

/** Intervalo entre leituras para "lê a cada ...": perto de um dia vira "1×/dia". */
export function fmtIntervalo(m: number | null | undefined, lang: string): string {
  const pt = lang !== 'en'
  if (m !== null && m !== undefined && m >= 1440 * 0.9 && m <= 1440 * 1.1) return pt ? '1×/dia' : 'once a day'
  return pt ? `a cada ~${fmtCad(m, lang)}` : `every ~${fmtCad(m, lang)}`
}

/** Barras das 24 horas (0 a 1) a partir do histograma de leituras por hora. */
export function barrasHoras(horas: Record<string, number> | undefined): number[] {
  const v = Array.from({ length: 24 }, (_, h) => Number((horas || {})[h] ?? (horas || {})[String(h)] ?? 0))
  const max = Math.max(...v)
  return max ? v.map((x) => x / max) : v
}

export const corte = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + '…' : s)

/** Nome curto da tabela no cartão (só o nome; o schema vai no título da coluna e no detalhe). */
export function nomeCurto(nome: string, kind: MNo['kind']): string {
  if (kind !== 'tabela') return nome
  return nome.split('.').pop() || nome
}
