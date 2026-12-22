import { FileArchive, KeyRound, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Scan } from '../api'
import { conteudoDoPacote, fmtBytes, tamanhoEstimado, urlPacote } from '../exportar'
import { Lang, useI18n } from '../i18n'

/** "Exportar para análise": ZIP com os resultados para um especialista da Databricks avaliar as recomendações. */
export default function ExportDialog({ scan, fonte, filtro, onClose }: { scan: Scan; fonte: string; filtro: string; onClose: () => void }) {
  const { t, lang } = useI18n()
  const [anon, setAnon] = useState(true)
  const [idioma, setIdioma] = useState<Lang>(lang)
  const [baixando, setBaixando] = useState(false)
  const [err, setErr] = useState('')
  const [feito, setFeito] = useState<{ nome: string; exportId: string; anon: boolean; bytes: number } | null>(null)
  const [prog, setProg] = useState<{ etapa: string; pct: number } | null>(null)
  const vivo = useRef(true)
  useEffect(() => () => { vivo.current = false }, [])
  const c = conteudoDoPacote(anon)
  const estimado = useMemo(() => tamanhoEstimado(scan), [scan])

  async function erroDe(r: Response) {
    const j = await r.json().catch(() => ({}))
    return new Error(typeof j.detail === 'string' ? j.detail : r.statusText)
  }

  // Gera no servidor em segundo plano (análises grandes passam do tempo limite de uma requisição) e baixa quando fica pronto.
  async function exportar() {
    setErr(''); setFeito(null); setBaixando(true); setProg({ etapa: 'fila', pct: 0 })
    try {
      const r = await fetch(urlPacote(fonte, anon, idioma, scan.scan_id, filtro, '/iniciar'), { method: 'POST' })
      if (!r.ok) throw await erroDe(r)
      const { job_id } = await r.json()
      for (;;) {
        await new Promise((ok) => setTimeout(ok, 1000))
        if (!vivo.current) return
        const s = await fetch(`/api/export/pacote/status/${job_id}`)
        if (!s.ok) throw await erroDe(s)
        const st = await s.json()
        setProg({ etapa: st.etapa, pct: st.pct })
        if (st.erro) throw new Error(st.erro)
        if (st.pronto) {
          const a = document.createElement('a')
          a.href = `/api/export/pacote/baixar/${job_id}`; a.download = st.nome; a.click()
          setFeito({ nome: st.nome, exportId: st.export_id, anon, bytes: st.bytes })
          break
        }
      }
    } catch (e: any) { setErr(e.message) } finally { setBaixando(false); setProg(null) }
  }

  return (
    <div className="drawer-bg" onClick={onClose}>
      <div className="dialog card" id="export-dialog" role="dialog" aria-labelledby="export-title" onClick={(e) => e.stopPropagation()}>
        <button className="btn btn-ghost sm close" onClick={onClose} aria-label={t('exp.close')}><X size={16} /></button>
        <div className="card-kicker" id="export-title"><FileArchive size={14} /> {t('exp.title')}</div>
        <p className="small">{t('exp.intro')}</p>
        <div className="exp-row"><span className="muted small">{t('exp.analise')}</span>
          <b>{scan.iniciado_em.replace('T', ' ').slice(0, 16)} · {t(`fonte.${scan.fonte || fonte}`)} · {t('exp.n', { n: scan.findings.length, w: scan.workspaces.length })}</b>
          {filtro && scan.filtro && <p className="muted tiny" id="export-recorte">{t('exp.recorte', { n: scan.filtro.presentes.length, total: scan.filtro.total })}</p>}</div>
        <fieldset className="exp-row">
          <legend className="muted small">{t('exp.anon')}</legend>
          <label><input type="radio" name="anon" checked={anon} onChange={() => setAnon(true)} data-anon="sim" /> {t('exp.anon_sim')}</label>
          <label><input type="radio" name="anon" checked={!anon} onChange={() => setAnon(false)} data-anon="nao" /> {t('exp.anon_nao')}</label>
          <p className="muted tiny">{t(anon ? 'exp.anon_sim_tip' : 'exp.anon_nao_tip')}</p>
        </fieldset>
        <label className="exp-row"><span className="muted small">{t('exp.idioma')}</span>
          <select className="input" value={idioma} onChange={(e) => setIdioma(e.target.value as Lang)} id="export-lang">
            <option value="pt-BR">Português</option><option value="en">English</option>
          </select></label>
        <div className="exp-cols">
          <div><b className="small">{t('exp.sai')}</b><ul className="small">{c.sai.map((k) => <li key={k}>{t(k)}</li>)}</ul></div>
          <div><b className="small">{t('exp.nao_sai')}</b><ul className="small">{c.nao_sai.map((k) => <li key={k}>{t(k)}</li>)}</ul></div>
        </div>
        <p className="muted tiny" id="export-tamanho">{t('exp.tamanho', { t: fmtBytes(estimado) })}</p>
        {prog && (
          <div className="exp-prog" id="export-prog" role="progressbar" aria-valuenow={prog.pct} aria-valuemin={0} aria-valuemax={100}>
            <div className="exp-prog-bar"><span style={{ width: `${Math.max(prog.pct, 3)}%` }} /></div>
            <span className="small">{t(`exp.etapa.${prog.etapa}`)} · {prog.pct}%</span>
          </div>
        )}
        {err && <div className="err">{err}</div>}
        {feito && (
          <div className="flash" id="export-ok">
            {t('exp.ok', { nome: feito.nome })} <span className="muted small">({fmtBytes(feito.bytes)})</span>
            {feito.anon && feito.exportId && (
              <a className="btn btn-ghost sm" id="export-mapa" href={`/api/export/mapa/${feito.exportId}`}><KeyRound size={14} /> {t('exp.mapa')}</a>
            )}
            {feito.anon && <p className="muted tiny">{t('exp.mapa_tip')}</p>}
          </div>
        )}
        <div className="row-actions" style={{ justifyContent: 'flex-end', marginTop: 10 }}>
          <button className="btn btn-ghost" onClick={onClose}>{t('exp.close')}</button>
          <button className="btn btn-brand" id="export-go" onClick={exportar} disabled={baixando}><FileArchive size={15} /> {baixando ? t('exp.gerando') : t('exp.go')}</button>
        </div>
      </div>
    </div>
  )
}
