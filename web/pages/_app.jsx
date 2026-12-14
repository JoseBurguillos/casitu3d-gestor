import Head from 'next/head'
import Script from 'next/script'
import { useEffect, useState } from 'react'
import { CalendarDays, LayoutDashboard, ListChecks, Mail, LogOut } from 'lucide-react'
import '../index.css'
import '../pendientes.css'
import '../calendario.css'
import '../tablero.css'
import '../panel.css'
import '../correo.css'

const secciones = [
  ['tablero', 'Tablero', LayoutDashboard],
  ['pendientes', 'Pendientes', ListChecks],
  ['calendario', 'Calendario', CalendarDays],
  ['correos', 'Correos', Mail],
]

export default function Aplicacion({ Component, router }) {
  const pagina = router.pathname.slice(1) || 'login'
  const [datos, actualizar] = useState(null)
  const [fallo, error] = useState('')
  const [porLeer, contar] = useState(0)
  useEffect(() => {
    document.body.dataset.page = pagina
    if (pagina === 'login') return
    const t = window.taller
    t.montarFicha()
    window.renderPagina = () => actualizar(t.estado())
    t.cargar().then(() => {
      window.renderPagina()
      const id = new URLSearchParams(location.search).get('pedido') || sessionStorage.getItem('abrir')
      if (id) {
        sessionStorage.removeItem('abrir')
        t.abrir(id)
      }
    }).catch(e => error(e.message))
    const reloj = setInterval(window.renderPagina, 60000)
    return () => { clearInterval(reloj); delete window.renderPagina }
  }, [pagina])
  useEffect(() => {
    if (datos?.usuario) window.taller.controlesPwa()
  }, [datos?.usuario?.nombre])
  if (pagina === 'login') return <Component/>
  const titulo = secciones.find(([ruta]) => ruta === pagina)?.[1]
  const pendientes = datos?.pedidos.filter(p => p.fase < 5 && !p.oculto) || []
  const contadores = {
    tablero: pendientes.filter(p => p.modelo === 'revisar' && !p.fase).length,
    pendientes: pendientes.length,
    calendario: pendientes.filter(p => window.taller.dias(p.limite) <= 0).length,
    correos: porLeer
  }
  return <div className="app">
    <Head><title>{titulo+' · Casi Tú 3D'}</title></Head>
    <Script type="module" src="https://ajax.googleapis.com/ajax/libs/model-viewer/4.0.0/model-viewer.min.js"/>
    <aside className="side">
      <div className="brand"><img className="brand-logo" src="/marca/logo.png" alt="Casi Tú 3D"/></div>
      <nav className="nav">{secciones.map(([ruta, texto, Icono]) =>
        <a key={ruta} aria-current={ruta === pagina ? 'page' : undefined} href={'/panel/'+ruta+'.html'}>
          <Icono size={18}/>{texto}{contadores[ruta] > 0 && <small>{contadores[ruta]}</small>}
        </a>)}</nav>
      <div className="side-foot">
        <b>{datos?.usuario.nombre}</b>
        <a className="linkbtn" href="/seguimiento" target="_blank" rel="noopener">Ver seguimiento</a>
        <div id="pwa-opciones"/>
        <button className="linkbtn" onClick={() => window.taller.cerrarSesion()}><LogOut size={15}/> Cerrar sesión</button>
      </div>
    </aside>
    <main className="main">
      <div id="pwa-inicio"/>
      {fallo ? <p role="alert">{fallo} <button className="btn" onClick={() => location.reload()}>Reintentar</button></p>
        : datos ? <Component {...datos} t={window.taller} contar={contar}/> : <p role="status">Cargando el taller…</p>}
    </main>
  </div>
}
