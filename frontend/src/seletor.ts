// Regras do seletor de workspaces (sem React, para os testes no Node).
import type { Workspace } from './api'

const sem = (s: string) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()

/** Busca por nome, id ou propósito, sem diferenciar maiúsculas nem acentos. */
export function filtrar(all: Workspace[], busca: string): Workspace[] {
  const q = sem(busca.trim())
  if (!q) return all
  return all.filter((w) => sem(`${w.workspace_name || ''} ${w.workspace_id} ${w.proposito || ''}`).includes(q))
}

export type Rotulo = { tipo: 'todos' | 'um' | 'alguns' | 'nenhum'; nome?: string; n: number; total: number; proposito?: string | null }

export function rotulo(all: Workspace[], sel: string[]): Rotulo {
  const total = all.length
  if (!sel.length) return { tipo: 'nenhum', n: 0, total }
  if (total > 0 && all.every((w) => sel.includes(w.workspace_id))) return { tipo: 'todos', n: total, total }
  if (sel.length === 1) {
    const w = all.find((x) => x.workspace_id === sel[0])
    return { tipo: 'um', nome: w?.workspace_name || sel[0], n: 1, total, proposito: w?.proposito || null }
  }
  return { tipo: 'alguns', n: sel.length, total }
}

/** Seleção inicial: a salva da fonte; senão os workspaces da última análise (a tela abre com ela inteira); sem
 * análise, dados reais começam só no hub (a conta pode ter muitos workspaces) e o sintético com todos. */
export function padrao(fonte: string, ws: Workspace[], salvo?: string[] | null, analise?: string[] | null): string[] {
  const valido = (salvo || []).filter((w) => ws.some((x) => x.workspace_id === w))
  if (valido.length) return valido
  const daAnalise = (analise || []).filter((w) => ws.some((x) => x.workspace_id === w))
  if (daAnalise.length) return daAnalise
  return fonte === 'sintetico' ? ws.map((w) => w.workspace_id)
    : ws.filter((w) => w.hub || w.origens.includes('sintetico')).map((w) => w.workspace_id)
}
