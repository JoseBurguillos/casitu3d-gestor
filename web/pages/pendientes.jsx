import { useState } from 'react'
import { Buscar, coincide, prioridad, Tarjeta } from '../pedidos'

export default function Pendientes({ pedidos, t }) {
  const [buscar, consulta] = useState('')
  const lista = pedidos.filter(p => p.fase<5 && !p.oculto && coincide(p,buscar)).sort(prioridad)
  const grupos = ['Atrasados','Hoy','Mañana','Próximos 7 días','Más adelante']
  function grupo(p) {
    const d = t.dias(p.limite)
    if (d<0) return 0
    if (d<=1) return d+1
    return d<=7 ? 3 : 4
  }
  return <>
    <header className="head"><div><h1>Pendientes</h1><p className="today">{lista.length} por terminar</p></div><Buscar value={buscar} cambiar={consulta}/></header>
    {grupos.map((nombre,i) => {
      const filas = lista.filter(p => grupo(p)===i)
      return filas.length>0 && <section className="group" key={nombre}><h2>{nombre} <span>{filas.length}</span></h2>
        <div className="filas">{filas.map(p => <Tarjeta key={p.id} p={p} t={t}/>)}</div></section>
    })}
    {!lista.length && <p className="vacio">No hay pedidos pendientes con estos filtros.</p>}
  </>
}
