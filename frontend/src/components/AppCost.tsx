import { AlertTriangle, AppWindow, BadgeDollarSign, CalendarClock, CheckCircle2, Info, Lightbulb, RefreshCw, Server } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { CustoApp } from '../api'
import { aguardar, api } from '../api'
import { useI18n } from '../i18n'
import { avisos, bytes, duracao } from '../custo'
import { CheckChip } from './bits'

export default function AppCost({ fonte }: { fonte: string }) {
  const { t, money, num } = useI18n()
  const [d, setD] = useState<CustoApp | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const carregar = useCallback(async (atualizar = false) => {
    setBusy(true); setErr('')
    try {
      const r = await api<CustoApp | { job_id: string }>(`/api/custo-app?fonte=${fonte}${atualizar ? '&atualizar=true' : ''}`)
      const res = 'job_id' in r ? await aguardar<CustoApp>(r.job_id) : r
      if (res.fonte === fonte) setD(res)
    } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
  }, [fonte])
  useEffect(() => { setD(null); carregar() }, [carregar])

  if (err) return <div className="err">{err}</div>
  if (!d) return (
    <div className="empty" id="cost-loading"><RefreshCw size={22} className="spin" /><p>{t('cost.loading')}</p></div>
  )
  const m = d.medido, p = d.projecao, $ = (v: number | null | undefined) => money(v ?? 0, d.moeda)
  const sintetico = d.avisos.includes('volumes_sinteticos')
  const semanal = p?.cenarios.find((c) => c.id === 'semanal')
  const chart = (p?.cenarios || []).map((c) => ({
    nome: t(`cost.sc.${c.id}`), wh1: c.um_workspace, whT: c.todos, fixo: d.app_fixo.mensal_ligado, var: d.variaveis_mes,
  }))
  return (
    <div className="cost" id="cost" data-fonte={fonte}>
      <section className="arch-intro">
        <h2>{t('cost.title')} <span className="badge-est">{t('est.badge')}</span></h2>
        <p>{t('cost.intro')}</p>
        <div className="cost-bar">
          <span className="muted small">{t('cost.calculated', { when: d.calculado_em.replace('T', ' ') })} · {t(`cost.desc_${d.fonte_desconto}`, { d: Math.round(100 * d.desconto) })}
            {' · '}{t('cost.currency', { m: d.moeda, c: num(d.cambio, 2) })}</span>
          <button className="btn btn-ghost sm" onClick={() => carregar(true)} disabled={busy} id="cost-refresh">
            <RefreshCw size={13} className={busy ? 'spin' : ''} /> {t('cost.refresh')}</button>
        </div>
      </section>

      {avisos(d.avisos).map(([k, q]) => (
        <div key={k} className={`cost-aviso ${k === 'volumes_sinteticos' ? 'sint' : ''}`} data-aviso={k}>
          {k === 'volumes_sinteticos' ? <Info size={15} /> : <AlertTriangle size={15} />}
          <span>{t(`cost.av.${k}`, { q })}</span>
        </div>
      ))}

      <div className="kpis" id="cost-kpis">
        <div className="kpi"><div className="kpi-label"><BadgeDollarSign size={18} /> {t('cost.k_measured')}</div>
          <div className="kpi-value">{m ? $(m.total_periodo) : '—'}</div>
          <div className="kpi-sub">{m ? t('cost.k_measured_sub', { d: m.dias_observados, since: m.desde || '—' }) : t('cost.av.sem_real')}</div></div>
        <div className="kpi"><div className="kpi-label"><CalendarClock size={18} /> {t('cost.k_pace')}</div>
          <div className="kpi-value">{m ? $(m.mensal_equivalente) : '—'}</div>
          <div className="kpi-sub">{m ? t('cost.k_pace_sub', { n: m.analises_periodo, d: m.dias_observados }) : ''}</div></div>
        <div className="kpi good"><div className="kpi-label"><Server size={18} /> {t('cost.k_projected')}</div>
          <div className="kpi-value">{semanal ? $(semanal.total_um) : '—'}</div>
          <div className="kpi-sub">{semanal ? t('cost.k_projected_sub', { v: $(semanal.total_todos) }) : t('cost.av.sem_volumes', { q: '' })}</div></div>
        <div className="kpi"><div className="kpi-label"><AppWindow size={18} /> {t('cost.k_fixed')}</div>
          <div className="kpi-value">{$(d.app_fixo.mensal_ligado)}</div>
          <div className="kpi-sub">{t('cost.k_fixed_sub', { h: num(d.app_fixo.dbu_h, 2), v: $(d.app_fixo.mensal_expediente) })}</div></div>
      </div>

      {m && (
        <section className="card" id="cost-measured">
          <div className="card-kicker">{t('cost.measured', { d: m.dias })}</div>
          <table className="tbl compact">
            <thead><tr><th>{t('cost.c_comp')}</th><th>{t('cost.c_usage')}</th><th className="num">{t('cost.c_value')}</th></tr></thead>
            <tbody>
              <tr data-comp="app"><td><b>{t('cost.m_app')}</b><small className="muted"> · {m.app.sku || '—'}</small></td>
                <td>{t('cost.m_app_use', { dbu: num(m.app.dbu, 1), h: m.app.horas, dbuh: num(m.app.dbu_h || 0, 2), tam: m.app.tamanho || '—' })}</td>
                <td className="num">{$(m.app.valor)}</td></tr>
              <tr data-comp="warehouse"><td><b>{t('cost.m_wh')}</b><small className="muted"> · {p?.warehouse.nome || d.premissas.sku_sql || '—'}</small></td>
                <td>{m.warehouse.medido ? t('cost.m_wh_use', {
                  pct: num(100 * m.warehouse.parcela, 1), total: $(m.warehouse.valor_total), q: num(m.warehouse.consultas_app), tb: bytes(m.warehouse.bytes_app),
                  h: num(m.warehouse.task_s_app / 3600, 1),
                }) : t('cost.m_wh_none')}</td>
                <td className="num">{$(m.warehouse.valor_app)}</td></tr>
              <tr data-comp="ia"><td><b>{t('cost.m_ia')}</b></td>
                <td>{m.ia.fonte === 'billing' ? t('cost.m_ia_billing', { dbu: num(m.ia.dbu, 2) }) : t('cost.m_ia_est', { n: m.ia.chamadas || 0, dbu: num(m.ia.dbu, 2) })}</td>
                <td className="num">{$(m.ia.valor)}</td></tr>
              <tr data-comp="jobs"><td><b>{t('cost.m_jobs')}</b><small className="muted"> · {d.identidade.jobs.join(', ') || '—'}</small></td>
                <td>{t('cost.m_jobs_use', { dbu: num(m.jobs.dbu, 3) })}</td><td className="num">{$(m.jobs.valor)}</td></tr>
              <tr data-comp="tabelas"><td><b>{t('cost.m_tables')}</b></td>
                <td>{t('cost.m_tables_use', { b: bytes(m.tabelas.bytes), n: m.tabelas.por_tabela.filter((x) => !x.ausente).length })}</td>
                <td className="num muted">{t('cost.m_tables_cost')}</td></tr>
              <tr className="tot"><td>{t('cost.m_total')}</td><td>{m.por_analise !== null ? t('cost.m_per_scan', { v: $(m.por_analise), b: bytes(m.bytes_por_analise) }) : ''}</td>
                <td className="num"><b>{$(m.total_periodo)}</b></td></tr>
            </tbody>
          </table>
          {m.warehouse.consultas_outros > 0 && <p className="muted small">{t('cost.m_dev', { n: num(m.warehouse.consultas_outros), h: num(m.warehouse.task_s_outros / 3600, 1) })}</p>}
          {(m.por_check || []).length > 0 && (
            <>
              <div className="card-kicker" style={{ marginTop: 14 }}>{t('cost.by_check')}</div>
              <table className="tbl compact" id="cost-by-check">
                <thead><tr><th>{t('tech.c_check')}</th><th className="num">{t('cost.c_runs')}</th><th className="num">{t('cost.c_task_run')}</th>
                  <th className="num">{t('cost.c_wall_run')}</th><th className="num">{t('cost.c_bytes_run')}</th><th>{t('cost.c_share')}</th></tr></thead>
                <tbody>{m.por_check!.map((c) => (
                  <tr key={c.check_id} data-check={c.check_id}><td><CheckChip id={c.check_id} /></td><td className="num">{c.consultas}</td>
                    <td className="num">{duracao(c.task_s_por_execucao)}</td><td className="num">{duracao(c.dur_s_por_execucao)}</td>
                    <td className="num">{bytes(c.bytes_por_execucao)}</td>
                    <td><div className="cost-share"><i style={{ width: `${Math.max(2, 100 * c.pct_task)}%` }} /><span>{num(100 * c.pct_task, 1)}%</span></div></td></tr>
                ))}</tbody>
              </table>
            </>
          )}
        </section>
      )}

      {p && (
        <section className="card" id="cost-scenarios">
          <div className="card-kicker">{t('cost.projection')} {sintetico && <span className="orig orig-sintetico">{t('cost.synthetic_volumes')}</span>}</div>
          <p className="muted small">{t('cost.proj_ref', {
            d: duracao(p.referencia.duracao_s), n: p.referencia.workspaces, base: t(`cost.base_${p.referencia.base}`, { n: p.referencia.analises }),
            wh: `${p.warehouse.tipo || '—'} ${p.warehouse.tamanho || '—'}`, dbuh: p.warehouse.dbu_h, h: $(p.warehouse.custo_hora),
          })}</p>
          <div className="grid-2b">
            <table className="tbl compact" id="cost-scopes">
              <thead><tr><th>{t('cost.c_scope')}</th><th className="num">{t('cost.c_ws')}</th><th className="num">{t('cost.c_volume')}</th>
                <th className="num">{t('cost.c_duration')}</th><th className="num">{t('cost.c_per_scan')}</th></tr></thead>
              <tbody>{(['hub', 'mediano', 'maior', 'todos'] as const).filter((k) => p.escopos[k]).map((k) => {
                const e = p.escopos[k]
                return (
                  <tr key={k} data-escopo={k}><td><b>{t(`cost.scope.${k}`)}</b>{e.nome && <small className="muted"> · {e.nome}</small>}</td>
                    <td className="num">{num(e.workspaces || 1)}</td><td className="num">{num(e.volume)}</td>
                    <td className="num">{duracao(e.duracao_s)}</td><td className="num"><b>{$(e.custo)}</b></td></tr>
                )
              })}</tbody>
            </table>
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={chart} margin={{ left: 10, right: 10 }}>
                <CartesianGrid vertical={false} stroke="var(--line)" />
                <XAxis dataKey="nome" fontSize={11} />
                <YAxis tickFormatter={(v) => $(Number(v))} fontSize={11} width={90} />
                <Tooltip formatter={(v: any) => $(Number(v))} />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="fixo" stackId="u" fill="var(--c-other)" name={t('cost.l_fixed')} />
                <Bar dataKey="var" stackId="u" fill="var(--c-sql)" name={t('cost.l_var')} />
                <Bar dataKey="wh1" stackId="u" fill="var(--brand)" name={t('cost.l_wh1')} radius={[6, 6, 0, 0]} />
                <Bar dataKey="whT" fill="var(--c-ap)" name={t('cost.l_whT')} radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <table className="tbl compact" style={{ marginTop: 12 }}>
            <thead><tr><th>{t('cost.c_scenario')}</th><th className="num">{t('cost.c_scans_month')}</th><th className="num">{t('cost.c_wh1')}</th>
              <th className="num">{t('cost.c_whT')}</th><th className="num">{t('cost.c_fixed')}</th><th className="num">{t('cost.c_var')}</th>
              <th className="num">{t('cost.c_total1')}</th><th className="num">{t('cost.c_totalT')}</th></tr></thead>
            <tbody>{p.cenarios.map((c) => (
              <tr key={c.id} data-cenario={c.id}><td><b>{t(`cost.sc.${c.id}`)}</b></td><td className="num">{num(c.analises_mes, 2)}</td>
                <td className="num">{$(c.um_workspace)}</td><td className="num">{$(c.todos)}</td><td className="num">{$(d.app_fixo.mensal_ligado)}</td>
                <td className="num">{$(d.variaveis_mes)}</td><td className="num"><b>{$(c.total_um)}</b></td><td className="num"><b>{$(c.total_todos)}</b></td></tr>
            ))}</tbody>
          </table>
          <details className="cost-ws">
            <summary>{t('cost.by_ws', { n: p.por_workspace.length, total: num(p.total_workspaces) })}</summary>
            <table className="tbl compact">
              <thead><tr><th>{t('cost.c_ws_name')}</th><th className="num">{t('cost.c_volume')}</th><th className="num">{t('cost.c_duration')}</th><th className="num">{t('cost.c_per_scan')}</th></tr></thead>
              <tbody>{p.por_workspace.map((w) => (
                <tr key={w.workspace_id}><td>{w.nome}{w.nome !== w.workspace_id && <small className="muted"> · {w.workspace_id}</small>}</td>
                  <td className="num">{num(w.volume)}</td><td className="num">{duracao(w.duracao_s)}</td><td className="num">{$(w.custo)}</td></tr>
              ))}</tbody>
            </table>
          </details>
        </section>
      )}

      <div className="grid-2">
        <section className="card" id="cost-premissas">
          <div className="card-kicker">{t('cost.assumptions')}</div>
          <ul className="cost-list">
            <li>{t('cost.a_share')}</li>
            <li>{t('cost.a_volume', { e: num(d.premissas.expoente_volume, 2) })}</li>
            <li>{t('cost.a_wh', { tab: Object.entries(d.premissas.dbu_h_warehouse as Record<string, number>).slice(0, 6).map(([k, v]) => `${k} ${v}`).join(' · '), p: $(d.premissas.preco_sql_dbu) })}</li>
            {d.premissas.cauda_auto_stop && <li>{t('cost.a_tail', { m: p?.warehouse.auto_stop ?? '—' })}</li>}
            <li>{t('cost.a_scenarios', { d: num(d.premissas.analises_mes.diaria, 2), s: num(d.premissas.analises_mes.semanal, 2), o: num(d.premissas.analises_mes.sob_demanda, 2) })}</li>
            <li>{t('cost.a_app', { h: num(d.premissas.horas_mes_ligado), e: num(d.premissas.horas_mes_expediente), p: $(d.app_fixo.preco_dbu) })}</li>
            <li>{t('cost.a_ia', { i: num(d.premissas.tokens_entrada), o: num(d.premissas.tokens_saida) })}</li>
            <li>{t(`cost.a_price_${d.fonte_desconto}`, { d: Math.round(100 * d.desconto), m: d.moeda, c: num(d.cambio, 2) })}</li>
            <li>{t('cost.a_billing')}</li>
          </ul>
        </section>
        <section className="card" id="cost-recs">
          <div className="card-kicker"><Lightbulb size={14} /> {t('cost.recs')}</div>
          <ul className="cost-recs">
            {d.recomendacoes.map((r) => (
              <li key={r.id} className={r.ok ? 'ok' : 'todo'} data-rec={r.id}>
                {r.ok ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
                <div><b>{t(`cost.r.${r.id}`)}</b><p>{t(`cost.r.${r.id}_txt`, { ...r, economia: $(r.economia) })}</p></div>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  )
}
