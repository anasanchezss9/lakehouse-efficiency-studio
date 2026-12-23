import { Bot, BookOpen, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { FiltroAchados, PublicConfig, Scan } from '../api'
import { statusDoCheck } from '../filtro'
import { useI18n } from '../i18n'
import { CheckChip, OrigemPill, SevDot, StatusPill } from './bits'

const TIPOS_OBJETO = ['area', 'catalogo', 'cluster', 'dag', 'job', 'pool', 'produto', 'schema', 'serving', 'tabela', 'warehouse', 'workspace']

export default function Findings({ scan, cfg, onOpen, filtroInicial }: {
  scan: Scan; cfg: PublicConfig; onOpen: (id: string) => void; filtroInicial?: FiltroAchados | null
}) {
  const { t, tx, money } = useI18n()
  const [cat, setCat] = useState('')
  const [chk, setChk] = useState(filtroInicial?.check || '')
  const [ws, setWs] = useState(filtroInicial?.ws || '')
  const [q, setQ] = useState('')
  const [onlyAuto, setOnlyAuto] = useState(false)
  const [verResolvidos, setVerResolvidos] = useState(true)
  const [orig, setOrig] = useState('')
  const [soQueda, setSoQueda] = useState(false)
  const checks = [...new Set(scan.findings.map((f) => f.check_id))].sort()
  const wss = [...new Set(scan.findings.map((f) => f.workspace_nome))].sort()
  const list = useMemo(() => scan.findings.filter((f) =>
    (!cat || f.categoria === cat) && (!chk || f.check_id === chk) && (!ws || f.workspace_nome === ws)
    && (!onlyAuto || f.disponibilidade.automatico) && (verResolvidos || f.status === 'aberto')
    && (!orig || f.origem === orig) && (!soQueda || !!f.recente?.queda)
    && (!q || `${tx(f.titulo)} ${f.objeto_id} ${f.objeto_nome}`.toLowerCase().includes(q.toLowerCase()))),
  [scan, cat, chk, ws, q, onlyAuto, verResolvidos, orig, soQueda, tx])
  const nQueda = scan.findings.filter((f) => f.status === 'aberto' && f.recente?.queda).length
  const total = list.filter((f) => f.status === 'aberto').reduce((s, f) => s + (f.economia_liquida ?? f.economia_mensal), 0)
  return (
    <div className="findings" id="findings">
      <div className="filters">
        <div className="search"><Search size={15} /><input placeholder={t('f.search')} value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <select value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">{t('f.all_cats')}</option>
          {['custo', 'engenharia', 'governanca', 'performance'].map((c) => <option key={c} value={c}>{t(`cat.${c}`)}</option>)}
        </select>
        <select value={chk} onChange={(e) => setChk(e.target.value)}>
          <option value="">{t('f.all_checks')}</option>
          {checks.map((c) => <option key={c} value={c}>{c} · {tx(statusDoCheck(scan.status, c)?.nome)}</option>)}
        </select>
        <select value={ws} onChange={(e) => setWs(e.target.value)}>
          <option value="">{t('f.all_ws')}</option>
          {wss.map((w) => <option key={w}>{w}</option>)}
        </select>
        {scan.fonte === 'misto' && (
          <select value={orig} onChange={(e) => setOrig(e.target.value)} id="f-origem">
            <option value="">{t('f.all_origens')}</option>
            <option value="real">{t('orig.real')}</option>
            <option value="sintetico">{t('orig.sintetico')}</option>
          </select>
        )}
        <label className="toggle"><input type="checkbox" checked={onlyAuto} onChange={(e) => setOnlyAuto(e.target.checked)} /> {t('f.only_auto')}</label>
        <label className="toggle"><input type="checkbox" checked={verResolvidos} onChange={(e) => setVerResolvidos(e.target.checked)} /> {t('f.show_resolved')}</label>
        {nQueda > 0 && <label className="toggle" id="f-queda" title={t('rec.filtro_tip')}><input type="checkbox" checked={soQueda} onChange={(e) => setSoQueda(e.target.checked)} /> {t('rec.filtro', { n: nQueda })}</label>}
        <span className="muted" id="f-count">{t('f.count', { n: list.length, v: money(total, cfg.moeda) })}</span>
      </div>
      <table className="tbl findings-tbl">
        <thead>
          <tr><th /><th>{t('f.check')}</th><th>{t('f.finding')}</th><th>{t('f.ws')}</th><th className="num">{t('f.savings')}</th>
            <th>{t('f.conf')}</th><th>{t('f.modes')}</th></tr>
        </thead>
        <tbody>
          {list.map((f) => (
            <tr key={f.id} onClick={() => onOpen(f.id)} data-finding={f.id} data-check={f.check_id} data-status={f.status}
              className={f.status !== 'aberto' ? 'row-resolvido' : ''}>
              <td><SevDot s={f.severidade} /></td>
              <td><CheckChip id={f.check_id} /><div className="muted tiny">{t(`cat.${f.categoria}`)}</div></td>
              <td className="f-title">{tx(f.titulo)} <StatusPill s={f.status} />
                {f.status === 'aberto' && f.recente?.queda && <span className="pill warn" data-queda title={t('rec.pill_tip')}>{t('rec.pill')}</span>}
                {f.status === 'aberto' && f.resolucao?.reaberto_pela_analise && <span className="pill warn" data-reaberto>{t('res.reaberto_pill')}</span>}
                <small><OrigemPill f={f} /> {TIPOS_OBJETO.includes(f.objeto_tipo) ? t(`tipo.${f.objeto_tipo}`) : f.objeto_tipo} · {f.objeto_id}</small></td>
              <td>{f.workspace_nome}</td>
              <td className="num">{f.economia_mensal ? money(f.economia_mensal, cfg.moeda) : '—'}</td>
              <td><span className={`conf conf-${f.confianca}`}>{t(`conf.${f.confianca}`)}</span></td>
              <td className="modes">{f.status !== 'aberto' ? <span className="muted small">{t('st.nada_a_fazer')}</span> : <>
                <span className="pill" title={t('mode.guide')}><BookOpen size={11} /> {t('mode.guide_short')}</span>
                {f.disponibilidade.automatico
                  ? <span className={`pill ${f.disponibilidade.simulado_provavel ? 'warn' : 'ok'}`} title={t('mode.auto')}>
                      <Bot size={11} /> {t('mode.auto_short')}{f.disponibilidade.simulado_provavel ? ` · ${t('fd.simulated')}` : ''}</span>
                  : f.acao ? <span className="pill off" title={f.disponibilidade.motivos.map((m) => tx(m.msg)).join(' · ')}><Bot size={11} /> {t('mode.auto_off')}</span> : null}
              </>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!list.length && <div className="empty small">{t('f.none')}</div>}
    </div>
  )
}
