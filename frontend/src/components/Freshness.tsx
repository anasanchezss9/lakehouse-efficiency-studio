import {
  AlertTriangle, BarChart3, Bot, Database, Download, ExternalLink, FileCode2, Gauge, Layers, Maximize2, Minus, Plus, Radio, Search,
  Settings2, Sparkles, Table2, User, Workflow, X,
} from 'lucide-react'
import { KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { L10n, PublicConfig, Scan, api } from '../api'
import { qsFiltro } from '../filtro'
import { useI18n } from '../i18n'
import { BotaoTelaCheia, useTelaCheia } from './TelaCheia'
import {
  CAMADAS, COL_W, FAresta, FNo, MNo, NH, NW, PAD, Posto, TOPO, ajuste, barrasHoras, caminhoAresta, condensar, corte, fmtCad,
  fmtIntervalo, layout, nomeCurto, vizinhanca,
} from '../tempestividade'

interface Binding { id: string; nome: string; subtipo: string; consumida_min: number | null; p90_min: number | null; horas: Record<string, number> }
export interface Fluxo {
  chave: string; origem: string; workspace_id: string; workspace_nome: string; produtor_tipo: string; produtor_id: string; produtor_nome: string
  cad_atual_min: number | null; continuo: boolean; necessaria_min: number | null; sugestao_min: number | null; status: string; raiz: string
  economia_mensal: number; economia_cascata?: number; base_mensal: number; confianca: string; finding_id: string | null; parcial: boolean
  truncado: boolean; esporadico: boolean; ramos_sem_consumidor: number; binding: Binding | null; caminho: string[]; caminho_nomes: string[]
  explicacao: L10n; tabelas: number; consumidores: number; nos_no_fluxo?: number; automatico?: boolean
}
interface StatusC45 { origem: string | null; status: string; erro: string; parcial: string[]; seg: number | null }
interface Lista {
  scan_id: string; fonte: string; moeda: string; fuso_horario: string; truncado: Record<string, boolean>; fluxos: Fluxo[]; limiares: Record<string, any>
  c45?: StatusC45[]
  dags?: Record<string, { produtores: number; execucoes_media: number | null } | null>; orquestrador?: string
}
interface Grafo extends Fluxo { nos: FNo[]; arestas: FAresta[]; fuso_horario: string; moeda: string }
interface Mapa {
  nos: FNo[]; arestas: FAresta[]; produtores: { chave: string; raiz: string; produtor_nome: string; status: string }[]; fuso_horario: string
  corte?: { fluxos: number; total: number } | null
}

type Filtro = 'oportunidade' | 'limitado' | 'todos'
type Vista = 'produtor' | 'mapa'

const ICONE: Record<string, any> = {
  JOB: Workflow, PIPELINE: Layers, TABELA: Table2, MV: Gauge, ST: Radio, DASHBOARD: BarChart3, GENIE: Sparkles, QUERY: Search,
  NOTEBOOK: FileCode2, USUARIO: User, BI_EXTERNO: BarChart3, ALERTA: AlertTriangle, APP: Bot,
}

export function motivoVazio(c45: StatusC45[] | undefined, t: (k: string, p?: Record<string, any>) => string): string {
  if (!c45 || !c45.length) return t('fr.empty')
  const falha = c45.find((s) => s.status === 'erro' || s.status === 'sem_acesso')
  if (falha) return t(falha.status === 'sem_acesso' ? 'fr.empty_no_access' : 'fr.empty_error', { erro: falha.erro || '—' })
  if (c45.every((s) => s.status === 'desligado')) return t('fr.empty_off')
  return t('fr.empty_no_flows')
}

export default function Freshness({ scan, cfg, fonte, recorte, extraQs = '', onOpen, foco = null }: {
  scan: Scan; cfg: PublicConfig; fonte: string; recorte: string; extraQs?: string; onOpen: (id: string) => void
  foco?: string | null
}) {
  const { t, money, lang } = useI18n()
  const [lista, setLista] = useState<Lista | null>(null)
  const [erro, setErro] = useState('')
  const [ws, setWs] = useState('')
  const [conf, setConf] = useState('')
  const [filtro, setFiltro] = useState<Filtro>('todos')
  const [sel, setSel] = useState<string | null>(null)
  const [grafo, setGrafo] = useState<Grafo | null>(null)
  const [vista, setVista] = useState<Vista>('produtor')
  const [mapa, setMapa] = useState<Mapa | null>(null)
  const [mapaWs, setMapaWs] = useState('')
  const [busca, setBusca] = useState('')
  const [focoAusente, setFocoAusente] = useState(false)
  const tela = useTelaCheia<HTMLElement>()

  useEffect(() => {
    setLista(null); setErro(''); setSel(null); setGrafo(null); setMapa(null)
    api<Lista>(`/api/tempestividade?fonte=${fonte}${qsFiltro(recorte)}${extraQs}`).then((l) => {
      if (l.fonte !== fonte) return
      setLista(l)
      const ordem = [...l.fluxos].sort((a, b) => b.economia_mensal - a.economia_mensal)
      // Vindo de um achado (ex.: C08 "ver na tempestividade"): abre o fluxo do produtor da tabela.
      const alvo = foco ? l.fluxos.find((f) => f.chave === foco) : undefined
      setFocoAusente(!!foco && !alvo)
      const primeiro = alvo || ordem.find((f) => f.status === 'oportunidade' && f.confianca !== 'baixa') || ordem[0]
      if (primeiro) { setSel(primeiro.chave); setMapaWs(primeiro.workspace_id) }
    }).catch((e) => setErro(e.message))
  }, [fonte, recorte, scan.scan_id, foco])

  useEffect(() => {
    if (!sel) return
    api<Grafo>(`/api/tempestividade/${sel}?fonte=${fonte}${qsFiltro(recorte)}${extraQs}`).then((g) => setGrafo(g)).catch((e) => setErro(e.message))
  }, [sel, fonte, recorte, extraQs])

  useEffect(() => {
    if (vista !== 'mapa') return
    setMapa(null)
    api<Mapa>(`/api/tempestividade/mapa?fonte=${fonte}&workspace=${mapaWs}${qsFiltro(recorte)}${extraQs}`).then(setMapa).catch((e) => setErro(e.message))
  }, [vista, mapaWs, fonte, recorte, scan.scan_id])

  const todos = lista?.fluxos || []
  const wss = useMemo(() => [...new Map(todos.map((f) => [f.workspace_id, f.workspace_nome])).entries()].sort((a, b) => a[1].localeCompare(b[1])), [todos])
  const linhas = useMemo(() => todos
    .filter((f) => (!ws || f.workspace_id === ws) && (!conf || f.confianca === conf)
      && (filtro === 'todos' || (filtro === 'oportunidade' ? f.status === 'oportunidade' : f.status === 'limitado')))
    .sort((a, b) => b.economia_mensal - a.economia_mensal || a.produtor_nome.localeCompare(b.produtor_nome)), [todos, ws, conf, filtro])
  const n = (s: string) => todos.filter((f) => f.status === s).length
  const econ = todos.filter((f) => f.status === 'oportunidade').reduce((s, f) => s + (f.economia_cascata ?? f.economia_mensal), 0)
  const th = lista?.limiares || {}
  const atual = todos.find((f) => f.chave === sel)
  const escolher = (f: Fluxo) => { setSel(f.chave); if (vista === 'mapa') setMapaWs(f.workspace_id) }

  return (
    <div className="freshness" id="freshness">
      <section className="fr-top">
        <div className="fr-top-txt">
          <h2>{t('fr.title')}</h2>
          <p>{t('fr.intro_short')}</p>
          <details id="fr-metodo">
            <summary>{t('fr.method_title')}</summary>
            <ol className="small">
              <li>{t('fr.method_1')}</li>
              <li>{t('fr.method_2', { s: th.sessao_min ?? 3, n: th.leituras_min ?? 5, f: th.fator_necessidade ?? 1 })}</li>
              <li>{t('fr.method_3')}</li>
              <li>{t('fr.method_4', { c: (th.cadencias_min || []).map((m: number) => fmtCad(m, lang)).join(', ') })}</li>
              <li>{t('fr.method_5')}</li>
            </ol>
          </details>
        </div>
        {lista && todos.length > 0 && (
          <div className="fr-kpis" id="fr-kpis">
            <span className="k opp" title={t('fr.k_opp_tip')}><b>{n('oportunidade')}</b>{t('fr.k_opp')}
              <small>{money(econ, cfg.moeda)} {t('fd.per_month')} {t('fr.k_opp_net')}</small></span>
            <span className="k lim"><b>{n('limitado')}</b>{t('fr.k_lim')}<small>{t('fr.k_lim_sub')}</small></span>
            <span className="k sem"><b>{n('sem_consumidor')}</b>{t('fr.k_sem')}<small>{t('fr.k_sem_sub')}</small></span>
            <a className="btn btn-ghost sm" id="fr-csv" title={t('fr.csv_tip')}
              href={`/api/export/tempestividade.csv?fonte=${fonte}&lang=${lang}${qsFiltro(recorte)}${extraQs}`}><Download size={14} /> CSV</a>
          </div>
        )}
      </section>

      {erro && <div className="err">{erro}</div>}
      {!lista && !erro && <div className="muted pad">{t('fr.loading')}</div>}
      {lista && !todos.length && <div className="empty" id="fr-vazio"><p>{motivoVazio(lista.c45, t)}</p></div>}
      {lista && Object.values(lista.truncado || {}).some(Boolean) && <div className="cost-aviso"><AlertTriangle size={15} /> {t('fr.truncated')}</div>}
      {lista && focoAusente && <div className="cost-aviso" id="fr-foco-ausente"><AlertTriangle size={15} /> {t('fr.foco_ausente')}</div>}
      {lista && Object.values(lista.dags || {}).map((d, i) => d && d.produtores > 0 && (d.execucoes_media ?? 0) < 2 && (
        <div className="cost-aviso" key={`dag-${i}`} id="fr-dags-sem-agrupar"><AlertTriangle size={15} /> {t('fr.dags_sem_agrupar', { n: d.produtores, orq: lista.orquestrador || 'orquestrador externo' })}</div>
      ))}

      {lista && todos.length > 0 && (
        <div className="fr-grid">
          <aside className="fr-lista" id="fr-lista" aria-label={t('fr.list_label')}>
            <div className="fr-filtros">
              <div className="subtabs" id="fr-filtro">
                {(['todos', 'oportunidade', 'limitado'] as Filtro[]).map((f) => (
                  <button key={f} className={filtro === f ? 'on' : ''} data-filtro={f} onClick={() => setFiltro(f)}>{t(`fr.f_${f}`)}</button>
                ))}
              </div>
              <div className="fr-sel">
                <select value={ws} onChange={(e) => setWs(e.target.value)} id="fr-ws" aria-label={t('f.all_ws')}>
                  <option value="">{t('f.all_ws')}</option>{wss.map(([id, nome]) => <option key={id} value={id}>{nome}</option>)}
                </select>
                <select value={conf} onChange={(e) => setConf(e.target.value)} id="fr-conf" aria-label={t('fr.all_conf')}>
                  <option value="">{t('fr.all_conf')}</option>{['alta', 'media', 'baixa'].map((c) => <option key={c} value={c}>{t(`conf.${c}`)}</option>)}
                </select>
              </div>
            </div>
            <ul className="fr-itens" role="listbox" aria-label={t('fr.producer')}>
              {linhas.map((f) => (
                <li key={f.chave}>
                  <button className={`fr-item ${sel === f.chave ? 'sel' : ''}`} data-chave={f.chave} data-status={f.status} role="option"
                    aria-selected={sel === f.chave} onClick={() => escolher(f)}>
                    <span className="fr-item-l1"><span className="pill">{f.produtor_tipo}</span><b title={f.produtor_nome}>{f.produtor_nome}</b></span>
                    <span className="fr-item-l2">
                      <span>{fmtCad(f.cad_atual_min, lang, f.continuo)} → {f.sugestao_min ? fmtCad(f.sugestao_min, lang) : t(`fr.st.${f.status}`)}</span>
                      <span className={`fr-st st-${f.status}`}>{t(`fr.st.${f.status}`)}</span>
                      {f.economia_mensal > 0 && <b className="fr-eco">{money(f.economia_mensal, cfg.moeda)}</b>}
                    </span>
                    <span className="fr-item-l3"><span className={`conf conf-${f.confianca}`}>{t(`conf.${f.confianca}`)}</span>
                      {f.binding && <span className="muted"> · {t(`fr.sub.${f.binding.subtipo}`)} {corte(f.binding.nome, 26)}</span>}
                      <span className="muted"> · {f.workspace_nome}</span></span>
                  </button>
                </li>
              ))}
              {!linhas.length && <li className="muted pad">{t('fr.none_filter')}</li>}
            </ul>
          </aside>

          <section className="fr-painel card" ref={tela.ref} id="fr-detalhe" data-chave={sel || ''} data-vista={vista}>
            <div className="fr-painel-bar">
              <div className="subtabs" id="fr-vista" role="tablist">
                {(['produtor', 'mapa'] as Vista[]).map((v) => (
                  <button key={v} role="tab" aria-selected={vista === v} className={vista === v ? 'on' : ''} data-vista={v}
                    onClick={() => { setVista(v); if (v === 'mapa' && atual) setMapaWs(atual.workspace_id) }}>{t(`fr.v_${v}`)}</button>
                ))}
              </div>
              {vista === 'mapa' && (
                <div className="fr-sel">
                  <select value={mapaWs} onChange={(e) => setMapaWs(e.target.value)} id="fr-mapa-ws" aria-label={t('f.all_ws')}>
                    <option value="">{t('f.all_ws')}</option>{wss.map(([id, nome]) => <option key={id} value={id}>{nome}</option>)}
                  </select>
                  <input id="fr-busca" value={busca} onChange={(e) => setBusca(e.target.value)} placeholder={t('fr.search')} aria-label={t('fr.search')} />
                </div>
              )}
            </div>
            {vista === 'produtor' && grafo && grafo.chave === sel && <CabecalhoFluxo g={grafo} onOpen={onOpen} />}
            {vista === 'produtor' && (grafo && grafo.chave === sel
              ? <MapaLinhagem key={grafo.chave} nos={grafo.nos} arestas={grafo.arestas} caminho={grafo.caminho} fuso={grafo.fuso_horario} tela={tela} />
              : <div className="muted pad fr-carregando">{t('fr.loading_graph')}</div>)}
            {vista === 'mapa' && mapa?.corte && (
              <div className="cost-aviso" id="fr-mapa-corte"><AlertTriangle size={15} /> {t('fr.map_cut', { n: mapa.corte.fluxos, total: mapa.corte.total })}</div>
            )}
            {vista === 'mapa' && (mapa
              ? <MapaLinhagem key={`mapa-${mapaWs}`} nos={mapa.nos} arestas={mapa.arestas} caminho={[]} fuso={mapa.fuso_horario} tela={tela}
                  realce={atual ? atual.raiz : undefined} busca={busca} completo />
              : <div className="muted pad fr-carregando">{t('fr.loading_graph')}</div>)}
          </section>
        </div>
      )}
    </div>
  )
}

function CabecalhoFluxo({ g, onOpen }: { g: Grafo; onOpen: (id: string) => void }) {
  const { t, tx, money, lang } = useI18n()
  return (
    <div className="fr-head">
      <div className="fr-head-l">
        <h3><span className="pill">{g.produtor_tipo}</span> {g.produtor_nome} <span className={`fr-st st-${g.status}`}>{t(`fr.st.${g.status}`)}</span>
          <small className="muted"> · {g.workspace_nome}</small></h3>
        <p className={`fr-explica st-${g.status}`} id="fr-explicacao">{tx(g.explicacao)}</p>
      </div>
      <div className="fr-acoes">
        <div className="fr-cads">
          <span><small>{t('fr.current')}</small><b>{fmtCad(g.cad_atual_min, lang, g.continuo)}</b></span>
          <span><small>{t('fr.needed')}</small><b>{fmtCad(g.necessaria_min, lang)}</b></span>
          <span><small>{t('fr.suggested')}</small><b>{g.sugestao_min ? fmtCad(g.sugestao_min, lang) : '—'}</b></span>
          {g.economia_mensal > 0 && <span><small>{t('f.savings')}</small><b>{money(g.economia_mensal, g.moeda)}</b></span>}
        </div>
        {g.finding_id && <button className="btn btn-brand sm" id="fr-abrir-achado" onClick={() => onOpen(g.finding_id!)}>
          <ExternalLink size={14} /> {t(g.automatico ? 'fr.open_fix' : 'fr.open_finding')}</button>}
      </div>
    </div>
  )
}

interface Vista2 { k: number; x: number; y: number }

function MapaLinhagem({ nos, arestas, caminho, fuso, realce, busca = '', completo = false, tela }: {
  nos: FNo[]; arestas: FAresta[]; caminho: string[]; fuso: string; realce?: string; busca?: string; completo?: boolean
  tela?: { ativa: boolean; alternar: () => void }
}) {
  const { t } = useI18n()
  const m = useMemo(() => condensar(nos, arestas, caminho), [nos, arestas, caminho])
  // Mapa completo e fluxos densos (coluna com muitos nós): encaixa pela largura, alinha ao topo e rola na vertical.
  const denso = completo || CAMADAS.some((c) => m.nos.filter((n) => n.camada === c).length > 7)
  const { postos, colunas, largura, altura } = useMemo(() => layout(m.nos, m.arestas, denso ? 'topo' : 'centro'), [m, denso])
  const porId = useMemo(() => Object.fromEntries(postos.map((p) => [p.id, p])), [postos])
  const [hover, setHover] = useState<string | null>(null)
  const [sel, setSel] = useState<string | null>(null)
  const caixa = useRef<HTMLDivElement>(null)
  const [vis, setVis] = useState<Vista2>({ k: 1, x: 0, y: 0 })
  const arrasto = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null)

  const encaixar = () => {
    const el = caixa.current
    if (!el) return
    const k = denso ? Math.max(0.5, Math.min(1, (el.clientWidth - 8) / largura)) : ajuste(largura, altura, el.clientWidth - 8, el.clientHeight - 8)
    setVis({ k, x: Math.max(4, (el.clientWidth - largura * k) / 2), y: 4 })
  }
  useEffect(encaixar, [largura, altura, denso])
  // Entrar e sair da tela cheia (ou redimensionar a janela) muda a área: o zoom se reajusta.
  const encaixarRef = useRef(encaixar)
  encaixarRef.current = encaixar
  useEffect(() => {
    const el = caixa.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let ult = `${el.clientWidth}x${el.clientHeight}`
    const ro = new ResizeObserver(() => {
      const k = `${el.clientWidth}x${el.clientHeight}`
      if (k !== ult) { ult = k; encaixarRef.current() }
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  useEffect(() => {
    const el = caixa.current
    if (!el) return
    const roda = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) {
        if (!denso) return
        e.preventDefault()
        setVis((v) => ({ ...v, x: v.x - e.deltaX, y: Math.min(4, v.y - e.deltaY) }))
        return
      }
      e.preventDefault()
      const r = el.getBoundingClientRect()
      const px = e.clientX - r.left, py = e.clientY - r.top
      setVis((v) => {
        const k = Math.max(0.25, Math.min(2.2, v.k * (e.deltaY < 0 ? 1.12 : 1 / 1.12)))
        return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k }
      })
    }
    el.addEventListener('wheel', roda, { passive: false })
    return () => el.removeEventListener('wheel', roda)
  }, [denso])
  const zoom = (f: number) => setVis((v) => {
    const el = caixa.current
    const cx = (el?.clientWidth || 800) / 2, cy = (el?.clientHeight || 500) / 2
    const k = Math.max(0.25, Math.min(2.2, v.k * f))
    return { k, x: cx - ((cx - v.x) * k) / v.k, y: cy - ((cy - v.y) * k) / v.k }
  })

  const foco = hover ?? sel
  const realceIds = useMemo(() => {
    const q = busca.trim().toLowerCase()
    const base = q ? postos.filter((p) => p.nome.toLowerCase().includes(q)).map((p) => p.id)
      : realce ? postos.filter((p) => p.escritores.some((e) => e.id === realce)).map((p) => p.id) : []
    if (!base.length) return null
    const s = new Set<string>()
    base.forEach((id) => vizinhanca(id, m.arestas).forEach((x) => s.add(x)))
    return s
  }, [busca, realce, postos, m.arestas])
  // Busca: leva a vista até o primeiro resultado (o mapa completo é mais alto que a área visível).
  useEffect(() => {
    const q = busca.trim().toLowerCase()
    const el = caixa.current
    const alvo = q ? postos.find((p) => p.nome.toLowerCase().includes(q)) : null
    if (!alvo || !el) return
    setVis((v) => ({ ...v, y: Math.min(4, el.clientHeight / 3 - (alvo.y + NH / 2) * v.k) }))
  }, [busca, postos])
  const ligados = useMemo(() => {
    if (!foco) return realceIds
    const s = vizinhanca(foco, m.arestas)
    if (porId[foco]?.caminho) postos.filter((p) => p.caminho).forEach((p) => s.add(p.id))
    return s
  }, [foco, m.arestas, realceIds, porId, postos])
  const cartao = sel ? porId[sel] : null
  const binding = postos.find((p) => p.binding)
  const titulo = (c: (typeof colunas)[number]) => {
    const base = t(`fr.layer.${c.camada}`)
    const extra = c.schemas.filter((x) => !base.toLowerCase().includes(x.toLowerCase()))
    return base + (c.camada !== 'consumidor' && extra.length && extra.length <= 2 ? ` · ${extra.join(', ')}` : '')
  }
  const tecla = (e: KeyboardEvent, id: string) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSel(sel === id ? null : id) }
    if (e.key === 'Escape') { setSel(null); setHover(null) }
  }

  return (
    <div className="fr-mapa">
      <div className="fr-corpo">
        <div className={`map-scroll fr-scroll ${completo ? 'completo' : ''}`} ref={caixa} id="fr-scroll"
          onPointerDown={(e) => { if ((e.target as Element).closest('.fnode')) return; arrasto.current = { x: e.clientX, y: e.clientY, vx: vis.x, vy: vis.y }; (e.target as Element).setPointerCapture?.(e.pointerId) }}
          onPointerMove={(e) => { const a = arrasto.current; if (a) setVis((v) => ({ ...v, x: a.vx + e.clientX - a.x, y: a.vy + e.clientY - a.y })) }}
          onPointerUp={() => { arrasto.current = null }} onPointerLeave={() => { arrasto.current = null; setHover(null) }}>
          <svg className="map-svg fr-svg" id="fr-svg" width="100%" height="100%" role="img" aria-label={t('fr.map_label')}>
            <defs>
              {(['opp', 'lim', 'cam', 'ok'] as const).map((e) => (
                <marker key={e} id={`fr-arr-${e}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" className={`fr-arr-${e}`} /></marker>
              ))}
            </defs>
            <g transform={`translate(${vis.x},${vis.y}) scale(${vis.k})`}>
              {colunas.map((c, i) => (
                <g key={c.camada} data-camada={c.camada}>
                  <rect x={PAD + i * COL_W - 10} y={10} width={NW + 20} height={altura - 20} rx={14} className="col-bg" />
                  <text x={PAD + i * COL_W} y={TOPO - 10} className="col-title">{corte(titulo(c), 34)}</text>
                </g>
              ))}
              {m.arestas.map((e, i) => {
                const a = porId[e.de], b = porId[e.para]
                if (!a || !b) return null
                const dim = ligados && !(ligados.has(e.de) && ligados.has(e.para))
                return (
                  <path key={`${e.de}>${e.para}`} d={caminhoAresta(a, b)} className={`fedge e-${e.estado} ${dim ? 'dim' : ''}`}
                    markerEnd={`url(#fr-arr-${e.estado})`} data-estado={e.estado} style={{ animationDelay: `${Math.min(i, 40) * 40}ms` }}>
                    <title>{`${a.nome} → ${b.nome}${e.via.length ? ` (${e.via.join(', ')})` : ''}`}</title>
                  </path>
                )
              })}
              {postos.map((p, i) => (
                <Cartao key={p.id} p={p} dim={!!ligados && !ligados.has(p.id)} sel={sel === p.id} atraso={Math.min(i, 60) * 30}
                  onEnter={() => setHover(p.id)} onLeave={() => setHover(null)} onClick={() => setSel(sel === p.id ? null : p.id)}
                  onKey={(e) => tecla(e, p.id)} />
              ))}
            </g>
          </svg>
          <div className="fr-zoom" role="group" aria-label="zoom">
            <button className="icon-btn" onClick={() => zoom(1.2)} title={t('fr.zoom_in')} aria-label={t('fr.zoom_in')}><Plus size={15} /></button>
            <button className="icon-btn" onClick={() => zoom(1 / 1.2)} title={t('fr.zoom_out')} aria-label={t('fr.zoom_out')}><Minus size={15} /></button>
            <button className="icon-btn" onClick={encaixar} title={t('fr.fit')} aria-label={t('fr.fit')}><Maximize2 size={15} /></button>
            {tela && <BotaoTelaCheia ativa={tela.ativa} alternar={tela.alternar} id="fr-tela-cheia" />}
          </div>
        </div>
        {cartao && <Detalhe p={cartao} fuso={fuso}
          lado={cartao.x * vis.k + vis.x > (caixa.current?.clientWidth || 0) / 2 ? 'esq' : 'dir'} onClose={() => { setSel(null); setHover(null) }} />}
      </div>
      <div className="legend" id="fr-legenda">
        <span><i className="lg fr-e-opp" />{t('fr.lg_opp')}</span>
        <span><i className="lg fr-e-lim" />{t('fr.lg_lim')}</span>
        <span><i className="lg fr-e-cam" />{t('fr.lg_path')}</span>
        <span><i className="lg fr-e-ok" />{t('fr.lg_ok_sem')}</span>
        <span><i className="fr-lg binding" />{t('fr.lg_binding')}</span>
        <span className="muted">{denso ? t('fr.hint_map', { n: postos.length }) : binding ? t('fr.hint_binding', { n: binding.nome }) : t('fr.hint')}</span>
      </div>
    </div>
  )
}

function Cartao({ p, dim, sel, atraso, onEnter, onLeave, onClick, onKey }: {
  p: Posto; dim: boolean; sel: boolean; atraso: number; onEnter: () => void; onLeave: () => void; onClick: () => void; onKey: (e: KeyboardEvent) => void
}) {
  const { t, lang } = useI18n()
  const Icone = ICONE[p.icone] || Database
  const n = p.no
  const w = p.escritores[0]
  return (
    <g transform={`translate(${p.x},${p.y})`} className={`node fnode k-${p.kind} st-${p.status} ${p.binding ? 'binding' : ''} ${p.raiz ? 'raiz' : ''} ${p.caminho ? 'cam' : ''} ${dim ? 'dim' : ''} ${sel ? 'sel' : ''}`}
      data-node={p.id} data-status={p.status} data-binding={p.binding ? '1' : undefined} tabIndex={0} role="button"
      aria-label={`${t(p.kind === 'tabela' ? 'fr.sub.TABELA' : `fr.sub.${n.subtipo}`)} ${p.nome}: ${t(`fr.st.${p.status}`)}`}
      onMouseEnter={onEnter} onMouseLeave={onLeave} onFocus={onEnter} onBlur={onLeave} onClick={onClick} onKeyDown={onKey}
      style={{ animationDelay: `${atraso}ms` }}>
      <rect width={NW} height={NH} rx={11} className="node-box" />
      <foreignObject x={10} y={6} width={NW - 18} height={NH - 10}>
        <div className="node-inner fr-inner">
          <div className="node-name"><Icone size={14} /><span>{nomeCurto(p.nome, p.kind)}</span></div>
          {p.kind === 'tabela' ? (
            <>
              <div className="fr-chip-linha">{w
                ? <span className={`fr-chip ${w.raiz ? 'raiz' : ''}`} title={p.escritores.map((e) => e.nome).join(', ')}><Settings2 size={10} />
                    {corte(w.nome, 20)} · {fmtCad(w.cad_atual_min, lang, w.continuo)}{p.escritores.length > 1 ? ` +${p.escritores.length - 1}` : ''}</span>
                : <span className="b-txt">{t('fr.no_writer')}</span>}</div>
              <div className="node-badges">
                <span className="b-txt">{t('fr.n_need', { n: n.necessaria_min != null ? fmtCad(n.necessaria_min, lang) : '—' })}</span>
                <span className={`b fr-b st-${p.status}`}>{t(`fr.st.${p.status}`)}</span>
                {(n.leitores_linhagem ?? 0) > (n.leitores ?? 0) && <span className="b fr-b cortado" title={t('fr.readers_cut', { n: n.leitores ?? 0, total: n.leitores_linhagem ?? 0 })}>
                  {t('fr.chip_cut', { n: (n.leitores_linhagem ?? 0) - (n.leitores ?? 0) })}</span>}
              </div>
            </>
          ) : (
            <>
              <div className="fr-chip-linha"><span className="fr-tipo">{t(`fr.sub.${n.subtipo}`)}</span>
                {n.workspace_externo && <span className="fr-ws-ext" data-ws-ext={n.workspace_id || ''} title={t('fr.ws_ext_tip', { ws: n.workspace_nome || '' })}>
                  {t('fr.ws_ext', { ws: corte(n.workspace_nome || '', 16) })}</span>}</div>
              <div className="node-badges">
                <span className="b-txt">{n.esporadico
                  ? (n.sessoes_binding != null ? t('fr.n_sporadic_n', { n: n.sessoes_binding, d: n.dias_binding ?? 0 }) : t('fr.n_sporadic'))
                  : t('fr.n_reads', { c: fmtIntervalo(n.consumida_min, lang) })}</span>
                {p.binding && <span className="b fr-b binding">{t('fr.chip_binding')}</span>}
              </div>
            </>
          )}
        </div>
      </foreignObject>
    </g>
  )
}

function Detalhe({ p, fuso, lado, onClose }: {
  p: MNo & { col: number }; fuso: string; lado: 'esq' | 'dir'; onClose: () => void
}) {
  const { t, lang } = useI18n()
  const n = p.no
  const quando = (s: string) => {
    try {
      return new Intl.DateTimeFormat(lang, { dateStyle: 'short', timeStyle: 'short', timeZone: fuso || 'UTC' }).format(new Date(s.endsWith('Z') || s.includes('+') ? s : s + 'Z'))
    } catch { return s }
  }
  const barras = barrasHoras(n.horas)
  return (
    <aside className={`map-side fr-card fr-card-${lado}`} id="fr-cartao" data-node={p.id} aria-live="polite">
      <button className="icon-btn" onClick={onClose} aria-label={t('fr.close')}><X size={16} /></button>
      <div className={`side-kind ${p.kind === 'consumidor' ? 'k-genie' : `k-${p.camada}`}`}>
        {p.kind === 'consumidor' ? t(`fr.sub.${n.subtipo}`) : t(`fr.layer.${p.camada}`)}</div>
      <h4>{nomeCurto(p.nome, p.kind)}</h4>
      {p.kind === 'tabela' && <div className="side-schema">{p.nome}</div>}
      <span className={`fr-st st-${p.status}`}>{p.binding ? t('fr.chip_binding') : t(`fr.st.${p.status}`)}</span>
      <dl>
        {p.kind === 'tabela' && <>
          <dt>{t('fr.writers')}</dt>
          <dd><ul className="fr-escritores">{p.escritores.map((e) => (
            <li key={e.id}><Settings2 size={11} /> <b>{e.nome}</b> · {fmtCad(e.cad_atual_min, lang, e.continuo)}
              {e.sugestao_min ? <> → <span className="st-txt-opp">{fmtCad(e.sugestao_min, lang)}</span></> : ''}
              {e.fora ? <span className="muted tiny"> · {t('fr.writer_out')}</span>
                : <span className={`fr-st st-${e.status}`}>{t(`fr.st.${e.status}`)}</span>}</li>
          ))}{!p.escritores.length && <li className="muted">{t('fr.no_writer')}</li>}</ul></dd>
          <dt>{t('fr.current')}</dt><dd>{fmtCad(n.cad_atual_min, lang, n.continuo)}</dd>
          {n.consumida_min != null && <><dt>{t('fr.consumed_direct')}</dt><dd>{fmtIntervalo(n.consumida_min, lang)}</dd></>}
          <dt>{t('fr.needed')}</dt><dd>{n.necessaria_min != null ? fmtCad(n.necessaria_min, lang) : t('fr.no_consumer')}</dd>
          <dt>{t('fr.readers')}</dt><dd>{n.leitores ?? 0}
            {(n.leitores_linhagem ?? 0) > (n.leitores ?? 0) && <p className="fr-cortados" id="fr-leitores-cortados">
              <AlertTriangle size={12} /> {t('fr.readers_cut', { n: n.leitores ?? 0, total: n.leitores_linhagem ?? 0 })}</p>}</dd>
        </>}
        {p.kind === 'consumidor' && <>
          {n.consumida_min != null && !n.esporadico && <><dt>{t('fr.consumed')}</dt>
            <dd>{t('fr.p50_p90', { a: fmtCad(n.consumida_min, lang), b: fmtCad(n.p90_min ?? null, lang) })}</dd></>}
          <dt>{t('fr.needed')}</dt><dd>{n.necessaria_min != null ? fmtCad(n.necessaria_min, lang) : '—'}{n.esporadico ? ` · ${t('fr.n_sporadic')}` : ''}</dd>
          {n.tabela_binding && <><dt>{t('fr.binding_table')}</dt><dd id="fr-binding-tabela"><code>{n.tabela_binding}</code>
            {n.sessoes_binding != null && <span className="muted tiny"> · {t('fr.reads_binding', { n: n.sessoes_binding, d: n.dias_binding ?? 0 })}</span>}</dd></>}
          <dt>{t(n.tabela_binding ? 'fr.reads_all' : 'fr.reads')}</dt><dd>{t('fr.reads_v', { n: n.sessoes ?? 0, d: n.dias ?? 0, u: n.usuarios ?? 0 })}</dd>
          {n.workspace_externo && <><dt>{t('fr.ws_origem')}</dt><dd id="fr-ws-origem">{n.workspace_nome}{' '}
            <span className="muted tiny">{t('fr.ws_ext_tip', { ws: n.workspace_nome || '' })}</span></dd></>}
          {n.app && <><dt>{t('fr.app')}</dt><dd>{n.app}</dd></>}
          {!!n.tabelas?.length && <><dt>{t('fr.tables_read')}</dt><dd>{n.tabelas.map((x) => <code key={x}>{x}</code>)}</dd></>}
          {!!n.exemplos_usuarios?.length && <><dt>{t('fr.users')}</dt><dd>{n.exemplos_usuarios.join(', ')}</dd></>}
          {!!n.ultimas?.length && <><dt>{t('fr.last_reads')}</dt><dd className="fr-ult">{[...n.ultimas].reverse().map(quando).join(' · ')}</dd></>}
        </>}
      </dl>
      {p.kind === 'consumidor' && barras.some((x) => x > 0) && (
        <div className="fr-horas" id="fr-horas">
          <div className="side-issues-title">{t('fr.hours', { tz: fuso })}</div>
          <svg width={240} height={58}>
            {barras.map((v, h) => <rect key={h} x={h * 10} y={44 - v * 40} width={8} height={Math.max(v * 40, 0.5)} rx={2} className={v ? 'on' : ''}><title>{`${h}h`}</title></rect>)}
            {[0, 6, 12, 18].map((h) => <text key={h} x={h * 10} y={56} className="fr-h-t">{h}h</text>)}
          </svg>
        </div>
      )}
      <p className="muted small">{t(`fr.st_explain.${p.binding ? 'binding' : p.status}`)}</p>
    </aside>
  )
}
