import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Workspace } from './api'
import { filtrar, padrao, rotulo } from './seletor.ts'

const w = (id: string, nome: string, extra: Partial<Workspace> = {}): Workspace => ({
  workspace_id: id, workspace_name: nome, workspace_url: '', hub: false, executor: false, origens: ['real'], ...extra,
})
const WS = [w('1001', 'hub-plataforma', { hub: true }), w('1002', 'Exploração', { proposito: 'sandbox de dados' }), w('1003', 'varejo-prod')]

test('busca por nome (sem acento e sem caixa), por id e por propósito', () => {
  assert.deepEqual(filtrar(WS, 'exploracao').map((x) => x.workspace_id), ['1002'])
  assert.deepEqual(filtrar(WS, 'VAREJO').map((x) => x.workspace_id), ['1003'])
  assert.deepEqual(filtrar(WS, '1001').map((x) => x.workspace_id), ['1001'])
  assert.deepEqual(filtrar(WS, 'sandbox').map((x) => x.workspace_id), ['1002'])
  assert.equal(filtrar(WS, '  ').length, 3)
  assert.equal(filtrar(WS, 'nada').length, 0)
})

test('"Todos" é a lista com todos os ids; um id mostra o nome e o propósito', () => {
  assert.equal(rotulo(WS, ['1003', '1001', '1002']).tipo, 'todos')
  assert.deepEqual(rotulo(WS, ['1002']), { tipo: 'um', nome: 'Exploração', n: 1, total: 3, proposito: 'sandbox de dados' })
  assert.equal(rotulo(WS, ['1001']).proposito, null)
  assert.equal(rotulo(WS, ['1001', '1003']).tipo, 'alguns')
  assert.equal(rotulo(WS, []).tipo, 'nenhum')
})

test('padrão: hub no real, todos no sintético; seleção salva válida prevalece', () => {
  assert.deepEqual(padrao('real', WS), ['1001'])
  assert.deepEqual(padrao('sintetico', WS), ['1001', '1002', '1003'])
  assert.deepEqual(padrao('real', WS, ['1003', 'removido']), ['1003'])
  assert.deepEqual(padrao('real', WS, ['removido']), ['1001'])
  const misto = [...WS, w('2001', 'sint-a', { origens: ['sintetico'] })]
  assert.deepEqual(padrao('misto', misto), ['1001', '2001'])
})
