import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { MatrizPonto } from './api'
import { AGRUPAR_ACIMA, AREA, X_CORTE, layout, quadrante, quadrantesRect, ticksY } from './matriz.ts'

const p = (id: string, check: string, esforco: string, economia: number, ws = 'ws-a'): MatrizPonto => ({
  id, check_id: check, esforco, peso: 1, economia, quadrante: quadrante(economia, esforco, 100),
  workspace_nome: ws, area: null, titulo: { 'pt-BR': id, en: id }, automatico: false,
})

test('quatro quadrantes: fácil à esquerda, ganho alto em cima, divididos pelos cortes', () => {
  const r = quadrantesRect(200)
  assert.deepEqual(r.map((x) => x.q), ['ganho_rapido', 'projeto', 'rotina', 'evitar'])
  assert.equal(r[0].x, AREA.x0); assert.equal(r[0].x + r[0].w, X_CORTE); assert.equal(r[0].y + r[0].h, 200)
  assert.equal(r[3].x + r[3].w, AREA.x1); assert.equal(r[3].y + r[3].h, AREA.y1)
})

test('bolhas: ganho maior fica mais alto e com raio maior; esforço define a faixa', () => {
  const { bolhas, yCorte } = layout([p('a', 'C03', 'trivial', 1000), p('b', 'C02', 'alto', 10), p('c', 'C14', 'baixo', 100)], 100)
  const by = Object.fromEntries(bolhas.map((b) => [b.principal, b]))
  assert.ok(by.a.y < by.c.y && by.c.y < by.b.y)
  assert.ok(by.a.r > by.c.r && by.c.r > by.b.r)
  assert.ok(by.a.x < X_CORTE && by.c.x < X_CORTE && by.b.x > X_CORTE)
  assert.equal(by.a.quadrante, 'ganho_rapido'); assert.equal(by.b.quadrante, 'evitar')
  assert.ok(yCorte !== null && Math.abs(yCorte - by.c.y) < 1e-9, 'o corte passa pela bolha que vale exatamente o corte')
})

test('poucos achados: um ponto por achado; muitos: um ponto por check e workspace com a economia somada', () => {
  assert.equal(layout([p('a', 'C03', 'trivial', 10), p('b', 'C03', 'trivial', 20)], 100).bolhas.length, 2)
  const muitos = Array.from({ length: AGRUPAR_ACIMA + 5 }, (_, i) => p(`f${i}`, i % 2 ? 'C03' : 'C10', 'trivial', 10 + i, i % 3 ? 'ws-a' : 'ws-b'))
  const lay = layout(muitos, 100)
  assert.ok(lay.agrupado)
  assert.equal(lay.bolhas.length, 4)
  const total = muitos.reduce((s, x) => s + x.economia, 0)
  assert.equal(Math.round(lay.bolhas.reduce((s, b) => s + b.economia, 0)), total)
  for (const b of lay.bolhas) {
    assert.equal(b.principal, b.ids[0].id, 'clicar abre o achado de maior economia')
    assert.ok(b.ids.every((x) => x.economia <= b.ids[0].economia))
    assert.equal(b.quadrante, quadrante(b.economia, b.esforco, 100))
  }
})

test('eixo de ganho em escala log com marcas em potências de 10', () => {
  assert.deepEqual(ticksY([10, 10000]), [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000])
  assert.deepEqual(ticksY([1, 1e6]), [1, 10, 100, 1000, 10000, 100000, 1000000])
  const { y, dom } = layout([p('a', 'C03', 'trivial', 5), p('b', 'C03', 'alto', 50000)], 100)
  assert.ok(dom[0] <= 5 && dom[1] >= 50000)
  assert.ok(Math.abs((y(10) - y(100)) - (y(100) - y(1000))) < 1e-9)
})
