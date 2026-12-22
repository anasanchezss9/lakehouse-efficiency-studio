export type Tela = 'carregando' | 'vazia' | 'fora' | 'analise'

// Ao trocar de fonte (ou de workspaces no filtro), a tela fica em "carregando" até chegar a última análise daquela
// fonte com aquele recorte: nunca mostra "nenhuma análise" antes da resposta, nem a análise de outra fonte ou de
// outros workspaces. `esperado` é a chave do que foi pedido (fonte e filtro); `carregada`, a do que chegou.
// "fora": nenhum dos workspaces escolhidos está na última análise da fonte.
export function telaDaFonte(fonte: string, carregada: string | null, scan: { fonte?: string; filtro?: { presentes: string[] } | null } | null,
  esperado: string = fonte): Tela {
  if (carregada !== esperado) return 'carregando'
  if (!scan || (scan.fonte || 'sintetico') !== fonte) return 'vazia'
  return scan.filtro && !scan.filtro.presentes.length ? 'fora' : 'analise'
}
