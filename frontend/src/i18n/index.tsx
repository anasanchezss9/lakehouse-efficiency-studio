import { createContext, ReactNode, useCallback, useContext, useMemo, useState } from 'react'
import type { L10n } from '../api'
import en from './en.json'
import pt from './pt-BR.json'

export type Lang = 'pt-BR' | 'en'
const DICTS: Record<Lang, Record<string, string>> = { 'pt-BR': pt, en }

export function fill(text: string, vars: Record<string, string | number | null | undefined>) {
  return text.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined || vars[k] === null ? m : String(vars[k])))
}

interface I18n {
  lang: Lang
  setLang: (l: Lang) => void
  t: (key: string, vars?: Record<string, any>) => string
  tx: (v: L10n | null | undefined) => string
  money: (v: number | null | undefined, moeda: string) => string
  num: (v: number | null | undefined, digits?: number) => string
}

const Ctx = createContext<I18n | null>(null)

export function I18nProvider({ initial, children }: { initial: Lang; children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(() => (localStorage.getItem('les-lang') as Lang) || initial)
  const setLang = useCallback((l: Lang) => { localStorage.setItem('les-lang', l); setLangState(l) }, [])
  const value = useMemo<I18n>(() => ({
    lang, setLang,
    t: (key, vars) => fill(DICTS[lang][key] ?? DICTS['pt-BR'][key] ?? key, vars || {}),
    tx: (v) => (v ? v[lang] ?? v['pt-BR'] : ''),
    // Valores pequenos (custo de uma execução) com centavos; os demais arredondados.
    money: (v, moeda) => new Intl.NumberFormat(lang, { style: 'currency', currency: moeda || 'USD',
      maximumFractionDigits: Math.abs(v || 0) < 100 && v ? 2 : 0 }).format(v || 0),
    num: (v, digits = 0) => new Intl.NumberFormat(lang, { maximumFractionDigits: digits }).format(v || 0),
  }), [lang, setLang])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useI18n() {
  const c = useContext(Ctx)
  if (!c) throw new Error('I18nProvider ausente')
  return c
}
