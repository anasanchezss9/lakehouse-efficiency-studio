import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { FAresta, FNo } from './tempestividade.ts'
import { NH, NW, ajuste, barrasHoras, camadaTabela, condensar, fmtCad, fmtIntervalo, layout, nomeCurto, vizinhanca } from './tempestividade.ts'

const no = (id: string, tipo: FNo['tipo'], extra: Partial<FNo> = {}): FNo => ({ id, tipo, subtipo: tipo === 'produtor' ? 'JOB' : tipo, nome: id, status: 'ok', ...extra })
const ar = (de: string, para: string): FAresta => ({ de, para, tipo: para.startsWith('tabela') ? 'escrita' : 'leitura', caminho: false })

// raw -> silver -> três golds e uma dimensão, cada gold com um consumidor (o cenário do preset sintético).
const NOS = [
  no('job:raw', 'produtor', { raiz: true, nome: 'raw_5min', cad_atual_min: 5 }), no('tabela:c.raw.ev', 'tabela', { nome: 'c.raw.ev', camada: 'raw', status: 'limitado' }),
  no('job:silver', 'produtor', { nome: 'silver_5min' }), no('tabela:c.silver.ev', 'tabela', { nome: 'c.silver.ev', camada: 'silver', status: 'limitado' }),
  no('job:g1', 'produtor', { nome: 'g1' }), no('job:g2', 'produtor', { nome: 'g2' }), no('job:g3', 'produtor', { nome: 'g3' }),
  no('tabela:c.gold.vendas', 'tabela', { nome: 'c.gold.vendas', camada: 'gold', status: 'oportunidade' }),
  no('tabela:c.gold.ruptura', 'tabela', { nome: 'c.gold.ruptura', camada: 'gold', status: 'limitado' }),
  no('tabela:c.gold.dim_loja', 'tabela', { nome: 'c.gold.dim_loja', camada: 'gold', status: 'oportunidade' }),
  no('dashboard:d', 'consumidor', { subtipo: 'DASHBOARD' }), no('genie:g', 'consumidor', { subtipo: 'GENIE' }),
  no('query:q', 'consumidor', { subtipo: 'QUERY', binding: true }),
]
const ARESTAS = [ar('job:raw', 'tabela:c.raw.ev'), ar('tabela:c.raw.ev', 'job:silver'), ar('job:silver', 'tabela:c.silver.ev'),
  ar('tabela:c.silver.ev', 'job:g1'), ar('tabela:c.silver.ev', 'job:g2'), ar('tabela:c.silver.ev', 'job:g3'),
  ar('job:g1', 'tabela:c.gold.vendas'), ar('job:g2', 'tabela:c.gold.ruptura'), ar('job:g3', 'tabela:c.gold.dim_loja'),
  ar('tabela:c.gold.vendas', 'dashboard:d'), ar('tabela:c.gold.dim_loja', 'genie:g'), ar('tabela:c.gold.ruptura', 'query:q')]
const CAMINHO = ['job:raw', 'tabela:c.raw.ev', 'job:silver', 'tabela:c.silver.ev', 'job:g2', 'tabela:c.gold.ruptura', 'query:q']

test('jobs viram chips das tabelas que escrevem; arestas tabela -> tabela via job', () => {
  const { nos, arestas } = condensar(NOS, ARESTAS, CAMINHO)
  assert.ok(nos.every((n) => n.kind !== ('produtor' as any)))
  const raw = nos.find((n) => n.id === 'tabela:c.raw.ev')!
  assert.deepEqual(raw.escritores.map((e) => e.nome), ['raw_5min']); assert.ok(raw.raiz && raw.caminho)
  const e = arestas.find((x) => x.de === 'tabela:c.raw.ev' && x.para === 'tabela:c.silver.ev')!
  assert.deepEqual(e.via, ['silver_5min']); assert.equal(e.estado, 'cam')
  assert.equal(arestas.find((x) => x.para === 'tabela:c.gold.vendas')!.estado, 'opp')
  assert.equal(arestas.find((x) => x.para === 'query:q')!.estado, 'cam')
  assert.equal(arestas.length, 7)
})

test('colunas por camada: raw, silver, gold fatos, gold dimensões, consumidores', () => {
  const { nos, arestas } = condensar(NOS, ARESTAS, CAMINHO)
  const { colunas, postos } = layout(nos, arestas)
  assert.deepEqual(colunas.map((c) => c.camada), ['raw', 'silver', 'gold_fato', 'gold_dim', 'consumidor'])
  const col = Object.fromEntries(postos.map((p) => [p.id, p.col]))
  assert.equal(col['tabela:c.gold.dim_loja'], 3); assert.equal(col['query:q'], 4); assert.equal(colunas[0].schemas[0], 'raw')
})

test('camada pelo nome e, sem pista, pela posição no grafo', () => {
  assert.equal(camadaTabela(no('t', 'tabela', { nome: 'c.s.dim_cliente' }), 1, false), 'gold_dim')
  assert.equal(camadaTabela(no('t', 'tabela', { nome: 'c.s.x' }), 0, true), 'raw')
  assert.equal(camadaTabela(no('t', 'tabela', { nome: 'c.s.x' }), 1, true), 'silver')
  assert.equal(camadaTabela(no('t', 'tabela', { nome: 'c.s.x' }), 1, false), 'gold_fato')
})

test('sem sobreposição e ordem que segue os pais', () => {
  const { nos, arestas } = condensar(NOS, ARESTAS, CAMINHO)
  const { postos, largura, altura } = layout(nos, arestas)
  for (const a of postos) for (const b of postos) {
    if (a === b) continue
    const sobrepoe = a.x < b.x + NW && b.x < a.x + NW && a.y < b.y + NH && b.y < a.y + NH
    assert.ok(!sobrepoe, `${a.id} × ${b.id}`)
  }
  const y = Object.fromEntries(postos.map((p) => [p.id, p.y]))
  assert.ok(y['dashboard:d'] < y['query:q'] === (y['tabela:c.gold.vendas'] < y['tabela:c.gold.ruptura']), 'consumidor na ordem da tabela que lê')
  assert.ok(largura >= 4 * 262 + NW && altura > 2 * NH)
})

test('mapa completo alinhado ao topo', () => {
  const { nos, arestas } = condensar(NOS, ARESTAS, CAMINHO)
  const { postos } = layout(nos, arestas, 'topo')
  const primeiro = Math.min(...postos.map((p) => p.y))
  for (const c of [0, 1, 2, 3, 4]) assert.equal(Math.min(...postos.filter((p) => p.col === c).map((p) => p.y)), primeiro)
})

test('hover destaca a montante e a jusante', () => {
  const { arestas } = condensar(NOS, ARESTAS, CAMINHO)
  const v = vizinhanca('tabela:c.gold.vendas', arestas)
  assert.ok(v.has('tabela:c.raw.ev') && v.has('tabela:c.silver.ev') && v.has('dashboard:d'))
  assert.ok(!v.has('query:q') && !v.has('tabela:c.gold.ruptura'), 'outros ramos esmaecem')
})

test('ciclo não trava e ajuste de escala', () => {
  const r = condensar([no('tabela:a', 'tabela'), no('job:x', 'produtor'), no('tabela:b', 'tabela')],
    [ar('tabela:a', 'job:x'), ar('job:x', 'tabela:b'), ar('tabela:b', 'job:x'), ar('job:x', 'tabela:a')])
  assert.equal(layout(r.nos, r.arestas).postos.length, 2)
  assert.equal(ajuste(2000, 600, 1000, 600), 0.5); assert.equal(ajuste(500, 300, 1000, 600), 1); assert.equal(ajuste(9000, 600, 1000, 600), 0.45)
})

test('cadência e intervalo em texto nos dois idiomas, horas e nome curto', () => {
  assert.equal(fmtCad(5, 'pt-BR'), '5 min'); assert.equal(fmtCad(60, 'pt-BR'), '1 h'); assert.equal(fmtCad(150, 'pt-BR'), '2,5 h')
  assert.equal(fmtCad(150, 'en'), '2.5 h'); assert.equal(fmtCad(1440, 'pt-BR'), 'diária'); assert.equal(fmtCad(1440, 'en'), 'daily')
  assert.equal(fmtCad(null, 'en', true), 'continuous'); assert.equal(fmtCad(null, 'pt-BR'), '—')
  assert.equal(fmtIntervalo(1441, 'pt-BR'), '1×/dia'); assert.equal(fmtIntervalo(60, 'en'), 'every ~1 h')
  const b = barrasHoras({ 8: 2, 9: 4 })
  assert.equal(b.length, 24); assert.equal(b[9], 1); assert.equal(b[8], 0.5)
  assert.equal(nomeCurto('cat.gold.vendas', 'tabela'), 'vendas'); assert.equal(nomeCurto('painel', 'consumidor'), 'painel')
})

test('tabela cujo escritor ficou fora do diagrama mostra o escritor que veio do backend', () => {
  const nos = [no('tabela:c.ctx.cli', 'tabela', { nome: 'c.ctx.cli', continuo: true,
    escritores: [{ id: 'job:stream', nome: 'StreamCtx', subtipo: 'JOB', cad_atual_min: null, continuo: true }] }),
  no('query:q', 'consumidor', { subtipo: 'QUERY' })]
  const { nos: m } = condensar(nos, [ar('tabela:c.ctx.cli', 'query:q')])
  const t = m.find((n) => n.id === 'tabela:c.ctx.cli')!
  assert.deepEqual(t.escritores.map((e) => [e.nome, e.fora, e.continuo]), [['StreamCtx', true, true]])
  assert.equal(t.icone, 'ST')
  const desenhado = condensar([no('job:j', 'produtor', { nome: 'J' }), ...nos], [ar('job:j', 'tabela:c.ctx.cli'), ar('tabela:c.ctx.cli', 'query:q')])
  assert.deepEqual(desenhado.nos.find((n) => n.id === 'tabela:c.ctx.cli')!.escritores.map((e) => [e.nome, !!e.fora]), [['J', false]])
})
