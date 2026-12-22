import { AlertTriangle, BookOpen, Bot, CheckCircle2, Copy, Download, ExternalLink, FlaskConical, History, Lock, RefreshCw, RotateCcw, Send, ShieldCheck, Sparkles, Workflow, X } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { ApiError, AppConfig, AuditEvent, Change, Finding, Motivo, api, job } from '../api'
import { useI18n } from '../i18n'
import { CheckChip, Markdown, OrigemPill, SevDot, StatusPill, fmtVal } from './bits'

interface Detail { finding: Finding; changes: Change[]; historico: AuditEvent[] }
interface Explain { explicacao: string; riscos: string[]; validar_com_negocio: string[]; acao_ia: string; acao_confere_com_regra: boolean; confianca: string }
interface Guide { markdown: string; template: string; versao: string; ia: boolean; erro_ia: string }

export default function FindingDetail({ id, cfg, onClose, scanId = '', onChanged, onFluxo }: {
  id: string; cfg: AppConfig; onClose: () => void; scanId?: string; onChanged?: () => void; onFluxo?: (chave: string) => void
}) {
  const { t, tx, money, lang } = useI18n()
  const c = cfg.config
  const [d, setD] = useState<Detail | null>(null)
  const [err, setErr] = useState('')
  const [ia, setIa] = useState<Explain | null>(null)
  const [iaBusy, setIaBusy] = useState(false)
  const [mode, setMode] = useState<'guide' | 'auto' | null>(null)
  const [guide, setGuide] = useState<Guide | null>(null)
  const [busy, setBusy] = useState('')
  const [params, setParams] = useState<Record<string, any>>({})
  const [ch, setCh] = useState<Change | null>(null)
  const [motivos, setMotivos] = useState<Motivo[]>([])
  const [numero, setNumero] = useState('')
  const [aceite, setAceite] = useState(false)
  const [copied, setCopied] = useState('')

  const qs = scanId ? `?scan_id=${scanId}` : ''
  const load = useCallback(() => api<Detail>(`/api/findings/${id}${qs}`).then((x) => {
    setD(x)
    const p = x.finding.acao?.params || {}
    const tipo = x.finding.acao?.tipo
    setParams(tipo === 'definir_auto_termination' || tipo === 'auto_stop_warehouse' ? { minutos: p.minutos } : tipo === 'aplicar_tag' ? { valor: '' } : {})
    return x
  }).catch((e) => setErr(e.message)), [id, qs])
  useEffect(() => { load() }, [load])
  useEffect(() => { setIa(null); setGuide(null) }, [lang])

  if (!d) return <Drawer onClose={onClose}>{err ? <div className="err">{err}</div> : <div className="muted pad">…</div>}</Drawer>
  const f = d.finding
  const disp = f.disponibilidade

  async function explain() {
    setIaBusy(true); setErr('')
    try { setIa(await job<Explain>(`/api/findings/${id}/explain`, { lang, scan_id: scanId })) } catch (e: any) { setErr(e.message) } finally { setIaBusy(false) }
  }
  async function genGuide() {
    setMode('guide'); setBusy('guide'); setErr('')
    try { setGuide(await job<Guide>(`/api/findings/${id}/guide`, { lang, scan_id: scanId })); load() } catch (e: any) { setErr(e.message) } finally { setBusy('') }
  }
  async function call(path: string, body: any, tag: string) {
    setBusy(tag); setErr(''); setMotivos([])
    try {
      const r = await api<Change>(path, body)
      setCh(r); load()
    } catch (e: any) {
      setErr(e.message)
      if (e instanceof ApiError && e.motivos) setMotivos(e.motivos)
    } finally { setBusy('') }
  }
  const copy = (txt: string, k: string) => { navigator.clipboard.writeText(txt); setCopied(k); setTimeout(() => setCopied(''), 1800) }
  const download = (txt: string) => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([txt], { type: 'text/markdown' }))
    a.download = `guia-${f.check_id}-${f.objeto_id}.md`.replace(/[^\w.-]+/g, '_'); a.click()
  }

  return (
    <Drawer onClose={onClose}>
      <div className="fd" id="finding-detail" data-finding={f.id}>
        <div className="fd-head">
          <div className="fd-tags"><SevDot s={f.severidade} /><CheckChip id={f.check_id} /><OrigemPill f={f} /><StatusPill s={f.status} />
            <span className="muted">{t(`cat.${f.categoria}`)} · {f.workspace_nome}</span>
            {f.workspace_proposito && <span className="pill" id="fd-proposito" title={t('prop.no_achado')}>{t(`prop.${f.workspace_proposito}`)}</span>}</div>
          <h2>{tx(f.titulo)}</h2>
          <p>{tx(f.resumo)}</p>
          <div className="fd-meta">
            {f.economia_mensal > 0 && <span className="fd-econ">{money(f.economia_mensal, c.moeda)}<small>{t('fd.per_month')}</small></span>}
            <span>{t('f.conf')}: <b>{t(`conf.${f.confianca}`)}</b></span>
            {f.amostra && <span>{t('fd.sample')}: <b>{f.amostra}</b></span>}
            <span>{t('fd.effort')}: <b>{t(`effort.${f.esforco}`)}</b></span>
            {f.economia_mensal > 0 && <span className="badge-est">{t('est.badge')}</span>}
            {f.link && <a href={f.link} target="_blank" rel="noreferrer"><ExternalLink size={13} /> {t('fd.open_obj')}</a>}
            {f.extra?.link_produtor && <a href={f.extra.link_produtor} target="_blank" rel="noreferrer" id="fd-produtor">
              <ExternalLink size={13} /> {t(f.extra.produtor_tipo === 'pipeline' ? 'fd.open_pipeline' : 'fd.open_job')}</a>}
            {f.extra?.fluxo_c45 && onFluxo && <button className="link-btn" id="fd-fluxo" onClick={() => onFluxo(f.extra.fluxo_c45)}>
              <Workflow size={13} /> {t('fd.see_flow')}</button>}
          </div>
        </div>

        {f.recente && (
          <section className={`fd-sec recente ${f.recente.queda ? 'queda' : ''}`} id="recente" data-queda={f.recente.queda ? '1' : '0'}>
            <h3>{t('rec.title')}</h3>
            <p className="small">{t('rec.valores', { periodo: money(f.recente.custo_mensal_periodo, c.moeda), semana: money(f.recente.custo_mensal_7d, c.moeda),
              desde: f.recente.desde })}</p>
            <p className="muted small">{t(f.recente.queda ? 'rec.queda' : 'rec.ativo')}</p>
          </section>
        )}

        <Resolvido f={f} id={id} onDone={() => { load(); onChanged?.() }} />

        {((f.status !== 'aberto' && f.status !== 'resolvido_manual') || f.estado_atual) && (
          <section className={`fd-sec estado-atual ${f.status !== 'aberto' ? 'ok' : ''}`} id="estado-atual">
            <h3>{f.status !== 'aberto' ? t('fd.resolved_title') : t('fd.current_state')}</h3>
            {f.estado_atual && <p className="small">{t('fd.current_state_api', { when: String(f.estado_atual.lido_em || '').replace('T', ' ') })}{' '}
              <code>{JSON.stringify(Object.fromEntries(Object.entries(f.estado_atual).filter(([k]) => !['lido_em', 'fonte'].includes(k))))}</code></p>}
            <p className="muted small">{f.status !== 'aberto' ? t('fd.billing_delay') : t('fd.still_open')}</p>
          </section>
        )}

        <section className="fd-sec">
          <h3>{t('fd.evidence')}</h3>
          <div className="ev-grid">
            {f.evidencia.map((e) => (
              <div key={e.k} className="ev"><span>{t(`ev.${e.k}`)}</span>
                <b>{typeof e.v === 'number' && e.u === c.moeda ? money(e.v, c.moeda)
                  : `${fmtVal(e.v && typeof e.v === 'object' && 'pt-BR' in e.v ? tx(e.v) : e.v)}${e.u && e.u !== c.moeda ? ` ${e.u}` : ''}`}</b></div>
            ))}
          </div>
          {f.travas.length > 0 && <div className="travas">{f.travas.map((m) => <div key={m.k}><Lock size={13} /> {tx(m.msg)}</div>)}</div>}
        </section>

        <section className="fd-sec">
          <div className="sec-row"><h3><Sparkles size={16} /> {t('fd.ai')}</h3>
            {!ia && <button className="btn btn-ghost sm" id="btn-explain" onClick={explain} disabled={iaBusy}>{iaBusy ? t('fd.ai_busy') : t('fd.ai_btn')}</button>}
          </div>
          {ia && (
            <div className="ia" id="ia-explain">
              <p>{ia.explicacao}</p>
              {ia.riscos.length > 0 && <><h4>{t('fd.risks')}</h4><ul>{ia.riscos.map((r, i) => <li key={i}>{r}</li>)}</ul></>}
              {ia.validar_com_negocio.length > 0 && <><h4>{t('fd.validate_biz')}</h4><ul>{ia.validar_com_negocio.map((r, i) => <li key={i}>{r}</li>)}</ul></>}
              <div className="muted small">{t('fd.ai_note', { acao: ia.acao_ia, conf: ia.confianca })}</div>
            </div>
          )}
          {!ia && !iaBusy && <p className="muted small">{t('fd.ai_hint')}</p>}
        </section>

        <section className="fd-sec fix" id="fix">
          <h3>{t('fd.fix')}</h3>
          <div className="mode-pick">
            <button className={`mode ${mode === 'guide' ? 'on' : ''}`} id="mode-guide" onClick={genGuide} disabled={busy === 'guide'}>
              <BookOpen size={18} /><span><b>{t('mode.guide')}</b><small>{t('mode.guide_sub')}</small></span>
            </button>
            <button className={`mode ${mode === 'auto' ? 'on' : ''}`} id="mode-auto" disabled={!disp.automatico}
              onClick={() => { setMode('auto'); setCh(null); setMotivos([]) }}
              title={disp.automatico ? '' : disp.motivos.map((m) => tx(m.msg)).join(' · ')}>
              <Bot size={18} /><span><b>{t('mode.auto')}</b><small>{disp.automatico ? tx(disp.titulo) : t('mode.auto_unavailable')}</small></span>
            </button>
          </div>
          {!disp.automatico && (
            <ul className="motivos">{disp.motivos.map((m, i) => <li key={i}><Lock size={13} /> {tx(m.msg)}</li>)}</ul>
          )}

          {mode === 'guide' && (
            <div className="guide" id="guide">
              {busy === 'guide' && <div className="muted pad">{t('fd.guide_busy')}</div>}
              {guide && (
                <>
                  <div className="guide-bar">
                    <span className="muted small">{t('fd.guide_meta', { tpl: guide.template, v: guide.versao })}{guide.ia ? ' · IA' : ` · ${t('fd.guide_noai')}`}</span>
                    <button className="btn btn-ghost sm" onClick={() => copy(guide.markdown, 'g')}><Copy size={13} /> {copied === 'g' ? t('fd.copied') : t('fd.copy')}</button>
                    <button className="btn btn-ghost sm" onClick={() => download(guide.markdown)}><Download size={13} /> Markdown</button>
                    <button className="btn btn-ghost sm" onClick={() => api(`/api/findings/${id}/done`, {}).then(load)}><CheckCircle2 size={13} /> {t('fd.mark_done')}</button>
                  </div>
                  <Markdown text={guide.markdown} />
                </>
              )}
            </div>
          )}

          {mode === 'auto' && (
            <div className="auto" id="auto-flow">
              <Steps ch={ch} />
              {!ch && (
                <div className="auto-params">
                  {f.acao?.tipo === 'definir_auto_termination' && (
                    <label>{t('fd.param_minutes')}
                      <input type="number" min={10} max={240} value={params.minutos ?? ''} onChange={(e) => setParams({ minutos: Number(e.target.value) })} />
                    </label>
                  )}
                  {f.acao?.tipo === 'auto_stop_warehouse' && (
                    <label>{t('fd.param_autostop')}
                      <input type="number" min={5} max={120} value={params.minutos ?? ''} onChange={(e) => setParams({ minutos: Number(e.target.value) })} />
                    </label>
                  )}
                  {f.acao?.tipo === 'pausar_job' && (
                    <label className="small" id="aceito-dependentes"><input type="checkbox" checked={!!params.aceito_dependentes}
                      onChange={(e) => setParams({ ...params, aceito_dependentes: e.target.checked })} style={{ width: 'auto' }} /> {t('fd.param_dependents')}</label>
                  )}
                  {f.acao?.tipo === 'aplicar_tag' && (
                    <label>{t('fd.param_tag', { k: f.acao.params.chave })}
                      <select value={params.valor} onChange={(e) => setParams({ valor: e.target.value })}>
                        <option value="">—</option>
                        {(f.acao.params.valores_permitidos || []).map((v: string) => <option key={v}>{v}</option>)}
                      </select>
                    </label>
                  )}
                  <button className="btn btn-brand" id="btn-dryrun" disabled={!!busy} onClick={() => call(`/api/findings/${id}/dryrun`, { params }, 'dry')}>
                    <FlaskConical size={15} /> {busy === 'dry' ? t('fd.dry_busy') : t('fd.dry_btn')}
                  </button>
                  <p className="muted small">{t('fd.dry_hint')}</p>
                </div>
              )}
              {ch && <ChangeView ch={ch} />}
              {ch?.estado === 'proposta' && (
                <div className="confirm">
                  {c.aprovacao.exigir_numero_mudanca && (
                    <label>{t('fd.change_number')}<input value={numero} onChange={(e) => setNumero(e.target.value)} placeholder="CHG-0000" /></label>
                  )}
                  {ch.reinicia && <label className="toggle warn"><input type="checkbox" checked={aceite} onChange={(e) => setAceite(e.target.checked)} /> {t('fd.restart_ok')}</label>}
                  <div className="row">
                    <button className="btn btn-brand" id="btn-confirm" disabled={!!busy}
                      onClick={() => call(`/api/changes/${ch.change_id}/confirm`, { numero_mudanca: numero, aceite_reinicio: aceite }, 'conf')}>
                      {ch.duas_pessoas || ch.exige_aprovacao ? <><Send size={15} /> {t('fd.send_approval')}</> : <><ShieldCheck size={15} /> {busy === 'conf' ? t('fd.applying') : t('fd.confirm_apply')}</>}
                    </button>
                    <button className="btn btn-ghost" onClick={() => call(`/api/changes/${ch.change_id}/reject`, {}, 'rej')}>{t('fd.discard')}</button>
                  </div>
                  <p className="muted small">{ch.simulado ? t('fd.sim_note') : t('fd.exec_note', { sp: cfg.status.sp_executor || c.executor.nome })}</p>
                </div>
              )}
              {ch?.estado === 'aguardando_aprovacao' && (
                <div className="aprovacao" id="aprovacao">
                  <p className="small">{ch.duas_pessoas ? t('fd.wait_two') : t('fd.wait_approval', { g: c.grupos.aprovadores })}</p>
                  {cfg.pessoa.papeis.includes('aprovador') && (!ch.duas_pessoas || cfg.pessoa.email !== ch.solicitante?.email) && (
                    <button className="btn btn-brand" id="btn-approve" disabled={!!busy} onClick={() => call(`/api/changes/${ch.change_id}/approve`, {}, 'apr')}>
                      <ShieldCheck size={15} /> {busy === 'apr' ? t('fd.applying') : t('fd.approve')}</button>
                  )}
                </div>
              )}
              {ch?.estado === 'aplicada' && (
                <div className="row">
                  <button className="btn btn-ghost" id="btn-revert" disabled={!!busy} onClick={() => call(`/api/changes/${ch.change_id}/revert`, {}, 'rev')}>
                    <RotateCcw size={15} /> {busy === 'rev' ? t('fd.reverting') : t('fd.revert')}
                  </button>
                </div>
              )}
              {(ch?.estado === 'aplicada' || ch?.estado === 'proposta') && ch.mensagem_dono && (
                <div className="owner-msg">
                  <h4>{t('fd.owner_msg')}</h4>
                  <p>{tx(ch.mensagem_dono)}</p>
                  <button className="btn btn-ghost sm" onClick={() => copy(tx(ch.mensagem_dono), 'm')}><Copy size={13} /> {copied === 'm' ? t('fd.copied') : t('fd.copy')}</button>
                </div>
              )}
              {ch && !['proposta', 'aguardando_aprovacao'].includes(ch.estado) && (
                <button className="btn btn-ghost sm" onClick={() => { setCh(null) }}>{t('fd.new_dry')}</button>
              )}
            </div>
          )}
          {err && <div className="err">{err}{motivos.length > 0 && <ul>{motivos.map((m, i) => <li key={i}>{tx(m.msg)}</li>)}</ul>}</div>}
        </section>

        {f.objeto_tipo === 'job' && f.origem === 'real' && <Execucoes id={id} qs={qs} />}

        <section className="fd-sec">
          <h3>{t('fd.history')}</h3>
          {d.historico.length === 0 && <p className="muted small">{t('fd.history_none')}</p>}
          <ul className="hist">
            {d.historico.map((a) => (
              <li key={a.evento_id}><span className={`ev-tag e-${a.evento}`}>{t(`evt.${a.evento}`)}</span>
                <span>{new Date(a.ts).toLocaleString()}</span><span>{a.pessoa_email}</span>
                {a.executor && <span className="muted">{t('aud.executor')}: {a.executor}</span>}
                {a.change_id && <code>{a.change_id}</code>}</li>
            ))}
          </ul>
        </section>
      </div>
    </Drawer>
  )
}

interface Run {
  run_id: string; inicio: number; duracao_min: number; partida_min: number; resultado: string; compute: string[]; photon: boolean
  custo_estimado_usd: number | null; vm_estimado_usd: number | null; billing: { dbus: number; usd: number } | null
}

function Execucoes({ id, qs }: { id: string; qs: string }) {
  const { t, money, num } = useI18n()
  const [d, setD] = useState<{ execucoes: Run[]; moeda: string; cambio: number; desconto: number; fator_photon: number } | null>(null)
  const [busy, setBusy] = useState(false)
  const [erro, setErro] = useState('')
  const load = useCallback(() => {
    setBusy(true); setErro('')
    api(`/api/findings/${id}/execucoes${qs}`).then(setD).catch((e) => setErro(e.message)).finally(() => setBusy(false))
  }, [id, qs])
  useEffect(() => { load() }, [load])
  const conv = (usd: number) => usd * (d?.cambio || 1) * (1 - (d?.desconto || 0))
  return (
    <section className="fd-sec" id="execucoes">
      <div className="sec-row"><h3><History size={16} /> {t('fd.runs')}</h3>
        <button className="btn btn-ghost sm" id="btn-runs" onClick={load} disabled={busy}><RefreshCw size={13} className={busy ? 'spin' : ''} /> {t('aud.reload')}</button></div>
      {erro && <div className="err small">{t('fd.runs_error', { erro })}</div>}
      {d && <p className="muted small">{t('fd.runs_note', { f: d.fator_photon })}</p>}
      {d && (
        <table className="tbl runs">
          <thead><tr><th>{t('fd.run_start')}</th><th>{t('fd.run_compute')}</th><th className="num">{t('fd.run_dur')}</th><th className="num">{t('fd.run_setup')}</th><th>{t('fd.run_result')}</th><th className="num">{t('fd.run_cost')}</th><th className="num">{t('fd.run_vm')}</th></tr></thead>
          <tbody>
            {d.execucoes.map((r) => (
              <tr key={r.run_id} data-run={r.run_id}>
                <td className="nowrap">{new Date(r.inicio).toLocaleString()}</td>
                <td>{r.compute.map((c) => <span key={c} className={`pill ${c === 'all-purpose' ? 'warn' : 'ok'}`}>{c}</span>)}{r.photon && <span className="pill photon">Photon</span>}</td>
                <td className="num"><b>{num(r.duracao_min, 1)} min</b></td>
                <td className="num">{r.partida_min ? `${num(r.partida_min, 1)} min` : '—'}</td>
                <td>{r.resultado}</td>
                <td className="num">{r.billing ? <>{money(conv(r.billing.usd), d.moeda)} <small className="ok-t">{t('fd.run_measured')}</small></>
                  : r.custo_estimado_usd != null ? <>{money(conv(r.custo_estimado_usd), d.moeda)} <small className="muted">{t('fd.run_estimated')}</small></>
                    : <small className="muted">{t('fd.run_cluster_cost')}</small>}</td>
                <td className="num">{r.vm_estimado_usd != null ? <>{money(r.vm_estimado_usd * (d.cambio || 1), d.moeda)} <small className="muted">{t('fd.run_estimated')}</small></> : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

/** Correção feita fora do app: marcar como resolvido (sai da matriz e da economia) ou reabrir. */
function Resolvido({ f, id, onDone }: { f: Finding; id: string; onDone: () => void }) {
  const { t } = useI18n()
  const [motivo, setMotivo] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  if (f.importado || !['aberto', 'resolvido_manual'].includes(f.status) || (f.anterior && f.status !== 'resolvido_manual')) return null
  const enviar = async (reabrir: boolean) => {
    setBusy(true); setErr('')
    try { await api(`/api/findings/${id}/resolvido`, { motivo, reabrir }); setMotivo(''); onDone() } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
  }
  const r = f.resolucao
  return (
    <section className="fd-sec resolvido-manual" id="resolvido-manual" data-status={f.status}>
      {f.status === 'resolvido_manual' && r ? <>
        <h3><CheckCircle2 size={16} /> {t('res.title_feito')}</h3>
        <p className="small">{t('res.feito', { quem: r.pessoa_email, quando: new Date(r.ts).toLocaleString() })}{r.motivo ? ` · ${r.motivo}` : ''}</p>
        <p className="muted small">{t('res.feito_nota')}</p>
        {!f.anterior && <button className="btn btn-ghost sm" id="btn-reabrir" disabled={busy} onClick={() => enviar(true)}><RotateCcw size={13} /> {t('res.reabrir')}</button>}
      </> : <>
        <h3>{t('res.title')}</h3>
        {r?.reaberto_pela_analise && <div className="travas"><div><AlertTriangle size={13} /> {t('res.reaberto', { quem: r.pessoa_email, quando: new Date(r.ts).toLocaleDateString() })}</div></div>}
        <p className="muted small">{t('res.hint')}</p>
        <div className="row">
          <input value={motivo} maxLength={500} onChange={(e) => setMotivo(e.target.value)} placeholder={t('res.motivo')} id="res-motivo" />
          <button className="btn btn-ghost sm" id="btn-resolvido" disabled={busy} onClick={() => enviar(false)}><CheckCircle2 size={13} /> {t('res.botao')}</button>
        </div>
      </>}
      {err && <div className="err small">{err}</div>}
    </section>
  )
}

function Steps({ ch }: { ch: Change | null }) {
  const { t } = useI18n()
  const st = ch?.estado
  const n = !ch ? 0 : st === 'proposta' || st === 'bloqueada' ? 1 : st === 'aguardando_aprovacao' ? 2 : st === 'revertida' ? 5 : 4
  const labels = [t('step.dry'), t('step.review'), t('step.approve'), t('step.exec'), t('step.audit'), t('step.revert')]
  return (
    <ol className="steps">
      {labels.map((l, i) => <li key={l} className={i < n ? 'done' : i === n ? 'cur' : ''}><i>{i + 1}</i>{l}</li>)}
    </ol>
  )
}

function ChangeView({ ch }: { ch: Change }) {
  const { t, tx } = useI18n()
  return (
    <div className={`change st-${ch.estado}`} id="change-view" data-estado={ch.estado}>
      <div className="change-head">
        <span className={`estado e-${ch.estado}`}>{t(`chg.${ch.estado}`)}</span>
        {ch.simulado && <span className="pill warn">{t('fd.simulated')}</span>}
        <code>{ch.change_id}</code>
        <span className="muted small">{t('fd.risk')}: {t(`risk.${ch.risco}`)}</span>
      </div>
      {ch.bloqueios?.length > 0 && <div className="travas">{ch.bloqueios.map((m, i) => <div key={i}><AlertTriangle size={13} /> {tx(m.msg)}</div>)}</div>}
      <h4>{t('fd.diff')}</h4>
      <table className="tbl diff">
        <thead><tr><th>{t('fd.field')}</th><th>{t('fd.before')}</th><th>{t('fd.after')}</th></tr></thead>
        <tbody>
          {ch.diff.map((x) => (
            <tr key={x.campo}><td><code>{x.campo}</code></td><td className="before"><pre>{pretty(x.antes)}</pre></td><td className="after"><pre>{pretty(x.depois)}</pre></td></tr>
          ))}
        </tbody>
      </table>
      <h4>{t('fd.impact')}</h4>
      <ul>{ch.impacto.map((i, k) => <li key={k}>{tx(i)}</li>)}</ul>
      <h4>{t('fd.rollback')}</h4>
      <p>{tx(ch.reversao)}</p>
      {ch.resultado && <div className={`result e-${ch.estado}`}><b>{t('fd.result')}:</b> {tx(ch.resultado)}</div>}
      <div className="who muted small">
        {t('fd.requested_by')}: {ch.solicitante?.email} {ch.aprovador && `· ${t('fd.approved_by')}: ${ch.aprovador.email}`}
        {ch.executor && ` · ${t('fd.executed_by')}: ${ch.executor}`}
        {ch.revertido_por && ` · ${t('fd.reverted_by')}: ${ch.revertido_por.email}`}
      </div>
      <div className="ua muted tiny">User-Agent: <code>{ch.user_agent}</code></div>
    </div>
  )
}

function pretty(v: any) {
  if (v === null || v === undefined) return '—'
  return typeof v === 'object' ? JSON.stringify(v, null, 1) : String(v)
}

function Drawer({ children, onClose }: { children: any; onClose: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [onClose])
  return (
    <div className="drawer-bg" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()}>
        <button className="icon-btn close" onClick={onClose} aria-label="close"><X size={18} /></button>
        {children}
      </aside>
    </div>
  )
}
