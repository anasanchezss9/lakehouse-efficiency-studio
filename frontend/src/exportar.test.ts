import assert from 'node:assert/strict'
import { test } from 'node:test'
import { conteudoDoPacote, fmtBytes, nomeArquivo, somenteLeitura, tamanhoEstimado, urlPacote, validarArquivo } from './exportar.ts'

test('URL do pacote leva fonte, anonimização, idioma e a análise', () => {
  assert.equal(urlPacote('real', true, 'pt-BR'), '/api/export/pacote?fonte=real&anonimizar=true&lang=pt-BR')
  assert.equal(urlPacote('misto', false, 'en', 'scan-1'), '/api/export/pacote?fonte=misto&anonimizar=false&lang=en&scan_id=scan-1')
  assert.equal(urlPacote('real', true, 'pt-BR', 'scan-1', '', '/iniciar'), '/api/export/pacote/iniciar?fonte=real&anonimizar=true&lang=pt-BR&scan_id=scan-1')
})

test('tamanho estimado cresce com os achados e sai em KB ou MB', () => {
  const um = tamanhoEstimado({ findings: [{ titulo: 'x'.repeat(1000) }] })
  const mil = tamanhoEstimado({ findings: Array.from({ length: 1000 }, () => ({ titulo: 'x'.repeat(1000) })) })
  assert.ok(mil > 900 * um)
  assert.equal(fmtBytes(10 * 1024), '10 KB')
  assert.equal(fmtBytes(3.5 * 1024 * 1024), '3.5 MB')
})

test('nome do arquivo vem do servidor; sem cabeçalho, um padrão', () => {
  assert.equal(nomeArquivo('attachment; filename=les-analise-real-2026-11-30-anonimizada.zip', 'real', true, 'x'),
    'les-analise-real-2026-11-30-anonimizada.zip')
  assert.equal(nomeArquivo(null, 'real', false, '2026-12-01'), 'les-analise-real-2026-12-01.zip')
})

test('anonimizado: nomes e o mapeamento não saem', () => {
  const a = conteudoDoPacote(true)
  assert.ok(a.nao_sai.includes('exp.nao.nomes') && a.nao_sai.includes('exp.nao.mapa') && a.sai.includes('exp.sai.pseudonimos'))
  const b = conteudoDoPacote(false)
  assert.ok(b.sai.includes('exp.sai.nomes') && !b.nao_sai.includes('exp.nao.nomes'))
  for (const c of [a, b]) assert.ok(c.nao_sai.includes('exp.nao.segredos') && c.nao_sai.includes('exp.nao.sp'))
})

test('importar: só ZIP até 50 MB; a fonte importada é somente leitura', () => {
  assert.equal(validarArquivo('pacote.zip', 1000), null)
  assert.equal(validarArquivo('pacote.json', 10), 'imp.err_zip')
  assert.equal(validarArquivo('p.ZIP', 51 * 1024 * 1024), 'imp.err_tamanho')
  assert.ok(somenteLeitura('importado') && !somenteLeitura('real'))
})
