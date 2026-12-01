/* ===== Taller 3D: lógica compartida del prototipo =====
   Los datos se guardan en este navegador (localStorage). En la versión real vendrán del servidor. */

// --- Acceso ---------------------------------------------------------------
// Hash SHA-256 de la clave. Para cambiarla: en la consola, await hashClave("nueva-clave") y pega el resultado aquí.
const CLAVE_HASH = '467db6739495059de4275f60e5203925fc1904ca5724463399489a33291ee62d';
const SESION = 'taller3d-sesion';

async function hashClave(txt){
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(txt));
  return [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2,'0')).join('');
}
function sesionValida(){
  const s = JSON.parse(localStorage.getItem(SESION) || sessionStorage.getItem(SESION) || 'null');
  return s && s.exp > Date.now();
}
function abrirSesion(recordar){
  const s = JSON.stringify({exp: Date.now() + (recordar ? 30 : 1) * 864e5});
  (recordar ? localStorage : sessionStorage).setItem(SESION, s);
}
function cerrarSesion(){ localStorage.removeItem(SESION); sessionStorage.removeItem(SESION); location.href = 'index.html'; }
if (document.body.dataset.page !== 'login' && !sesionValida()) location.replace('index.html');

// --- Datos ----------------------------------------------------------------
const FASES = [
  {n:'Revisar modelo', c:'#7C3AED'},
  {n:'Imprimiendo',    c:'#2D5BFF'},
  {n:'Pintando',       c:'#D6336C'},
  {n:'Por enviar',     c:'#D97706'},
  {n:'Enviado',        c:'#12805C'}
];
const MESES = ['ene','feb','mar','abr','may','jun','jul','ago','sep','oct','nov','dic'];
const MESES_L = ['enero','febrero','marzo','abril','mayo','junio','julio','agosto','septiembre','octubre','noviembre','diciembre'];
const HOY = new Date(); HOY.setHours(12,0,0,0);
const iso = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
const enDias = n => { const d = new Date(HOY); d.setDate(d.getDate()+n); return iso(d); };

function semilla(){
  const P = (id,cliente,producto,custom,fase,dd,extra={}) => ({id,cliente,producto,custom,fase,limite:enDias(dd),precio:custom?59.9:34.9,ciudad:'Valencia',fotos:custom?3:0,modelo:custom?(fase===0?'revisar':'aprobado'):null,color:'#2D5BFF',pelo:'#3B2A20',log:[{t:'Pedido recibido de Shopify',d:'hace '+(Math.abs(dd)+2)+' días'}],...extra});
  return [
    P(1047,'Ana Torres','Figura de pareja 20 cm',true,0,2,{precio:89.9,pelo:'#2B1D14',nota:'Quiere el pelo de Leo más oscuro que en la foto 2. Lo confirmó por correo.'}),
    P(1049,'Iván Mora','Figura de mascota 12 cm',true,0,4,{modelo:'generando',ciudad:'Bilbao',color:'#12805C',pelo:'#C9A27E',precio:49.9}),
    P(1053,'Nuria Blanco','Figura personalizada 15 cm',true,0,6,{ciudad:'Alicante',color:'#D6336C',pelo:'#8A5A2B'}),
    P(1054,'Paula Ortega','Figura de graduación 15 cm',true,0,11,{ciudad:'Córdoba',color:'#18212B',pelo:'#5A3A22'}),
    P(1045,'Pedro Sanz','Figura personalizada 15 cm',true,1,-1,{ciudad:'Zaragoza',color:'#D6336C',pelo:'#18212B'}),
    P(1051,'Laura Gómez','Figura personalizada 15 cm',true,1,5,{ciudad:'Sevilla',color:'#E8590C',pelo:'#6B3E1F'}),
    P(1048,'Lucía Vega','Figura Mago',false,1,3,{ciudad:'Málaga'}),
    P(1052,'Carlos Ruiz','Llavero de figura, 2 uds.',false,1,7,{ciudad:'Madrid',precio:24}),
    P(1043,'Marta Gil','Figura familiar, 3 personas',true,2,0,{ciudad:'Granada',precio:129,color:'#D97706'}),
    P(1050,'Diego Ramos','Figura de novios 20 cm',true,2,9,{ciudad:'Toledo',precio:99,color:'#F1F3F6',pelo:'#2B1D14'}),
    P(1041,'Jorge León','Pack de 2 figuras',false,3,0,{ciudad:'Barcelona',precio:64}),
    P(1040,'Sara Ruiz','Figura personalizada 10 cm',true,3,0,{ciudad:'Murcia',precio:44.9,color:'#7C3AED',pelo:'#8A5A2B'}),
    P(1038,'Elena Cruz','Figura Guerrera',false,4,-2,{ciudad:'Valladolid'}),
    P(1037,'Raúl Díaz','Figura personalizada 15 cm',true,4,-3,{ciudad:'Oviedo',color:'#12805C',pelo:'#18212B'})
  ];
}
const DATOS = 'taller3d-pedidos-v2';
let pedidos = JSON.parse(localStorage.getItem(DATOS) || 'null') || semilla();
const guardar = () => localStorage.setItem(DATOS, JSON.stringify(pedidos));
guardar();
function restablecer(){ pedidos = semilla(); guardar(); toast('Datos de ejemplo restablecidos'); window.renderPagina?.(); }

// --- Utilidades -----------------------------------------------------------
const get = id => pedidos.find(p => p.id === +id);
const fechaDe = f => new Date(f+'T12:00:00');
const dias = f => Math.round((fechaDe(f) - HOY) / 864e5);
const fecha = f => { const d = fechaDe(f); return d.getDate()+' '+MESES[d.getMonth()]; };
const fechaL = f => { const d = fechaDe(f); return d.getDate()+' de '+MESES_L[d.getMonth()]; };
const euros = n => n.toLocaleString('es-ES',{minimumFractionDigits:2})+' €';
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const hoyTexto = () => cap(HOY.toLocaleDateString('es-ES',{weekday:'long', day:'numeric', month:'long'}));
const activos = () => pedidos.filter(p => p.fase < 4);

function plazo(p){
  if (p.fase === 4) return {txt:'Enviado', u:'var(--faint)', ub:'var(--plate)', k:'sent'};
  const n = dias(p.limite);
  if (n < 0)  return {txt:`Atrasado ${-n} ${-n===1?'día':'días'}`, u:'var(--late)', ub:'var(--late-bg)', k:'late'};
  if (n === 0) return {txt:'Vence hoy', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  if (n === 1) return {txt:'Vence mañana', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  if (n === 2) return {txt:'Faltan 2 días', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  return {txt:`Faltan ${n} días`, u:'var(--ok)', ub:'var(--ok-bg)', k:'ok'};
}
// La única acción de cada pedido: revisar el modelo o pasarlo a la siguiente fase.
function accionDe(p){
  if (p.fase === 0) return p.modelo === 'generando'
    ? {txt:'Generando modelo…', tipo:'espera'}
    : {txt:'Revisar modelo', tipo:'revisar'};
  if (p.fase === 3) return {txt:'Marcar como enviado', tipo:'next'};
  if (p.fase < 3) return {txt:`Pasar a ${FASES[p.fase+1].n}`, tipo:'next'};
  return p.oculto ? {txt:'Volver a mostrar', tipo:'mostrar'} : {txt:'Llegó bien, ocultar', tipo:'ocultar'};
}
function botonAccion(p){
  const a = accionDe(p); if (!a) return '';
  return `<button class="action ${a.tipo==='revisar'?'':'next'}" data-accion="${p.id}" ${a.tipo==='espera'?'disabled':''}>${esc(a.txt)}</button>`;
}
function ejecutarAccion(id){
  const p = get(id), a = accionDe(p); if (!a) return;
  if (a.tipo === 'revisar') return abrir(p.id);
  if (a.tipo === 'next') return mover(p.id, p.fase + 1);
  if (a.tipo === 'ocultar' || a.tipo === 'mostrar') ocultar(p.id, a.tipo === 'ocultar');
}
function ocultar(id, si){
  const p = get(id); p.oculto = si;
  p.log.unshift({t: si ? 'Entregado y ocultado' : 'Vuelto a mostrar', d:'ahora'});
  guardar(); window.renderPagina?.(); if (abierto === p.id) ficha(p);
  toast(si ? `Pedido de ${p.cliente} ocultado. Lo encontrarás en el filtro Ocultos.` : `Pedido de ${p.cliente} visible de nuevo`);
}
function mover(id, f){
  const p = get(id); if (!p || p.fase === f) return window.renderPagina?.();
  if (f < 4) p.oculto = false;
  if (f >= 1 && p.modelo === 'revisar') { p.modelo = 'aprobado'; p.log.unshift({t:'Modelo aprobado', d:'ahora'}); }
  p.fase = f; p.log.unshift({t: f === 4 ? 'Marcado como enviado' : `Pasó a ${FASES[f].n}`, d:'ahora'});
  guardar(); window.renderPagina?.(); if (abierto === p.id) ficha(p);
  toast(f === 4 ? `Pedido de ${p.cliente} enviado` : `${p.cliente} pasó a ${FASES[f].n}`);
}

// --- Menú lateral ---------------------------------------------------------
function pintarMenu(){
  const side = document.getElementById('side'); if (!side) return;
  const pag = document.body.dataset.page;
  const revisar = pedidos.filter(p => p.modelo === 'revisar').length;
  const hoy = activos().filter(p => dias(p.limite) <= 0).length;
  const L = (href,k,txt,extra='') => `<a href="${href}" ${pag===k?'aria-current="page"':''}>${txt}${extra?`<small>${extra}</small>`:''}</a>`;
  side.innerHTML = `
    <div class="brand"><span class="brand-mark" aria-hidden="true"></span>Taller 3D</div>
    <nav class="nav">
      ${L('tablero.html','tablero','Tablero', revisar ? `${revisar} por revisar` : '')}
      ${L('pendientes.html','pendientes','Pendientes', String(activos().length))}
      ${L('calendario.html','calendario','Calendario', hoy ? `${hoy} para hoy` : '')}
    </nav>
    <div class="side-foot">
      <span><i></i>Shopify, Meshy y Gmail conectados</span>
      <button class="linkbtn" onclick="restablecer()">Restablecer datos de ejemplo</button>
      <button class="linkbtn" onclick="cerrarSesion()">Cerrar sesión</button>
    </div>`;
}

// --- Ficha del pedido -----------------------------------------------------
let abierto = null, anim = null, ry = -24, arrastrando = false;
function montarFicha(){
  if (document.getElementById('sheet')) return;
  document.body.insertAdjacentHTML('beforeend', `
    <div class="scrim" id="scrim"></div>
    <aside class="sheet" id="sheet" aria-hidden="true" aria-label="Ficha del pedido"><div class="sheet-in" id="sheet-in"></div></aside>
    <div class="toast" id="toast" role="status"></div>`);
  document.getElementById('scrim').addEventListener('click', cerrar);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && abierto) cerrar(); });
}
function abrir(id){
  abierto = +id; ficha(get(id));
  const s = document.getElementById('sheet'); s.classList.add('on'); s.setAttribute('aria-hidden','false');
  document.getElementById('scrim').classList.add('on'); s.querySelector('.x').focus();
}
function cerrar(){
  abierto = null; cancelAnimationFrame(anim);
  const s = document.getElementById('sheet'); s.classList.remove('on'); s.setAttribute('aria-hidden','true');
  document.getElementById('scrim').classList.remove('on');
}
function ficha(p){
  const pl = plazo(p);
  const em = {revisar:['Pendiente de revisar','var(--soon)','var(--soon-bg)'], generando:['Generando en Meshy…','var(--accent)','var(--accent-bg)'], aprobado:['Aprobado','var(--ok)','var(--ok-bg)']}[p.modelo] || null;
  const dueTxt = p.fase === 4 ? 'Enviado' : pl.txt.replace('Faltan', 'Enviar en');
  document.getElementById('sheet-in').innerHTML = `
    <div class="sheet-top"><span>Pedido #${p.id}</span><button class="x" aria-label="Cerrar ficha">×</button></div>
    <div class="row">
      <div><h2>${esc(p.cliente)}</h2><p class="sum">${esc(p.producto)}, ${euros(p.precio)} pagado</p></div>
      <div class="due" style="--u:${pl.u};--ub:${pl.ub}"><strong>${dueTxt}</strong><span>Fecha límite: ${fechaL(p.limite)}</span></div>
    </div>
    <div class="phases" role="group" aria-label="Cambiar fase">
      ${FASES.map((f,i)=>`<button data-fase="${i}" class="${i<p.fase?'done':i===p.fase?'now':''}" aria-pressed="${i===p.fase}" ${i===0&&!p.custom?'disabled':''}><i></i>${f.n}</button>`).join('')}
    </div>
    ${p.custom ? `
    <section class="panel model">
      <div class="stage" id="stage" aria-label="Vista previa 3D. Arrastra para girarla.">
        <div class="floor"></div><div class="fig" id="fig"></div>
        <p class="stage-hint">Arrastra para girar la figura</p>
        <div class="gen ${p.modelo==='generando'?'on':''}" id="gen">Meshy está generando el modelo…</div>
      </div>
      <div class="model-side">
        <h3>Modelo 3D</h3>
        ${em ? `<span class="pill" style="color:${em[1]};background:${em[2]}">${em[0]}</span>` : ''}
        <div class="photos">${Array.from({length:Math.min(Math.max(p.fotos,1),3)},(_,i)=>`<div>Foto ${i+1}</div>`).join('')}</div>
        <div class="kv"><span>Fotos</span><span>Enviadas por el cliente al comprar</span></div>
        <div class="kv"><span>Estilo</span><span>Funko, cabeza grande</span></div>
        <div class="btns">
          ${p.modelo==='revisar' ? '<button class="btn btn-accent" id="aprobar">Aprobar y mandar a imprimir</button>' : ''}
          ${p.fase<=1 ? `<button class="btn" id="regen" ${p.modelo==='generando'?'disabled':''}>Regenerar</button>` : ''}
        </div>
        <div class="links"><button onclick="toast('Descargando figura-${p.id}.stl')">Descargar STL</button></div>
      </div>
    </section>` : ''}
    <div class="two">
      <section class="panel pad">
        <h4>Productos</h4>
        <div class="item"><div>${esc(p.producto)}<small>${p.custom?'Personalizada, pintada a mano':'Modelo de catálogo'}</small></div><div>${euros(p.precio)}</div></div>
        ${p.nota?`<h4 style="margin-top:8px">Nota interna</h4><p class="note">${esc(p.nota)}</p>`:''}
        ${accionDe(p) && ['next','ocultar','mostrar'].includes(accionDe(p).tipo) ? `<button class="btn btn-dark" id="siguiente" style="margin-top:auto;align-self:flex-start">${accionDe(p).txt}</button>` : ''}
      </section>
      <section class="panel pad">
        <h4>Envío</h4>
        <div class="kv"><span>Ciudad</span><span>${esc(p.ciudad)}</span></div>
        <div class="kv"><span>Transportista</span><span>Correos Express</span></div>
        <h4 style="margin-top:8px">Actividad</h4>
        <ul class="log">${p.log.slice(0,6).map(l=>`<li><span>${esc(l.t)}</span><time>${esc(l.d)}</time></li>`).join('')}</ul>
      </section>
    </div>`;

  const s = document.getElementById('sheet-in');
  s.querySelector('.x').onclick = cerrar;
  s.querySelectorAll('.phases button').forEach(b => b.onclick = () => mover(p.id, +b.dataset.fase));
  const ap = document.getElementById('aprobar'); if (ap) ap.onclick = () => mover(p.id, 1);
  const sg = document.getElementById('siguiente'); if (sg) sg.onclick = () => ejecutarAccion(p.id);
  const rg = document.getElementById('regen'); if (rg) rg.onclick = () => {
    document.getElementById('gen').classList.add('on'); rg.disabled = true;
    setTimeout(() => { p.modelo = 'revisar'; if (p.fase !== 0) p.fase = 0; p.log.unshift({t:'Meshy regeneró el modelo', d:'ahora'}); guardar(); ficha(p); window.renderPagina?.(); toast('Nuevo modelo listo para revisar'); }, 1600);
  };
  cancelAnimationFrame(anim);
  if (p.custom) figura(p);
}

// --- Figura 3D en CSS -----------------------------------------------------
function cuboid(w,h,d,color,x,y,front=''){
  const el = document.createElement('div'); el.className = 'cub';
  el.style.cssText = `width:${w}px;height:${h}px;left:${x-w/2}px;top:${y}px`;
  [[w,h,`translateZ(${d/2}px)`,1,front],[w,h,`rotateY(180deg) translateZ(${d/2}px)`,.78,''],
   [d,h,`rotateY(90deg) translateZ(${w/2}px)`,.88,''],[d,h,`rotateY(-90deg) translateZ(${w/2}px)`,.88,''],
   [w,d,`rotateX(90deg) translateZ(${h/2}px)`,1.1,''],[w,d,`rotateX(-90deg) translateZ(${h/2}px)`,.65,'']]
  .forEach(([fw,fh,t,b,inner]) => { const f = document.createElement('div'); f.className = 'face';
    f.style.cssText = `width:${fw}px;height:${fh}px;left:${(w-fw)/2}px;top:${(h-fh)/2}px;transform:${t};background:${color};filter:brightness(${b})`;
    f.innerHTML = inner; el.appendChild(f); });
  return el;
}
function figura(p, figId='fig', stageId='stage', auto=true){
  const fig = document.getElementById(figId), stage = document.getElementById(stageId);
  const ojos = '<span class="eye" style="left:30px"></span><span class="eye" style="right:30px"></span>';
  fig.innerHTML = '';
  fig.append(cuboid(130,14,96,'#2A3542',0,56), cuboid(58,48,40,p.color||'#2D5BFF',0,8),
             cuboid(112,100,100,'#F2C9A8',0,-94,ojos), cuboid(118,30,106,p.pelo||'#3B2A20',0,-110));
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let giro = -24, drag = false, x0 = 0;
  const loop = () => { if (!drag && !reduce && auto) giro += .35; fig.style.transform = `translateY(-10px) rotateX(-14deg) rotateY(${giro}deg)`; anim = requestAnimationFrame(loop); };
  loop();
  stage.onpointerdown = e => { drag = true; x0 = e.clientX; stage.setPointerCapture(e.pointerId); };
  stage.onpointermove = e => { if (drag) { giro += (e.clientX - x0) * .6; x0 = e.clientX; } };
  stage.onpointerup = stage.onpointercancel = () => drag = false;
}

let tt; function toast(m){ const t = document.getElementById('toast'); if (!t) return; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), 2400); }

if (document.body.dataset.page !== 'login'){ montarFicha(); pintarMenu(); }
