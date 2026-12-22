// Geometria da matriz facilidade × ganho (SVG próprio): escalas, agrupamento e bolhas. Sem React,
// para os testes no Node.
import type { MatrizPonto } from './api'

export const ESFORCOS = ['trivial', 'baixo', 'medio', 'alto'] as const
export const QUADRANTES = ['ganho_rapido', 'projeto', 'rotina', 'evitar'] as const
export type Quadrante = typeof QUADRANTES[number]
const FACEIS = ['trivial', 'baixo']

/** Acima disso, os achados viram um ponto por (check, workspace, esforço) com a economia somada. */
export const AGRUPAR_ACIMA = 30

export const VB = { w: 980, h: 540 }
export const AREA = { x0: 96, x1: 948, y0: 30, y1: 452 }
const R_MIN = 7, R_MAX = 28

export interface Bolha {
  key: string; check_id: string; workspace_nome: string | null; esforco: string; economia: number
  quadrante: Quadrante; ids: { id: string; economia: number; titulo: MatrizPonto['titulo'] }[]
  principal: string; x: number; y: number; r: number; agrupado: boolean
}

export function quadrante(valor: number, esforco: string, corte: number): Quadrante {
  const alto = valor > 0 && valor >= corte
  const facil = FACEIS.includes(esforco)
  return alto ? (facil ? 'ganho_rapido' : 'projeto') : (facil ? 'rotina' : 'evitar')
}

function hash(s: string) {
  let h = 0
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0
  return Math.abs(h)
}

/** Um grupo por (check, workspace, esforço). Sem agrupar, cada achado é um grupo de um. */
export function agrupar(pontos: MatrizPonto[], corte: number, forcar?: boolean) {
  const agrupa = forcar ?? pontos.length > AGRUPAR_ACIMA
  const grupos = new Map<string, Omit<Bolha, 'x' | 'y' | 'r'>>()
  for (const p of pontos) {
    const key = agrupa ? `${p.check_id}|${p.workspace_nome || ''}|${p.esforco}` : p.id
    const g = grupos.get(key) ?? {
      key, check_id: p.check_id, workspace_nome: p.workspace_nome, esforco: p.esforco, economia: 0,
      quadrante: p.quadrante, ids: [], principal: p.id, agrupado: agrupa,
    }
    g.economia += p.economia
    g.ids.push({ id: p.id, economia: p.economia, titulo: p.titulo })
    grupos.set(key, g)
  }
  return [...grupos.values()].map((g) => {
    g.ids.sort((a, b) => b.economia - a.economia)
    return {
      ...g, economia: Math.round(g.economia * 100) / 100, principal: g.ids[0].id,
      quadrante: g.ids.length > 1 ? quadrante(g.economia, g.esforco, corte) : g.quadrante,
    }
  })
}

/** Domínio log do ganho com folga, sempre contendo o corte. */
export function dominio(valores: number[], corte: number): [number, number] {
  const vs = [...valores, ...(corte > 0 ? [corte] : [])].filter((v) => v > 0)
  if (!vs.length) return [1, 10]
  const lo = Math.min(...vs), hi = Math.max(...vs)
  const a = Math.pow(10, Math.floor(Math.log10(lo / 1.6)))
  const b = Math.pow(10, Math.ceil(Math.log10(hi * 1.6)))
  return [a, b > a ? b : a * 10]
}

export function escalaY(dom: [number, number]) {
  const [a, b] = [Math.log10(dom[0]), Math.log10(dom[1])]
  return (v: number) => AREA.y1 - ((Math.log10(Math.max(v, dom[0])) - a) / (b - a || 1)) * (AREA.y1 - AREA.y0)
}

/** Marcas do eixo de ganho: potências de 10; com poucas décadas, também 2× e 5×. */
export function ticksY(dom: [number, number]): number[] {
  const out: number[] = []
  const decadas = Math.round(Math.log10(dom[1] / dom[0]))
  for (let d = dom[0]; d <= dom[1] * 1.0001; d *= 10) {
    out.push(d)
    if (decadas <= 3) for (const m of [2, 5]) if (d * m < dom[1]) out.push(d * m)
  }
  return out.sort((x, y) => x - y)
}

const BANDA = (AREA.x1 - AREA.x0) / ESFORCOS.length
export const xBanda = (i: number) => AREA.x0 + BANDA * (i + 0.5)
export const X_CORTE = AREA.x0 + BANDA * 2

export function layout(pontos: MatrizPonto[], corte: number, forcar?: boolean) {
  const grupos = agrupar(pontos, corte, forcar)
  const dom = dominio(grupos.map((g) => g.economia), corte)
  const y = escalaY(dom)
  const vmax = Math.max(...grupos.map((g) => g.economia), 1)
  const bolhas: Bolha[] = grupos.map((g) => {
    const i = Math.max(0, ESFORCOS.indexOf(g.esforco as typeof ESFORCOS[number]))
    // Deslocamento estável dentro da faixa de esforço, para os pontos não se sobreporem.
    const jit = ((hash(g.key) % 1000) / 1000 - 0.5) * BANDA * 0.62
    return { ...g, x: xBanda(i) + jit, y: y(g.economia), r: R_MIN + (R_MAX - R_MIN) * Math.sqrt(g.economia / vmax) }
  }).sort((a, b) => b.r - a.r)
  afastar(bolhas)
  return { bolhas, dom, y, ticks: ticksY(dom), yCorte: corte > 0 ? y(corte) : null, agrupado: grupos.some((g) => g.agrupado) }
}

/** Afasta bolhas sobrepostas só na horizontal (a altura é o ganho), sem sair da faixa de esforço. */
function afastar(bolhas: Bolha[], voltas = 60) {
  for (let v = 0; v < voltas; v++) {
    let mexeu = false
    for (let i = 0; i < bolhas.length; i++) {
      for (let j = i + 1; j < bolhas.length; j++) {
        const a = bolhas[i], b = bolhas[j]
        if (a.esforco !== b.esforco) continue
        const dx = b.x - a.x, dy = b.y - a.y, min = a.r + b.r + 2
        if (Math.abs(dy) >= min) continue
        const alvo = Math.sqrt(min * min - dy * dy)
        if (Math.abs(dx) >= alvo) continue
        const passo = (alvo - Math.abs(dx)) / 2 + 0.5, s = dx >= 0 ? 1 : -1
        a.x -= s * passo; b.x += s * passo
        mexeu = true
      }
    }
    for (const b of bolhas) {
      const c = xBanda(ESFORCOS.indexOf(b.esforco as typeof ESFORCOS[number]))
      b.x = Math.min(Math.max(b.x, c - BANDA / 2 + b.r + 2), c + BANDA / 2 - b.r - 2)
    }
    if (!mexeu) break
  }
}

export function rotulo(b: Pick<Bolha, 'check_id' | 'ids' | 'r'>) {
  const texto = b.check_id + (b.ids.length > 1 ? `·${b.ids.length}` : '')
  const fonte = Math.min(12.5, (2 * b.r - 5) / (texto.length * 0.62))
  return fonte >= 8 ? { texto, dentro: true, fonte } : { texto, dentro: false, fonte: 11 }
}

/** Retângulos dos quadrantes: fácil à esquerda, ganho alto em cima. */
export function quadrantesRect(yCorte: number | null) {
  const ym = yCorte ?? (AREA.y0 + AREA.y1) / 2
  return [
    { q: 'ganho_rapido' as Quadrante, x: AREA.x0, y: AREA.y0, w: X_CORTE - AREA.x0, h: ym - AREA.y0, ancora: 'start' as const },
    { q: 'projeto' as Quadrante, x: X_CORTE, y: AREA.y0, w: AREA.x1 - X_CORTE, h: ym - AREA.y0, ancora: 'end' as const },
    { q: 'rotina' as Quadrante, x: AREA.x0, y: ym, w: X_CORTE - AREA.x0, h: AREA.y1 - ym, ancora: 'start' as const },
    { q: 'evitar' as Quadrante, x: X_CORTE, y: ym, w: AREA.x1 - X_CORTE, h: AREA.y1 - ym, ancora: 'end' as const },
  ]
}
