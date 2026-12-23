import { FileUp, Settings2, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api'
import { FONTE_IMPORTADO, ImportMeta, MAX_MB_IMPORT, validarArquivo } from '../exportar'
import { useI18n } from '../i18n'

interface Editavel { chave: string; tipo: 'opcao' | 'lista' | 'bool' | 'numero'; opcoes?: string[]; min?: number; max?: number; valor: any
  rotulo?: string; sugerido?: string | null }
interface Registro { chave: string; valor: any; anterior: any; versao: number; alterado_por: string; alterado_em: string; motivo: string }
interface AdminOut { editaveis: Editavel[]; historico: Registro[]; ignorados: string[]; fixos: Record<string, string | null> }

const GRUPOS = ['modo_automatico', 'aprovacao', 'cambio', 'orcamentos', 'propositos', 'limiares']
const fmt = (v: any) => (Array.isArray(v) ? v.join(', ') : typeof v === 'boolean' ? (v ? 'true' : 'false') : String(v))
const valor = (t: (k: string) => string, v: any) => (v === 'ligado' || v === 'desligado' ? t(`a.v.${v}`) : fmt(v))

export default function Admin() {
  const { t } = useI18n()
  const [d, setD] = useState<AdminOut | null>(null)
  const [edit, setEdit] = useState<{ chave: string; valor: any; motivo: string } | null>(null)
  const [err, setErr] = useState('')
  const [filtro, setFiltro] = useState('')
  const load = () => api<AdminOut>('/api/admin/config').then(setD).catch((e) => setErr(e.message))
  useEffect(() => { load() }, [])
  const salvar = async () => {
    if (!edit) return
    setErr('')
    try {
      await api('/api/admin/config', edit)
      setEdit(null)
      await load()
    } catch (e: any) { setErr(e.message) }
  }
  if (!d) return <div className="card muted">{err || t('a.loading')}</div>
  return <><ImportPanel /><AdminConfig d={d} err={err} filtro={filtro} setFiltro={setFiltro} edit={edit} setEdit={setEdit} salvar={salvar} /></>
}

/** Importar um pacote exportado ("Exportar para análise") como análise somente leitura, na fonte "Importado". */
function ImportPanel() {
  const { t } = useI18n()
  const [meta, setMeta] = useState<ImportMeta | null>(null)
  const [err, setErr] = useState('')
  const [enviando, setEnviando] = useState(false)
  useEffect(() => { api<{ importado?: ImportMeta | null }>('/api/config').then((c) => setMeta(c.importado || null)).catch(() => null) }, [])
  async function enviar(f: File | undefined) {
    if (!f) return
    const e = validarArquivo(f.name, f.size)
    if (e) return setErr(t(e, { mb: MAX_MB_IMPORT }))
    setErr(''); setEnviando(true)
    try {
      const r = await fetch('/api/import/pacote', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: f })
      const j = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : r.statusText)
      localStorage.setItem('les-fonte', FONTE_IMPORTADO)
      window.location.reload()
    } catch (x: any) { setErr(x.message) } finally { setEnviando(false) }
  }
  async function remover() {
    await fetch('/api/import/pacote', { method: 'DELETE' })
    if (localStorage.getItem('les-fonte') === FONTE_IMPORTADO) localStorage.removeItem('les-fonte')
    window.location.reload()
  }
  return (
    <div className="card" id="import-pacote">
      <div className="card-kicker"><FileUp size={14} /> {t('imp.title')}</div>
      <p className="muted small">{t('imp.note', { mb: MAX_MB_IMPORT })}</p>
      {meta && (
        <p className="small" id="import-atual"><span className="orig orig-importado">{t('orig.importado')}</span>{' '}
          {t('imp.atual', { n: meta.achados, w: meta.workspaces, quando: (meta.exportado_em || '').replace('T', ' ').slice(0, 16),
            anon: t(meta.anonimizado ? 'imp.anon' : 'imp.nao_anon') })}{' '}
          <button className="btn btn-ghost sm" onClick={remover} id="import-remover"><Trash2 size={13} /> {t('imp.remover')}</button></p>
      )}
      <label className="btn btn-brand sm">
        <FileUp size={14} /> {enviando ? t('imp.enviando') : t('imp.escolher')}
        <input type="file" accept=".zip,application/zip" id="import-arquivo" hidden disabled={enviando}
          onChange={(e) => enviar(e.target.files?.[0])} />
      </label>
      {err && <div className="err" id="import-erro">{err}</div>}
    </div>
  )
}

function AdminConfig({ d, err, filtro, setFiltro, edit, setEdit, salvar }: {
  d: AdminOut; err: string; filtro: string; setFiltro: (v: string) => void
  edit: { chave: string; valor: any; motivo: string } | null; setEdit: (v: { chave: string; valor: any; motivo: string } | null) => void
  salvar: () => void
}) {
  const { t } = useI18n()
  const grupo = (k: string) => GRUPOS.find((g) => k.startsWith(g)) || 'cambio'
  const linhas = d.editaveis.filter((e) => !filtro || e.chave.includes(filtro))
  return (
    <div className="card" id="admin-config">
      <div className="card-kicker"><Settings2 size={14} /> {t('a.title')}</div>
      <p className="muted small">{t('a.note')}</p>
      <div className="fixos">
        {Object.entries(d.fixos).filter(([, v]) => v).map(([k, v]) => <span key={k} className="pill">{t(`a.fixo.${k}`)}: <b>{v}</b></span>)}
      </div>
      {err && <div className="err">{err}</div>}
      {d.ignorados.length > 0 && <div className="err">{t('a.ignored')}: {d.ignorados.join('; ')}</div>}
      <input className="input" placeholder={t('a.filter')} value={filtro} onChange={(e) => setFiltro(e.target.value)} style={{ margin: '8px 0' }} />
      <table className="tbl compact">
        <thead><tr><th>{t('a.key')}</th><th>{t('a.value')}</th><th /></tr></thead>
        <tbody>
          {linhas.map((e, i) => (
            <tr key={e.chave} data-chave={e.chave}>
              <td>{(i === 0 || grupo(linhas[i - 1].chave) !== grupo(e.chave)) && <div className="card-kicker">{t(`a.g.${grupo(e.chave)}`)}</div>}
                <code>{e.chave}</code>
                {e.rotulo && <span className="small"> {e.rotulo}</span>}
                {e.sugerido && <span className="muted tiny"> · {t('a.sugerido')}: {t(`prop.${e.sugerido}`)}</span>}</td>
              <td>
                {edit?.chave === e.chave ? (
                  <Campo e={e} valor={edit.valor} onChange={(v) => setEdit({ ...edit, valor: v })} />
                ) : <b>{e.chave.startsWith('propositos.') ? t(`prop.${e.valor}`) : valor(t, e.valor)}</b>}
              </td>
              <td className="num">
                {edit?.chave === e.chave ? (
                  <span className="row-actions">
                    <input className="input" placeholder={t('a.reason')} value={edit.motivo} onChange={(x) => setEdit({ ...edit, motivo: x.target.value })} />
                    <button className="btn btn-brand sm" disabled={edit.motivo.trim().length < 3} onClick={salvar}>{t('a.save')}</button>
                    <button className="btn btn-ghost sm" onClick={() => setEdit(null)}>{t('a.cancel')}</button>
                  </span>
                ) : <button className="btn btn-ghost sm" onClick={() => setEdit({ chave: e.chave, valor: e.valor, motivo: '' })}>{t('a.edit')}</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="card-kicker" style={{ marginTop: 14 }}>{t('a.history')}</div>
      {d.historico.length === 0 ? <p className="muted small">{t('a.no_history')}</p> : (
        <table className="tbl compact" id="admin-historico">
          <thead><tr><th>{t('a.when')}</th><th>{t('a.key')}</th><th>{t('a.change')}</th><th>{t('a.who')}</th><th>{t('a.reason')}</th></tr></thead>
          <tbody>{d.historico.map((r) => (
            <tr key={r.chave + r.versao}><td className="small">{r.alterado_em.replace('T', ' ').slice(0, 19)}</td><td><code>{r.chave}</code></td>
              <td>{valor(t, r.anterior)} → <b>{valor(t, r.valor)}</b></td><td className="small">{r.alterado_por}</td><td className="small">{r.motivo}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  )
}

function Campo({ e, valor, onChange }: { e: Editavel; valor: any; onChange: (v: any) => void }) {
  const { t } = useI18n()
  const nome = (o: string) => (e.chave.startsWith('propositos.') ? t(`prop.${o}`) : o)
  if (e.tipo === 'opcao') return <select className="input" value={valor} onChange={(x) => onChange(x.target.value)}>{e.opcoes!.map((o) => <option key={o} value={o}>{nome(o)}</option>)}</select>
  if (e.tipo === 'bool') return <input type="checkbox" checked={!!valor} onChange={(x) => onChange(x.target.checked)} />
  if (e.tipo === 'lista') return (
    <span className="row-actions">{e.opcoes!.map((o) => (
      <label key={o} className="small"><input type="checkbox" checked={(valor as string[]).includes(o)}
        onChange={(x) => onChange(x.target.checked ? [...valor, o] : (valor as string[]).filter((v) => v !== o))} /> {o}</label>
    ))}</span>
  )
  return <input className="input" type="number" step="any" min={e.min} max={e.max} value={valor} onChange={(x) => onChange(x.target.value === '' ? '' : Number(x.target.value))} style={{ width: 120 }} />
}
