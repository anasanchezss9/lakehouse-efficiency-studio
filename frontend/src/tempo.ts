/** Duração em minutos para "cerca de N min" (arredonda para cima); abaixo de 1 min, `lt1`. */
export function minutos(s: number | null | undefined): { lt1: boolean; n: number } {
  const v = Math.max(Number(s) || 0, 0)
  return v < 60 ? { lt1: true, n: 1 } : { lt1: false, n: Math.ceil(v / 60) }
}
