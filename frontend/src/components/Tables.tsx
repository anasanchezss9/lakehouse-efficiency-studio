import { useMemo, useState } from 'react'
import { Download } from 'lucide-react'
import type { PublicConfig, Scan, TableUse } from '../api'
import { useI18n } from '../i18n'

type View = 'mais' | 'menos' | 'sem_leitura' | 'freq'
type Dias = 30 | 60 | 90

// Dias sem leitura contados até a data da análise. Sem leitura na janela de 90 dias da linhagem, conta como 90 ou mais.
function diasSemLeitura(x: TableUse, ref: number): number {
  if (!x.leituras_janela || !x.ultima_leitura) return Infinity
  const t = Date.parse(String(x.ultima_leitura).replace(' ', 'T'))
  return Number.isNaN(t) ? Infinity : Math.floor((ref - t) / 86400000)
}

function csvCelula(v: unknown): string {
  const s = v === null || v === undefined ? '' : String(v)
  return /[",\n;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

export default function Tables({ scan, cfg, onOpen }: { scan: Scan; cfg: PublicConfig; onOpen: (id: string) => void }) {
  const { t, money, num } = useI18n()
  const [view, setView] = useState<View>('freq')
  const [dias, setDias] = useState<Dias>(90)
  const ref = useMemo(() => Date.parse(scan.iniciado_em) || Date.now(), [scan])
  const semLeitura = (x: TableUse) => diasSemLeitura(x, ref) > dias
  const byTable = useMemo(() => Object.fromEntries(scan.findings.filter((f) => f.objeto_tipo === 'tabela').map((f) => [f.objeto_id, f.id])), [scan])
  const rows: TableUse[] = useMemo(() => {
    const all = scan.tabelas
    if (view === 'mais') return [...all].sort((a, b) => b.leituras_dia - a.leituras_dia).slice(0, 50)
    if (view === 'menos') return [...all].filter((x) => x.leituras_janela > 0).sort((a, b) => a.leituras_dia - b.leituras_dia).slice(0, 50)
    if (view === 'sem_leitura') return all.filter(semLeitura).sort((a, b) => b.custo_mensal - a.custo_mensal)
    return [...all].filter((x) => x.escritas_dia >= 24).sort((a, b) => b.escritas_por_leitura - a.escritas_por_leitura)
  }, [scan, view, dias, ref])
  const naoLidas = scan.tabelas.filter(semLeitura)
  const tot = scan.tabelas_totais?.total
  const totSem = tot?.sem_leitura[String(dias)]
  const nTabelas = tot?.tabelas ?? scan.tabelas.length
  const nSem = totSem?.n ?? naoLidas.length
  const custoSemLeitura = totSem?.custo ?? naoLidas.reduce((s, x) => s + x.custo_mensal, 0)
  const cortada = scan.tabelas.length < nTabelas
  const exportar = () => {
    const cols = ['tabela', 'workspace_id', 'workspace_nome', 'produtor_tipo', 'produtor_id', 'produtor_nome', 'escritas_dia', 'leituras_dia',
      'escritas_por_leitura', 'leituras_janela', 'leituras_por_view', 'dias_com_escrita', 'leitores_distintos', 'ativos_bi_e_genie',
      'pipelines_consumidores', 'ultima_escrita', 'ultima_leitura', 'custo_mensal', 'custo_mensal_30min', 'custo_mensal_60min']
    const linhas = [[...cols, 'dias_sem_leitura', 'moeda'].join(',')]
    for (const r of [...scan.tabelas].sort((a, b) => b.custo_mensal - a.custo_mensal)) {
      const d = diasSemLeitura(r, ref)
      linhas.push([...cols.map((c) => csvCelula((r as unknown as Record<string, unknown>)[c])), Number.isFinite(d) ? String(d) : '90+', cfg.moeda].join(','))
    }
    const url = URL.createObjectURL(new Blob(['\ufeff' + linhas.join('\n')], { type: 'text/csv;charset=utf-8' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `les-tabelas-${scan.scan_id}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }
  return (
    <div className="tables" id="tables">
      <div className="kpis small">
        <div className="kpi"><div className="kpi-label">{t('tb.k_tables')}</div><div className="kpi-value">{num(nTabelas)}</div></div>
        <div className="kpi bad"><div className="kpi-label">{t('tb.k_unread', { dias })}</div>
          <div className="kpi-value">{num(nSem)}</div>
          <div className="kpi-sub">{money(custoSemLeitura, cfg.moeda)} {t('fd.per_month')}</div></div>
        <div className="kpi"><div className="kpi-label">{t('tb.k_freq')}</div>
          <div className="kpi-value">{num(scan.tabelas.filter((x) => x.escritas_dia >= 48 && x.leituras_dia <= 4).length)}</div>
          <div className="kpi-sub">{t('tb.k_freq_sub')}</div></div>
      </div>
      <div className="subtabs">
        {(['freq', 'mais', 'menos', 'sem_leitura'] as View[]).map((v) => (
          <button key={v} className={view === v ? 'on' : ''} onClick={() => setView(v)} data-view={v}>{t(`tb.v_${v}`)}</button>
        ))}
        <label className="tb-dias">{t('tb.dias')}{' '}
          <select value={dias} onChange={(e) => setDias(Number(e.target.value) as Dias)} data-testid="tb-dias">
            {([30, 60, 90] as Dias[]).map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
        <button className="btn btn-ghost sm" id="tb-csv" onClick={exportar}><Download size={14} /> {t('tb.csv')}</button>
        <span className="badge-est">{t('est.badge')}</span>
      </div>
      <p className="muted small">{t(`tb.d_${view}`, { dias })}</p>
      {cortada && <p className="cost-aviso small" id="tb-corte">{view === 'sem_leitura'
        ? t('tb.cut_unread', { x: num(naoLidas.length), y: num(nSem) })
        : t('tb.cut_note', { x: num(scan.tabelas.length), y: num(nTabelas) })}</p>}
      <table className="tbl">
        <thead>
          <tr><th>{t('tb.table')}</th><th>{t('tb.producer')}</th><th className="num">{t('tb.writes_day')}</th><th className="num">{t('tb.reads_day')}</th>
            <th className="num">{t('tb.wpr')}</th><th className="num">{t('tb.readers')}</th><th className="num">{t('tb.cost')}</th>
            <th className="num">{t('tb.c30')}</th><th className="num">{t('tb.c60')}</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.tabela} className={byTable[r.tabela] ? 'clickable' : ''} onClick={() => byTable[r.tabela] && onOpen(byTable[r.tabela])}>
              <td className="f-title"><code>{r.tabela}</code><small>{r.workspace_nome}</small></td>
              <td>{r.produtor_tipo ? <><span className="pill">{r.produtor_tipo}</span> {r.produtor_nome}</> : '—'}</td>
              <td className="num">{num(r.escritas_dia, 1)}</td>
              <td className="num">{num(r.leituras_dia, 1)}</td>
              <td className="num">{num(r.escritas_por_leitura, 0)}</td>
              <td className="num">{r.leitores_distintos}{r.ativos_bi_e_genie ? <small> · {r.ativos_bi_e_genie} BI</small> : ''}</td>
              <td className="num">{money(r.custo_mensal, cfg.moeda)}</td>
              <td className="num">{r.escritas_dia > 48 ? money(r.custo_mensal_30min, cfg.moeda) : '—'}</td>
              <td className="num">{r.escritas_dia > 24 ? money(r.custo_mensal_60min, cfg.moeda) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">{t('tb.note')}</p>
    </div>
  )
}
