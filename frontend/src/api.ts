import type { ImportMeta } from './exportar'
import type { Filtro } from './filtro'
export type L10n = { 'pt-BR': string; en: string }
/** Filtro com que a aba Achados abre quando outra tela leva até ela (ex.: um ponto agrupado da matriz). */
export interface FiltroAchados { check?: string; ws?: string }

export interface Motivo { k: string; msg: L10n }
export interface Evidence { k: string; v: any; u: string }
export interface Disponibilidade {
  passo_a_passo: boolean; automatico: boolean; motivos: Motivo[]; acao: string | null; risco: string | null
  titulo: L10n | null; simulado_provavel: boolean
}
export interface Finding {
  id: string; check_id: string; categoria: string; severidade: string; workspace_id: string; workspace_nome: string
  workspace_url: string; workspace_proposito?: string | null; objeto_tipo: string; objeto_id: string; objeto_nome: string; titulo: L10n; resumo: L10n
  evidencia: Evidence[]; economia_mensal: number; economia_liquida?: number; custo_ref?: string; confianca: string; amostra: string; esforco: string; prioridade: number
  acao: { tipo: string; params: Record<string, any> } | null; recomendacao: string; travas: Motivo[]; link: string
  extra: Record<string, any>; disponibilidade: Disponibilidade
  origem: 'real' | 'sintetico' | 'importado'; importado?: boolean; status: 'aberto' | 'resolvido' | 'resolvido_simulado' | 'resolvido_manual'
  area?: string | null
  estado_atual?: Record<string, any>
  recente?: Recente
  resolucao?: Resolucao
  anterior?: boolean
}
/** Custo do objeto nos últimos 7 dias contra a média do período da análise (valores mensais na moeda). */
export interface Recente { dias: number; desde: string; custo_mensal_periodo: number; custo_mensal_7d: number; queda: boolean; ativo: boolean; ultimo_dia: string }
export interface Resolucao { finding_id: string; estado: 'resolvido' | 'reaberto'; pessoa_email: string; motivo: string; ts: string; reaberto_pela_analise?: boolean }
export interface AnaliseGravada { scan_id: string; iniciado_em: string; dias: number; workspaces: number; pessoa_email: string; achados: number; ultima: boolean }
export interface TableUse {
  tabela: string; workspace_id: string; workspace_nome: string; produtor_tipo: string; produtor_id: string
  produtor_nome: string; escritas_dia: number; leituras_dia: number; escritas_por_leitura: number; leituras_janela: number
  dias_com_escrita: number; leitores_distintos: number; ativos_bi_e_genie: number; pipelines_consumidores: number
  custo_mensal: number; custo_anual: number; custo_mensal_30min: number; custo_mensal_60min: number
  ultima_escrita: string | null; ultima_leitura: string | null
}
export interface CheckStatus { status: 'ok' | 'sem_acesso' | 'erro' | 'desligado'; achados: number; linhas?: number; erro?: string; parcial?: string[]; fonte_desconto?: string; desconto?: number; fonte_vm?: string; nome: L10n; categoria: string; seg: number; origem?: string }
export interface InventoryRow {
  origem: string; workspace_id: string; workspace: string; cluster_id: string; cluster: string; tipo: string; dono: string
  driver: number; workers: string; tipo_no_driver: string; tipo_no_worker: string; runtime: string; policy_id: string
  modo_acesso: string; auto_termination_min: number; horas_ligado: number; cpu_media: number | null; cpu_p95: number | null
  mem_media: number | null; workers_vistos: number; jobs: number; exemplos_jobs: string[]; area: string; custo_dbu_mensal: number
}
export interface MatrizPonto {
  id: string; check_id: string; esforco: string; peso: number; economia: number; quadrante: 'ganho_rapido' | 'projeto' | 'rotina' | 'evitar'
  workspace_nome: string | null; area: string | null; titulo: L10n; automatico: boolean
}
export interface Matriz { corte_ganho: number; faceis: string[]; pontos: MatrizPonto[]; por_quadrante: Record<string, { achados: number; economia: number }> }
export interface RecorteC02 {
  origem: string; policy_id: string; policy_nome: string; area: string; workflows: boolean; clusters: number
  custo_mensal: number; economia_mensal: number; jobs: number
}
export interface Scan {
  scan_id: string; iniciado_em: string; pessoa_email: string; workspaces: string[]; dias: number; elapsed_s: number
  status: Record<string, CheckStatus>; findings: Finding[]; tabelas: (TableUse & { origem?: string })[]; fonte: string
  inventario?: InventoryRow[]
  // Totais da aba Tabelas antes do corte de gravação (a lista `tabelas` guarda até 3.000 + 50 por workspace).
  tabelas_totais?: { total: { tabelas: number; sem_leitura: Record<string, { n: number; custo: number }> } } | null
  importado?: ImportMeta
  matriz?: Matriz
  aviso_carga?: string
  recorte_c02?: RecorteC02[]
  cascata?: { bruto: number; liquido: number; sobreposicao: number; fora_confianca_baixa?: number; passos: { check_id: string; bruto: number; liquido: number; achados: number }[] }
  ao_vivo?: { ativo: boolean; lido_em?: string; resolvidos?: number; achados?: number; erros?: string[] }
  // Gasto e % all-purpose ficam null no recorte de uma análise anterior ao gasto guardado por workspace.
  overview: {
    gasto_mensal: number | null; por_tipo: Record<string, number>; por_workspace: Record<string, number>; economia_mensal: number
    economia_por_categoria: Record<string, number>; pct_all_purpose: number | null; achados: number; acionaveis: number; resolvidos?: number
  }
  filtro?: Filtro | null
  tempestividade_n?: number
  anterior?: boolean
}
export interface Workspace {
  workspace_id: string; workspace_name: string; workspace_url: string; hub: boolean; executor: boolean; origens: string[]
  proposito?: string | null; proposito_sugerido?: string | null; proposito_fonte?: 'admin' | 'inferido' | null
}
export interface PublicConfig {
  modo: 'demo' | 'producao'; preset_demo: string; organizacao: { nome: string; nome_real?: string; logo: string }; cloud: string; regiao: string
  idioma_padrao: 'pt-BR' | 'en'; tema: 'neutro' | 'databricks'; moeda: string; cambio: number; desconto: number
  tag_chargeback: { chave: string; valores: string[] }; orquestrador_externo: string
  grupos: { usuarios: string; aprovadores: string; admins: string }; workspace_hub: string; warehouse_id: string
  llm_endpoint: string; schema_app: string; schema_fontes: string; fonte_dados: string; fontes_disponiveis: string[]
  executor: { nome: string; configurado: boolean; workspaces: string[] }
  modo_automatico: { global: string; por_acao: Record<string, string> }
  aprovacao: { duas_pessoas_riscos: string[]; exigir_numero_mudanca: boolean }; periodo_padrao_dias: number
}
export interface AppConfig {
  versao: string; config: PublicConfig; pessoa: { email: string; papeis: string[]; origem_grupos: string }
  importado?: ImportMeta | null
  adaptador: { cloud: string; nome: string }
  status: {
    sp_leitor: string; sp_executor: string; executor_configurado: boolean; store_ok: boolean; n_workspaces: number | null
    ultimas_acoes: { ts: string; evento: string; change_id: string; pessoa: string }[]; escopos: string[]
  }
}
export interface Change {
  change_id: string; finding_id: string; acao: string; risco: string; titulo: L10n; estado: string; simulado: boolean
  bloqueios: Motivo[]; antes: Record<string, any>; depois: Record<string, any>; diff: { campo: string; antes: any; depois: any }[]
  estado_lido: Record<string, any>; estado_apos?: Record<string, any>; impacto: L10n[]; reversao: L10n; reinicia: boolean
  duas_pessoas: boolean; exige_aprovacao?: boolean; solicitante: { email: string } | null; aprovador: { email: string } | null; executor: string | null
  numero_mudanca: string | null; resultado: L10n | null; criado_em: string; atualizado_em: string; user_agent: string
  mensagem_dono: L10n | null; objeto_nome: string; workspace_nome: string; revertido_por?: { email: string }
}
export interface AuditEvent {
  evento_id: string; ts: string; evento: string; change_id: string; finding_id: string; modo: string
  pessoa_email: string; executor: string; detalhes: Record<string, any>
}

export class ApiError extends Error {
  motivos?: Motivo[]
  constructor(msg: string, motivos?: Motivo[]) { super(msg); this.motivos = motivos }
}

export async function api<T = any>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const t = await r.text()
  let j: any
  try { j = t ? JSON.parse(t) : {} } catch { j = { detail: t } }
  if (!r.ok) throw new ApiError(typeof j.detail === 'string' ? j.detail : r.statusText, j.motivos)
  return j as T
}

export interface Progresso {
  feitos: number; total: number; pct: number; eta_s: number; decorrido_s: number; estimativa_s?: number; base?: string
  etapa: { id: string; nome: L10n; origem: string | null } | null
}
export interface Estimativa {
  total_s: number; base: 'historico' | 'padrao'; n_analises: number; escala: number; cobertura: number; passos: number
  origens: string[]; workspaces: number; dias: number; fonte: string
}

/** Roda um trabalho demorado e acompanha /api/jobs/{id}; `onProgress` recebe o texto e, se houver, o progresso estruturado. */
export async function job<T = any>(path: string, body: unknown, onProgress?: (p: string, prog?: Progresso) => void): Promise<T> {
  const { job_id } = await api<{ job_id: string }>(path, body)
  return aguardar<T>(job_id, onProgress)
}

/** Acompanha um trabalho já iniciado até terminar. */
export async function aguardar<T = any>(job_id: string, onProgress?: (p: string, prog?: Progresso) => void): Promise<T> {
  for (;;) {
    await new Promise((r) => setTimeout(r, 1200))
    const j = await api(`/api/jobs/${job_id}`)
    if (onProgress && (j.progress || j.progresso)) onProgress(j.progress || '', j.progresso)
    if (j.state === 'done') return j.result as T
    if (j.state === 'error') throw new ApiError(j.error)
  }
}

export interface CatalogoCheck {
  id: string; nome: L10n; categoria: string; emite: string[]; system_tables: string[]; apis: string[]; grava: string[]
  arquivos: { nome: string; sql: string; modelo: string; system_tables: string[]; usa_custo: boolean }[]
  limiares: Record<string, Record<string, any>>; audit_verboso: boolean; informativo: boolean; timeout_s: number | null
  acoes: { tipo: string; titulo: L10n; risco: string; objetos: string[]; automatico_ligado: boolean }[]
  desligado_em: string[]; duracao: { media_s: number; max_s: number; analises: number } | null
}
export interface CatalogoTecnico {
  checks: CatalogoCheck[]; componentes: { id: string; nome: L10n; valor: string; detalhe: L10n }[]
  system_tables: string[]; schema_fontes: string; paralelismo: number; fonte: string; sintetico: boolean
}

export interface CustoAnalise { volume: number; duracao_s: number; custo: number; workspaces?: number; workspace_id?: string; nome?: string }
export interface CustoApp {
  moeda: string; cambio: number; desconto: number; fonte_desconto: 'account_prices' | 'parametro'; fonte: string; calculado_em: string
  avisos: string[]; variaveis_mes: number; identidade: { app: string; sp: string; jobs: string[] }
  app_fixo: { dbu_h: number; preco_dbu: number; sku: string | null; mensal_ligado: number; mensal_expediente: number }
  medido: null | {
    dias: number; dias_observados: number; desde: string | null; total_periodo: number; mensal_equivalente: number
    analises_periodo: number; por_analise: number | null; bytes_por_analise: number | null
    app: { dbu: number; valor: number; horas: number; dbu_h: number | null; tamanho: string | null; sku: string | null }
    warehouse: { valor_total: number; dbu_total: number; parcela: number; valor_app: number; sku: string | null; consultas_app: number
      consultas_total: number; task_s_app: number; task_s_total: number; dur_s_app: number; bytes_app: number; consultas_outros: number
      task_s_outros: number; medido: boolean }
    ia: { dbu: number; valor: number; fonte: 'billing' | 'estimativa'; chamadas?: number }
    jobs: { dbu: number; valor: number }
    tabelas: { bytes: number; por_tabela: { tabela: string; bytes: number; arquivos: number; ausente?: boolean }[] }
    por_check?: { check_id: string; consultas: number; task_s: number; pct_task: number; bytes: number; task_s_por_execucao: number
      dur_s_por_execucao: number; bytes_por_execucao: number }[]
  }
  projecao: null | {
    origem: string; total_workspaces: number
    referencia: { duracao_s: number; volume: number; workspaces: number; base: 'historico' | 'padrao'; analises: number }
    warehouse: { id: string; nome: string | null; tipo: string | null; tamanho: string | null; auto_stop: number | null; dbu_h: number
      preco_dbu: number; custo_hora: number; cauda_h: number }
    escopos: Record<string, CustoAnalise>
    cenarios: { id: string; analises_mes: number; um_workspace: number; todos: number; total_um: number; total_todos: number }[]
    por_workspace: (CustoAnalise & { workspace_id: string; nome: string })[]
  }
  recomendacoes: { id: string; ok: boolean; [k: string]: any }[]
  premissas: Record<string, any>
}
