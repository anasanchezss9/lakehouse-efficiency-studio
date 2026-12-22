import { useMemo, useRef, useState } from 'react'
import type { FiltroAchados, PublicConfig, Scan } from '../api'
import { useI18n } from '../i18n'
import { AREA, Bolha, ESFORCOS, QUADRANTES, VB, X_CORTE, layout, quadrantesRect, rotulo, xBanda } from '../matriz'

// Cor de cada quadrante (bolha e legenda); o fundo suave sai da mesma cor sobre o painel do tema.
export const COR: Record<string, string> = {
  ganho_rapido: 'var(--c-pipe)', projeto: 'var(--brand)', rotina: 'var(--c-sql)', evitar: 'var(--c-other)',
}

const compacto = (v: number, moeda: string, lang: string) =>
  new Intl.NumberFormat(lang, { style: 'currency', currency: moeda || 'USD', notation: 'compact', maximumFractionDigits: 1 }).format(v)

export default function Matrix({ scan, cfg, onOpen, onGrupo }: {
  scan: Scan; cfg: PublicConfig; onOpen: (id: string) => void; onGrupo?: (f: FiltroAchados) => void
}) {
  const { t, tx, money, lang } = useI18n()
  const [ws, setWs] = useState('')
  const [area, setArea] = useState('')
  const [hover, setHover] = useState<Bolha | null>(null)
  const boxRef = useRef<HTMLDivElement>(null)
  const m = scan.matriz
  const todos = m?.pontos || []
  const wss = [...new Set(todos.map((p) => p.workspace_nome || ''))].filter(Boolean).sort()
  const areas = [...new Set(todos.map((p) => p.area || ''))].filter(Boolean).sort()
  const pontos = useMemo(() => todos.filter((p) => (!ws || p.workspace_nome === ws) && (!area || p.area === area)), [todos, ws, area])
  const lay = useMemo(() => layout(pontos, m?.corte_ganho || 0), [pontos, m?.corte_ganho])
  if (!m || !todos.length) return null
  const resumo = QUADRANTES.map((q) => ({
    q, n: pontos.filter((p) => p.quadrante === q).length, v: pontos.filter((p) => p.quadrante === q).reduce((s, p) => s + p.economia, 0),
  }))
  const rects = quadrantesRect(lay.yCorte)
  const fmtTick = (v: number) => compacto(v, cfg.moeda, lang)
  // Ponto que soma vários achados abre a lista deles (check e workspace do ponto); ponto de um achado abre o detalhe.
  const abrir = (b: Bolha) => (b.ids.length > 1 && onGrupo ? onGrupo({ check: b.check_id, ws: b.workspace_nome || '' }) : onOpen(b.principal))
  return (
    <div className="card" id="matriz">
      <div className="card-kicker">{t('mx.title')} <span className="badge-est">{t('est.badge')}</span></div>
      <div className="filters compact">
        <select value={ws} onChange={(e) => setWs(e.target.value)} id="mx-ws">
          <option value="">{t('f.all_ws')}</option>
          {wss.map((w) => <option key={w}>{w}</option>)}
        </select>
        <select value={area} onChange={(e) => setArea(e.target.value)} id="mx-area">
          <option value="">{t('mx.all_areas')}</option>
          {areas.map((a) => <option key={a}>{a}</option>)}
        </select>
        <span className="muted small">{t('mx.cut', { v: money(m.corte_ganho, cfg.moeda) })}</span>
        {lay.agrupado && <span className="pill" id="mx-agrupado">{t('mx.grouped', { n: pontos.length, g: lay.bolhas.length })}</span>}
      </div>
      <div className="mx-wrap">
        <div className="mx-plot" ref={boxRef}>
          <svg viewBox={`0 0 ${VB.w} ${VB.h}`} className="matriz" role="img" aria-label={t('mx.title')} id="mx-svg">
            {rects.map((r) => (
              <g key={r.q} data-q={r.q}>
                <rect x={r.x} y={r.y} width={r.w} height={Math.max(r.h, 0)} className={`mx-q mx-q-${r.q}`} />
                {(() => {
                  const top = r.q === 'ganho_rapido' || r.q === 'projeto'
                  const tx0 = r.ancora === 'start' ? r.x + 14 : r.x + r.w - 14
                  const ty = top ? r.y + 22 : r.y + r.h - 26
                  return <>
                    <text x={tx0} y={ty} textAnchor={r.ancora} className="q-tit">{t(`mx.q.${r.q}`)}</text>
                    <text x={tx0} y={ty + 17} textAnchor={r.ancora} className="q-sub">{t(`mx.d.${r.q}`)}</text>
                  </>
                })()}
              </g>
            ))}
            <line x1={X_CORTE} y1={AREA.y0} x2={X_CORTE} y2={AREA.y1} className="med" />
            {lay.yCorte !== null && <line x1={AREA.x0} y1={lay.yCorte} x2={AREA.x1} y2={lay.yCorte} className="med" id="mx-corte" />}
            <line x1={AREA.x0} y1={AREA.y1} x2={AREA.x1} y2={AREA.y1} className="eixo" />
            <line x1={AREA.x0} y1={AREA.y0} x2={AREA.x0} y2={AREA.y1} className="eixo" />
            {ESFORCOS.map((e, i) => (
              <text key={e} x={xBanda(i)} y={AREA.y1 + 20} textAnchor="middle" className="tick">{t(`mx.e.${e}`)}</text>
            ))}
            {lay.ticks.map((v) => (
              <g key={v}>
                <line x1={AREA.x0 - 4} y1={lay.y(v)} x2={AREA.x0} y2={lay.y(v)} className="eixo" />
                <text x={AREA.x0 - 10} y={lay.y(v) + 4} textAnchor="end" className="tick">{fmtTick(v)}</text>
              </g>
            ))}
            <text x={(AREA.x0 + AREA.x1) / 2} y={AREA.y1 + 48} textAnchor="middle" className="ax">{t('mx.axis_x')}</text>
            <text transform={`translate(24,${(AREA.y0 + AREA.y1) / 2}) rotate(-90)`} textAnchor="middle" className="ax">
              {t('mx.axis_y', { moeda: cfg.moeda })}</text>
            {lay.bolhas.map((b) => {
              const rt = rotulo(b)
              return (
                <g key={b.key} className={`bolha ${hover?.key === b.key ? 'on' : ''}`} tabIndex={0} role="button"
                  data-check={b.check_id} data-quadrante={b.quadrante} data-n={b.ids.length} data-finding={b.principal}
                  aria-label={`${b.check_id} · ${money(b.economia, cfg.moeda)}`}
                  onMouseEnter={() => setHover(b)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(b)} onBlur={() => setHover(null)}
                  onClick={() => abrir(b)} onKeyDown={(e) => { if (e.key === 'Enter') abrir(b) }}>
                  <circle cx={b.x} cy={b.y} r={b.r} style={{ fill: COR[b.quadrante], stroke: COR[b.quadrante] }} />
                  <text x={b.x} y={rt.dentro ? b.y + rt.fonte * 0.36 : b.y - b.r - 4} textAnchor="middle" className="bid"
                    style={{ fill: COR[b.quadrante], fontSize: rt.fonte }}>{rt.texto}</text>
                </g>
              )
            })}
          </svg>
          {hover && (
            <div className="tip mx-tip" id="mx-tip" style={{
              left: `${(hover.x / VB.w) * 100}%`, top: `${(hover.y / VB.h) * 100}%`,
              transform: `translate(${hover.x > VB.w * 0.62 ? 'calc(-100% - 14px)' : '14px'}, -50%)`,
            }}>
              <b>{hover.check_id}</b> {hover.ids.length > 1 ? t('mx.group_tip', { n: hover.ids.length, ws: hover.workspace_nome || '—' }) : tx(hover.ids[0].titulo)}
              <div>{money(hover.economia, cfg.moeda)} {t('fd.per_month')} · {t(`effort.${hover.esforco}`)}</div>
              <div><span className="dot" style={{ background: COR[hover.quadrante] }} /> {t(`mx.q.${hover.quadrante}`)}</div>
              {hover.ids.length > 1 && (
                <ul className="mx-tip-list">
                  {hover.ids.slice(0, 5).map((x) => <li key={x.id}><span>{tx(x.titulo)}</span><b>{money(x.economia, cfg.moeda)}</b></li>)}
                  {hover.ids.length > 5 && <li className="muted">{t('mx.group_more', { n: hover.ids.length - 5 })}</li>}
                </ul>
              )}
              <small className="muted">{t(hover.ids.length > 1 ? 'mx.click_group' : 'mx.click', { n: hover.ids.length })}</small>
            </div>
          )}
        </div>
        <table className="tbl compact" id="mx-quadrantes">
          <thead><tr><th>{t('mx.quadrant')}</th><th className="num">{t('kpi.findings')}</th><th className="num">{t('ov.cascade_net')}</th></tr></thead>
          <tbody>
            {resumo.map((r) => (
              <tr key={r.q} data-quadrante={r.q}>
                <td><span className="dot" style={{ background: COR[r.q] }} /> <b>{t(`mx.q.${r.q}`)}</b><small className="muted"> · {t(`mx.d.${r.q}`)}</small></td>
                <td className="num">{r.n}</td><td className="num">{money(r.v, cfg.moeda)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="legenda" id="mx-legenda">
        {QUADRANTES.map((q) => <span key={q}><span className="dot" style={{ background: COR[q] }} />{t(`mx.q.${q}`)}</span>)}
        <span><svg width="26" height="14" aria-hidden><circle cx="5" cy="7" r="3" className="lg-bolha" /><circle cx="18" cy="7" r="6" className="lg-bolha" /></svg>{t('mx.lg_size')}</span>
        <span><svg width="24" height="10" aria-hidden><line x1="0" y1="5" x2="24" y2="5" className="med" /></svg>{t('mx.lg_median')}</span>
      </div>
      <p className="muted small">{t('mx.note')}{lay.agrupado ? ' ' + t('mx.group_note') : ''}</p>
    </div>
  )
}
