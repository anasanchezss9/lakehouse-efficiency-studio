import { Fragment, ReactNode } from 'react'
import { useI18n } from '../i18n'

export function SevDot({ s }: { s: string }) {
  const { t } = useI18n()
  return <span className={`sev sev-${s}`} title={t(`sev.${s}`)} />
}

export function CheckChip({ id }: { id: string }) {
  return <span className="chk">{id}</span>
}

export function OrigemPill({ f }: { f: { origem?: string; extra?: Record<string, any> } }) {
  const { t } = useI18n()
  const k = f.origem === 'real' ? ((f.extra || {}).fonte === 'api' ? 'api' : 'real') : f.origem === 'importado' ? 'importado' : 'sintetico'
  return <span className={`orig orig-${k}`} title={t(`orig.${k}_tip`)}>{t(`orig.${k}`)}</span>
}

export function StatusPill({ s }: { s?: string }) {
  const { t } = useI18n()
  if (!s || s === 'aberto') return null
  return <span className="pill ok resolvido">{t(`st.${s}`)}</span>
}

export function fmtVal(v: any): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

/** Markdown mínimo para os guias: títulos, listas, citações, código, negrito e código inline. */
export function Markdown({ text }: { text: string }) {
  const out: ReactNode[] = []
  const lines = text.split('\n')
  let i = 0
  let key = 0
  const inline = (s: string) => {
    const parts = s.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|https?:\/\/\S+)/g)
    return parts.map((p, j) => {
      if (p.startsWith('`') && p.endsWith('`')) return <code key={j}>{p.slice(1, -1)}</code>
      if (p.startsWith('**') && p.endsWith('**')) return <b key={j}>{p.slice(2, -2)}</b>
      if (p.length > 2 && p.startsWith('*') && p.endsWith('*')) return <i key={j}>{p.slice(1, -1)}</i>
      if (/^https?:\/\//.test(p)) return <a key={j} href={p} target="_blank" rel="noreferrer">{p}</a>
      return <Fragment key={j}>{p}</Fragment>
    })
  }
  while (i < lines.length) {
    const l = lines[i]
    if (l.startsWith('```')) {
      const lang = l.slice(3).trim()
      const buf: string[] = []
      i++
      while (i < lines.length && !lines[i].startsWith('```')) buf.push(lines[i++])
      i++
      out.push(<pre key={key++} className={`code lang-${lang}`}><span className="code-lang">{lang}</span><code>{buf.join('\n')}</code></pre>)
      continue
    }
    if (/^#{1,3} /.test(l)) {
      const n = l.match(/^#+/)![0].length
      const H = (`h${n + 1}`) as 'h2' | 'h3' | 'h4'
      out.push(<H key={key++}>{inline(l.replace(/^#+ /, ''))}</H>)
    } else if (l.startsWith('> ')) {
      const buf: string[] = []
      while (i < lines.length && lines[i].startsWith('> ')) buf.push(lines[i++].slice(2))
      out.push(<blockquote key={key++}>{buf.map((b, j) => <p key={j}>{inline(b)}</p>)}</blockquote>)
      continue
    } else if (/^(\s*[-*] |\d+\. )/.test(l)) {
      const ordered = /^\d+\. /.test(l)
      const buf: string[] = []
      while (i < lines.length && /^(\s*[-*] |\d+\. )/.test(lines[i])) buf.push(lines[i++].replace(/^(\s*[-*] |\d+\. )/, ''))
      const items = buf.map((b, j) => <li key={j}>{inline(b)}</li>)
      out.push(ordered ? <ol key={key++}>{items}</ol> : <ul key={key++}>{items}</ul>)
      continue
    } else if (l.trim()) {
      out.push(<p key={key++}>{inline(l)}</p>)
    }
    i++
  }
  return <div className="md">{out}</div>
}
