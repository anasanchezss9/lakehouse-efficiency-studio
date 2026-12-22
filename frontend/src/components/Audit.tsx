import { RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { AuditEvent, api } from '../api'
import { useI18n } from '../i18n'

export default function Audit() {
  const { t } = useI18n()
  const [rows, setRows] = useState<AuditEvent[]>([])
  const [err, setErr] = useState('')
  const [only, setOnly] = useState(false)
  const load = () => api<AuditEvent[]>('/api/audit').then(setRows).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])
  const list = only ? rows.filter((r) => r.modo === 'automatico') : rows
  return (
    <div className="audit" id="audit">
      <div className="filters">
        <h3>{t('aud.title')}</h3>
        <label className="toggle"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> {t('aud.only_auto')}</label>
        <button className="btn btn-ghost sm" onClick={load}><RefreshCw size={13} /> {t('aud.reload')}</button>
      </div>
      <p className="muted small">{t('aud.note')}</p>
      {err && <div className="err">{err}</div>}
      <table className="tbl">
        <thead><tr><th>{t('aud.when')}</th><th>{t('aud.event')}</th><th>{t('aud.mode')}</th><th>{t('aud.person')}</th><th>{t('aud.executor')}</th><th>{t('aud.change')}</th><th>{t('aud.details')}</th></tr></thead>
        <tbody>
          {list.map((r) => (
            <tr key={r.evento_id}>
              <td className="nowrap">{new Date(r.ts).toLocaleString()}</td>
              <td><span className={`ev-tag e-${r.evento}`}>{t(`evt.${r.evento}`)}</span></td>
              <td>{r.modo ? t(`modo.${r.modo}`) : '—'}</td>
              <td>{r.pessoa_email}</td>
              <td>{r.executor || '—'}</td>
              <td>{r.change_id ? <code>{r.change_id}</code> : '—'}</td>
              <td className="det">{summary(r)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function summary(r: AuditEvent) {
  const d = r.detalhes || {}
  if (d.acao) return `${d.acao}${d.simulado ? ' (simulado)' : ''}`
  if (d.template) return `${d.template} v${d.versao} · ${d.idioma}`
  if (d.scan_id) return `${d.scan_id} · ${d.achados} · ${(d.workspaces || []).length} ws`
  if (d.depois) return JSON.stringify(d.depois).slice(0, 120)
  return ''
}
