import { useState } from 'react'
import { Columns3, ListOrdered, RefreshCw } from 'lucide-react'
import { Buscar, coincide, prioridad, Tarjeta } from '../pedidos'

export default function Tablero({ pedidos, t }) {
  const [buscar, consulta] = useState('')
  const [filtro, filtrar] = useState('Tablero')
  const [columnas, agrupar] = useState(false)
  const [cargando, esperar] = useState(false)
  const [sobre, resaltar] = useState(null)
  const [fase, elegir] = useState('')
  const filtros = {
    Tablero:p => !p.oculto,
    Pendientes:p => p.fase<5 && !p.oculto,
    Atrasados:p => p.fase<5 && t.dias(p.limite)<0,
    'Vencen hoy':p => p.fase<5 && t.dias(p.limite)===0,
    'Por revisar':p => p.modelo==='revisar' && p.fase===0,
    Enviados:p => p.fase===5 && !p.oculto,
    Ocultos:p => p.oculto,
    Todos:() => true
  }
  const lista = pedidos.filter(p => filtros[filtro](p) && coincide(p,buscar) &&
    (columnas || !fase || p.fase===Number(fase))).sort(prioridad)
  async function importar() {
    esperar(true)
    try {
      const r = await t.api('/api/shopify/importar', {method:'POST'})
      await t.cargar()
      window.renderPagina()
      t.toast(r.nuevos+' nuevos · '+r.fechas+' fechas actualizadas')
    } catch (e) { t.toast(e.message) } finally { esperar(false) }
  }
  function mover(e, indice) {
    e.preventDefault()
    resaltar(null)
    const p = pedidos.find(p => p.id===Number(e.dataTransfer.getData('application/x-pedido')))
    if (!p) return
    if (!indice && !p.custom) return t.toast('Los pedidos de catálogo no tienen modelo que revisar')
    t.mover(p.id, indice)
  }
  return <>
    <header className="head"><div><h1>Tablero</h1>
      <p className="today">{pedidos.filter(filtros.Pendientes).length} pendientes · {pedidos.filter(filtros.Atrasados).length} con retraso · {pedidos.filter(filtros['Vencen hoy']).length} para hoy</p>
    </div><div className="tools"><Buscar value={buscar} cambiar={consulta}/>
      <button className="btn btn-dark" onClick={importar} disabled={cargando}><RefreshCw size={16}/> {cargando?'Actualizando…':'Actualizar Shopify'}</button>
    </div></header>
    <div className="pestanas">{Object.entries(filtros).map(([nombre,mostrar]) =>
      <button key={nombre} aria-pressed={nombre===filtro} onClick={() => {filtrar(nombre); elegir('')}}>{nombre} <b>{pedidos.filter(mostrar).length}</b></button>)}</div>
    <div className="opciones">
      <div className="cambiar-vista">
        <button aria-pressed={!columnas} onClick={() => agrupar(false)}><ListOrdered size={17}/> Por vencimiento</button>
        <button aria-pressed={columnas} onClick={() => agrupar(true)}><Columns3 size={17}/> Por fases</button>
      </div>
      {!columnas && <select aria-label="Filtrar por fase" value={fase} onChange={e => elegir(e.target.value)}>
        <option value="">Todas las fases</option>{t.fases.map((f,i) => <option key={i} value={i}>{f.n}</option>)}
      </select>}
    </div>
    {columnas ? <div className="board">{t.fases.map((f,i) => {
      const grupo = lista.filter(p => p.fase === i)
      return <section className={'col'+(sobre===i?' over':'')} key={i} aria-label={f.n} onDragOver={e => { e.preventDefault(); resaltar(i) }}
        onDragLeave={e => { if(!e.currentTarget.contains(e.relatedTarget)) resaltar(null) }} onDrop={e => mover(e,i)}>
        <div className="col-head" style={{'--pc':f.c}}><div className="spool"/><div><h2>{f.n}</h2><span>{grupo.length}</span></div></div>
        {grupo.map(p => <Tarjeta key={p.id} p={p} t={t} columna/>)}
        {!grupo.length && <p className="empty">Suelta aquí un pedido</p>}
      </section>
    })}</div> : <div className="filas">
      {lista.map(p => <Tarjeta key={p.id} p={p} t={t}/>)}
      {!lista.length && <p className="vacio">No hay pedidos con estos filtros.</p>}
    </div>}
  </>
}
