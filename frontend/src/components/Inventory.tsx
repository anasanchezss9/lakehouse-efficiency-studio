import { Download, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { PublicConfig, Scan } from '../api'
import { basePreco } from '../custo'
import { qsFiltro } from '../filtro'
import { useI18n } from '../i18n'
import { OrigemPill } from './bits'

export default function Inventory({ scan, cfg, fonte, filtro, extraQs = '' }: { scan: Scan; cfg: PublicConfig; fonte: string; filtro: string; extraQs?: string }) {
  const { t, money, num } = useI18n()
  const [ws, setWs] = useState('')
  const [tipo, setTipo] = useState('')
  const [q, setQ] = useState('')
  const all = scan.inventario || []
  const wss = [...new Set(all.map((r) => r.workspace))].sort()
  const tipos = [...new Set(all.map((r) => r.tipo))].sort()
  const rows = useMemo(() => all.filter((r) => (!ws || r.workspace === ws) && (!tipo || r.tipo === tipo)
    && (!q || `${r.cluster} ${r.cluster_id} ${r.tipo_no_worker} ${r.policy_id} ${r.exemplos_jobs.join(' ')}`.toLowerCase().includes(q.toLowerCase()))),
  [all, ws, tipo, q])
  const total = rows.reduce((s, r) => s + (r.custo_dbu_mensal || 0), 0)
  const st = scan.status.C38 || Object.entries(scan.status).find(([k]) => k.startsWith('C38·'))?.[1]
  return (
    <div className="tables" id="inventory">
      <div className="kpis small">
        <div className="kpi"><div className="kpi-label">{t('inv.k_clusters')}</div><div className="kpi-value">{num(rows.length)}</div>
          <div className="kpi-sub">{t('inv.k_clusters_sub', { ap: rows.filter((r) => r.tipo === 'all-purpose').length, job: rows.filter((r) => r.tipo === 'job').length })}</div></div>
        <div className="kpi"><div className="kpi-label">{t('inv.k_cost')}</div><div className="kpi-value">{money(total, cfg.moeda)}</div>
          <div className="kpi-sub">{t(basePreco(scan.status) === 'lista' ? 'inv.k_cost_sub_lista' : 'inv.k_cost_sub')}</div></div>
        <div className="kpi"><div className="kpi-label">{t('inv.k_jobs')}</div>
          <div className="kpi-value">{num(rows.reduce((s, r) => s + (r.jobs || 0), 0))}</div><div className="kpi-sub">{t('inv.k_jobs_sub')}</div></div>
      </div>
      <div className="filters">
        <div className="search"><Search size={15} /><input placeholder={t('inv.search')} value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <select value={ws} onChange={(e) => setWs(e.target.value)}>
          <option value="">{t('f.all_ws')}</option>
          {wss.map((w) => <option key={w}>{w}</option>)}
        </select>
        <select value={tipo} onChange={(e) => setTipo(e.target.value)} id="inv-tipo">
          <option value="">{t('inv.all_types')}</option>
          {tipos.map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
        <a className="btn btn-ghost sm" id="inv-csv" href={`/api/export/inventario.csv?fonte=${fonte}${qsFiltro(filtro)}${extraQs}`}><Download size={14} /> CSV</a>
      </div>
      <p className="muted small">{t('inv.desc')}{st && st.status !== 'ok' ? ` ${t(`status.${st.status}`)}` : ''}</p>
      <table className="tbl" id="inv-tbl">
        <thead>
          <tr><th>{t('inv.cluster')}</th><th>{t('f.ws')}</th><th>{t('inv.type')}</th><th>{t('inv.size')}</th><th>{t('inv.node')}</th>
            <th>{t('inv.runtime')}</th><th>{t('inv.policy')}</th><th className="num">{t('inv.hours')}</th><th className="num">{t('inv.cpu')}</th>
            <th className="num">{t('inv.mem')}</th><th className="num">{t('inv.jobs')}</th><th className="num">{t('tb.cost')}</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.origem}-${r.workspace_id}-${r.cluster_id}`} data-cluster={r.cluster_id}>
              <td className="f-title">{r.cluster}<small>{scan.fonte === 'misto' && <OrigemPill f={{ origem: r.origem }} />} {r.cluster_id}{r.area ? ` · ${r.area}` : ''}</small></td>
              <td>{r.workspace}</td>
              <td><span className="pill">{r.tipo}</span></td>
              <td>{t('inv.size_val', { w: r.workers })}</td>
              <td><code>{r.tipo_no_worker || '—'}</code>{r.tipo_no_driver && r.tipo_no_driver !== r.tipo_no_worker ? <small> · {r.tipo_no_driver}</small> : null}</td>
              <td className="f-title small">{r.runtime || '—'}<small>{r.modo_acesso}</small></td>
              <td className="small">{r.policy_id || '—'}</td>
              <td className="num">{num(r.horas_ligado, 0)}</td>
              <td className="num">{r.cpu_media ?? '—'}{r.cpu_p95 != null ? <small> · p95 {r.cpu_p95}</small> : null}</td>
              <td className="num">{r.mem_media ?? '—'}</td>
              <td className="num" title={r.exemplos_jobs.join(', ')}>{r.jobs || '—'}</td>
              <td className="num">{money(r.custo_dbu_mensal || 0, cfg.moeda)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <div className="empty small">{t('inv.none')}</div>}
      <p className="muted small">{t('inv.note')}</p>
    </div>
  )
}
