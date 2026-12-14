import { useState } from 'react'

const iso = d => new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Madrid'}).format(d)
const diaDe = (mes,dia) => new Date(Date.UTC(mes.getUTCFullYear(),mes.getUTCMonth(),dia,12))

export default function Calendario({ pedidos, t }) {
  const hoy = iso(new Date())
  const [offset, desplazar] = useState(0)
  const [expandido, expandir] = useState('')
  const vista = new Date(hoy.slice(0,7)+'-01T12:00Z')
  vista.setUTCMonth(vista.getUTCMonth()+offset)
  const lunes = (vista.getUTCDay()+6)%7

  const fin = new Date(Date.UTC(vista.getUTCFullYear(),vista.getUTCMonth()+1,0)).getUTCDate()
  const dias = Array.from({length:Math.ceil((lunes+fin)/7)*7},(_,i) => diaDe(vista,1-lunes+i))
  return <>
    <header className="head"><div><h1>Calendario de entregas</h1>
      <p className="today">{pedidos.filter(p => p.fase<5 && t.dias(p.limite)>=0 && t.dias(p.limite)<=6).length} entregas en los próximos 7 días</p></div>
      <div className="cal-bar"><h2>{vista.toLocaleDateString('es-ES',{month:'long',year:'numeric',timeZone:'UTC'})}</h2>
        <button className="nav-btn" aria-label="Mes anterior" onClick={() => desplazar(offset-1)}>‹</button>
        <button className="nav-btn" aria-label="Mes siguiente" onClick={() => desplazar(offset+1)}>›</button>
        <button className="btn" onClick={() => desplazar(0)}>Hoy</button>
      </div>
    </header>
    <div className="legend">{t.fases.map(f => <span key={f.n} style={{'--pc':f.c}}><i/>{f.n}</span>)}</div>
    <div className="grid">
      {['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo'].map(d => <div key={d} className="dow">{d}</div>)}
      {dias.map(d => {
        const fecha = iso(d)
        const filas = pedidos.filter(p => p.limite===fecha && !p.oculto).sort((a,b) => a.fase-b.fase)
        const total = filas.filter(p => p.fase<5).length
        return <div key={fecha} className={'cell '+(fecha===hoy?'today':d.getUTCMonth()!==vista.getUTCMonth()?'out':'')}>
          <div className="n"><b>{d.getUTCDate()}</b>{total>0 && <small>{total}</small>}</div>
          {filas.slice(0,expandido===fecha?filas.length:3).map(p =>
            <button key={p.id} className={'chip '+(p.fase===5?'sent':fecha<hoy?'late':'')} style={{'--pc':t.fases[p.fase].c}}
              onClick={() => t.abrir(p.id)} title={p.cliente+' · '+t.fases[p.fase].n}><i/><span>{p.cliente}</span></button>)}
          {filas.length>3 && <button className="more" onClick={() => expandir(expandido===fecha?'':fecha)}>{expandido===fecha?'Ver menos':'+'+(filas.length-3)}</button>}
          {total>0 && <div className="load" style={{'--lw':Math.min(total*25,100)+'%','--lc':total>=3?'var(--soon)':'var(--ok)'}}><div/></div>}
        </div>
      })}
    </div>
  </>
}
