// Formatação da aba de custo (sem React, para os testes no Node).

/** Base de preço da análise pelo status do PRECOS: desconto do contrato (account_prices), desconto informado na
 * instalação ou preço de lista sem desconto. */
export function basePreco(status: Record<string, { fonte_desconto?: string; desconto?: number }>): 'contrato' | 'parametro' | 'lista' | null {
  const p = Object.entries(status).find(([k]) => k.split('·')[0] === 'PRECOS')?.[1]
  return !p ? null : p.fonte_desconto === 'account_prices' ? 'contrato' : (p.desconto ?? 0) > 0 ? 'parametro' : 'lista'
}

export function bytes(v: number | null | undefined) {
  const b = Number(v) || 0
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0, x = b
  while (x >= 1000 && i < u.length - 1) { x /= 1000; i++ }
  return `${x.toFixed(x >= 100 || i === 0 ? 0 : 1)} ${u[i]}`
}

export function duracao(s: number | null | undefined) {
  const v = Math.round(Number(s) || 0)
  if (v < 60) return `${v} s`
  if (v < 3600) return `${Math.floor(v / 60)} min${v % 60 ? ` ${v % 60} s` : ''}`
  return `${Math.floor(v / 3600)} h ${Math.round((v % 3600) / 60)} min`
}

/** Avisos do backend ("chave:detalhe") agrupados por chave, com os detalhes juntos. */
export function avisos(lista: string[]): [string, string][] {
  const por = new Map<string, string[]>()
  for (const a of lista) {
    const [k, ...resto] = a.split(':')
    const q = resto.join(':')
    por.set(k, [...(por.get(k) || []), ...(q ? [q] : [])])
  }
  return [...por].map(([k, qs]) => [k, qs.join(', ')])
}
