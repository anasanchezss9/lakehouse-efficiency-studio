import { ArrowRight, BadgeDollarSign, Bot, ListChecks, PiggyBank, Server } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { FiltroAchados, PublicConfig, Scan } from '../api'
import { basePreco } from '../custo'
import { useI18n } from '../i18n'
import { CheckChip, SevDot } from './bits'
import Matrix from './Matrix'

const COLORS: Record<string, string> = {
  'all-purpose': 'var(--c-ap)', jobs: 'var(--c-jobs)', sql: 'var(--c-sql)', pipelines: 'var(--c-pipe)',
  serverless: 'var(--c-sls)', outros: 'var(--c-other)',
}

export default function Overview({ scan, cfg, onOpen, goFindings }: {
  scan: Scan; cfg: PublicConfig; onOpen: (id: string) => void; goFindings: (f?: FiltroAchados) => void
}) {
  const { t, tx, money, num } = useI18n()
  const o = scan.overview
  const tipos = Object.entries(o.por_tipo).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ k, label: t(`sku.${k}`), v }))
  const wss = Object.entries(o.por_workspace).map(([k, v]) => ({ k, v }))
  const cats = ['custo', 'engenharia', 'governanca', 'performance'].filter((c) => o.economia_por_categoria[c] !== undefined)
  const top = scan.findings.filter((f) => f.economia_mensal > 0 && f.status === 'aberto').slice(0, 10)
  const semAcesso = Object.entries(scan.status).filter(([, s]) => s.status === 'sem_acesso' || s.status === 'erro')
  const precos = Object.entries(scan.status).find(([k]) => k.split('·')[0] === 'PRECOS')?.[1]
  const base = basePreco(scan.status)
  return (
    <div className="overview" id="overview">
      {base && <div className={`base-preco ${base === 'lista' ? 'cost-aviso' : 'muted small'}`} id="base-preco" data-base={base}>
        {t(`ov.base_${base}`, { d: Math.round(100 * (precos?.desconto ?? 0)) })}</div>}
      <div className="kpis">
        <Kpi icon={<BadgeDollarSign size={18} />} label={t('kpi.spend')} value={o.gasto_mensal == null ? '—' : money(o.gasto_mensal, cfg.moeda)} sub={t(base === 'lista' ? 'kpi.spend_sub_lista' : 'kpi.spend_sub', { d: scan.dias })} />
        <Kpi icon={<PiggyBank size={18} />} label={t('kpi.savings')} value={money(o.economia_mensal, cfg.moeda)} tone="good"
          sub={o.gasto_mensal ? t('kpi.savings_sub', { pct: Math.round(100 * o.economia_mensal / o.gasto_mensal) }) : t('kpi.savings_sub_sem_gasto')} />
        <Kpi icon={<ListChecks size={18} />} label={t('kpi.findings')} value={num(o.achados)}
          sub={t('kpi.findings_sub', { n: o.acionaveis }) + (o.resolvidos ? ' · ' + t('kpi.resolved', { n: o.resolvidos }) : '')} />
        <Kpi icon={<Server size={18} />} label={t('kpi.ap')} value={o.pct_all_purpose == null ? '—' : `${num(o.pct_all_purpose, 1)}%`} sub={t('kpi.ap_sub')}
          tone={o.pct_all_purpose != null && o.pct_all_purpose > 40 ? 'bad' : undefined} />
      </div>
      <div className="grid-2">
        <div className="card">
          <div className="card-kicker">{t('ov.by_type')}</div>
          {!tipos.length && <p className="muted small" id="by-type-vazio">{t(scan.filtro && !scan.filtro.gasto_por_ws ? 'filtro.antiga' : 'ov.no_spend')}</p>}
          <ResponsiveContainer width="100%" height={230}>
            <BarChart data={tipos} layout="vertical" margin={{ left: 20, right: 30 }}>
              <CartesianGrid horizontal={false} stroke="var(--line)" />
              <XAxis type="number" tickFormatter={(v) => money(v, cfg.moeda)} fontSize={11} />
              <YAxis type="category" dataKey="label" width={110} fontSize={12} />
              <Tooltip formatter={(v: any) => money(Number(v), cfg.moeda)} />
              <Bar dataKey="v" radius={[0, 6, 6, 0]}>{tipos.map((x) => <Cell key={x.k} fill={COLORS[x.k] || 'var(--c-other)'} />)}</Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <div className="card-kicker">{t('ov.by_ws')}</div>
          <ResponsiveContainer width="100%" height={230}>
            <BarChart data={wss} margin={{ right: 10 }}>
              <CartesianGrid vertical={false} stroke="var(--line)" />
              <XAxis dataKey="k" fontSize={11} interval={0} />
              <YAxis tickFormatter={(v) => money(v, cfg.moeda)} fontSize={11} width={90} />
              <Tooltip formatter={(v: any) => money(Number(v), cfg.moeda)} />
              <Bar dataKey="v" fill="var(--brand)" radius={[6, 6, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
      <Matrix scan={scan} cfg={cfg} onOpen={onOpen} onGrupo={goFindings} />
      {(scan.recorte_c02 || []).length > 0 && (
        <div className="card" id="recorte-c02" style={{ marginBottom: 16 }}>
          <div className="card-kicker"><CheckChip id="C02" /> {t('rc.title')}</div>
          <table className="tbl compact">
            <thead><tr><th>{t('rc.policy')}</th><th>{t('rc.area')}</th><th className="num">{t('rc.clusters')}</th>
              <th className="num">{t('rc.jobs')}</th><th className="num">{t('rc.cost')}</th><th className="num">{t('rc.savings')}</th></tr></thead>
            <tbody>
              {scan.recorte_c02!.map((g) => (
                <tr key={`${g.origem}-${g.policy_id}-${g.area}`} data-policy={g.policy_id}>
                  <td>{g.policy_nome || g.policy_id || t('rc.no_policy')}{g.workflows && <span className="pill warn" style={{ marginLeft: 6 }}>{t('rc.workflows')}</span>}</td>
                  <td>{g.area || t('rc.no_area')}</td><td className="num">{g.clusters}</td><td className="num">{g.jobs}</td>
                  <td className="num">{money(g.custo_mensal, cfg.moeda)}</td><td className="num"><b>{money(g.economia_mensal, cfg.moeda)}</b></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">{t('rc.note')}</p>
        </div>
      )}
      <div className="grid-2b">
        <div className="card">
          <div className="card-kicker">{t('ov.by_cat')} <span className="badge-est">{t('est.badge')}</span></div>
          <div className="cats">
            {cats.map((c) => (
              <div key={c} className={`cat cat-${c}`}>
                <span>{t(`cat.${c}`)}</span><b>{money(o.economia_por_categoria[c], cfg.moeda)}</b>
              </div>
            ))}
          </div>
          <p className="muted small">{t('ov.no_double')}</p>
          {scan.cascata && scan.cascata.passos.length > 0 && (
            <div className="cascata" id="cascata">
              <div className="card-kicker" style={{ marginTop: 10 }}>{t('ov.cascade')}</div>
              <table className="tbl compact">
                <thead><tr><th>{t('ov.cascade_check')}</th><th className="num">{t('ov.cascade_gross')}</th><th className="num">{t('ov.cascade_net')}</th></tr></thead>
                <tbody>
                  {scan.cascata.passos.map((p) => (
                    <tr key={p.check_id}><td><CheckChip id={p.check_id} /> <small className="muted">{p.achados}</small></td>
                      <td className="num muted">{money(p.bruto, cfg.moeda)}</td><td className="num"><b>{money(p.liquido, cfg.moeda)}</b></td></tr>
                  ))}
                  <tr className="tot"><td>{t('ov.cascade_total')}</td><td className="num muted">{money(scan.cascata.bruto, cfg.moeda)}</td>
                    <td className="num"><b>{money(scan.cascata.liquido, cfg.moeda)}</b></td></tr>
                </tbody>
              </table>
              <p className="muted small">{t('ov.cascade_note', { v: money(scan.cascata.sobreposicao, cfg.moeda) })}</p>
              {(scan.cascata.fora_confianca_baixa ?? 0) > 0 && (
                <p className="muted small" id="fora-baixa">{t('ov.fora_baixa', { v: money(scan.cascata.fora_confianca_baixa ?? 0, cfg.moeda) })}</p>
              )}
            </div>
          )}
          <p className="muted small" id="billing-note">{t('ov.billing_delay')}</p>
          <div className="card-kicker" style={{ marginTop: 14 }}>{t('ov.checks')}</div>
          <ul className="check-status">
            {Object.entries(scan.status).map(([id, s]) => (
              <li key={id} className={`st-${s.status}${s.parcial?.length ? ' st-parcial' : ''}`} title={s.parcial?.length ? s.erro : undefined}>
                <CheckChip id={id === 'AO_VIVO' ? 'API' : id.split('·')[0]} /> {tx(s.nome)}
                {s.origem && <span className={`orig orig-${id === 'AO_VIVO' ? 'api' : s.origem}`}>{t(`orig.${id === 'AO_VIVO' ? 'api' : s.origem}`)}</span>}
                <span>{s.status !== 'ok' ? t(`status.${s.status}`) : s.parcial?.length ? `${t('ov.check_ok', { n: s.achados })} · ${t('status.parcial')}` : s.fonte_desconto ? t(`ov.precos_${s.fonte_desconto}`, { d: Math.round(100 * (s.desconto || 0)) })
                  + (s.fonte_vm === 'cloud_infra_cost' ? ` · ${t('ov.precos_vm')}` : '')
                  : s.linhas !== undefined ? t('ov.check_rows', { n: s.linhas }) : t('ov.check_ok', { n: s.achados })}</span></li>
            ))}
          </ul>
          {semAcesso.length > 0 && <p className="muted small">{t('ov.sem_acesso')}</p>}
        </div>
        <div className="card" id="top-actions">
          <div className="card-kicker">{t('ov.top')} <small>{t('ov.top_sub')}</small></div>
          <ol className="top-list">
            {top.map((f) => (
              <li key={f.id} onClick={() => onOpen(f.id)} data-finding={f.id}>
                <SevDot s={f.severidade} /><CheckChip id={f.check_id} />
                <span className="top-title">{tx(f.titulo)}<small>{f.workspace_nome} · {t(`effort.${f.esforco}`)}</small></span>
                <b>{money(f.economia_mensal, cfg.moeda)}</b>
                {f.disponibilidade.automatico ? <span className="pill ok" title={t('mode.auto')}><Bot size={11} /></span> : null}
              </li>
            ))}
          </ol>
          <button className="btn btn-ghost sm" onClick={() => goFindings()}>{t('ov.see_all')} <ArrowRight size={14} /></button>
        </div>
      </div>
    </div>
  )
}

function Kpi({ icon, label, value, sub, tone }: { icon: any; label: string; value: string; sub: string; tone?: 'good' | 'bad' }) {
  return (
    <div className={`kpi ${tone || ''}`}>
      <div className="kpi-label">{icon} {label}</div>
      <div className="kpi-value">{value}</div>
      <div className="kpi-sub">{sub}</div>
    </div>
  )
}
