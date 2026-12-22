// Filtro global por workspace (sem React, para os testes no Node): o seletor recorta a última análise da fonte em
// todas as abas que dependem dela, e continua sendo o escopo da próxima análise.
import type { Workspace } from './api'
import { rotulo } from './seletor.ts'

export interface Filtro {
  pedidos: string[]; presentes: string[]; ausentes: string[]; total: number; analise_ws: string[]; completo: boolean
  gasto_por_ws: boolean; incompletos: string[]
}

/** Parâmetro `workspaces` das chamadas: vazio quando a seleção é "Todos" ou cobre todos os workspaces da análise que
 * o seletor lista (contas grandes: a lista tem só os primeiros, e a análise pode ter outros). */
export function chaveFiltro(all: Workspace[], sel: string[], analise?: string[] | null): string {
  if (!sel.length || rotulo(all, sel).tipo === 'todos') return ''
  const listados = (analise || []).filter((w) => !all.length || all.some((x) => x.workspace_id === w))
  if (listados.length && listados.every((w) => sel.includes(w))) return ''
  return [...new Set(sel)].sort().join(',')
}

/** Status do check para o rótulo do filtro da aba Achados: C08 e C22 saem da consulta do C07 e usam o status dele.
 * Na fonte Misto a chave do status leva a origem (`C07·real`). */
export function statusDoCheck<T>(status: Record<string, T>, check: string): T | undefined {
  const c = check === 'C08' || check === 'C22' ? 'C07' : check
  return status[c] || Object.entries(status).find(([k]) => k.startsWith(c + '·'))?.[1]
}

/** Sufixo de query string com o filtro (`&workspaces=...`), vazio sem filtro. */
export function qsFiltro(chave: string): string {
  return chave ? `&workspaces=${encodeURIComponent(chave)}` : ''
}

export type Cabecalho = { k: 'scan.last' | 'scan.anterior' | 'scan.last_recorte' | 'scan.fora'; n: number; total: number }

/** Texto do cabeçalho: a análise inteira (a última ou uma anterior escolhida no seletor), o recorte ("mostrando 1 de 200
 * workspaces") ou nenhum workspace dela. */
export function cabecalho(scan: { workspaces: string[]; filtro?: Filtro | null }, anterior = false): Cabecalho {
  const f = scan.filtro
  if (!f || f.completo) return { k: anterior ? 'scan.anterior' : 'scan.last', n: f ? f.total : scan.workspaces.length, total: f ? f.total : scan.workspaces.length }
  if (!f.presentes.length) return { k: 'scan.fora', n: 0, total: f.total }
  return { k: 'scan.last_recorte', n: f.presentes.length, total: f.total }
}

/** Avisos do recorte: workspaces escolhidos fora da análise, análise antiga sem gasto por workspace e listas cortadas na gravação. */
export function avisos(f?: Filtro | null): { k: string; n?: number }[] {
  if (!f || !f.presentes.length) return []
  const out: { k: string; n?: number }[] = []
  if (f.ausentes.length) out.push({ k: 'filtro.ausentes', n: f.ausentes.length })
  if (!f.gasto_por_ws) out.push({ k: 'filtro.antiga' })
  for (const l of f.incompletos) out.push({ k: `filtro.incompleto_${l}` })
  return out
}
