import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Workspace } from './api'
import { urlPacote } from './exportar.ts'
import { avisos, cabecalho, chaveFiltro, qsFiltro, statusDoCheck, type Filtro } from './filtro.ts'
import { telaDaFonte } from './fonte.ts'
import { padrao } from './seletor.ts'

const w = (id: string, extra: Partial<Workspace> = {}): Workspace => ({
  workspace_id: id, workspace_name: `ws-${id}`, workspace_url: '', hub: false, executor: false, origens: ['real'], ...extra,
})
const WS = [w('1', { hub: true }), w('2'), w('3')]
const filtro = (p: Partial<Filtro>): Filtro => ({
  pedidos: [], presentes: [], ausentes: [], total: 200, analise_ws: [], completo: false, gasto_por_ws: true, incompletos: [], ...p,
})

test('"Todos" ou seleção que cobre a análise inteira não filtram; o resto vira o parâmetro workspaces', () => {
  assert.equal(chaveFiltro(WS, ['3', '1', '2']), '', 'Todos')
  assert.equal(chaveFiltro(WS, []), '')
  assert.equal(chaveFiltro(WS, ['2']), '2')
  assert.equal(chaveFiltro(WS, ['3', '1']), '1,3', 'ordenado: a mesma seleção é a mesma chave')
  assert.equal(chaveFiltro(WS, ['1', '2'], ['2', '1']), '', 'cobre todos os workspaces da análise')
  assert.equal(chaveFiltro(WS, ['1'], ['1', '2']), '1')
  assert.equal(chaveFiltro(WS, ['1'], ['1', '999']), '', 'workspaces da análise fora da lista do seletor não contam')
  assert.equal(qsFiltro(''), '')
  assert.equal(qsFiltro('1,3'), '&workspaces=1%2C3')
})

test('cabeçalho: análise inteira, "mostrando 1 de 200" ou nenhum workspace dela', () => {
  assert.deepEqual(cabecalho({ workspaces: ['1', '2'] }), { k: 'scan.last', n: 2, total: 2 })
  assert.deepEqual(cabecalho({ workspaces: ['1', '2'] }, true), { k: 'scan.anterior', n: 2, total: 2 }, 'análise anterior do seletor não é a "última"')
  assert.deepEqual(cabecalho({ workspaces: ['1'], filtro: filtro({ presentes: ['1'] }) }), { k: 'scan.last_recorte', n: 1, total: 200 })
  assert.deepEqual(cabecalho({ workspaces: [], filtro: filtro({ ausentes: ['9'] }) }), { k: 'scan.fora', n: 0, total: 200 })
  assert.equal(cabecalho({ workspaces: ['1', '2'], filtro: filtro({ presentes: ['1', '2'], completo: true, total: 2 }) }).k, 'scan.last')
})

test('workspace fora da última análise vira o estado "fora", nunca dados de outros workspaces', () => {
  assert.equal(telaDaFonte('real', 'real|9', { fonte: 'real', filtro: { presentes: [] } }, 'real|9'), 'fora')
  assert.equal(telaDaFonte('real', 'real|1', { fonte: 'real', filtro: { presentes: ['1'] } }, 'real|1'), 'analise')
  assert.equal(telaDaFonte('real', 'real|', { fonte: 'real' }, 'real|1'), 'carregando', 'troca de seleção: carrega antes de mostrar')
  assert.equal(telaDaFonte('real', 'real|1', null, 'real|1'), 'vazia')
})

test('avisos do recorte: ausentes, análise antiga e listas cortadas', () => {
  assert.deepEqual(avisos(null), [])
  assert.deepEqual(avisos(filtro({ ausentes: ['9'] })), [], 'sem nenhum presente, a tela é o estado "fora"')
  assert.deepEqual(avisos(filtro({ presentes: ['1'], ausentes: ['9', '8'], gasto_por_ws: false, incompletos: ['inventario'] })).map((a) => a.k),
    ['filtro.ausentes', 'filtro.antiga', 'filtro.incompleto_inventario'])
})

test('seleção inicial sem nada salvo: os workspaces da última análise; a salva prevalece', () => {
  assert.deepEqual(padrao('real', WS, null, ['2', '3']), ['2', '3'])
  assert.deepEqual(padrao('real', WS, ['1'], ['2', '3']), ['1'])
  assert.deepEqual(padrao('real', WS, null, ['999']), ['1'], 'análise sem workspace listado: o hub')
})

test('"Exportar para análise" leva o filtro', () => {
  assert.equal(urlPacote('real', true, 'pt-BR', 's1', '1'), '/api/export/pacote?fonte=real&anonimizar=true&lang=pt-BR&scan_id=s1&workspaces=1')
  assert.equal(urlPacote('real', true, 'pt-BR', 's1', ''), '/api/export/pacote?fonte=real&anonimizar=true&lang=pt-BR&scan_id=s1')
})

test('rótulo do filtro de checks: C08 e C22 usam o nome do C07, inclusive na fonte Misto', () => {
  const st = { C07: { nome: 'Uso de tabelas' }, C45: { nome: 'Tempestividade' } }
  assert.equal(statusDoCheck(st, 'C22')?.nome, 'Uso de tabelas')
  assert.equal(statusDoCheck(st, 'C08')?.nome, 'Uso de tabelas')
  assert.equal(statusDoCheck(st, 'C45')?.nome, 'Tempestividade')
  assert.equal(statusDoCheck({ 'C07·real': { nome: 'Uso de tabelas' } }, 'C22')?.nome, 'Uso de tabelas')
  assert.equal(statusDoCheck(st, 'C99'), undefined)
})
