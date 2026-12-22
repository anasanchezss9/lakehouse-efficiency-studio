import { Check, ChevronDown, Search, Server } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Workspace } from '../api'
import { useI18n } from '../i18n'
import { filtrar, rotulo } from '../seletor'

export default function WorkspacePicker({ all, sel, setSel }: { all: Workspace[]; sel: string[]; setSel: (s: string[]) => void }) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const [busca, setBusca] = useState('')
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [])
  useEffect(() => { if (!open) setBusca('') }, [open])
  // Propósito (C39) vem como código: o seletor mostra e busca pelo rótulo no idioma da interface.
  const comRotulo = all.map((w) => (w.proposito ? { ...w, proposito: t(`prop.${w.proposito}`) } : w))
  const r = rotulo(comRotulo, sel)
  const label = r.tipo === 'todos' ? t('scope.all', { n: r.total }) : r.tipo === 'um' ? r.nome!
    : r.tipo === 'alguns' ? t('scope.some', { n: r.n }) : t('scope.none')
  const lista = filtrar(comRotulo, busca)
  const escolher = (ids: string[]) => { setSel(ids); setOpen(false) }
  return (
    <div className="ws-picker" ref={ref}>
      <button className="ws-btn" id="ws-picker" onClick={() => setOpen(!open)} aria-expanded={open}>
        <Server size={15} /> <span>{label}</span> <ChevronDown size={14} />
      </button>
      <span className="ws-count" id="ws-count">{t('scope.count', { n: r.n, total: r.total })}</span>
      {r.tipo === 'um' && r.proposito && <span className="ws-purpose" id="ws-purpose" title={r.proposito}>{r.proposito}</span>}
      {open && (
        <div className="ws-pop" role="listbox">
          <label className="ws-search">
            <Search size={14} />
            <input id="ws-busca" autoFocus value={busca} placeholder={t('scope.search')} onChange={(e) => setBusca(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setOpen(false)
                if (e.key === 'Enter' && lista.length) escolher(busca.trim() ? [lista[0].workspace_id] : all.map((w) => w.workspace_id))
              }} />
          </label>
          {!busca.trim() && (
            <button className={`ws-item ws-all ${r.tipo === 'todos' ? 'on' : ''}`} id="ws-todos" role="option" aria-selected={r.tipo === 'todos'}
              onClick={() => escolher(all.map((w) => w.workspace_id))}>
              <span className="ws-name">{t('scope.all_option')}</span><span className="ws-id">{all.length}</span>
              {r.tipo === 'todos' && <Check size={14} />}
            </button>
          )}
          {lista.map((w) => {
            const on = sel.length === 1 && sel[0] === w.workspace_id
            return (
              <button key={w.workspace_id} className={`ws-item ${on ? 'on' : ''}`} role="option" aria-selected={on} data-ws={w.workspace_id}
                onClick={() => escolher([w.workspace_id])}>
                <span className="ws-main">
                  <span className="ws-name">{w.workspace_name}</span>
                  {w.proposito && <small className="ws-prop" title={w.proposito_fonte === 'admin' ? t('prop.fonte_admin') : t('prop.fonte_inferido')}>
                    {w.proposito}{w.proposito_fonte === 'admin' ? ' ✓' : ''}</small>}
                </span>
                <span className="ws-id">{w.workspace_id}</span>
                {w.hub && <span className="pill">{t('scope.hub')}</span>}
                {(w.origens || []).map((o) => <span key={o} className={`orig orig-${o}`}>{t(`orig.${o}`)}</span>)}
                {w.executor && <span className="pill ok" title={t('scope.executor_tip')}><Check size={11} /> {t('scope.executor')}</span>}
              </button>
            )
          })}
          {!all.length && <div className="muted pad">{t('scope.loading')}</div>}
          {all.length > 0 && !lista.length && <div className="muted pad" id="ws-vazio">{t('scope.no_match', { q: busca })}</div>}
          {r.tipo === 'alguns' && <div className="muted tiny ws-foot">{t('scope.custom', { n: r.n })}</div>}
        </div>
      )}
    </div>
  )
}
