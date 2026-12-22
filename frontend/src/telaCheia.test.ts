import assert from 'node:assert/strict'
import { test } from 'node:test'
import { CLASSE, CLASSE_OVERLAY, TelaCheia } from './telaCheia.ts'

function ambiente({ api = true, falha = false } = {}) {
  const ev: Record<string, ((e: any) => void)[]> = {}
  const classes = new Set<string>()
  const doc: any = {
    fullscreenEnabled: api, fullscreenElement: null as unknown,
    exitFullscreen: async () => { doc.fullscreenElement = null; ev.fullscreenchange?.forEach((f) => f({})) },
    addEventListener: (n: string, f: any) => { (ev[n] ||= []).push(f) },
    removeEventListener: (n: string, f: any) => { ev[n] = (ev[n] || []).filter((x) => x !== f) },
  }
  const el: any = {
    classList: { toggle: (c: string, on: boolean) => { if (on) classes.add(c); else classes.delete(c) } },
    requestFullscreen: async () => { if (falha) throw new Error('negado'); doc.fullscreenElement = el },
  }
  const disparar = (n: string, e: any = {}) => ev[n]?.forEach((f) => f(e))
  return { doc, el, classes, disparar, ev }
}

test('Fullscreen API: entra, marca a classe e sai pelo mesmo botão', async () => {
  const a = ambiente()
  const tc = new TelaCheia(a.doc, () => a.el)
  const estados: boolean[] = []
  tc.ouvir((x) => estados.push(x))
  await tc.alternar()
  assert.equal(tc.modo, 'api'); assert.ok(a.classes.has(CLASSE) && !a.classes.has(CLASSE_OVERLAY)); assert.equal(a.doc.fullscreenElement, a.el)
  await tc.alternar()
  assert.equal(tc.ativa, false); assert.equal(a.doc.fullscreenElement, null); assert.ok(!a.classes.has(CLASSE))
  assert.deepEqual(estados, [true, false])
})

test('Esc no navegador (fullscreenchange) volta ao normal', async () => {
  const a = ambiente()
  const tc = new TelaCheia(a.doc, () => a.el)
  await tc.entrar()
  a.doc.fullscreenElement = null
  a.disparar('fullscreenchange')
  assert.equal(tc.ativa, false); assert.ok(!a.classes.has(CLASSE))
})

test('sem a API ou com a API negada: overlay na janela inteira, Esc sai', async () => {
  for (const opc of [{ api: false }, { api: true, falha: true }]) {
    const a = ambiente(opc)
    const tc = new TelaCheia(a.doc, () => a.el)
    await tc.entrar()
    assert.equal(tc.modo, 'overlay'); assert.ok(a.classes.has(CLASSE) && a.classes.has(CLASSE_OVERLAY))
    a.disparar('keydown', { key: 'a' })
    assert.equal(tc.ativa, true)
    a.disparar('keydown', { key: 'Escape' })
    assert.equal(tc.ativa, false); assert.ok(!a.classes.has(CLASSE_OVERLAY))
  }
})

test('destruir remove os ouvintes e sai da tela cheia', async () => {
  const a = ambiente({ api: false })
  const tc = new TelaCheia(a.doc, () => a.el)
  await tc.entrar()
  tc.destruir()
  assert.equal(tc.ativa, false); assert.equal((a.ev.keydown || []).length, 0); assert.equal((a.ev.fullscreenchange || []).length, 0)
})
