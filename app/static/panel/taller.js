const camposDireccion = [
  ['firstName','Nombre',true], ['lastName','Apellidos'], ['company','Empresa'],
  ['address1','Dirección',true], ['address2','Piso o complemento'], ['city','Localidad',true],
  ['zip','Código postal',true], ['provinceCode','Código de provincia'],
  ['countryCode','Código de país (ES, PT…)',true], ['phone','Teléfono']
];

function _ponerPedido(p){
  const pedido = normalizar(p);
  pedidos = pedidos.map(x => x.id === pedido.id ? pedido : x);
  window.renderPagina?.();
  if (abierto === pedido.id) ficha(pedido);
}

function _modal(titulo){
  document.querySelector('#modal-taller')?.remove();
  const dialogo = document.createElement('dialog');
  dialogo.id = 'modal-taller';
  dialogo.className = 'modal-taller';
  dialogo.innerHTML = '<header><h2></h2><button class="x" aria-label="Cerrar">×</button></header><div class="modal-contenido"></div>';
  dialogo.querySelector('h2').textContent = titulo;
  dialogo.querySelector('.x').onclick = () => dialogo.close();
  dialogo.addEventListener('keydown', e => { if (e.key === 'Escape') e.stopPropagation(); });
  dialogo.addEventListener('close', () => dialogo.remove(), {once:true});
  document.body.append(dialogo);
  dialogo.showModal();
  return {dialogo, cuerpo:dialogo.querySelector('.modal-contenido')};
}

function _estado(salida, texto, error=false){
  salida.textContent = texto;
  salida.classList.toggle('error', error);
}

async function fichaGestion(id, inicio='datos'){
  const {dialogo, cuerpo} = _modal('Gestionar pedido #' + id);
  cuerpo.textContent = 'Consultando pedido…';
  let detalle;
  try { detalle = await api('/api/pedidos/' + id + '/detalle'); }
  catch (e) { cuerpo.textContent = e.message; return; }
  _ponerPedido(detalle.pedido);
  const tabs = [['datos','Datos de entrega'],['productos','Editar productos'],['enviar','Expedición']];
  cuerpo.innerHTML = '<div class="gestor-tabs" role="group" aria-label="Gestionar pedido">'
    + tabs.map(([clave, texto]) => '<button class="btn" type="button" data-tab="' + clave + '">' + texto + '</button>').join('')
    + '</div><p class="gestor-aviso muted"></p><section id="gestor-cuerpo"></section>';
  cuerpo.querySelector('.gestor-aviso').textContent = detalle.aviso;
  const panel = cuerpo.querySelector('#gestor-cuerpo');
  const botones = [...cuerpo.querySelectorAll('[data-tab]')];
  for (const boton of botones) {
    boton.onclick = () => {
      botones.forEach(b => b.setAttribute('aria-pressed', b === boton));
      const tab = boton.dataset.tab;
      if (tab === 'datos') editarEntrega(panel, detalle, dialogo);
      if (tab === 'productos') editarProductos(panel, detalle, dialogo);
      if (tab === 'enviar') editarExpedicion(panel, detalle, dialogo);
    };
  }
  botones.find(b => b.dataset.tab === inicio).click();
}

function editarEntrega(panel, detalle, dialogo) {
  const d = detalle.pedido.direccion || {};
  const p = detalle.pedido;
  const puede = !p.shopify_id || detalle.permisos.includes('write_orders');
  const valores = {...{firstName:p.nombre, lastName:p.apellidos, city:p.ciudad}, ...d};
  panel.innerHTML = '<form class="gestor-form"><fieldset class="gestor-grid" ' + (puede ? '' : 'disabled') + '>'
    + camposDireccion.map(([k,label,req]) => '<label>' + label + '<input class="campo" name="' + k
      + '" value="' + esc(valores[k]) + '" maxlength="' + (k === 'countryCode' ? 2 : 160) + '" ' + (req?'required':'') + '></label>').join('')
    + '<label>Correo electrónico<input class="campo" type="email" name="email" value="' + esc(p.email)
    + '" maxlength="254"></label></fieldset>'
    + (puede ? '<button class="btn btn-accent">Guardar datos de entrega</button>'
      : '<p class="muted">Shopify debe conceder al gestor permiso para editar los datos de entrega.</p>')
    + '<p class="gestor-estado" role="status"></p></form>';
  const form = panel.querySelector('form');
  form.onsubmit = async event => {
    event.preventDefault();
    const boton = form.querySelector('button');
    boton.disabled = true;
    const {email, ...direccion} = Object.fromEntries(new FormData(form));
    try {
      const datos = await api('/api/pedidos/' + p.id + '/datos', {method:'PUT',body:JSON.stringify({email,direccion})});
      _ponerPedido(datos);
      dialogo.close();
      toast('Datos de entrega guardados');
    } catch (e) { _estado(form.querySelector('[role=status]'),e.message,true); }
    finally { boton.disabled = false; }
  };
}

function editarProductos(panel, detalle, dialogo){
  const p = detalle.pedido;
  const puede = detalle.permisos.includes('write_order_edits') && detalle.permisos.includes('read_order_edits');
  const catalogo = detalle.permisos.includes('read_products');
  panel.innerHTML = '<form class="gestor-form">'
    + p.lineas.map(l => '<label class="gestor-producto">' + miniatura(l)
      + '<span>' + esc(l.producto) + '<small>' + esc(l.variante) + '</small></span>'
      + '<input class="campo" type="number" aria-label="Cantidad de '+esc(l.producto)+'" name="' + l.id + '" value="' + l.cantidad
      + '" min="0" max="100" required ' + (puede && l.shopify_linea ? '' : 'disabled') + '></label>').join('')
    + (puede && catalogo
      ? '<div class="busca-catalogo"><label>Buscar producto o variante<input type="search" class="campo" id="buscar-variante"></label>'
        + '<button type="button" class="btn" id="buscar-producto">Buscar</button></div><div id="resultados-catalogo"></div><div id="productos-nuevos"></div>' : '')
    + (puede ? '<p class="muted">Pon una cantidad de 0 para quitar un producto. Revisa el total antes de confirmar.</p>'
      + '<button class="btn btn-dark">Calcular nuevo total</button><div id="resumen-edicion"></div>'
      : '<p class="muted">Shopify debe conceder al gestor permiso para editar los productos del pedido.</p>')
    + '<p class="gestor-estado" role="status"></p></form>';
  if (!puede) return;
  const form = panel.querySelector('form');
  const salida = form.querySelector('[role=status]');
  const nuevas = new Map();
  const resumen = panel.querySelector('#resumen-edicion');
  form.oninput = () => resumen.replaceChildren();
  const buscar = panel.querySelector('#buscar-producto');
  if (buscar) {
    const campo = panel.querySelector('#buscar-variante');
    campo.addEventListener('keydown', e => { if(e.key === 'Enter') { e.preventDefault(); buscar.click(); } });
    buscar.onclick = async () => {
      const resultados = panel.querySelector('#resultados-catalogo');
      resultados.textContent = 'Buscando…';
      try {
        const variantes = await api('/api/catalogo/variantes?q=' + encodeURIComponent(campo.value.trim()));
        resultados.replaceChildren();
        for (const v of variantes) {
          const boton = document.createElement('button');
          boton.type = 'button'; boton.className = 'btn';
          boton.textContent = v.displayName + (v.price ? ' · ' + euros(Number(v.price)) : '');
          boton.onclick = () => {
            if (nuevas.has(v.id)) return;
            resumen.replaceChildren();
            const div = document.createElement('div');
            div.className = 'gestor-producto';
            div.innerHTML = '<label>' + esc(v.displayName)
              + '<input class="campo" type="number" value="1" min="1" max="100" required aria-label="Cantidad"></label>'
              + '<button type="button" class="btn">Quitar</button>';
            div.querySelector('button').onclick = () => { nuevas.delete(v.id); div.remove(); resumen.replaceChildren(); };
            nuevas.set(v.id, div.querySelector('input'));
            panel.querySelector('#productos-nuevos').append(div);
          };
          resultados.append(boton);
        }
        if (!variantes.length) resultados.textContent = 'No se encontraron variantes.';
      } catch (e) { resultados.textContent = e.message; }
    };
  }
  form.onsubmit = async event => {
    event.preventDefault();
    const calcular = form.querySelector('button:not([type=button])');
    calcular.disabled = true;
    resumen.replaceChildren();
    _estado(salida,'Calculando en Shopify…');
    try {
      const campos = Object.fromEntries(new FormData(form));
      const cantidades = Object.fromEntries(Object.entries(campos).map(([k,v]) => [k, Number(v)]));
      const r = await api('/api/pedidos/' + p.id + '/edicion', {method:'POST',
        body:JSON.stringify({cantidades,nuevas:[...nuevas].map(([variante,c]) => ({variante,cantidad:Number(c.value)}))})});
      resumen.innerHTML = '<p>Nuevo total <strong>' + esc(moneda(r.total)) + '</strong></p>'
        + '<p class="muted">Si cambia el importe pendiente, revisa el cobro o el reembolso del pedido.</p>'
        + '<button type="button" class="btn btn-accent">Confirmar cambios en Shopify</button>';
      _estado(salida,'');
      resumen.querySelector('button').onclick = async e => {
        const b = e.target; b.disabled = true;
        try {
          const guardado = await api('/api/pedidos/' + p.id + '/edicion/confirmar', {method:'POST',
            body:JSON.stringify({confirmacion:r.confirmacion})});
          _ponerPedido(guardado.pedido);
          dialogo.close();
          toast(guardado.aviso || 'Productos actualizados en Shopify', 5500);
        } catch (ex) { _estado(salida,ex.message,true); b.disabled = false; }
      };
    } catch (e) { _estado(salida,e.message,true); }
    finally { calcular.disabled = false; }
  };
}

function moneda(total) {
  if (!total) return '';
  return new Intl.NumberFormat('es-ES', {style:'currency',currency:total.currencyCode || total.currency}).format(Number(total.amount ?? total.value));
}

async function editarExpedicion(panel, detalle, dialogo) {
  const p = detalle.pedido;
  const base = '/api/pedidos/' + p.id;
  panel.innerHTML = '<div class="btns" id="documentos-envio"><a class="btn btn-accent" href="' + base
    + '/albaran" target="_blank" rel="noopener">Imprimir albarán</a></div>'
    + '<p id="aviso-envio" class="muted" role="status">Consultando etiquetas…</p>'
    + '<details id="sendcloud-alternativa"><summary>Sendcloud · envío alternativo</summary>'
    + '<div id="gestor-etiquetas"></div></details>';
  const documentos = panel.querySelector('#documentos-envio');
  const aviso = panel.querySelector('#aviso-envio');
  const sendcloud = panel.querySelector('#sendcloud-alternativa');
  const etiquetas = panel.querySelector('#gestor-etiquetas');
  let shop = {pedido_url:'',sendcloud_preferente:false,etiquetas:[],aviso:''};
  try {
    shop = await api(base + '/etiquetas-shopify');
  } catch (e) {
    shop.aviso = e.message;
  }
  if (!documentos.isConnected) return;
  const agregarEnlace = (texto,url) => {
    const a = document.createElement('a');
    a.className = 'btn';
    a.href = url;
    a.textContent = texto;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    documentos.append(a);
  };

  if (shop.aviso) aviso.textContent = shop.aviso;
  else if (shop.etiquetas.length || detalle.etiqueta) aviso.textContent = '';
  else if (shop.sendcloud_preferente) aviso.textContent = 'Para este destino, consulta los servicios disponibles en Sendcloud.';
  else if (shop.pedido_url) aviso.textContent = 'Compra la etiqueta de Correos en el pedido de Shopify. Después podrás imprimirla desde esta ficha.';
  else aviso.textContent = '';

  for (const etiqueta of shop.etiquetas) {
    const numero = shop.etiquetas.length > 1 && etiqueta.numero ? ' · ' + etiqueta.numero : '';
    agregarEnlace('Imprimir etiqueta de Shopify' + numero, etiqueta.url);
  }
  if (detalle.etiqueta) {
    agregarEnlace('Imprimir etiqueta de Sendcloud', base + '/etiqueta');
    if (detalle.etiqueta.requiere_aduana) {
      agregarEnlace('Imprimir declaración de aduanas', base + '/etiqueta?tipo=customs-declaration');
    }
  }
  if (shop.pedido_url) {
    agregarEnlace(shop.etiquetas.length || detalle.etiqueta ? 'Ver pedido en Shopify' : 'Abrir pedido en Shopify', shop.pedido_url);
  }

  if (shop.etiquetas.length || detalle.etiqueta) {
    sendcloud.remove();
    return;
  }
  if (p.oculto || p.fase >= ENVIADO) {
    sendcloud.remove();
    return;
  }
  if (shop.sendcloud_preferente || !shop.pedido_url) {
    sendcloud.open = true;
  }
  if (!detalle.envios) {
    etiquetas.textContent = 'La compra de etiquetas estará disponible al conectar Sendcloud.';
    return;
  }
  etiquetas.innerHTML = '<form class="gestor-form"><h3>Etiqueta de envío</h3><fieldset class="gestor-grid">'
    + [['gramos','Peso (g)',10,30000,1],['largo','Largo (cm)',1,160,0.1],['ancho','Ancho (cm)',1,160,0.1],['alto','Alto (cm)',1,160,0.1]].map(
      ([k,n,min,max,step]) => '<label>' + n + '<input type="number" name="' + k + '" min="' + min
        + '" max="' + max + '" step="' + step + '" class="campo" required></label>').join('')
    + '</fieldset><button class="btn btn-dark">Consultar tarifas</button><p class="gestor-estado" role="status"></p></form><div id="tarifas"></div>';
  const form = etiquetas.querySelector('form');
  const tarifas = etiquetas.querySelector('#tarifas');
  const estado = form.querySelector('[role=status]');
  form.oninput = () => tarifas.replaceChildren();
  form.onsubmit = async event => {
    event.preventDefault();
    const boton = form.querySelector('button');
    boton.disabled = true;
    tarifas.replaceChildren();
    _estado(estado,'Consultando tarifas…');
    try {
      const bulto = Object.fromEntries([...new FormData(form)].map(([k,v]) => [k,Number(v)]));
      const opciones = await api(base + '/etiqueta/tarifas',{method:'POST',body:JSON.stringify(bulto)});
      _estado(estado, opciones.length ? '' : 'Sin tarifas con precio para este bulto y destino.');
      for (const opcion of opciones) {
        const linea = document.createElement('div');
        linea.className = 'tarifa';
        linea.innerHTML = '<div><strong>' + esc(opcion.name) + '</strong><br>' + esc(moneda(opcion.total))
          + '</div><button class="btn">Comprar etiqueta</button>';
        const comprar = async (b, aduana = null) => {
          if (!confirm('¿Comprar esta etiqueta por ' + moneda(opcion.total) + '?')) return;
          b.disabled = true;
          try {
            await api(base + '/etiqueta',{method:'POST',body:JSON.stringify({confirmacion:opcion.confirmacion,aduana})});
            try { await cargar(); } catch {}
            if (get(p.id)) _ponerPedido(get(p.id));
            dialogo.close();
            await fichaGestion(p.id,'enviar');
          } catch (ex) {
            _estado(estado,ex.message,true);
            b.disabled = false;
          }
        };
        const botonTarifa = linea.querySelector('button');
        if (opcion.requiere_aduana) {
          botonTarifa.textContent = 'Completar aduanas';
          botonTarifa.onclick = () => {
            tarifas.querySelector('#declaracion-aduanas')?.remove();
            formularioAduana(linea,p,comprar,opcion.total);
          };
        } else {
          botonTarifa.onclick = e => comprar(e.target);
        }
        tarifas.append(linea);
      }
    } catch (e) { _estado(estado,e.message,true); }
    finally { boton.disabled = false; }
  };
}

function formularioAduana(linea,p,comprar,total){
  const form = document.createElement('form');
  form.className = 'gestor-form';
  form.id = 'declaracion-aduanas';
  const canarias = p.direccion?.countryCode === 'ES' && /^(35|38)[0-9]{3}$/.test(p.direccion.zip || '');
  const campo = (label,name,otros='') => '<label>' + label + '<input class="campo" name="' + name + '" ' + otros + '></label>';
  form.innerHTML = '<h3>Declaración de aduanas</h3><fieldset class="gestor-grid">'
    + campo('Número de factura','factura','maxlength="40" required')
    + campo('Fecha de factura','fecha_factura','type="date" required')
    + '<label>Tipo de venta<select class="campo" name="tipo_exportacion"><option value="commercial_b2c">A particular</option>'
    + '<option value="commercial_b2b">A empresa</option></select></label>'
    + '<label>Identificación del destinatario<select class="campo" name="tipo_id_destinatario">'
    + '<option value="NID">DNI o NIE</option><option value="VAT">NIF de empresa</option><option value="PAS">Pasaporte</option></select></label>'
    + campo(canarias ? 'Número de identificación del destinatario' : 'Número de identificación, si procede',
      'nif_destinatario','maxlength="100"' + (canarias ? ' required' : ''))
    + campo('NIF-IVA del remitente, si procede','nif_remitente','maxlength="100"')
    + campo('EORI del remitente, si procede','eori_remitente','maxlength="100"')
    + '</fieldset>' + p.lineas.map(l => '<fieldset class="gestor-grid aduana-articulo" data-linea="' + l.id + '">'
      + '<legend>' + esc(l.producto) + ' · ' + l.cantidad + ' ud.</legend>'
      + campo('Descripción aduanera','descripcion','maxlength="255" required value="' + esc(l.producto) + '"')
      + campo('Código arancelario (SA)','codigo_sa','inputmode="numeric" pattern="[0-9]{6,12}" required')
      + campo('País de fabricación (ES, PT…)','origen','maxlength="2" pattern="[A-Za-z]{2}" required')
      + campo('Peso por unidad (g)','peso_gramos','type="number" min="1" max="30000" step="1" required')
      + campo('Valor declarado por unidad (€)','valor_unitario','type="number" min="0.01" step="0.01" required')
      + '</fieldset>').join('')
    + '<button class="btn btn-accent">Comprar etiqueta · ' + esc(moneda(total)) + '</button>';
  linea.after(form);
  form.elements.factura.focus();
  form.onsubmit = e => {
    e.preventDefault();
    const datos = new FormData(form);
    const aduana = Object.fromEntries(['factura','fecha_factura','tipo_exportacion','tipo_id_destinatario',
      'nif_destinatario','nif_remitente','eori_remitente'].map(k => [k,datos.get(k)]));
    aduana.articulos = [...form.querySelectorAll('.aduana-articulo')].map(f => ({
      linea:Number(f.dataset.linea), descripcion:f.querySelector('[name=descripcion]').value,
      codigo_sa:f.querySelector('[name=codigo_sa]').value, origen:f.querySelector('[name=origen]').value,
      peso_gramos:Number(f.querySelector('[name=peso_gramos]').value), valor_unitario:f.querySelector('[name=valor_unitario]').value
    }));
    comprar(form.querySelector('button'),aduana);
  };
}

function abrirCorte(mid, cuellos){
  const {cuerpo} = _modal('Preparar cabeza y cuerpo');
  const base = '/api/modelos/' + mid;
  cuerpo.innerHTML = '<p>Gira el modelo de frente y toca el centro de ' + (cuellos === 2 ? 'cada cuello.' : 'su cuello.')
    + ' El taller genera la espiga y el alojamiento a partir de ese corte.</p>'
    + '<model-viewer class="visor-corte" src="' + base + '/archivo" camera-controls interaction-prompt="none" alt="Visor para marcar el cuello"></model-viewer>'
    + '<div class="gestor-tabs"><button type="button" class="btn" id="limpiar-cortes">Borrar marcas</button><span id="marcas" role="status"></span></div>'
    + '<form class="gestor-form"><fieldset class="gestor-grid">' + [
      ['altura_mm','Altura de la figura (mm)',120,50,350,1], ['diametro_mm','Diámetro de espiga (mm)',6,2.5,14,0.1],
      ['holgura_mm','Holgura por lado (mm)',0.25,0.1,0.8,0.05], ['profundidad_mm','Profundidad (mm)',5,2,12,0.1]
    ].map(([k,n,v,min,max,step]) => '<label>' + n + '<input type="number" class="campo" name="' + k + '" min="' + min + '" max="' + max
      + '" step="' + step + '" value="' + v + '" required></label>').join('')
    + '</fieldset><button class="btn btn-accent" disabled>Descargar piezas STL</button><p class="gestor-estado" role="status"></p></form>';
  const visor = cuerpo.querySelector('model-viewer');
  const form = cuerpo.querySelector('form');
  const boton = form.querySelector('button');
  const marcas = cuerpo.querySelector('#marcas');
  const estado = form.querySelector('[role=status]');
  const seleccion = [];
  const actualizar = () => {
    marcas.textContent = seleccion.length + ' de ' + cuellos + ' cuellos marcados';
    boton.disabled = seleccion.length !== cuellos;
  };
  actualizar();
  visor.addEventListener('error', () => _estado(estado,'No se pudo cargar el modelo 3D.',true));
  visor.addEventListener('click', event => {
    if (seleccion.length >= cuellos || !visor.positionAndNormalFromPoint) return;
    const punto = visor.positionAndNormalFromPoint(event.clientX,event.clientY);
    if (!punto) return;
    const dim = visor.getDimensions();
    const centro = visor.getBoundingBoxCenter();
    const x = (punto.position.x - centro.x) / dim.x + 0.5;
    const altura = (punto.position.y - centro.y) / dim.y + 0.5;
    if (x <= 0 || x >= 1 || altura <= 0.15 || altura >= 0.9) return;
    seleccion.push({x,altura});
    const puntoVista = document.createElement('button');
    puntoVista.type = 'button'; puntoVista.tabIndex = -1;
    puntoVista.slot = 'hotspot-corte-' + seleccion.length;
    puntoVista.className = 'marca-corte';
    puntoVista.textContent = seleccion.length;
    puntoVista.dataset.position = [punto.position.x,punto.position.y,punto.position.z].map(v=>v+'m').join(' ');
    visor.append(puntoVista);
    actualizar();
  });
  cuerpo.querySelector('#limpiar-cortes').onclick = () => {
    seleccion.length = 0;
    visor.querySelectorAll('.marca-corte').forEach(m=>m.remove());
    actualizar();
  };
  form.onsubmit = async event => {
    event.preventDefault();
    boton.disabled = true;
    _estado(estado,'Cortando y comprobando encajes…');
    try {
      const medidas = Object.fromEntries([...new FormData(form)].map(([k,v])=>[k, Number(v)]));
      const r = await fetch(base + '/piezas',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...medidas,cuellos:seleccion})});
      if (!r.ok) {
        const fallo = await r.json().catch(() => ({}));
        throw new Error(typeof fallo.detail === 'string' ? fallo.detail : 'Revisa las marcas y las medidas.');
      }
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement('a');
      a.href = url; a.download = 'piezas-modelo-' + mid + '.zip'; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      _estado(estado,'Piezas listas. Mantén su escala al laminar.');
    } catch (e) { _estado(estado,e.message,true); }
    finally { actualizar(); }
  };
}
