import assert from 'node:assert/strict'
import { test } from 'node:test'
import { telaDaFonte } from './fonte.ts'

test('trocar de fonte mostra carregamento, não o estado vazio', () => {
  assert.equal(telaDaFonte('real', null, null), 'carregando')
  assert.equal(telaDaFonte('real', 'sintetico', null), 'carregando')
})

test('análise de outra fonte nunca aparece', () => {
  assert.equal(telaDaFonte('real', 'sintetico', { fonte: 'sintetico' }), 'carregando')
  assert.equal(telaDaFonte('real', 'real', { fonte: 'sintetico' }), 'vazia')
  assert.equal(telaDaFonte('sintetico', 'sintetico', {}), 'analise')
})

test('depois da resposta: vazia só se a fonte não tem análise', () => {
  assert.equal(telaDaFonte('real', 'real', null), 'vazia')
  assert.equal(telaDaFonte('real', 'real', { fonte: 'real' }), 'analise')
})
