import assert from 'node:assert/strict'
import { test } from 'node:test'
import { avisos, basePreco, bytes, duracao } from './custo.ts'

test('avisos agrupados por chave, com os detalhes juntos', () => {
  assert.deepEqual(avisos(['system_direto:a.sql', 'system_direto:b.sql', 'volumes_sinteticos', 'sem_consultas:x:y']),
    [['system_direto', 'a.sql, b.sql'], ['volumes_sinteticos', ''], ['sem_consultas', 'x:y']])
})

test('bytes e duração legíveis', () => {
  assert.equal(bytes(7.4e12), '7.4 TB')
  assert.equal(bytes(512), '512 B')
  assert.equal(duracao(45), '45 s')
  assert.equal(duracao(113), '1 min 53 s')
  assert.equal(duracao(3421), '57 min 1 s')
  assert.equal(duracao(7300), '2 h 2 min')
})

test('base de preço: contrato, desconto da instalação ou lista sem desconto (o subtítulo do gasto segue o aviso)', () => {
  assert.equal(basePreco({ PRECOS: { fonte_desconto: 'account_prices', desconto: 0 } }), 'contrato')
  assert.equal(basePreco({ 'PRECOS·real': { desconto: 0.32 } }), 'parametro')
  assert.equal(basePreco({ PRECOS: { desconto: 0 } }), 'lista')
  assert.equal(basePreco({ C01: {} }), null)
})
