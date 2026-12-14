import { Search } from 'lucide-react'

export function prioridad(a, b) {
  if (a.fase === 5 && b.fase === 5) return (b.enviado_el || '').localeCompare(a.enviado_el || '') || a.id-b.id
  if (a.fase === 5 || b.fase === 5) return a.fase === 5 ? 1 : -1
  return (a.limite || '9999').localeCompare(b.limite || '9999') || a.id-b.id
}

export function coincide(p, texto) {
  const filtro = texto.trim().toLowerCase().replace(/^#/, '')
  return [p.cliente,p.producto,String(p.id)].some(v => v.toLowerCase().includes(filtro))
}

export function Buscar({ value, cambiar }) {
  return <label className="search"><Search size={17}/>
    <input type="search" aria-label="Buscar pedidos" placeholder="Cliente, producto o número" value={value} onChange={e => cambiar(e.target.value)}/>
  </label>
}

function Fotos({ p, t }) {
  return <div className="fotos-producto">{p.lineas.slice(0,4).map(l => {
    const fotos = t.fotosDeCliente(l)
    const src = l.personalizada ? (fotos.find(([k]) => /^foto principal/i.test(k)) || fotos[0])?.[1] : l.imagen
    return /^https?:\/\//.test(src) && <img className="foto-producto" key={l.id} src={src} alt={l.producto} loading="lazy" referrerPolicy="no-referrer"/>
  })}</div>
}

export function Tarjeta({ p, t, columna=false }) {
  const fase = t.fases[p.fase]
  const plazo = t.plazo(p)
  const accion = t.accionDe(p)
  const enviado = p.fase === 5
  const hoy = new Intl.DateTimeFormat('sv-SE', {timeZone:'Europe/Madrid'}).format(new Date())
  return <article className={'pedido '+(columna?'compacto':'')+(p.oculto?' oculto':'')} tabIndex={0}
    aria-label={'Pedido '+p.id+' de '+p.cliente} data-id={p.id} style={{'--u':plazo.u,'--pc':fase.c,'--fondo':plazo.ub}}
    onClick={() => t.abrir(p.id)} onKeyDown={e => { if(e.target === e.currentTarget && e.key === 'Enter') t.abrir(p.id) }}
    draggable={columna} onDragStart={e => e.dataTransfer.setData('application/x-pedido',String(p.id))}>
    <div className="vencimiento">
      {enviado ? <><span>Enviado el</span><strong>{p.enviado_el?.split('-').reverse().join('/') || 'Sin registrar'}</strong>
        {p.enviado_el === hoy && <b>HOY</b>}</> : <><strong>{plazo.txt}</strong><time dateTime={p.limite}>{p.limite ? t.fecha(p.limite) : 'Sin fecha'}</time></>}
    </div>
    <div className="identidad"><Fotos t={t} p={p}/><div>
      <h3>{p.cliente} <span className="num">#{p.id}</span></h3>
      <p>{p.producto}</p><small>Pedido el {t.fecha(p.creado)}</small>
    </div></div>
    <div className="fase-pedido">
      {!columna && <span className="phase-pill"><i/>{fase.n}</span>}
      {p.custom && !enviado && <span className="tag">Personalizada</span>}
      {p.cajas.total>0 && !enviado && (p.cajas.hechas===p.cajas.total ? <span className="tag tag-caja-ok">Caja hecha</span> : <span className="tag tag-caja">Caja pendiente</span>)}
      {p.oculto && <span className="tag">Oculto</span>}
    </div>
    <div onClick={e => e.stopPropagation()}>
      {accion.tipo === 'shopify' ? <a className="action" target="_blank" rel="noopener noreferrer" href={'/api/pedidos/'+p.id+'/abrir-shopify'}>{accion.txt}</a>
        : <button className="action" disabled={accion.tipo==='espera'} onClick={() => t.ejecutarAccion(p.id)}>{accion.txt}</button>}
    </div>
  </article>
}
