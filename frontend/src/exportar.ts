// "Exportar para análise" e importação do pacote: montagem da URL, nome do arquivo e o que vai (e não vai) no ZIP.

export interface ImportMeta {
  scan_id: string; achados: number; workspaces: number; exportado_em?: string; exportado_por?: string; anonimizado?: boolean
  fonte_original?: string; importado_por?: string; importado_em?: string; app?: { versao?: string; codigo_sha256?: string }
}

export const FONTE_IMPORTADO = 'importado'
export const MAX_MB_IMPORT = 50

/** `workspaces`: filtro global da tela (vazio: a análise inteira). */
export function urlPacote(fonte: string, anonimizar: boolean, lang: string, scanId?: string, workspaces?: string, rota = ''): string {
  const q = new URLSearchParams({ fonte, anonimizar: String(anonimizar), lang })
  if (scanId) q.set('scan_id', scanId)
  if (workspaces) q.set('workspaces', workspaces)
  return `/api/export/pacote${rota}?${q.toString()}`
}

/** Tamanho aproximado do ZIP (bytes): o JSON dos achados, tabelas e inventário comprime para cerca de 1/5. */
export function tamanhoEstimado(scan: { findings: unknown[]; tabelas?: unknown[]; inventario?: unknown[] }): number {
  const bruto = JSON.stringify(scan.findings).length + JSON.stringify(scan.tabelas || []).length + JSON.stringify(scan.inventario || []).length
  return Math.round(bruto * 0.2)
}

export function fmtBytes(n: number): string {
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

/** Nome do arquivo pelo Content-Disposition, ou um nome padrão com a fonte e a data. */
export function nomeArquivo(disposition: string | null, fonte: string, anonimizar: boolean, hoje: string): string {
  const m = /filename="?([^";]+)"?/i.exec(disposition || '')
  if (m) return m[1]
  return `les-analise-${fonte}-${hoje}${anonimizar ? '-anonimizada' : ''}.zip`
}

/** Chaves i18n do que sai e do que não sai no pacote, conforme a anonimização. */
export function conteudoDoPacote(anonimizar: boolean): { sai: string[]; nao_sai: string[] } {
  const sai = ['exp.sai.achados', 'exp.sai.resumo', 'exp.sai.catalogo', 'exp.sai.relatorio', 'exp.sai.manifesto']
  const nao = ['exp.nao.segredos', 'exp.nao.sp', 'exp.nao.urls', 'exp.nao.dados']
  return anonimizar ? { sai: [...sai, 'exp.sai.pseudonimos'], nao_sai: [...nao, 'exp.nao.nomes', 'exp.nao.mapa'] }
    : { sai: [...sai, 'exp.sai.nomes'], nao_sai: nao }
}

/** Arquivo aceito para importar: ZIP até o limite. Devolve a chave i18n do erro, ou null. */
export function validarArquivo(nome: string, bytes: number): string | null {
  if (!/\.zip$/i.test(nome)) return 'imp.err_zip'
  if (bytes > MAX_MB_IMPORT * 1024 * 1024) return 'imp.err_tamanho'
  return null
}

export function somenteLeitura(fonte: string): boolean {
  return fonte === FONTE_IMPORTADO
}
