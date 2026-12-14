/* ===== Casi Tú 3D: lógica compartida del panel =====
   Los pedidos vienen del servidor (/api/pedidos). Cada cambio se guarda allí y queda en la actividad. */

const FASES = [
  {n:'Revisar modelo', c:'#7C3AED'},
  {n:'Por imprimir',   c:'#64748B'},
  {n:'Imprimiendo',    c:'#2D5BFF'},
  {n:'Pintando',       c:'#D6336C'},
  {n:'Por enviar',     c:'#D97706'},
  {n:'Enviado',        c:'#12805C'}
];
const MESES = ['ene','feb','mar','abr','may','jun','jul','ago','sep','oct','nov','dic'];
const MESES_L = ['enero','febrero','marzo','abril','mayo','junio','julio','agosto','septiembre','octubre','noviembre','diciembre'];
const HOY = new Date(); HOY.setHours(12,0,0,0);
const iso = d => `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;

let pedidos = [], yo = null;

// --- Servidor -------------------------------------------------------------
async function api(url, opciones = {}){
  const r = await fetch(url, {headers:{'Content-Type':'application/json'}, credentials:'same-origin', ...opciones});
  if (r.status === 401 && document.body.dataset.page !== 'login'){ location.replace('index.html'); throw new Error('Sin sesión'); }
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.detail || 'Algo ha fallado. Inténtalo de nuevo.');
  return datos;
}
// Adapta un pedido del servidor a lo que usan las páginas.
function normalizar(p){
  const lineas = p.lineas || [];
  return {...p,
    cliente: `${p.nombre} ${p.apellidos || ''}`.trim(),
    producto: lineas.length ? lineas[0].producto + (lineas.length > 1 ? ` y ${lineas.length-1} más` : '') : 'Sin productos',
    custom: p.personalizado,
    cajas: {total: lineas.filter(l => l.lleva_caja).length, hechas: lineas.filter(l => l.caja_hecha).length},
    limite: p.envio_hasta,
    precio: p.total,
    log: (p.actividad || []).map(a => ({t: a.texto + (a.usuario && a.usuario !== 'Sistema' ? ` (${a.usuario})` : ''), d: cuando(a.momento)}))
  };
}
function cuando(m){
  const d = new Date(m); if (isNaN(d)) return m;
  return `${d.getDate()} ${MESES[d.getMonth()]}, ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
}
async function cargar(){
  const [lista, u] = await Promise.all([api('/api/pedidos'), api('/api/yo')]);
  pedidos = lista.map(normalizar); yo = u;
}
async function guardarCambio(id, cambios, mensaje){
  try {
    const p = normalizar(await api(`/api/pedidos/${id}`, {method:'PATCH', body: JSON.stringify(cambios)}));
    pedidos = pedidos.map(x => x.id === p.id ? p : x);
    window.renderPagina?.(); if (abierto === p.id) ficha(p);
    if (p.aviso) toast(p.aviso, 7000); else if (mensaje) toast(mensaje(p));
  } catch (e) { toast(e.message); window.renderPagina?.(); }
}
async function cerrarSesion(){ await api('/api/logout', {method:'POST'}).catch(()=>{}); location.href = 'index.html'; }

// --- Utilidades -----------------------------------------------------------
const get = id => pedidos.find(p => p.id === +id);
const fechaDe = f => new Date(f+'T12:00:00');
const dias = f => Math.round((fechaDe(f) - HOY) / 864e5);
const fecha = f => { const d = fechaDe(f); return d.getDate()+' '+MESES[d.getMonth()]; };
const fechaL = f => { const d = fechaDe(f); return d.getDate()+' de '+MESES_L[d.getMonth()]; };
const euros = n => (n || 0).toLocaleString('es-ES',{minimumFractionDigits:2})+' €';
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const hoyTexto = () => cap(HOY.toLocaleDateString('es-ES',{weekday:'long', day:'numeric', month:'long'}));
const POR_ENVIAR = 4, ENVIADO = 5;   // índices de FASES
const activos = () => pedidos.filter(p => p.fase < ENVIADO);

function plazo(p){
  if (p.fase === ENVIADO) return {txt:'Enviado', u:'var(--faint)', ub:'var(--plate)', k:'sent'};
  const n = dias(p.limite);
  if (n < 0)  return {txt:`Atrasado ${-n} ${-n===1?'día':'días'}`, u:'var(--late)', ub:'var(--late-bg)', k:'late'};
  if (n === 0) return {txt:'Vence hoy', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  if (n === 1) return {txt:'Vence mañana', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  if (n === 2) return {txt:'Faltan 2 días', u:'var(--soon)', ub:'var(--soon-bg)', k:'soon'};
  return {txt:`Faltan ${n} días`, u:'var(--ok)', ub:'var(--ok-bg)', k:'ok'};
}
// La única acción de cada pedido: revisar el modelo, pasarlo de fase u ocultarlo cuando llegó bien.
function accionDe(p){
  if (p.fase === 0) return p.modelo === 'generando'
    ? {txt:'Generando modelo…', tipo:'espera'}
    : {txt:'Revisar modelo', tipo:'revisar'};
  if (p.fase === POR_ENVIAR) return {txt:'Marcar como enviado', tipo:'next'};
  if (p.fase < POR_ENVIAR) return {txt:`Pasar a ${FASES[p.fase+1].n}`, tipo:'next'};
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
  guardarCambio(id, {oculto: si}, p => si ? `Pedido de ${p.cliente} ocultado. Lo encontrarás en el filtro Ocultos.` : `Pedido de ${p.cliente} visible de nuevo`);
}
function mover(id, f){
  const p = get(id); if (!p || p.fase === f) return window.renderPagina?.();
  const cambios = {fase: f};
  if (f === ENVIADO) {
    // Al enviar se marca también en Shopify, que avisa al cliente con el número de seguimiento.
    const n = prompt(`Número de seguimiento del envío de ${p.cliente} (opcional):`, p.seguimiento || '');
    if (n === null) return window.renderPagina?.();          // canceló: no se envía
    cambios.seguimiento = n.trim();
  }
  guardarCambio(id, cambios, q => f === ENVIADO
    ? (q.shopify_seguimiento ? `Enviado. Shopify ha avisado a ${q.nombre} con el seguimiento` : `Pedido de ${q.cliente} enviado`)
    : f === POR_ENVIAR && q.shopify_enviado ? `${q.cliente} por enviar: marcado como Preparado en Shopify`
    : `${q.cliente} pasó a ${FASES[f].n}`);
}
async function reintentarShopify(id){
  try {
    const p = normalizar(await api(`/api/pedidos/${id}/shopify-sincronizar`, {method:'POST'}));
    pedidos = pedidos.map(x => x.id === p.id ? p : x); ficha(p); window.renderPagina?.();
    toast('Shopify actualizado');
  } catch (e) { toast(e.message, 7000); }
}

// --- Menú lateral ---------------------------------------------------------
function pintarMenu(){
  const side = document.getElementById('side'); if (!side) return;
  const pag = document.body.dataset.page;
  const revisar = pedidos.filter(p => p.modelo === 'revisar' && p.fase === 0).length;
  const hoy = activos().filter(p => dias(p.limite) <= 0).length;
  const L = (href,k,txt,extra='') => `<a href="${href}" ${pag===k?'aria-current="page"':''}>${txt}${extra?`<small>${extra}</small>`:''}</a>`;
  side.innerHTML = `
    <div class="brand"><span class="brand-mark" aria-hidden="true"></span>Casi Tú 3D</div>
    <nav class="nav">
      ${L('tablero.html','tablero','Tablero', revisar ? `${revisar} por revisar` : '')}
      ${L('pendientes.html','pendientes','Pendientes', String(activos().length))}
      ${L('calendario.html','calendario','Calendario', hoy ? `${hoy} para hoy` : '')}
      ${L('correos.html','correos','Correos', window.correosPorRevisar ? `${window.correosPorRevisar} por revisar` : '')}
    </nav>
    <div class="side-foot">
      ${yo ? `<span>Hola, ${esc(yo.nombre)}</span>` : ''}
      <a class="linkbtn" href="/seguimiento" target="_blank" rel="noopener">Ver página de seguimiento</a>
      <button class="linkbtn" onclick="cerrarSesion()">Cerrar sesión</button>
    </div>`;
}

// --- Ficha del pedido -----------------------------------------------------
let abierto = null;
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
  abierto = null;
  const s = document.getElementById('sheet'); s.classList.remove('on'); s.setAttribute('aria-hidden','true');
  document.getElementById('scrim').classList.remove('on');
}
function ficha(p){
  const pl = plazo(p);
  const em = {revisar:['Pendiente de revisar','var(--soon)','var(--soon-bg)'], generando:['Generando en Meshy…','var(--accent)','var(--accent-bg)'], aprobado:['Aprobado','var(--ok)','var(--ok-bg)']}[p.modelo] || null;
  const dueTxt = p.fase === ENVIADO ? 'Enviado' : pl.txt.replace('Faltan', 'Enviar en');
  const ac = accionDe(p);
  document.getElementById('sheet-in').innerHTML = `
    <div class="sheet-top"><span>Pedido #${p.id}</span><button class="x" aria-label="Cerrar ficha">×</button></div>
    <div class="row">
      <div><h2>${esc(p.cliente)}</h2><p class="sum">Pedido el ${fechaL(p.creado)}, ${euros(p.precio)} pagado</p></div>
      <div class="due" style="--u:${pl.u};--ub:${pl.ub}"><strong>${dueTxt}</strong><span>Fecha límite de envío: ${fechaL(p.limite)}</span></div>
    </div>
    <div class="phases" role="group" aria-label="Cambiar fase">
      ${FASES.map((f,i)=>`<button data-fase="${i}" class="${i<p.fase?'done':i===p.fase?'now':''}" aria-pressed="${i===p.fase}" ${i===0&&!p.custom?'disabled':''}><i></i>${f.n}</button>`).join('')}
    </div>
    ${p.custom ? `
    <section class="panel meshy-panel">
      <div class="meshy-head">
        <h3>Modelo 3D con Meshy</h3>
        ${em ? `<span class="pill" style="color:${em[1]};background:${em[2]}">${em[0]}</span>` : ''}
        <span class="saldo" id="saldo"></span>
      </div>
      <div id="meshy" class="meshy-body"><p class="muted">Cargando…</p></div>
      ${p.modelo !== 'aprobado' && p.fase === 0 ? '<div class="btns"><button class="btn btn-accent" id="aprobar">Aprobar modelo y pasar a Por imprimir</button></div>' : ''}
    </section>` : ''}
    <div class="two">
      <section class="panel pad">
        <h4>Productos</h4>
        ${p.lineas.map(l => linea(l, p.id)).join('')}
        <h4 style="margin-top:8px">Nota interna</h4>
        <textarea class="nota" id="nota" rows="3" placeholder="Algo que deba saber tu socio…">${esc(p.nota)}</textarea>
        ${ac && ['next','ocultar','mostrar'].includes(ac.tipo) ? `<button class="btn btn-dark" id="siguiente" style="align-self:flex-start">${ac.txt}</button>` : ''}
      </section>
      <section class="panel pad">
        <h4>Envío</h4>
        <div class="kv"><span>Ciudad</span><span>${esc(p.ciudad)}</span></div>
        <label class="kv"><span>Nº de seguimiento</span></label>
        <input class="campo" id="tracking" value="${esc(p.seguimiento)}" placeholder="Lo verá el cliente al enviarse">
        ${p.fase >= POR_ENVIAR && p.shopify_id ? (p.shopify_enviado
          ? `<div class="kv"><span>Shopify</span><span style="color:var(--ok)">Preparado ✓${p.shopify_seguimiento ? ', cliente avisado' : ''}</span></div>`
          : `<button class="btn btn-sm" onclick="reintentarShopify(${p.id})" style="align-self:flex-start">Marcar como Preparado en Shopify</button>`) : ''}
        <a class="linkbtn" href="/seguimiento/${p.id}" target="_blank" rel="noopener">Ver lo que ve el cliente</a>
        <h4 style="margin-top:8px">Actividad</h4>
        <ul class="log">${p.log.slice(0,8).map(l=>`<li><span>${esc(l.t)}</span><time>${esc(l.d)}</time></li>`).join('')}</ul>
      </section>
    </div>`;

  const s = document.getElementById('sheet-in');
  s.querySelector('.x').onclick = cerrar;
  s.querySelectorAll('.phases button').forEach(b => b.onclick = () => mover(p.id, +b.dataset.fase));
  const ap = document.getElementById('aprobar'); if (ap) ap.onclick = () => mover(p.id, 1);
  if (p.custom) cargarModelos(p.id);
  const sg = document.getElementById('siguiente'); if (sg) sg.onclick = () => ejecutarAccion(p.id);
  const nt = document.getElementById('nota'); nt.onchange = () => guardarCambio(p.id, {nota: nt.value}, () => 'Nota guardada');
  const tr = document.getElementById('tracking'); tr.onchange = () => guardarCambio(p.id, {seguimiento: tr.value.trim()}, () => 'Número de seguimiento guardado');
}

// Una línea del pedido con lo que rellenó el cliente: fotos, instrucciones, color de la base…
const esUrl = v => /^https?:\/\//.test(String(v));
function linea(l, pid){
  const at = Object.entries(l.atributos || {});
  const fotos = at.filter(([,v]) => esUrl(v)), otros = at.filter(([,v]) => !esUrl(v));
  const instr = otros.find(([k]) => /instrucc/i.test(k));
  return `<div class="linea">
    <div class="item"><div>${l.cantidad > 1 ? l.cantidad+' × ' : ''}${esc(l.producto)}<small>${esc(l.variante || 'Sin variante')}</small></div><div>${euros(l.precio)}</div></div>
    ${fotos.length ? `<div class="fotos">${fotos.map(([k,v]) => `<a href="${esc(v)}" target="_blank" rel="noopener" title="${esc(k)}"><img src="${esc(v)}" alt="${esc(k)}" loading="lazy"><span>${esc(k)}</span></a>`).join('')}</div>` : ''}
    ${l.personalizada ? '' : '<span class="modelo-fijo">Modelo fijo de catálogo: no se genera</span>'}
    ${l.lleva_caja ? `<label class="caja ${l.caja_hecha ? 'ok' : ''}"><input type="checkbox" ${l.caja_hecha ? 'checked' : ''} onchange="marcarCaja(${pid}, ${l.id}, this.checked)"> Caja hecha</label>` : ''}
    ${instr ? `<p class="instr">${esc(instr[1])}</p>` : ''}
    ${otros.filter(x => x !== instr).map(([k,v]) => `<div class="kv"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join('')}
  </div>`;
}

async function marcarCaja(pid, lineaId, hecha){
  try {
    const p = normalizar(await api(`/api/pedidos/${pid}/lineas/${lineaId}/caja`, {method:'PUT', body: JSON.stringify({hecha})}));
    pedidos = pedidos.map(x => x.id === p.id ? p : x); ficha(p); window.renderPagina?.();
    toast(hecha ? 'Caja marcada como hecha' : 'Caja marcada como pendiente');
  } catch (e) { toast(e.message); }
}

// --- Meshy: boceto, chat de cambios y modelo 3D ------------------------------
let refrescoMeshy = null;
const estadoTxt = m => m.tipo === 'modelo' ? 'Meshy está creando el modelo 3D' : m.instrucciones ? 'Aplicando tu cambio al boceto' : 'Meshy está dibujando el boceto con vuestro estilo';
async function cargarModelos(pid){
  clearTimeout(refrescoMeshy);
  const caja = document.getElementById('meshy'); if (!caja || abierto !== pid) return;
  try {
    const r = await api(`/api/pedidos/${pid}/modelos`);
    const p = normalizar(r.pedido); pedidos = pedidos.map(x => x.id === p.id ? p : x);
    if (!r.configurado) { caja.innerHTML = '<p class="muted">Meshy aún no está conectado. Falta poner la clave <code>MESHY_API_KEY</code> en Railway.</p>'; return; }
    caja.innerHTML = p.lineas.filter(l => l.personalizada).map(l => bloqueMeshy(p, l, r.modelos.filter(m => m.linea_id === l.id))).join('');
    if (r.modelos.some(m => ['PENDING','IN_PROGRESS'].includes(m.estado))) refrescoMeshy = setTimeout(() => cargarModelos(pid), 8000);
    else window.renderPagina?.();
    api('/api/meshy/saldo').then(s => { const e = document.getElementById('saldo'); if (e && s.configurado) e.textContent = `Saldo: ${s.balance} créditos`; }).catch(() => {});
  } catch (e) { caja.innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
}
function bloqueMeshy(p, l, ms){
  const at = Object.entries(l.atributos || {});
  const foto = at.find(([k,v]) => /^foto principal/i.test(k) && esUrl(v)) || at.find(([,v]) => esUrl(v));
  const bocetos = ms.filter(m => m.tipo !== 'modelo' && m.estado === 'SUCCEEDED' && m.archivo);
  const actual = bocetos[bocetos.length - 1];
  const modelo = [...ms].reverse().find(m => m.tipo === 'modelo' && m.estado === 'SUCCEEDED' && m.archivo);
  const enCurso = ms.filter(m => ['PENDING','IN_PROGRESS'].includes(m.estado));
  const fallo = [...ms].reverse().find(m => m.estado === 'FAILED');
  const img = m => `/api/modelos/${m.id}/archivo`;
  return `<div class="meshy-linea">
    <h4>${esc(l.producto)}</h4>
    <div class="meshy-cols">
      <figure>${foto ? `<a href="${esc(foto[1])}" target="_blank" rel="noopener"><img src="${esc(foto[1])}" alt="Foto del cliente"></a>` : '<div class="vacio">Sin foto</div>'}<figcaption>Foto del cliente</figcaption></figure>
      <figure>${actual ? `<a href="${img(actual)}" target="_blank" rel="noopener"><img src="${img(actual)}" alt="Boceto"></a>` : '<div class="vacio">Sin boceto</div>'}<figcaption>Boceto${bocetos.length > 1 ? ` (versión ${bocetos.length})` : ''}</figcaption></figure>
      <figure class="visor">${modelo ? `<model-viewer src="${img(modelo)}" camera-controls auto-rotate shadow-intensity="1" alt="Modelo 3D"></model-viewer>` : '<div class="vacio">Sin modelo 3D</div>'}<figcaption>Modelo 3D</figcaption></figure>
    </div>
    ${enCurso.map(m => `<div class="progreso"><span>${estadoTxt(m)}${m.instrucciones ? `: «${esc(m.instrucciones)}»` : ''}…</span><b>${m.progreso || 0}%</b><i style="width:${m.progreso || 3}%"></i></div>`).join('')}
    ${fallo && !enCurso.length ? `<p class="error">Meshy no pudo terminar el último paso: ${esc(fallo.error)}</p>` : ''}
    ${!ms.length || ms.every(m => m.estado === 'FAILED') ? `<button class="btn btn-dark" onclick="accionMeshy(${p.id}, ${l.id}, 'boceto')" ${foto ? '' : 'disabled'}>Generar boceto (3 créditos)</button>` : ''}
    ${actual && !enCurso.length ? `
      <div class="chat">
        <textarea id="cambio-${l.id}" rows="2" placeholder="Pide un cambio al boceto, por ejemplo: pelo más corto, camiseta negra, quitar las gafas…"></textarea>
        <button class="btn" onclick="accionMeshy(${p.id}, ${l.id}, 'cambio')">Pedir cambio (3 créditos)</button>
      </div>
      <div class="btns">
        <button class="btn btn-dark" onclick="accionMeshy(${p.id}, ${l.id}, 'modelo3d')">${modelo ? 'Volver a crear el 3D' : 'Boceto bien: crear modelo 3D'} (30 créditos)</button>
        <button class="btn" onclick="accionMeshy(${p.id}, ${l.id}, 'boceto')">Boceto nuevo desde las fotos (3 créditos)</button>
      </div>
      ${modelo ? `<div class="descargas">
        <a class="btn btn-accent" href="/api/modelos/${modelo.id}/color?descargar=1" onclick="preparandoColor(this)" title="3MF con cada zona pintada de un filamento: se abre en Bambu Studio ya en color">Para imprimir en color (3MF pintado)</a>
        <a class="btn" href="${img(modelo)}?descargar=1" title="GLB con la textura de Meshy: para verlo en 3D en el ordenador. Bambu Studio no usa su color">Para ver en 3D (GLB)</a>
        ${modelo.extra ? `<a class="btn" href="/api/modelos/${modelo.id}/extra?descargar=1" title="STL: solo la forma, sin ningún color">Solo forma (STL)</a>` : ''}
      </div>
      ${modelo.filamentos?.length ? `<p class="filamentos">Filamentos del 3MF en color: ${modelo.filamentos.map((f, i) =>
        `<span><i style="background:${esc(f.color)}"></i>${i + 1}. ${esc(f.nombre)} (${Math.round(f.parte * 100)}%)</span>`).join('')}</p>` : ''}` : ''}` : ''}
    ${ms.some(m => m.instrucciones) ? `<details class="historial"><summary>Cambios pedidos</summary><ul>${ms.filter(m => m.instrucciones).map(m => `<li>${esc(m.instrucciones)}</li>`).join('')}</ul></details>` : ''}
  </div>`;
}
function preparandoColor(a){
  if (a.dataset.avisado) return;
  a.dataset.avisado = 1;
  toast('Preparando el 3MF en color: la primera vez tarda hasta un minuto', 6000);
}
async function accionMeshy(pid, lid, accion){
  let body;
  if (accion === 'cambio') {
    const t = document.getElementById(`cambio-${lid}`).value.trim();
    if (t.length < 3) return toast('Escribe qué quieres cambiar');
    body = JSON.stringify({instrucciones: t});
  }
  if (accion === 'modelo3d' && !confirm('Se creará el modelo 3D con este boceto (30 créditos de Meshy). ¿Seguimos?')) return;
  try {
    await api(`/api/pedidos/${pid}/lineas/${lid}/${accion}`, {method:'POST', body});
    toast({boceto:'Meshy está dibujando el boceto', cambio:'Cambio enviado a Meshy', modelo3d:'Meshy está creando el modelo 3D'}[accion]);
    cargarModelos(pid);
  } catch (e) { toast(e.message, 6000); }
}

// --- Figura 3D en CSS (decoración de la pantalla de acceso) ---------------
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
function figura(p, figId='fig', stageId='stage'){
  const fig = document.getElementById(figId), stage = document.getElementById(stageId);
  const ojos = '<span class="eye" style="left:30px"></span><span class="eye" style="right:30px"></span>';
  fig.innerHTML = '';
  fig.append(cuboid(130,14,96,'#2A3542',0,56), cuboid(58,48,40,p.color||'#2D5BFF',0,8),
             cuboid(112,100,100,'#F2C9A8',0,-94,ojos), cuboid(118,30,106,p.pelo||'#3B2A20',0,-110));
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let giro = -24, drag = false, x0 = 0;
  const loop = () => { if (!drag && !reduce) giro += .35; fig.style.transform = `translateY(-10px) rotateX(-14deg) rotateY(${giro}deg)`; requestAnimationFrame(loop); };
  loop();
  stage.onpointerdown = e => { drag = true; x0 = e.clientX; stage.setPointerCapture(e.pointerId); };
  stage.onpointermove = e => { if (drag) { giro += (e.clientX - x0) * .6; x0 = e.clientX; } };
  stage.onpointerup = stage.onpointercancel = () => drag = false;
}

let tt; function toast(m, ms = 2600){ const t = document.getElementById('toast'); if (!t) return; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), ms); }

// Arranque de las páginas del panel: cargar datos del servidor y pintar.
if (document.body.dataset.page !== 'login'){
  montarFicha();
  document.addEventListener('DOMContentLoaded', () =>
    cargar().then(() => {
      window.renderPagina?.();
      const pendiente = sessionStorage.getItem('abrir');          // venir desde Correos -> "Ver pedido"
      if (pendiente && get(pendiente)) { sessionStorage.removeItem('abrir'); abrir(pendiente); }
    }).catch(e => toast(e.message)));
}
