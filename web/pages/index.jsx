import Head from 'next/head'
import { useEffect, useState } from 'react'

function entrar() {
  const vuelta = sessionStorage.getItem('vuelta') || ''
  sessionStorage.removeItem('vuelta')
  location.replace(/^\/panel\/(tablero|pendientes|calendario|correos)\.html(?:\?|$)/.test(vuelta) ? vuelta : '/panel/tablero.html')
}

export default function Acceso() {
  const [mostrar, ver] = useState(false)
  const [error, avisar] = useState('')
  const [ocupado, esperar] = useState(false)
  useEffect(() => {
    document.body.dataset.page = 'login'
    window.taller.api('/api/yo').then(entrar).catch(() => {})
    window.taller.figura({color:'#2D5BFF', pelo:'#2B1D14'})
  }, [])
  async function enviar(e) {
    e.preventDefault()
    const { usuario, clave, recordar } = e.currentTarget.elements
    esperar(true)
    try {
      await window.taller.api('/api/login', {method:'POST', body:JSON.stringify({
        usuario:usuario.value, clave:clave.value, recordar:recordar.checked
      })})
      entrar()
    } catch (e) { avisar(e.message); esperar(false); clave.select() }
  }
  return <div className="login">
    <Head><title>Entrar al taller · Casi Tú 3D</title></Head>
    <section className="show" id="stage" aria-hidden="true">
      <div className="brand"><img className="brand-logo" src="/marca/logo.png" alt="Casi Tú 3D"/></div>
      <div className="floor"/><div className="fig" id="fig"/>
      <p className="big">Cada figura, <span>a tiempo</span>.</p>
    </section>
    <section className="form-side"><form className="box" onSubmit={enviar} onInput={() => avisar('')}>
      <h1>Entrar al taller</h1><p className="lead">Panel de producción del equipo</p>
      <label className="lbl" htmlFor="usuario">Usuario</label>
      <div className="field"><input id="usuario" autoComplete="username" autoCapitalize="none" required autoFocus/></div>
      <label className="lbl" htmlFor="clave">Contraseña</label>
      <div className="field"><input id="clave" type={mostrar?'text':'password'} autoComplete="current-password" required/>
        <button type="button" className="eyebtn" aria-pressed={mostrar} onClick={() => ver(!mostrar)}>{mostrar?'Ocultar':'Mostrar'}</button>
      </div>
      <p className="err" role="alert">{error}</p>
      <label className="check"><input type="checkbox" name="recordar"/> Recordar en este equipo durante 30 días</label>
      <button className="btn btn-dark" disabled={ocupado}>{ocupado?'Entrando…':'Entrar'}</button>
    </form></section>
  </div>
}
