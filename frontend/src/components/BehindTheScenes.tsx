import { AppWindow, Bot, ChevronDown, ChevronRight, Clock, Database, KeyRound, Search, ShieldCheck, Table, Timer, Wrench } from 'lucide-react'
import { Fragment, useEffect, useMemo, useState } from 'react'
import type { CatalogoTecnico, L10n } from '../api'
import { api } from '../api'
import { useI18n } from '../i18n'
import { tokens } from '../sql'
import { CheckChip } from './bits'

const ICONES: Record<string, any> = {
  app: AppWindow, warehouse: Database, sp_leitor: KeyRound, sp_executor: Wrench, ia: Bot, delta: Table, job: Clock, tracing: ShieldCheck,
}

function Sql({ sql }: { sql: string }) {
  return (
    <pre className="code sql-hl"><code>{tokens(sql).map((k, i) => k.t === 'txt' ? k.v : <span key={i} className={`k-${k.t}`}>{k.v}</span>)}</code></pre>
  )
}

/** Diagrama sequencial de uma análise: seletor → consultas por check → estado ao vivo → cascata → matriz → gravação. */
function Sequencia({ n, p, tx }: { n: number; p: number; tx: (v: L10n) => string }) {
  const atores: [string, L10n][] = [
    ['voce', { 'pt-BR': 'Você (seletor)', en: 'You (selector)' }], ['app', { 'pt-BR': 'App', en: 'App' }],
    ['wh', { 'pt-BR': 'SQL Warehouse', en: 'SQL Warehouse' }], ['sys', { 'pt-BR': 'System tables (views)', en: 'System tables (views)' }],
    ['api', { 'pt-BR': 'API do workspace', en: 'Workspace API' }], ['delta', { 'pt-BR': 'Delta de controle', en: 'Delta control tables' }],
  ]
  const msgs: [string, string, L10n, 'ida' | 'volta' | 'self'][] = [
    ['voce', 'app', { 'pt-BR': 'workspaces, período e fonte', en: 'workspaces, period and source' }, 'ida'],
    ['app', 'wh', { 'pt-BR': 'preços: list_prices e account_prices', en: 'prices: list_prices and account_prices' }, 'ida'],
    ['app', 'wh', { 'pt-BR': `${n} checks, até ${p} consultas ao mesmo tempo`, en: `${n} checks, up to ${p} queries at a time` }, 'ida'],
    ['wh', 'sys', { 'pt-BR': 'SELECT nas views de fontes', en: 'SELECT on the source views' }, 'ida'],
    ['wh', 'app', { 'pt-BR': 'linhas → regras em Python (achados)', en: 'rows → Python rules (findings)' }, 'volta'],
    ['app', 'api', { 'pt-BR': 'estado ao vivo: clusters, jobs, warehouses', en: 'live state: clusters, jobs, warehouses' }, 'ida'],
    ['api', 'app', { 'pt-BR': 'achados novos e resolvidos', en: 'new and resolved findings' }, 'volta'],
    ['app', 'app', { 'pt-BR': 'cascata: sem contar o mesmo custo duas vezes', en: 'cascade: same cost never counted twice' }, 'self'],
    ['app', 'app', { 'pt-BR': 'matriz facilidade × ganho', en: 'ease × gain matrix' }, 'self'],
    ['app', 'delta', { 'pt-BR': 'grava análise e achados', en: 'stores the scan and findings' }, 'ida'],
    ['app', 'voce', { 'pt-BR': 'progresso e resultado', en: 'progress and result' }, 'volta'],
  ]
  const W = 980, top = 64, passo = 40, h = top + msgs.length * passo + 30
  const x = (id: string) => 80 + atores.findIndex((a) => a[0] === id) * ((W - 160) / (atores.length - 1))
  return (
    <svg viewBox={`0 0 ${W} ${h}`} className="seq-svg" role="img" aria-label="sequence">
      <defs>
        <marker id="seq-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" className="seq-head" />
        </marker>
      </defs>
      {atores.map(([id, nome]) => (
        <g key={id} data-ator={id}>
          <rect x={x(id) - 70} y={10} width={140} height={34} rx={9} className="seq-ator" />
          <text x={x(id)} y={32} textAnchor="middle" className="seq-nome">{tx(nome)}</text>
          <line x1={x(id)} y1={44} x2={x(id)} y2={h - 10} className="seq-vida" />
        </g>
      ))}
      {msgs.map(([de, para, rot, tipo], i) => {
        const y = top + i * passo + 14
        const x1 = x(de), x2 = x(para)
        return (
          <g key={i} data-passo={i + 1}>
            {tipo === 'self' ? (
              <path d={`M ${x1} ${y - 6} h 46 v 14 h -44`} className="seq-msg" markerEnd="url(#seq-arr)" />
            ) : (
              <line x1={x1} y1={y} x2={x2 + (x2 > x1 ? -3 : 3)} y2={y} className={`seq-msg ${tipo === 'volta' ? 'volta' : ''}`} markerEnd="url(#seq-arr)" />
            )}
            <circle cx={Math.min(x1, x2) - 16} cy={y} r={9} className="seq-num" />
            <text x={Math.min(x1, x2) - 16} y={y + 3.5} textAnchor="middle" className="seq-num-t">{i + 1}</text>
            <text x={tipo === 'self' ? x1 + 54 : (x1 + x2) / 2} y={tipo === 'self' ? y + 4 : y - 6}
              textAnchor={tipo === 'self' ? 'start' : 'middle'} className="seq-rot">{tx(rot)}</text>
          </g>
        )
      })}
    </svg>
  )
}

export default function BehindTheScenes({ fonte, scanId }: { fonte: string; scanId?: string }) {
  const { t, tx, num } = useI18n()
  const [cat, setCat] = useState<CatalogoTecnico | null>(null)
  const [err, setErr] = useState('')
  const [q, setQ] = useState('')
  const [categoria, setCategoria] = useState('')
  const [soAuto, setSoAuto] = useState(false)
  const [aberto, setAberto] = useState<string | null>(null)
  const [arquivo, setArquivo] = useState(0)
  useEffect(() => {
    setErr('')
    api<CatalogoTecnico>(`/api/catalogo-tecnico?fonte=${fonte}`).then(setCat).catch((e) => setErr(e.message))
  }, [fonte, scanId])
  const lista = useMemo(() => (cat?.checks || []).filter((c) => {
    const s = q.trim().toLowerCase()
    return (!s || `${c.id} ${tx(c.nome)} ${c.system_tables.join(' ')} ${c.emite.join(' ')}`.toLowerCase().includes(s))
      && (!categoria || c.categoria === categoria) && (!soAuto || c.acoes.length > 0)
  }), [cat, q, categoria, soAuto, tx])
  if (err) return <div className="err">{err}</div>
  if (!cat) return <div className="empty"><p>{t('tech.loading')}</p></div>
  const cats = [...new Set(cat.checks.map((c) => c.categoria))].sort()
  const comDur = cat.checks.filter((c) => c.duracao)
  return (
    <div className="tech" id="tech">
      <section className="arch-intro">
        <h2>{t('tech.title')}</h2>
        <p>{t('tech.intro', { n: cat.checks.length, s: cat.system_tables.length, p: cat.paralelismo, schema: cat.schema_fontes })}</p>
        {cat.sintetico && <p className="muted small" id="tech-sintetico">{t('tech.synthetic_note')}</p>}
      </section>

      <div className="kpis">
        <div className="kpi"><div className="kpi-label"><Search size={16} /> {t('tech.k_checks')}</div><div className="kpi-value">{cat.checks.length}</div>
          <div className="kpi-sub">{t('tech.k_checks_sub', { n: cat.checks.filter((c) => c.acoes.length).length })}</div></div>
        <div className="kpi"><div className="kpi-label"><Database size={16} /> {t('tech.k_tables')}</div><div className="kpi-value">{cat.system_tables.length}</div>
          <div className="kpi-sub">{t('tech.k_tables_sub')}</div></div>
        <div className="kpi"><div className="kpi-label"><Timer size={16} /> {t('tech.k_parallel')}</div><div className="kpi-value">{cat.paralelismo}</div>
          <div className="kpi-sub">{t('tech.k_parallel_sub')}</div></div>
        <div className="kpi"><div className="kpi-label"><Clock size={16} /> {t('tech.k_time')}</div>
          <div className="kpi-value">{comDur.length ? `${num(comDur.reduce((s, c) => s + c.duracao!.media_s, 0), 0)} s` : '—'}</div>
          <div className="kpi-sub">{comDur.length ? t('tech.k_time_sub', { fonte: t(`fonte.${fonte}`) }) : t('tech.k_time_none', { fonte: t(`fonte.${fonte}`) })}</div></div>
      </div>

      <section>
        <h3>{t('tech.components')}</h3>
        <div className="comp-grid tech-comp" id="tech-comp">
          {cat.componentes.map((c) => {
            const Icon = ICONES[c.id] || Database
            return (
              <div key={c.id} className="comp" data-comp={c.id}>
                <div className="comp-h"><Icon size={17} /> <b>{tx(c.nome)}</b></div>
                <code className="tech-val">{c.valor}</code>
                <p>{tx(c.detalhe)}</p>
              </div>
            )
          })}
        </div>
      </section>

      <section className="card" id="tech-seq">
        <h3>{t('tech.seq')}</h3>
        <p className="muted small">{t('tech.seq_sub')}</p>
        <Sequencia n={cat.checks.length} p={cat.paralelismo} tx={tx} />
      </section>

      <section className="card" id="tech-checks">
        <h3>{t('tech.checks')}</h3>
        <div className="filters">
          <label className="search"><Search size={14} /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('tech.search')} id="tech-busca" /></label>
          <select value={categoria} onChange={(e) => setCategoria(e.target.value)} id="tech-cat">
            <option value="">{t('tech.all_cats')}</option>
            {cats.map((c) => <option key={c} value={c}>{t(`cat.${c}`)}</option>)}
          </select>
          <label className="small"><input type="checkbox" checked={soAuto} onChange={(e) => setSoAuto(e.target.checked)} /> {t('tech.only_auto')}</label>
          <span className="muted small">{t('tech.count', { n: lista.length, total: cat.checks.length })}</span>
        </div>
        <table className="tbl compact">
          <thead><tr><th /><th>{t('tech.c_check')}</th><th>{t('tech.c_cat')}</th><th>{t('tech.c_tables')}</th><th>{t('tech.c_action')}</th>
            <th>{t('tech.c_verbose')}</th><th className="num">{t('tech.c_time')}</th></tr></thead>
          <tbody>
            {lista.map((c) => (
              <Fragment key={c.id}>
                <tr className="clickable" data-check={c.id} onClick={() => { setAberto(aberto === c.id ? null : c.id); setArquivo(0) }}>
                  <td>{aberto === c.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</td>
                  <td><CheckChip id={c.id} /> {tx(c.nome)}
                    {c.emite.length > 1 && <small className="muted"> · {t('tech.emits', { ids: c.emite.filter((x) => x !== c.id).join(', ') })}</small>}
                    {c.desligado_em.length > 0 && <span className="pill off" style={{ marginLeft: 6 }}>{t('tech.off_in', { o: c.desligado_em.map((o) => t(`orig.${o}`)).join(', ') })}</span>}</td>
                  <td>{t(`cat.${c.categoria}`)}</td>
                  <td className="tech-tbls">{c.system_tables.map((s) => <code key={s}>{s.replace(/^system\./, '')}</code>)}</td>
                  <td>{c.acoes.length ? c.acoes.map((a) => <span key={a.tipo} className={`pill ${a.risco === 'baixo' ? 'ok' : 'warn'}`} title={tx(a.titulo)}>{t('tech.risk', { r: t(`risk.${a.risco}`) })}</span>)
                    : <span className="muted small">{t('tech.guide_only')}</span>}</td>
                  <td>{c.audit_verboso ? <span className="pill warn">{t('tech.verbose')}</span> : <span className="muted small">—</span>}</td>
                  <td className="num">{c.duracao ? `${num(c.duracao.media_s, 1)} s` : '—'}</td>
                </tr>
                {aberto === c.id && (
                  <tr className="tech-det-row"><td colSpan={7}>
                    <div className="tech-det">
                      <div className="tech-sql">
                        {c.arquivos.length > 1 && (
                          <div className="subtabs">{c.arquivos.map((a, i) => <button key={a.nome} className={i === arquivo ? 'on' : ''} onClick={() => setArquivo(i)}>{a.nome}</button>)}</div>
                        )}
                        <div className="small"><code>app/rules/sql/{c.arquivos[arquivo]?.nome}</code>
                          {c.arquivos[arquivo]?.usa_custo && <span className="muted"> · {t('tech.uses_cost')}</span>}</div>
                        {c.arquivos[arquivo] && <Sql sql={c.arquivos[arquivo].sql} />}
                        <p className="muted tiny">{t('tech.sql_note', { schema: cat.schema_fontes })}</p>
                      </div>
                      <dl className="tech-dl">
                        <dt>{t('tech.d_tables')}</dt><dd>{c.system_tables.map((s) => <code key={s}>{s}</code>)}</dd>
                        <dt>{t('tech.d_apis')}</dt><dd>{c.apis.length ? c.apis.map((a) => <code key={a}>{a}</code>) : <span className="muted">{t('tech.none')}</span>}</dd>
                        <dt>{t('tech.d_thresholds')}</dt>
                        <dd>{Object.keys(c.limiares).length ? Object.entries(c.limiares).map(([k, v]) => (
                          <div key={k} className="tech-th"><b>{k}</b> {Object.entries(v).map(([kk, vv]) => <code key={kk}>{kk} = {Array.isArray(vv) ? vv.join(', ') : String(vv)}</code>)}</div>
                        )) : <span className="muted">{t('tech.none')}</span>}</dd>
                        <dt>{t('tech.d_writes')}</dt><dd>{c.grava.map((g) => <code key={g}>{g}</code>)}</dd>
                        <dt>{t('tech.d_action')}</dt>
                        <dd>{c.acoes.length ? c.acoes.map((a) => (
                          <div key={a.tipo}><b>{tx(a.titulo)}</b> <code>{a.tipo}</code> · {t('tech.risk', { r: t(`risk.${a.risco}`) })} · {a.objetos.join(', ')}
                            {' · '}{a.automatico_ligado ? t('tech.auto_on') : t('tech.auto_off')}</div>
                        )) : <span className="muted">{t('tech.guide_only')}</span>}</dd>
                        <dt>{t('tech.d_verbose')}</dt><dd>{c.audit_verboso ? t('tech.verbose_yes') : t('tech.verbose_no')}</dd>
                        <dt>{t('tech.d_time')}</dt>
                        <dd>{c.duracao ? t('tech.time_detail', { m: num(c.duracao.media_s, 1), x: num(c.duracao.max_s, 1), n: c.duracao.analises })
                          : t('tech.k_time_none', { fonte: t(`fonte.${fonte}`) })}{c.timeout_s ? ` · ${t('tech.timeout', { s: c.timeout_s })}` : ''}</dd>
                      </dl>
                    </div>
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}
