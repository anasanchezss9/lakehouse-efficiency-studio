import {
  AppWindow, ChevronLeft, ChevronRight, Code, Database, Download, Eye, Image, KeyRound, Layers, Library, MousePointerClick,
  ScrollText, ShieldCheck, Sparkles, Table, UserCheck, Users, Undo2, Wrench, X,
} from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import type { AppConfig, L10n, Scan } from '../api'
import ARQ from '../arquitetura.json'
import { fill, useI18n } from '../i18n'
import { BotaoTelaCheia, useTelaCheia } from './TelaCheia'

const ICONS: Record<string, any> = {
  users: Users, 'user-check': UserCheck, 'app-window': AppWindow, sparkles: Sparkles, wrench: Wrench, code: Code, eye: Eye,
  database: Database, 'key-round': KeyRound, layers: Layers, table: Table, library: Library, 'scroll-text': ScrollText,
  'shield-check': ShieldCheck, 'mouse-pointer-click': MousePointerClick, 'undo-2': Undo2,
}

interface ANode { id: string; faixa: string; linha?: number; icone: string; nome: L10n; detalhe: L10n; identidade: L10n; o_que_faz: L10n; permissoes: L10n; fase?: number }
interface AEdge { id: string; de: string; para: string; modo: 'leitura' | 'correcao'; rotulo: L10n; tracejada?: boolean }
interface AStep { id: string; titulo: L10n; texto: L10n; nos: string[]; ligacoes: string[] }
const A = ARQ as unknown as {
  titulo: L10n; introducao: L10n[]; faixas: { id: string; nome: L10n }[]; nos: ANode[]; ligacoes: AEdge[]; passos: AStep[]
  trilhas: { id: string; nome: L10n; passos: string[] }[]; identidades: { titulo: L10n; texto: L10n }
  permissoes: { titulo: L10n; linhas: { quem: L10n; precisa: L10n }[] }
  altera: { titulo: L10n; itens: (L10n & { acao?: string; fase?: number })[]; rodape: L10n }
  nunca: { titulo: L10n; itens: L10n[] }; seguranca: { titulo: L10n; itens: { icone: string; titulo: L10n; texto: L10n }[] }
  componentes: { titulo: L10n; nos: string[] }; status: { titulo: L10n; campos: (L10n & { chave: string })[] }
}

const W = 212, H = 66, COL_W = 300, GAP_Y = 42, PAD = 28, TOP = 58

interface Placed extends ANode { x: number; y: number; col: number; row: number }

function layout() {
  const placed: Placed[] = []
  A.faixas.forEach((f, col) => {
    A.nos.filter((n) => n.faixa === f.id).forEach((n, i) => {
      const row = n.linha ?? i
      placed.push({ ...n, col, row, x: PAD + col * COL_W, y: TOP + row * (H + GAP_Y) })
    })
  })
  const rows = Math.max(...placed.map((p) => p.row)) + 1
  return { placed, width: PAD * 2 + (A.faixas.length - 1) * COL_W + W, height: TOP + rows * (H + GAP_Y) + 10 }
}

/** Curvas entre nós (base: edgePath do OntologyMap), com rota por baixo quando a ligação pula uma faixa. */
function edgePath(a: Placed, b: Placed): { d: string; mx: number; my: number; side?: boolean } {
  const ay = a.y + H / 2, by = b.y + H / 2
  const mid = (p0: number[], p1: number[], p2: number[], p3: number[]) =>
    [(p0[0] + 3 * p1[0] + 3 * p2[0] + p3[0]) / 8, (p0[1] + 3 * p1[1] + 3 * p2[1] + p3[1]) / 8]
  if (a.col === b.col) {
    const dr = Math.abs(a.row - b.row)
    if (dr === 1) {
      const x = a.x + W / 2
      const [y1, y2] = a.row < b.row ? [a.y + H, b.y] : [a.y, b.y + H]
      return { d: `M ${x} ${y1} L ${x} ${y2}`, mx: x, my: (y1 + y2) / 2, side: true }
    }
    const x = a.x, bend = 30 + 16 * dr
    const [mx, my] = mid([x, ay], [x - bend, ay], [x - bend, by], [x, by])
    return { d: `M ${x} ${ay} C ${x - bend} ${ay}, ${x - bend} ${by}, ${x} ${by}`, mx, my }
  }
  const [s, t] = a.x < b.x ? [a, b] : [b, a]
  const sx = s.x + W, tx = t.x, sy = s === a ? ay : by, ty = s === a ? by : ay
  if (Math.abs(a.col - b.col) > 1) {
    // Pula uma faixa: passa pelo vão entre as linhas, sem atravessar os nós do meio.
    const gy = sy === ty ? sy + H / 2 + GAP_Y / 2 : Math.min(sy, ty) + H / 2 + GAP_Y / 2
    const [mx, my] = mid([sx, sy], [sx + 90, gy], [tx - 90, gy], [tx, ty])
    return { d: `M ${sx} ${sy} C ${sx + 90} ${gy}, ${tx - 90} ${gy}, ${tx} ${ty}`, mx, my }
  }
  const dx = (tx - sx) * 0.5
  const [mx, my] = mid([sx, sy], [sx + dx, sy], [tx - dx, ty], [tx, ty])
  return { d: `M ${sx} ${sy} C ${sx + dx} ${sy}, ${tx - dx} ${ty}, ${tx} ${ty}`, mx, my }
}

const cut = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + '…' : s)

// Estilo embutido no SVG, para o arquivo exportado ficar igual ao da tela.
const SVG_STYLE = `
.ln-bg{fill:#F3F5F8;stroke:#E3E7ED}.ln-title{font:700 12px 'DM Sans',sans-serif;fill:#5B6B7C;letter-spacing:.06em;text-transform:uppercase}
.nd rect{fill:#fff;stroke:#CBD3DD;stroke-width:1.2}.nd .nm{font:700 13px 'DM Sans',sans-serif;fill:#1F2A44}.nd .dt{font:400 11px 'DM Sans',sans-serif;fill:#5B6B7C}
.nd .ic{color:#3B5BDB}.nd.f2 rect{stroke-dasharray:5 4;fill:#FAFBFC}.nd.f2 .nm{fill:#6B7A8C}
.nd.on rect{stroke:#3B5BDB;stroke-width:2.2;fill:#EEF2FF}.nd.sel rect{stroke:#F59E0B;stroke-width:2.4}
.nd.dim{opacity:.28}.eg{fill:none;stroke-width:1.7}.eg.leitura{stroke:#3B82F6}.eg.correcao{stroke:#F97316}.eg.dash{stroke-dasharray:6 5}
.eg.dim{opacity:.12}.eg.on{stroke-width:3}.lbl rect{fill:#fff;opacity:.92}.lbl text{font:500 10.5px 'DM Sans',sans-serif;fill:#334155}
.lbl.dim{opacity:0}.lbl.leitura text{fill:#1D4ED8}.lbl.correcao text{fill:#C2410C}`

export default function Architecture({ cfg, scan, goAudit, orgName }: { cfg: AppConfig; scan: Scan | null; goAudit: () => void; orgName: string }) {
  const { t, tx, lang } = useI18n()
  const c = cfg.config
  const svgRef = useRef<SVGSVGElement>(null)
  const tela = useTelaCheia<HTMLElement>()
  const { placed, width, height } = useMemo(layout, [])
  const byId = useMemo(() => Object.fromEntries(placed.map((p) => [p.id, p])), [placed])
  const [trail, setTrail] = useState(A.trilhas[2].id)
  const [idx, setIdx] = useState(-1)
  const [sel, setSel] = useState<string | null>(null)
  const steps = A.trilhas.find((x) => x.id === trail)!.passos.map((id) => A.passos.find((p) => p.id === id)!)
  const step = idx >= 0 ? steps[idx] : null

  const ma = c.modo_automatico
  const autoOn = ma.global === 'ligado'
  const vars: Record<string, string | number> = {
    organizacao: orgName || (lang === 'pt-BR' ? 'sua empresa' : 'your company'),
    workspace_hub: (c.workspace_hub || '').replace(/^https?:\/\//, ''), grupo_usuarios: c.grupos.usuarios,
    grupo_aprovadores: c.grupos.aprovadores, regiao: c.regiao || '—', n_workspaces: scan?.filtro?.total ?? scan?.workspaces.length ?? '—',
    warehouse: c.warehouse_id || '—', endpoint_llm: c.llm_endpoint || '—', schema_app: c.schema_app,
    sp_leitor: cfg.status.sp_leitor, sp_executor: cfg.status.sp_executor || c.executor.nome,
    workspaces_executor: c.executor.workspaces.map((w) => w.replace(/^https?:\/\//, '')).join(', ') || '—',
    versao: cfg.versao, modo: t(`modo_app.${c.modo}`),
    modo_automatico: autoOn ? `${t('arq.on')} (${Object.values(ma.por_acao).filter((v) => v === 'ligado').length}/${Object.keys(ma.por_acao).length})` : t('arq.off'),
    escopos: cfg.status.escopos.join(', '),
  }
  const T = (v: L10n | undefined) => fill(tx(v), vars)

  const activeNodes = new Set(step?.nos ?? [])
  const activeEdges = new Set(step?.ligacoes ?? [])
  const selNode = sel ? byId[sel] : null

  function exportSvg(png: boolean) {
    const el = svgRef.current
    if (!el) return
    const xml = new XMLSerializer().serializeToString(el)
    const blob = new Blob([xml], { type: 'image/svg+xml' })
    const url = URL.createObjectURL(blob)
    const save = (href: string, ext: string) => {
      const a = document.createElement('a'); a.href = href; a.download = `lakehouse-efficiency-studio-arquitetura.${ext}`; a.click()
    }
    if (!png) return save(url, 'svg')
    const img = new window.Image()
    img.onload = () => {
      const cv = document.createElement('canvas'); cv.width = width * 2; cv.height = height * 2
      const ctx = cv.getContext('2d')!
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, cv.width, cv.height); ctx.scale(2, 2); ctx.drawImage(img, 0, 0)
      save(cv.toDataURL('image/png'), 'png')
    }
    img.src = url
  }

  return (
    <div className="arch" id="arch">
      <section className="arch-intro">
        <h2>{T(A.titulo)}</h2>
        {A.introducao.map((p, i) => <p key={i}>{T(p)}</p>)}
      </section>

      <section className="card arch-diagram" ref={tela.ref}>
        <div className="arch-bar">
          <div className="trails" role="group">
            {A.trilhas.map((tr) => (
              <button key={tr.id} className={trail === tr.id ? 'on' : ''} data-trail={tr.id}
                onClick={() => { setTrail(tr.id); setIdx(0) }}>{T(tr.nome)}</button>
            ))}
          </div>
          <div className="stepper">
            <button className="btn btn-ghost sm" id="step-prev" disabled={idx < 0} onClick={() => setIdx(idx - 1)}><ChevronLeft size={14} /> {t('arq.prev')}</button>
            <div className="dots">
              <button className={idx === -1 ? 'on' : ''} onClick={() => setIdx(-1)} title={t('arq.overview')}>·</button>
              {steps.map((s, i) => <button key={s.id} className={i === idx ? 'on' : ''} onClick={() => setIdx(i)}>{i + 1}</button>)}
            </div>
            <button className="btn btn-ghost sm" id="step-next" disabled={idx >= steps.length - 1} onClick={() => setIdx(idx + 1)}>{t('arq.next')} <ChevronRight size={14} /></button>
          </div>
          <div className="exports">
            <BotaoTelaCheia ativa={tela.ativa} alternar={tela.alternar} className="btn btn-ghost sm" id="arch-tela-cheia" />
            <button className="btn btn-ghost sm" onClick={() => exportSvg(false)}><Download size={13} /> SVG</button>
            <button className="btn btn-ghost sm" onClick={() => exportSvg(true)}><Image size={13} /> PNG</button>
          </div>
        </div>
        <div className={`step-text ${step ? '' : 'overview'}`} id="step-text">
          {step ? <><b>{idx + 1}. {T(step.titulo)}</b><p>{T(step.texto)}</p></> : <p>{t('arq.overview_hint')}</p>}
        </div>
        <div className="arch-body">
          <div className="arch-scroll">
            <svg ref={svgRef} xmlns="http://www.w3.org/2000/svg" width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="arch-svg">
              <style>{SVG_STYLE}</style>
              <defs>
                {(['leitura', 'correcao'] as const).map((m) => (
                  <marker key={m} id={`arr-${m}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill={m === 'leitura' ? '#3B82F6' : '#F97316'} />
                  </marker>
                ))}
              </defs>
              {A.faixas.map((f, i) => (
                <g key={f.id}>
                  <rect x={PAD + i * COL_W - 14} y={8} width={W + 28} height={height - 14} rx={16} className="ln-bg" />
                  <text x={PAD + i * COL_W} y={36} className="ln-title">{T(f.nome)}</text>
                </g>
              ))}
              {A.ligacoes.map((e) => {
                const a = byId[e.de], b = byId[e.para]
                const p = edgePath(a, b)
                const on = activeEdges.has(e.id)
                const dim = step ? !on : sel ? !(e.de === sel || e.para === sel) : false
                return (
                  <path key={e.id} d={p.d} className={`eg ${e.modo} ${e.tracejada ? 'dash' : ''} ${on ? 'on' : ''} ${dim ? 'dim' : ''}`}
                    markerEnd={`url(#arr-${e.modo})`} data-edge={e.id}><title>{T(e.rotulo)}</title></path>
                )
              })}
              {placed.map((n) => {
                const Icon = ICONS[n.icone] || Layers
                const on = activeNodes.has(n.id)
                const dim = step ? !on : false
                return (
                  <g key={n.id} transform={`translate(${n.x},${n.y})`} data-node={n.id}
                    className={`nd ${n.fase ? 'f2' : ''} ${on ? 'on' : ''} ${dim ? 'dim' : ''} ${sel === n.id ? 'sel' : ''}`}
                    onClick={() => setSel(sel === n.id ? null : n.id)} style={{ cursor: 'pointer' }}>
                    <rect width={W} height={H} rx={12} />
                    <g className="ic" transform="translate(12,13)"><Icon size={18} color={n.fase ? '#94A3B8' : '#3B5BDB'} /></g>
                    <text x={40} y={27} className="nm">{cut(T(n.nome), 25)}</text>
                    <text x={14} y={50} className="dt">{cut(T(n.detalhe), 36)}</text>
                  </g>
                )
              })}
              {A.ligacoes.map((e) => {
                const p = edgePath(byId[e.de], byId[e.para])
                const on = activeEdges.has(e.id)
                // Rótulos só no passo ativo ou no componente selecionado, para o diagrama não poluir.
                const show = step ? on : sel ? (e.de === sel || e.para === sel) : false
                const label = T(e.rotulo)
                const w = label.length * 5.6 + 10
                const x = p.side ? p.mx + 8 : p.mx - w / 2
                return (
                  <g key={`l-${e.id}`} className={`lbl ${e.modo} ${show ? '' : 'dim'}`} transform={`translate(${x},${p.my - 8})`}>
                    <rect width={w} height={16} rx={5} /><text x={5} y={11.5}>{label}</text>
                  </g>
                )
              })}
            </svg>
          </div>
          {selNode && (
            <aside className="arch-side" id="arch-card">
              <button className="icon-btn" onClick={() => setSel(null)}><X size={16} /></button>
              <div className="side-kind">{T(A.faixas.find((f) => f.id === selNode.faixa)!.nome)}{selNode.fase ? ` · ${t('arq.phase2')}` : ''}</div>
              <h4>{T(selNode.nome)}</h4>
              <p>{T(selNode.o_que_faz)}</p>
              <dl>
                <dt>{t('arq.identity')}</dt><dd>{T(selNode.identidade)}</dd>
                <dt>{t('arq.permissions')}</dt><dd>{T(selNode.permissoes)}</dd>
                <dt>{t('arq.detail')}</dt><dd>{T(selNode.detalhe)}</dd>
              </dl>
            </aside>
          )}
        </div>
        <div className="legend">
          <span><i className="lg leitura" />{t('arq.lg_read')}</span>
          <span><i className="lg correcao" />{t('arq.lg_fix')}</span>
          <span><i className="lg dash" />{t('arq.lg_future')}</span>
          <span className="muted">{t('arq.click_hint')}</span>
        </div>
      </section>

      <section>
        <h3>{T(A.componentes.titulo)}</h3>
        <div className="comp-grid" id="arch-components">
          {A.componentes.nos.map((id) => {
            const n = byId[id]
            const Icon = ICONS[n.icone] || Layers
            return (
              <div key={id} className={`comp ${n.fase ? 'f2' : ''} ${sel === id ? 'sel' : ''}`} onClick={() => setSel(id)}>
                <div className="comp-h"><Icon size={17} /> <b>{T(n.nome)}</b></div>
                <p>{T(n.o_que_faz)}</p>
                <div className="comp-id"><span>{t('arq.identity')}</span> {T(n.identidade)}</div>
              </div>
            )
          })}
        </div>
      </section>

      <section className="card">
        <h3>{T(A.identidades.titulo)}</h3>
        <p>{T(A.identidades.texto)}</p>
        <h3>{T(A.permissoes.titulo)}</h3>
        <table className="tbl perm" id="arch-permissions">
          <thead><tr><th>{t('arq.who')}</th><th>{t('arq.needs')}</th></tr></thead>
          <tbody>{A.permissoes.linhas.map((l, i) => <tr key={i}><td><b>{T(l.quem)}</b></td><td>{T(l.precisa)}</td></tr>)}</tbody>
        </table>
      </section>

      <section className="grid-2 changes-cols" id="arch-changes">
        <div className="card can">
          <h3>{T(A.altera.titulo)}</h3>
          <ul>
            {A.altera.itens.map((it, i) => {
              const st = it.acao ? (autoOn && ma.por_acao[it.acao] === 'ligado' ? 'on' : 'off') : 'f2'
              return <li key={i}><span>{T(it)}</span>
                <span className={`pill ${st === 'on' ? 'ok' : st === 'off' ? 'off' : ''}`}>{st === 'on' ? t('arq.on') : st === 'off' ? t('arq.off') : t('arq.phase2')}</span></li>
            })}
          </ul>
          <p className="muted small">{T(A.altera.rodape)}</p>
        </div>
        <div className="card never">
          <h3>{T(A.nunca.titulo)}</h3>
          <ul>{A.nunca.itens.map((it, i) => <li key={i}><X size={14} /> {T(it)}</li>)}</ul>
        </div>
      </section>

      <section>
        <h3>{T(A.seguranca.titulo)}</h3>
        <div className="sec-grid" id="arch-security">
          {A.seguranca.itens.map((s, i) => {
            const Icon = ICONS[s.icone] || ShieldCheck
            return <div key={i} className="sec-item"><Icon size={20} /><b>{T(s.titulo)}</b><p>{T(s.texto)}</p></div>
          })}
        </div>
      </section>

      <section className="card status-live" id="arch-status">
        <h3>{T(A.status.titulo)}</h3>
        <div className="status-grid">
          {A.status.campos.map((f) => (
            <div key={f.chave}><span>{T(f)}</span><b>{String(vars[f.chave] ?? '—')}</b></div>
          ))}
        </div>
        <h4>{t('arq.last_actions')}</h4>
        {cfg.status.ultimas_acoes.length === 0 ? <p className="muted small">{t('arq.no_actions')}</p> : (
          <ul className="hist">
            {cfg.status.ultimas_acoes.map((a, i) => (
              <li key={i}><span className={`ev-tag e-${a.evento}`}>{t(`evt.${a.evento}`)}</span><span>{new Date(a.ts).toLocaleString()}</span>
                <span>{a.pessoa}</span><code>{a.change_id}</code></li>
            ))}
          </ul>
        )}
        <button className="btn btn-ghost sm" onClick={goAudit}>{t('arq.go_audit')}</button>
      </section>
    </div>
  )
}
