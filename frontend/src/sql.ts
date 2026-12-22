// Realce simples de SQL (sem dependências): comentários, strings, parâmetros, system tables e palavras-chave.
export type Tok = { t: 'com' | 'str' | 'par' | 'tbl' | 'kw' | 'num' | 'txt'; v: string }

const KW = new Set(('select from where join left right inner full outer cross on and or not in is null as with group by order ' +
  'having limit union all distinct case when then else end over partition qualify row_number count sum avg min max ' +
  'coalesce cast date_sub current_date current_timestamp interval between like rlike exists array_contains split ' +
  'explode lateral view desc asc true false round greatest least percentile_approx filter struct map').split(' '))

const RX = /(--[^\n]*)|('(?:[^'\\]|\\.)*')|(:[a-z_]\w*)|(system\.[a-z_]+\.[a-z_]+)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)|(\s+|[^\sA-Za-z_\d'-]+|-|')/g

export function tokens(sql: string): Tok[] {
  const out: Tok[] = []
  for (const m of sql.matchAll(RX)) {
    const v = m[0]
    const t: Tok['t'] = m[1] ? 'com' : m[2] ? 'str' : m[3] ? 'par' : m[4] ? 'tbl' : m[5] ? 'num'
      : m[6] && KW.has(v.toLowerCase()) ? 'kw' : 'txt'
    const prev = out[out.length - 1]
    if (t === 'txt' && prev?.t === 'txt') prev.v += v
    else out.push({ t, v })
  }
  return out
}
