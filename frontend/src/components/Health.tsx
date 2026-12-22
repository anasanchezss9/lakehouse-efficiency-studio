import { CheckCircle2, Database, HeartPulse, RefreshCw, XCircle } from 'lucide-react'
import { useState } from 'react'
import { api, job } from '../api'
import Admin from './Admin'
import { useI18n } from '../i18n'

type Fonte = Record<string, { ok: boolean; faltando?: string[]; erro?: string; vazia?: boolean }>
interface HealthOut {
  versao: string; modo: string; fontes: Fonte; fontes_real?: Fonte
  acesso_direto?: Record<string, { ok: boolean; erro?: string }>
  leitura_api?: { ok: boolean; clusters_visiveis?: number; jobs_visiveis?: number; erros?: string[]; erro?: string }
  llm: { ok: boolean; endpoint?: string; erro?: string }; tracing?: { ok: boolean; experimento?: string; erro?: string }; executor: Record<string, { ok: boolean; erro?: string }>
  gravacao?: { ok: boolean; erro?: string }; store: { ok: boolean; erro: string; carga?: Carga }
}

interface Carga { feita: boolean; ok: boolean; erros: Record<string, string>; em?: string; linhas_invalidas?: number; erro?: string }
interface RecargaOut { carga: Carga; analises: { scan_id: string; fonte: string; iniciado_em: string; aviso_carga?: string; achados: number }[] }

/** Relê do Delta as análises gravadas (e as outras partes) quando a carga na partida falhou. */
function Recarga() {
  const { t } = useI18n()
  const [r, setR] = useState<RecargaOut | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const run = async () => {
    setBusy(true); setErr('')
    try { setR(await api<RecargaOut>('/api/admin/recarregar', {})) } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <div className="card" id="recarga">
      <div className="filters"><h3><Database size={17} /> {t('rl.title')}</h3>
        <button className="btn" id="btn-recarregar" onClick={run} disabled={busy}><RefreshCw size={15} className={busy ? 'spin' : ''} /> {busy ? t('rl.running') : t('rl.run')}</button></div>
      <p className="muted small">{t('rl.note')}</p>
      {err && <div className="err">{err}</div>}
      {r && <>
        <p id="recarga-estado" data-ok={r.carga.ok ? '1' : '0'}>{r.carga.ok ? <><CheckCircle2 size={15} className="ok" /> {t('rl.ok')}</> : <><XCircle size={15} className="bad" /> {t('rl.erros')}</>}</p>
        {!r.carga.ok && <ul className="health-list">{Object.entries(r.carga.erros).map(([k, v]) => <li key={k}><code>{k}</code> <span className="muted small">{v}</span></li>)}</ul>}
        {!!r.carga.linhas_invalidas && <p className="muted small">{t('rl.invalidas', { n: r.carga.linhas_invalidas })}</p>}
        <ul className="health-list">{r.analises.map((a) => (
          <li key={a.scan_id}>{a.aviso_carga ? <XCircle size={15} className="bad" /> : <CheckCircle2 size={15} className="ok" />} {t('rl.analise', {
            fonte: t(`fonte.${a.fonte || 'sintetico'}`), id: a.scan_id, n: a.achados, quando: String(a.iniciado_em || '').replace('T', ' ').slice(0, 16) })}
            {a.aviso_carga && <span className="muted small"> · {a.aviso_carga}</span>}</li>
        ))}</ul>
      </>}
    </div>
  )
}

export default function Health() {
  const { t } = useI18n()
  const [h, setH] = useState<HealthOut | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const run = async () => {
    setBusy(true); setErr('')
    try { setH(await job<HealthOut>('/api/health/iniciar', {})) } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
  }
  const Ok = ({ ok }: { ok: boolean }) => ok ? <CheckCircle2 size={15} className="ok" /> : <XCircle size={15} className="bad" />
  return (
    <div className="health" id="health">
      <Recarga />
      <Admin />
      <div className="filters"><h3><HeartPulse size={17} /> {t('h.title')}</h3>
        <button className="btn btn-brand" onClick={run} disabled={busy}>{busy ? t('h.running') : t('h.run')}</button></div>
      <p className="muted small">{t('h.note')}</p>
      {err && <div className="err">{err}</div>}
      {h && (
        <div className="grid-2">
          <div className="card">
            {([['fontes', h.fontes], ['fontes_real', h.fontes_real]] as [string, Fonte | undefined][]).filter(([, v]) => v).map(([nome, fonte]) => (
              <div key={nome}>
                <div className="card-kicker">{t(`h.${nome}`)}</div>
                <table className="tbl"><tbody>
                  {Object.entries(fonte!).map(([k, v]) => (
                    <tr key={k}><td><Ok ok={v.ok} /></td><td><code>{k}</code></td><td className="muted small">{v.erro || (v.faltando?.length ? `${t('h.missing')}: ${v.faltando.join(', ')}` : v.vazia ? t('h.empty') : t('h.contract_ok'))}</td></tr>
                  ))}
                </tbody></table>
              </div>
            ))}
            {h.acesso_direto && <>
              <div className="card-kicker" style={{ marginTop: 14 }}>{t('h.direct')}</div>
              <p className="muted small">{t('h.direct_note')}</p>
              <table className="tbl"><tbody>
                {Object.entries(h.acesso_direto).map(([k, v]) => (
                  <tr key={k}><td><Ok ok={v.ok} /></td><td><code>{k}</code></td><td className="muted small">{v.erro || 'SELECT ok'}</td></tr>
                ))}
              </tbody></table>
            </>}
          </div>
          <div className="card">
            <div className="card-kicker">{t('h.services')}</div>
            <ul className="health-list">
              <li><Ok ok={h.store.ok && h.store.carga?.ok !== false} /> {t('h.store')} {h.store.erro && <span className="muted small">{h.store.erro}</span>}</li>
              {h.leitura_api && <li><Ok ok={h.leitura_api.ok} /> {t('h.api_read', { c: h.leitura_api.clusters_visiveis ?? 0, j: h.leitura_api.jobs_visiveis ?? 0 })}</li>}
              <li><Ok ok={h.llm.ok} /> {t('h.llm')} <code>{h.llm.endpoint}</code> {h.llm.erro && <span className="muted small">{h.llm.erro}</span>}</li>
              {h.tracing && <li><Ok ok={h.tracing.ok} /> {t('h.tracing')} <code>{h.tracing.experimento || '—'}</code> {h.tracing.erro && <span className="muted small">{h.tracing.erro}</span>}</li>}
              {h.gravacao && <li><Ok ok={h.gravacao.ok} /> {t('h.write')} {h.gravacao.erro && <span className="muted small">{h.gravacao.erro}</span>}</li>}
              {Object.entries(h.executor).map(([host, v]) => (
                <li key={host}><Ok ok={v.ok} /> {t('h.executor')} <code>{host}</code> {v.erro && <span className="muted small">{v.erro}</span>}</li>
              ))}
            </ul>
            <p className="muted small">{t('h.version', { v: h.versao, m: h.modo })}</p>
          </div>
        </div>
      )}
    </div>
  )
}
