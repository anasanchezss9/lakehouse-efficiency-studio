import { Expand, Shrink } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../i18n'
import { TelaCheia } from '../telaCheia'

/** Tela cheia para o container de um diagrama: `ref` vai no container, `alternar` no botão. */
export function useTelaCheia<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [ativa, setAtiva] = useState(false)
  const tc = useRef<TelaCheia | null>(null)
  useEffect(() => {
    const x = new TelaCheia(document as any, () => ref.current as any)
    x.ouvir(setAtiva)
    tc.current = x
    return () => x.destruir()
  }, [])
  return { ref, ativa, alternar: () => { void tc.current?.alternar() } }
}

export function BotaoTelaCheia({ ativa, alternar, className = 'icon-btn', id }: { ativa: boolean; alternar: () => void; className?: string; id?: string }) {
  const { t } = useI18n()
  const rotulo = t(ativa ? 'tc.sair' : 'tc.entrar')
  return (
    <button type="button" className={className} id={id} onClick={alternar} title={rotulo} aria-label={rotulo} aria-pressed={ativa}>
      {ativa ? <Shrink size={15} /> : <Expand size={15} />}
    </button>
  )
}
