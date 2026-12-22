import { Activity, Boxes, Cpu, Download, FileArchive, HeartPulse, LayoutDashboard, ListChecks, Network, Play, RefreshCw, ScrollText, Table2, Terminal, Timer, Wallet } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { AnaliseGravada, AppConfig, Estimativa, FiltroAchados, Progresso, Scan, Workspace, api, job } from './api'
import { telaDaFonte } from './fonte'
import { somenteLeitura } from './exportar'
import { avisos, cabecalho, chaveFiltro, qsFiltro } from './filtro'
import ExportDialog from './components/ExportDialog'
import { padrao } from './seletor'
import { minutos } from './tempo'
import Architecture from './components/Architecture'
import AppCost from './components/AppCost'
import Audit from './components/Audit'
import BehindTheScenes from './components/BehindTheScenes'
import FindingDetail from './components/FindingDetail'
import Findings from './components/Findings'
import Freshness from './components/Freshness'
import Health from './components/Health'
import Inventory from './components/Inventory'
import Overview from './components/Overview'
import Tables from './components/Tables'
import WorkspacePicker from './components/WorkspacePicker'
import { I18nProvider, Lang, useI18n } from './i18n'

// Abas que não dependem de uma análise na fonte.
const SEM_ANALISE: string[] = ['arch', 'health', 'audit', 'tech', 'cost']

type Tab = 'overview' | 'findings' | 'tables' | 'freshness' | 'compute' | 'audit' | 'arch' | 'tech' | 'cost' | 'health'

export default function Root() {
  const [cfg, setCfg] = useState<AppConfig | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    api<AppConfig>('/api/config').then((c) => {
      document.documentElement.dataset.theme = c.config.tema
      setCfg(c)
    }).catch((e) => setErr(e.message))
  }, [])
  if (err) return <div className="boot-err">{err}</div>
  if (!cfg) return <div className="boot">Lakehouse Efficiency Studio…</div>
  return (
    <I18nProvider initial={cfg.config.idioma_padrao as Lang}>
      <App cfg={cfg} reloadCfg={() => api<AppConfig>('/api/config').then(setCfg)} />
    </I18nProvider>
  )
}

function App({ cfg, reloadCfg }: { cfg: AppConfig; reloadCfg: () => void }) {
  const { t, tx, lang, setLang } = useI18n()
  const c = cfg.config
  const [tab, setTab] = useState<Tab>('overview')
  const [filtroAchados, setFiltroAchados] = useState<FiltroAchados | null>(null)
  const [focoFluxo, setFocoFluxo] = useState<string | null>(null)
  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [sel, setSel] = useState<string[]>([])
  const [dias, setDias] = useState(c.periodo_padrao_dias || 30)
  const [fonte, setFonte] = useState<string>(() => localStorage.getItem('les-fonte') || c.fonte_dados)
  const [scan, setScan] = useState<Scan | null>(null)
  const [running, setRunning] = useState(false)
  const [progress, setProgress] = useState('')
  const [prog, setProg] = useState<Progresso | null>(null)
  const [est, setEst] = useState<Estimativa | null>(null)
  const [err, setErr] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [flash, setFlash] = useState('')
  const [exportar, setExportar] = useState(false)
  // Filtro de histórico: '' é a última análise da fonte; um scan_id abre uma anterior (somente leitura).
  const [analiseId, setAnaliseId] = useState('')
  const [analises, setAnalises] = useState<AnaliseGravada[]>([])
  const analiseAtual = useRef(analiseId)
  analiseAtual.current = analiseId
  const isAdmin = cfg.pessoa.papeis.includes('admin')

  useEffect(() => { document.documentElement.lang = lang }, [lang])

  // A tela mostra só a última análise da fonte selecionada (nunca a de outra fonte), recortada pelos workspaces do
  // seletor: o seletor é o filtro global das abas que dependem da análise e o escopo da próxima análise.
  const [carregada, setCarregada] = useState<string | null>(null)
  const [carga, setCarga] = useState<{ erro: string; pendente: boolean }>({ erro: '', pendente: false })
  const [selPronta, setSelPronta] = useState<string | null>(null)
  const [analiseWs, setAnaliseWs] = useState<string[] | null>(null)
  const chave = chaveFiltro(workspaces, sel, analiseWs)
  const fonteAtual = useRef(fonte)
  fonteAtual.current = fonte
  const chaveAtual = useRef(chave)
  chaveAtual.current = chave
  const loadScan = useCallback(async (f: string, k: string, sid = '') => {
    const r = await api<{ scan: Scan | null; carga_erro?: string; carga_pendente?: boolean }>(
      `/api/scan/latest?fonte=${f}${qsFiltro(k)}${sid ? `&scan_id=${sid}` : ''}`)
    if (fonteAtual.current !== f || chaveAtual.current !== k || analiseAtual.current !== sid) return r.scan
    const s = (r.scan && (r.scan.fonte || 'sintetico') === f) ? r.scan : null
    setCarga({ erro: (r.carga_erro || '').replace(/[.\s]+$/, ''), pendente: !!r.carga_pendente })
    setScan(s)
    setCarregada(`${f}|${k}`)
    if (s) setAnaliseWs(s.filtro ? s.filtro.analise_ws : s.workspaces)
    return s
  }, [])
  const loadAnalises = useCallback((f: string) => {
    api<{ analises: AnaliseGravada[] }>(`/api/scans?fonte=${f}`)
      .then((r) => { if (fonteAtual.current === f) setAnalises(r.analises) }).catch(() => setAnalises([]))
  }, [])

  // Lista do seletor e seleção inicial (a salva da fonte; senão, os workspaces da última análise) antes da análise.
  useEffect(() => {
    localStorage.setItem('les-fonte', fonte)
    setWorkspaces([]); setSel([]); setSelPronta(null); setAnaliseWs(null)
    setScan(null); setOpen(null); setCarregada(null); setAnaliseId(''); setAnalises([])
    loadAnalises(fonte)
    Promise.all([
      api<Workspace[]>(`/api/workspaces?fonte=${fonte}`).catch((e) => { setErr(e.message); return [] as Workspace[] }),
      api<{ escopo: { workspaces: string[] } | null }>(`/api/scan/latest?fonte=${fonte}&escopo=true`).catch(() => ({ escopo: null })),
    ]).then(([ws, r]) => {
      if (fonteAtual.current !== fonte) return
      const daAnalise = r.escopo?.workspaces || null
      setWorkspaces(ws); setAnaliseWs(daAnalise)
      setSel(padrao(fonte, ws, JSON.parse(localStorage.getItem(`les-ws-${fonte}`) || 'null') as string[] | null, daAnalise))
      setSelPronta(fonte)
    })
  }, [fonte])

  useEffect(() => {
    if (selPronta !== fonte) return
    setScan(null); setOpen(null)
    loadScan(fonte, chave, analiseId).catch((e) => { setErr(e.message); setCarregada(`${fonte}|${chave}`) })
  }, [fonte, selPronta, chave, analiseId, loadScan])
  const qsScan = analiseId ? `&scan_id=${analiseId}` : ''
  const tela = telaDaFonte(fonte, carregada, scan, `${fonte}|${chave}`)
  const escolherWs = (ids: string[]) => { setSel(ids); localStorage.setItem(`les-ws-${fonte}`, JSON.stringify(ids)) }

  // Tempo estimado da análise para a seleção atual (duração dos checks nas análises anteriores da fonte).
  const leitura = somenteLeitura(fonte)
  useEffect(() => {
    setEst(null)
    if (!sel.length || leitura) return
    const h = setTimeout(() => {
      api<Estimativa>(`/api/scan/estimativa?fonte=${fonte}&dias=${dias}&workspaces=${sel.join(',')}`)
        .then((e) => { if (fonteAtual.current === e.fonte) setEst(e) }).catch(() => setEst(null))
    }, 300)
    return () => clearTimeout(h)
  }, [sel, fonte, dias, scan?.scan_id])

  async function runScan() {
    if (!sel.length) return setErr(t('scope.pick_one'))
    setErr(''); setRunning(true); setProgress(''); setProg(null)
    localStorage.setItem(`les-ws-${fonte}`, JSON.stringify(sel))
    try {
      const r = await job<{ achados: number; elapsed_s: number; resolvidos: number }>('/api/scan', { workspaces: sel, dias, fonte },
        (p, pr) => { setProgress(p); if (pr) setProg(pr) })
      // A análise nova cobre a seleção: a tela volta a mostrá-la inteira (filtro vazio).
      setAnaliseWs([...sel])
      setAnaliseId(''); analiseAtual.current = ''
      await loadScan(fonte, '')
      loadAnalises(fonte)
      reloadCfg()
      setFlash(t('scan.done', { n: r.achados, s: r.elapsed_s }) + (r.resolvidos ? ' ' + t('scan.resolved', { n: r.resolvidos }) : ''))
      setTimeout(() => setFlash(''), 5000)
      if (tab === 'arch' || tab === 'health') setTab('overview')
    } catch (e: any) { setErr(e.message) } finally { setRunning(false); setProg(null) }
  }
  const dur = (s: number | null | undefined, k: string) => { const m = minutos(s); return t(m.lt1 ? `${k}_lt1` : k, { n: m.n }) }

  const TABS: [Tab, string, any][] = [
    ['overview', t('tab.overview'), LayoutDashboard], ['findings', t('tab.findings'), ListChecks],
    ['tables', t('tab.tables'), Table2], ['freshness', t('tab.freshness'), Timer], ['compute', t('tab.compute'), Cpu], ['audit', t('tab.audit'), ScrollText], ['arch', t('tab.arch'), Network],
    ['tech', t('tab.tech'), Terminal], ['cost', t('tab.cost'), Wallet],
    ...(isAdmin ? [['health', t('tab.health'), HeartPulse] as [Tab, string, any]] : []),
  ]
  // Em demo, o nome configurado é o da empresa fictícia dos dados sintéticos.
  const nomeReal = c.organizacao.nome_real || workspaces.find((w) => w.hub)?.workspace_name || ''
  const orgName = c.modo !== 'demo' || fonte === 'sintetico' ? c.organizacao.nome
    : fonte === 'real' ? nomeReal : t('org.misto', { real: nomeReal, fict: c.organizacao.nome })

  return (
    <div className="app">
      {c.modo === 'demo' && <div className="demo-banner" id="demo-banner">{t('demo.banner', { preset: c.preset_demo })}</div>}
      <header className="topbar">
        <div className="brand">
          {c.organizacao.logo ? <img src={c.organizacao.logo} alt="" className="org-logo" /> : <Boxes size={24} className="brand-icon" />}
          <div>
            <b>Lakehouse Efficiency Studio</b>
            <small id="org-nome" data-fonte={fonte}>{orgName ? `${orgName} · ` : ''}{t('brand.sub')}</small>
          </div>
        </div>
        <div className="top-right">
          <div className="lang" role="group">
            {(['pt-BR', 'en'] as Lang[]).map((l) => (
              <button key={l} className={lang === l ? 'on' : ''} onClick={() => setLang(l)} data-lang={l}>{l === 'pt-BR' ? 'PT' : 'EN'}</button>
            ))}
          </div>
          <span className="user" title={cfg.pessoa.papeis.join(', ')}>{cfg.pessoa.email}
            <small>{cfg.pessoa.papeis.map((p) => t(`role.${p}`)).join(' · ')}</small></span>
        </div>
      </header>

      <div className="scopebar">
        {c.fontes_disponiveis.length > 1 && (
          <div className="fonte" role="group" id="fonte">
            <span>{t('fonte.label')}</span>
            {c.fontes_disponiveis.map((f) => (
              <button key={f} className={fonte === f ? 'on' : ''} data-fonte={f} onClick={() => setFonte(f)} title={t(`fonte.${f}_tip`)}>{t(`fonte.${f}`)}</button>
            ))}
          </div>
        )}
        <WorkspacePicker all={workspaces} sel={sel} setSel={escolherWs} />
        <label className="period">{t('scope.period')}
          <select value={dias} onChange={(e) => setDias(Number(e.target.value))}>
            {[7, 30, 60, 90].map((d) => <option key={d} value={d}>{t('scope.days', { n: d })}</option>)}
          </select>
        </label>
        {analises.length > 1 && (
          <label className="period" id="historico" title={t('hist.tip')}>{t('hist.label')}
            <select value={analiseId} onChange={(e) => setAnaliseId(e.target.value)}>
              {analises.map((a) => (
                <option key={a.scan_id} value={a.ultima ? '' : a.scan_id} data-scan={a.scan_id}>
                  {t(a.ultima ? 'hist.opcao_ultima' : 'hist.opcao', { when: (a.iniciado_em || '').replace('T', ' ').slice(0, 16), d: a.dias, n: a.workspaces, a: a.achados })}
                </option>
              ))}
            </select>
          </label>
        )}
        <button className="btn btn-brand" id="run-scan" onClick={runScan} disabled={running || leitura} title={leitura ? t('imp.leitura') : undefined}>
          {running ? <RefreshCw size={15} className="spin" /> : <Play size={15} />}
          {running ? t('scan.running', { p: prog ? `${Math.round(prog.pct)}%` : progress }) : t('scan.run')}
        </button>
        {!running && est && (
          <span className="scan-est" id="scan-estimate" data-base={est.base}
            title={est.base === 'historico' ? t('est.tip_hist', { n: est.n_analises, f: est.escala }) : t('est.tip_padrao')}>
            {dur(est.total_s, 'est.label')}
          </span>
        )}
        <div className="scope-info">
          {scan && tela !== 'carregando' && tela !== 'vazia' ? (() => {
            const h = cabecalho(scan, !!analiseId)
            return <span id="scope-recorte" data-recorte={h.k} data-n={h.n} data-total={h.total}>
              {t(h.k, { when: scan.iniciado_em.replace('T', ' '), n: h.n, total: h.total, d: scan.dias, who: scan.pessoa_email })
                + ' · ' + t(`fonte.${scan.fonte || 'sintetico'}`)}</span>
          })()
            : tela !== 'carregando' && carga.erro ? t('scan.carga_erro_curto')
            : t(tela === 'carregando' ? 'scan.loading_fonte' : 'scan.none_fonte', { fonte: t(`fonte.${fonte}`) })}
        </div>
        {scan && tela === 'analise' && <a className="btn btn-ghost sm" id="csv" href={`/api/export.csv?lang=${lang}&fonte=${fonte}${qsFiltro(chave)}${qsScan}`}><Download size={14} /> CSV</a>}
        {scan && tela === 'analise' && <button className="btn btn-ghost sm" id="export-pacote" onClick={() => setExportar(true)} title={t('exp.tip')}>
          <FileArchive size={14} /> {t('exp.botao')}</button>}
      </div>
      {leitura && scan?.importado && (
        <div className="import-banner" id="import-banner">
          <span className="orig orig-importado">{t('orig.importado')}</span>{' '}
          {t('imp.banner', { quando: (scan.importado.exportado_em || '').replace('T', ' ').slice(0, 16), quem: scan.importado.exportado_por || '—',
            fonte: scan.importado.fonte_original || '—', anon: t(scan.importado.anonimizado ? 'imp.anon' : 'imp.nao_anon'),
            versao: scan.importado.app?.versao || '?' })}
        </div>
      )}
      {scan?.anterior && tela === 'analise' && (
        <div className="import-banner" id="banner-anterior">
          {t('hist.banner', { when: scan.iniciado_em.replace('T', ' ').slice(0, 16), d: scan.dias, who: scan.pessoa_email })}{' '}
          <button className="btn btn-ghost sm" onClick={() => setAnaliseId('')}>{t('hist.voltar')}</button>
        </div>
      )}
      {tela === 'analise' && scan && avisos(scan.filtro).length > 0 && (
        <div className="filtro-aviso" id="filtro-avisos">
          {avisos(scan.filtro).map((a) => <p key={a.k} data-aviso={a.k}>{t(a.k, { n: a.n ?? 0 })}</p>)}
        </div>
      )}
      {exportar && scan && <ExportDialog scan={scan} fonte={fonte} filtro={chave} onClose={() => setExportar(false)} />}

      {running && (
        <div className="scan-progress" id="scan-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={prog?.pct ?? 0}>
          <div className="sp-bar"><i style={{ width: `${Math.max(prog?.pct ?? 0, 2)}%` }} /></div>
          <div className="sp-text">
            <b>{Math.round(prog?.pct ?? 0)}%</b>
            {prog?.etapa && <span id="scan-step">{prog.etapa.id in { AO_VIVO: 1, CASCATA: 1, GRAVACAO: 1 } ? tx(prog.etapa.nome) : `${prog.etapa.id} · ${tx(prog.etapa.nome)}`}
              {prog.etapa.origem && c.fontes_disponiveis.length > 1 && fonte === 'misto' ? ` (${t(`orig.${prog.etapa.origem}`)})` : ''}</span>}
            {prog && <span className="muted">{t('prog.steps', { f: prog.feitos, n: prog.total })}</span>}
            <span className="sp-eta" id="scan-eta">{prog ? dur(prog.eta_s, 'prog.eta') : t('prog.starting')}</span>
          </div>
        </div>
      )}

      <nav className="tabs" id="tabs">
        {TABS.map(([id, label, Icon]) => (
          <button key={id} className={tab === id ? 'on' : ''} data-tab={id} onClick={() => { setFiltroAchados(null); setFocoFluxo(null); setTab(id) }}>
            <Icon size={16} /> {label}
            {id === 'findings' && scan && tela === 'analise' ? <span className="count">{scan.findings.length}</span> : null}
          </button>
        ))}
      </nav>

      <main className="content">
        {err && <div className="err">{err}</div>}
        {flash && <div className="flash"><Activity size={15} /> {flash}</div>}
        {tela === 'carregando' && !SEM_ANALISE.includes(tab) && (
          <div className="empty" id="carregando-fonte" data-fonte={fonte}>
            <RefreshCw size={22} className="spin" />
            <p>{t('scan.loading_fonte', { fonte: t(`fonte.${fonte}`) })}</p>
          </div>
        )}
        {tela === 'vazia' && !SEM_ANALISE.includes(tab) && (
          <div className="empty" id="empty-fonte" data-fonte={fonte} data-carga={carga.erro ? 'erro' : carga.pendente ? 'pendente' : 'ok'}>
            {carga.erro ? <>
              <h2>{t('empty.carga_title')}</h2>
              <p id="carga-erro">{t('empty.carga_text', { erro: carga.erro })}</p>
              {isAdmin && <button className="btn" onClick={() => setTab('health')}>{t('empty.carga_admin')}</button>}
            </> : carga.pendente ? <>
              <h2>{t('empty.carga_pendente_title')}</h2>
              <p>{t('empty.carga_pendente_text')}</p>
            </> : <>
              <h2>{t(`empty.title_${fonte}`)}</h2>
              <p>{t('empty.text_fonte', { fonte: t(`fonte.${fonte}`) })}</p>
            </>}
            <button className="btn btn-brand" onClick={runScan} disabled={running}><Play size={15} /> {t('scan.run')}</button>
          </div>
        )}
        {tela === 'fora' && scan?.filtro && !SEM_ANALISE.includes(tab) && (
          <div className="empty" id="fora-analise" data-fonte={fonte}>
            <h2>{t(sel.length === 1 ? 'fora.title_um' : 'fora.title_varios')}</h2>
            <p>{t('fora.text', { when: scan.iniciado_em.replace('T', ' ').slice(0, 16), total: scan.filtro.total })}</p>
            <button className="btn btn-brand" onClick={runScan} disabled={running || leitura}><Play size={15} /> {t('scan.run')}</button>
          </div>
        )}
        {scan?.aviso_carga && tela === 'analise' && !SEM_ANALISE.includes(tab) && (
          <div className="err" id="aviso-carga">{t('scan.aviso_carga', { erro: scan.aviso_carga })}</div>
        )}
        {scan && tela === 'analise' && tab === 'overview' && <Overview scan={scan} cfg={c} onOpen={(id) => setOpen(id)} goFindings={(f) => { setFiltroAchados(f || null); setTab('findings') }} />}
        {scan && tela === 'analise' && tab === 'findings' && <Findings scan={scan} cfg={c} onOpen={(id) => setOpen(id)} filtroInicial={filtroAchados} />}
        {scan && tela === 'analise' && tab === 'tables' && <Tables scan={scan} cfg={c} onOpen={(id) => setOpen(id)} />}
        {scan && tela === 'analise' && tab === 'freshness' && <Freshness scan={scan} cfg={c} fonte={fonte} recorte={chave} extraQs={qsScan} onOpen={(id) => setOpen(id)} foco={focoFluxo} />}
        {scan && tela === 'analise' && tab === 'compute' && <Inventory scan={scan} cfg={c} fonte={fonte} filtro={chave} extraQs={qsScan} />}
        {tab === 'audit' && <Audit />}
        {tab === 'arch' && <Architecture cfg={cfg} scan={scan} goAudit={() => setTab('audit')}
          orgName={c.modo === 'demo' ? nomeReal : c.organizacao.nome} />}
        {tab === 'tech' && <BehindTheScenes fonte={fonte} scanId={scan?.scan_id} />}
        {tab === 'cost' && <AppCost fonte={fonte} />}
        {tab === 'health' && isAdmin && <Health />}
      </main>

      {open && scan && (
        <FindingDetail id={open} cfg={cfg} onClose={() => setOpen(null)} scanId={scan.anterior ? scan.scan_id : ''}
          onFluxo={(k) => { setOpen(null); setFocoFluxo(k); setTab('freshness') }}
          onChanged={() => { loadScan(fonte, chave, analiseId).catch(() => {}) }} />
      )}
    </div>
  )
}
