import { Fragment, useEffect, useRef, useState } from 'react'
import { Archive, ArrowLeft, CheckCheck, FileText, Mail, Paperclip, RefreshCw, Search, Send, Sparkles, X } from 'lucide-react'

const filtros = {
  'Por revisar': h => ['nuevo','borrador'].includes(h.estado),
  Respondidos: h => h.estado === 'enviado',
  Descartados: h => h.estado === 'descartado',
  Todos: () => true
}
const madrid = {timeZone:'Europe/Madrid'}
const momento = valor => new Date(valor+'Z')
const dia = valor => momento(valor).toLocaleDateString('es-ES',{...madrid,day:'numeric',month:'short',year:'numeric'})
const hora = valor => momento(valor).toLocaleTimeString('es-ES',{...madrid,hour:'2-digit',minute:'2-digit'})
// Por dónde salió nuestra última respuesta: desde el gestor, o fuera de él (web o móvil de Zoho/Gmail)
const BUZON = {zoho:'Zoho', gmail:'Gmail'}
const fuera = r => !!(r && BUZON[r.via])
const respondido = r => (fuera(r) ? 'Respondido en '+BUZON[r.via] : 'Respondido aquí')+' · '+dia(r.fecha).slice(0,-5)
function Avatar({ nombre }) {
  const partes = nombre.split('@')[0].split(/[ ._-]+/).filter(Boolean)
  return <span className="avatar" aria-hidden="true">{partes.slice(0,2).map(p => p[0].toUpperCase()).join('')}</span>
}

function Archivos({ lista, quitar }) {
  if (!lista.length) return null
  return <div className="archivos">{lista.map(a => {
    const url = '/api/adjuntos/'+a.id
    return <div key={a.id}><a href={url} target="_blank" rel="noopener">
      {a.tipo.startsWith('image/') && a.tipo!=='image/heic' ? <img src={url} alt={a.nombre} loading="lazy"/> : <FileText size={22}/>}
      <span>{a.nombre}</span></a>
      {quitar && <button aria-label={'Quitar '+a.nombre} onClick={() => quitar(a.id)}><X size={15}/></button>}
    </div>
  })}</div>
}

function Historial({ hilo }) {
  const lista = useRef(null)
  useEffect(() => { lista.current.scrollTop = lista.current.scrollHeight }, [hilo.id, hilo.mensajes.length])
  return <div className="historial" ref={lista} role="log" aria-label="Mensajes de la conversación">
    {hilo.mensajes.map((m,i) => <Fragment key={m.id+'-'+m.equipo}>
      {(!i || dia(m.fecha)!==dia(hilo.mensajes[i-1].fecha)) && <time className="separador">{dia(m.fecha)}</time>}
      <article className={'burbuja '+(m.equipo?'propia':'recibida')}>
        <header><b>{m.equipo ? m.autor || 'Taller' : hilo.nombre}</b> · {m.alias}{fuera(m) && <span className="via-fuera"> · enviado desde {BUZON[m.via]}</span>}</header>
        {m.asunto && <small>{m.asunto}</small>}
        {m.cita && <details><summary>Texto citado</summary><p>{m.cita}</p></details>}
        <p>{m.texto}</p>
        <Archivos lista={m.adjuntos}/>
        <footer><time>{hora(m.fecha)}</time>{m.equipo && <CheckCheck size={15} aria-label="Enviado"/>}</footer>
      </article>
    </Fragment>)}
  </div>
}

function leerArchivo(archivo) {
  return new Promise((ok, error) => {
    const lector = new FileReader()
    lector.onload = () => ok(lector.result)
    lector.onerror = () => error(new Error('No se pudo leer '+archivo.name))
    lector.readAsDataURL(archivo)
  })
}

function Respuesta({ hilo, ia, puede, t, refrescar }) {
  const c = hilo.actual
  const [texto, escribir] = useState(c.borrador || '')
  const [ocupado, esperar] = useState('')
  const [error, avisar] = useState('')
  const [editado, editar] = useState(false)
  const [guardado, guardar] = useState('')
  const [adjuntos, adjuntar] = useState(c.adjuntos.filter(a => a.pendiente))
  const cola = useRef(Promise.resolve())
  const ruta = '/api/correos/'+c.id+'/'
  const enviar = (accion, datos, method='POST') => t.api(ruta+accion,{method,body:JSON.stringify(datos)})
  function guardarTexto() {
    if (!editado) return
    editar(false)
    guardar('Guardando…')
    cola.current = cola.current.then(() => enviar('borrador',{texto},'PUT')).then(() => guardar('Guardado'))
      .catch(e => { guardar(''); avisar(e.message); t.toast(e.message) })
  }
  async function ejecutar(accion, trabajo) {
    if (ocupado) return
    esperar(accion)
    avisar('')
    try { await cola.current; await trabajo() }
    catch (e) { avisar(e.message) }
    finally { esperar('') }
  }
  async function cambiar(accion) {
    if (accion==='enviar' && !confirm('¿Enviar a '+c.de+' desde '+c.para+' con '+adjuntos.length+' adjuntos?')) return
    if (accion==='borrador' && texto.trim() && !confirm('¿Sustituir el texto actual por una nueva propuesta con todo el historial?')) return
    await ejecutar(accion, async () => {
      const datos = await enviar(accion,accion==='enviar'?{texto}:undefined)
      if (accion==='borrador') { escribir(datos.borrador); guardar(''); editar(false) }
      await refrescar(accion)
    })
  }
  async function subir(e) {
    const archivos = Array.from(e.target.files)
    e.target.value = ''
    await ejecutar('subir', async () => {
      for (const f of archivos) {
        if (f.size>15*1024*1024) throw new Error(f.name+' supera los 15 MB.')
        const datos = await enviar('adjuntos',{nombre:f.name,datos:await leerArchivo(f)})
        adjuntar(datos.adjuntos.filter(a => a.pendiente))
      }
    })
  }
  return <section className="responder">
    <div className="autor-respuesta"><b><Sparkles size={16}/> {c.autor_borrador==='ia' && !editado && !guardado?'Propuesta de IA':'Tu respuesta'}</b>
      <span>{guardado || c.para}</span></div>
    {c.nota_ia && <details className="nota-equipo" open={!!c.urgente}><summary>Nota para el equipo</summary>{c.nota_ia}</details>}
    {c.borrador && !c.autor_borrador && <small>Borrador anterior. Puedes actualizarlo con la conversación completa.</small>}
    <textarea aria-label="Respuesta al cliente" rows={4} maxLength={20000} value={texto} disabled={!!ocupado} onBlur={guardarTexto}
      onChange={e => { escribir(e.target.value); editar(true); guardar('') }} placeholder="Escribe una respuesta…"/>
    <Archivos lista={adjuntos} quitar={id => ejecutar('quitar',async () => {
      const datos = await enviar('adjuntos/'+id,undefined,'DELETE')
      adjuntar(datos.adjuntos.filter(a => a.pendiente))
    })}/>
    {error && <p role="alert">{error}</p>}
    <div className="barra-respuesta">
      {ia && <button className="mail-btn generar" disabled={!!ocupado} onClick={() => cambiar('borrador')}>
        <Sparkles size={16}/>{ocupado==='borrador'?'Preparando…':texto?'Rehacer con IA':'Generar con IA'}</button>}
      <label className="mail-btn"><Paperclip size={17}/> Adjuntar<input hidden type="file" accept="image/*,application/pdf" multiple disabled={!!ocupado} onChange={subir}/></label>
      <button className="mail-btn" disabled={!!ocupado} onClick={() => cambiar('descartar')}><Archive size={16}/> Descartar</button>
      <button className="btn btn-accent mail-btn" disabled={!!ocupado || !texto.trim() || !puede} onClick={() => cambiar('enviar')}>
        <Send size={16}/>{ocupado==='enviar'?'Enviando…':'Enviar'}</button>
    </div>
  </section>
}

export default function Correos({ t, contar }) {
  const [datos, actualizar] = useState(null)
  const [vista, filtrar] = useState('Por revisar')
  const [busqueda, buscar] = useState('')
  const [hilo, mostrar] = useState(null)
  const [cargando, esperar] = useState(false)
  const [error, avisar] = useState('')
  const peticion = useRef(0)
  async function abrir(id) {
    const numero = ++peticion.current
    avisar('')
    try {
      const r = await t.api('/api/conversaciones/'+id)
      if (numero===peticion.current) mostrar(r)
    } catch (e) { if (numero===peticion.current) avisar(e.message) }
  }
  async function listar() {
    const r = await t.api('/api/conversaciones')
    actualizar(r)
    contar(r.conversaciones.filter(filtros['Por revisar']).length)
    return r.conversaciones
  }
  useEffect(() => {
    listar().then(lista => {
      const id = Number(new URLSearchParams(location.search).get('correo'))
      if (id) { filtrar('Todos'); abrir(id) }
      else if (matchMedia('(min-width: 861px)').matches) {
        const primero = lista.find(filtros['Por revisar'])
        if (primero) abrir(primero.id)
        else filtrar('Todos')
      }
    }).catch(e => avisar(e.message))
    const intervalo = setInterval(() => { if (!document.hidden) listar().catch(e => avisar(e.message)) },60000)
    return () => clearInterval(intervalo)
  }, [])
  function volver() { peticion.current++; mostrar(null) }
  async function sincronizar() {
    esperar(true)
    avisar('')
    try {
      const r = await t.api('/api/correos/sincronizar',{method:'POST'})
      await listar()
      t.toast(r.nuevos+' mensajes nuevos')
    } catch (e) { avisar(e.message) } finally { esperar(false) }
  }
  async function refrescar(accion, previo) {
    const lista = await listar()
    if (previo !== peticion.current) return
    if (accion==='descartar') {
      volver()
      t.toast('Conversación descartada')
      const siguiente = lista.find(filtros[vista])
      if (siguiente && matchMedia('(min-width:861px)').matches) abrir(siguiente.id)
    } else {
      if (accion==='enviar') { t.toast('Respuesta enviada'); filtrar('Respondidos') }
      await abrir(hilo.id)
    }
  }
  const lista = datos?.conversaciones || []
  const pendientes = lista.filter(filtros['Por revisar']).length
  const visibles = lista.filter(h => filtros[vista](h) && [h.nombre,h.de,h.asunto,h.vista,'#'+h.pedido_id]
    .some(campo => campo?.toLowerCase().includes(busqueda.toLowerCase().trim())))
  const vigente = lista.find(h => h.de.toLowerCase()===hilo?.de.toLowerCase())
  const version = peticion.current
  return <div className={'correo '+(hilo?'abierto':'')}>
    <header className="head"><div><h1>Correos</h1><p className="today">{pendientes} {pendientes===1?'conversación':'conversaciones'} por revisar</p></div>
      <button className="btn btn-dark mail-btn" disabled={cargando || !(datos?.zoho || datos?.gmail)} onClick={sincronizar}><RefreshCw size={16}/>{cargando?'Sincronizando…':'Sincronizar correo'}</button>
    </header>
    {error && <p role="alert">{error}</p>}
    {datos && !datos.zoho && <p>Zoho está desconectado.</p>}
    {datos && !datos.gmail && <p>Gmail está desconectado: lo que llegue solo a casitu3d@gmail.com no aparece aquí.</p>}
    {datos && !datos.ia && <p>Los borradores de IA están desactivados.</p>}
    <div className="bandeja">
      <section className="contactos">
        <label className="search"><Search size={16}/><input aria-label="Buscar conversación" type="search" placeholder="Buscar cliente, asunto o pedido" value={busqueda} onChange={e => buscar(e.target.value)}/></label>
        <div className="vistas-correo">{Object.keys(filtros).map(f => <button key={f} aria-pressed={vista===f} onClick={() => {filtrar(f); volver()}}>{f}</button>)}</div>
        <div className="contactos-lista">{visibles.map(h => <button className={'contacto'+(h.respondido ? fuera(h.respondido) ? ' resp-fuera' : ' resp-gestor' : '')} key={h.id} aria-current={hilo?.id===h.id} onClick={() => abrir(h.id)}>
          <Avatar nombre={h.nombre}/><span><span className="cab-contacto"><b>{h.nombre}</b><time>{dia(h.fecha)===new Date().toLocaleDateString('es-ES',{...madrid,day:'numeric',month:'short',year:'numeric'})?hora(h.fecha):dia(h.fecha).slice(0,-5)}</time></span>
          <span className="extracto">{h.equipo?'Tú · ':''}{h.vista || h.asunto}</span>
          <span className="marcas">{h.pedido_id && <b>#{h.pedido_id}</b>}{!!h.urgente && filtros['Por revisar'](h) && <b className="prioritario">Urgente</b>}{h.estado==='borrador' && <b>Borrador</b>}
            {h.estado==='enviado' && h.respondido && <b className={fuera(h.respondido) ? 'fuera' : 'aqui'} title={fuera(h.respondido) ? 'Contestado desde '+BUZON[h.respondido.via]+', fuera del gestor' : 'Contestado desde el gestor'}>{respondido(h.respondido)}</b>}</span></span>
        </button>)}
        {!visibles.length && <p className="sin-hilos">{datos?'Sin conversaciones en esta vista.':'Cargando conversaciones…'}</p>}</div>
      </section>
      {hilo ? <section className="dialogo">
        <header className="cab-hilo"><button className="volver" onClick={volver} aria-label="Volver a conversaciones"><ArrowLeft size={20}/></button>
          <Avatar nombre={hilo.nombre}/><div><b>{hilo.nombre}</b><small>{hilo.de}</small></div>
          {hilo.actual.pedido && <button className="btn btn-sm" onClick={() => t.abrir(hilo.actual.pedido.id)}>Pedido #{hilo.actual.pedido.id}</button>}
        </header>
        <Historial hilo={hilo}/>
        {vigente && (vigente.id!==hilo.id || vigente.estado!==hilo.estado && !filtros['Por revisar'](vigente))
          ? <button className="btn" onClick={() => abrir(vigente.id)}>La conversación ha cambiado · Ver últimos mensajes</button>
          : filtros['Por revisar'](hilo) ? <Respuesta key={hilo.id} hilo={hilo} ia={datos.ia} puede={hilo.actual.origen==='gmail' ? datos.gmail : datos.zoho} t={t} refrescar={a => refrescar(a, version)}/>
          : <p className="cerrado">{hilo.estado==='descartado' ? 'Conversación descartada'
            : !hilo.respondido ? 'Conversación respondida'
            : fuera(hilo.respondido) ? 'Respondida fuera del gestor, desde '+BUZON[hilo.respondido.via]+', el '+dia(hilo.respondido.fecha)+' a las '+hora(hilo.respondido.fecha)
            : 'Respondida desde el gestor'+(hilo.respondido.autor ? ' por '+hilo.respondido.autor : '')+' el '+dia(hilo.respondido.fecha)+' a las '+hora(hilo.respondido.fecha)}</p>}
      </section> : <div className="elige"><Mail size={32}/>Selecciona una conversación</div>}
    </div>
  </div>
}
