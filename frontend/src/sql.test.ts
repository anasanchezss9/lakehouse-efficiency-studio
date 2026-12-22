import assert from 'node:assert/strict'
import { test } from 'node:test'
import { tokens } from './sql.ts'

test('realce de SQL preserva o texto e marca comentários, strings, parâmetros e system tables', () => {
  const sql = "-- C03: it's a comment\nSELECT u.sku_name, 'PREMIUM' AS t\nFROM system.billing.usage u WHERE u.dias >= :dias AND x = 'a''b' -- fim"
  const tk = tokens(sql)
  assert.equal(tk.map((k) => k.v).join(''), sql)
  assert.ok(tk.some((k) => k.t === 'com' && k.v.startsWith("-- C03: it's")))
  assert.ok(tk.some((k) => k.t === 'tbl' && k.v === 'system.billing.usage'))
  assert.ok(tk.some((k) => k.t === 'par' && k.v === ':dias'))
  assert.ok(tk.some((k) => k.t === 'str' && k.v === "'PREMIUM'"))
  assert.deepEqual(tk.filter((k) => k.t === 'kw').map((k) => k.v.toUpperCase()), ['SELECT', 'AS', 'FROM', 'WHERE', 'AND'])
})
