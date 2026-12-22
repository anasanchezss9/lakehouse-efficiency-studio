// Tela cheia de um diagrama: Fullscreen API no container e, sem ela (iframe sem permissão, navegador antigo),
// um overlay que ocupa a janela inteira. Esc ou o mesmo botão saem. Sem React aqui, para testar no Node.

export interface DocTela {
  fullscreenEnabled?: boolean
  fullscreenElement?: unknown
  exitFullscreen?: () => Promise<void>
  addEventListener: (ev: string, fn: (e: any) => void) => void
  removeEventListener: (ev: string, fn: (e: any) => void) => void
}
export interface ElTela { requestFullscreen?: () => Promise<void>; classList: { toggle: (c: string, on: boolean) => void } }

export const CLASSE = 'tela-cheia'
export const CLASSE_OVERLAY = 'tela-cheia-overlay'

export class TelaCheia {
  ativa = false
  modo: 'api' | 'overlay' | null = null
  private ouvintes: ((ativa: boolean) => void)[] = []
  private doc: DocTela
  private alvo: () => ElTela | null

  constructor(doc: DocTela, alvo: () => ElTela | null) {
    this.doc = doc
    this.alvo = alvo
    this.aoMudar = this.aoMudar.bind(this)
    this.aoTecla = this.aoTecla.bind(this)
    doc.addEventListener('fullscreenchange', this.aoMudar)
    doc.addEventListener('keydown', this.aoTecla)
  }

  ouvir(fn: (ativa: boolean) => void) { this.ouvintes.push(fn) }

  get suportaApi() {
    const el = this.alvo()
    return !!(this.doc.fullscreenEnabled && el && typeof el.requestFullscreen === 'function')
  }

  async entrar() {
    const el = this.alvo()
    if (!el || this.ativa) return
    if (this.suportaApi) {
      try {
        await el.requestFullscreen!()
        this.definir(true, 'api')
        return
      } catch { /* sem permissão (iframe) ou gesto inválido: cai no overlay */ }
    }
    this.definir(true, 'overlay')
  }

  async sair() {
    if (!this.ativa) return
    if (this.modo === 'api' && this.doc.fullscreenElement && this.doc.exitFullscreen) {
      try { await this.doc.exitFullscreen() } catch { /* já saiu */ }
    }
    if (this.ativa) this.definir(false, null)  // o fullscreenchange pode ter saído antes
  }

  alternar() { return this.ativa ? this.sair() : this.entrar() }

  destruir() {
    this.doc.removeEventListener('fullscreenchange', this.aoMudar)
    this.doc.removeEventListener('keydown', this.aoTecla)
    if (this.ativa) this.definir(false, null)
  }

  // Esc na Fullscreen API: o navegador sai sozinho e avisa por fullscreenchange.
  private aoMudar() {
    if (this.modo === 'api' && !this.doc.fullscreenElement) this.definir(false, null)
  }

  private aoTecla(e: { key?: string }) {
    if (e.key === 'Escape' && this.ativa && this.modo === 'overlay') this.definir(false, null)
  }

  private definir(ativa: boolean, modo: 'api' | 'overlay' | null) {
    const el = this.alvo()
    el?.classList.toggle(CLASSE, ativa)
    el?.classList.toggle(CLASSE_OVERLAY, ativa && modo === 'overlay')
    this.ativa = ativa
    this.modo = modo
    this.ouvintes.forEach((f) => f(ativa))
  }
}
