let instalacion;
const registroPush = 'serviceWorker' in navigator
  ? navigator.serviceWorker.register('/panel/sw.js').catch(() => null) : Promise.resolve(null);

window.addEventListener('beforeinstallprompt', event => {
  event.preventDefault();
  instalacion = event;
});

async function quitarAvisosLocales() {
  const r = await registroPush;
  const suscripcion = await r?.pushManager?.getSubscription();
  if (!suscripcion) return;
  await api('/api/avisos/dispositivo', {method:'DELETE',body:JSON.stringify({endpoint:suscripcion.endpoint})});
  await suscripcion.unsubscribe();
}

async function controlesPwa() {
  const panel = document.getElementById('pwa-opciones');
  if (!panel) return;
  const instalado = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  panel.innerHTML = (instalado ? '' : '<button type="button" class="linkbtn" id="instalar-app">Instalar en el móvil</button>')
    + '<button type="button" class="linkbtn" id="avisos-app">Avisos en este dispositivo</button><button type="button" class="linkbtn" id="probar-aviso" hidden>Enviar aviso de prueba</button><small id="pwa-mensaje" role="status"></small>';
  const salida = panel.querySelector('#pwa-mensaje');
  const instalar = panel.querySelector('#instalar-app');
  if (instalar) instalar.onclick = async () => {
    if (instalacion) {
      await instalacion.prompt();
      instalacion = null;
    } else {
      salida.textContent = /iPhone|iPad|iPod/.test(navigator.userAgent)
        ? 'En Safari, toca Compartir y luego Añadir a pantalla de inicio.'
        : 'En el menú del navegador, elige Instalar aplicación o Añadir a pantalla de inicio.';
    }
  };
  const boton = panel.querySelector('#avisos-app');
  const registro = await registroPush;
  if (!registro?.pushManager || !('Notification' in window)) {
    boton.onclick = () => { salida.textContent = 'Instala el panel en la pantalla de inicio y ábrelo desde su icono para activar los avisos.'; };
    return;
  }
  let suscripcion = await registro.pushManager.getSubscription();
  const prueba = panel.querySelector('#probar-aviso');
  const rotulo = () => {
    boton.textContent = suscripcion ? 'Desactivar avisos' : 'Activar avisos';
    prueba.hidden = !suscripcion;
  };
  prueba.onclick = async () => {
    prueba.disabled = true;
    try {
      await api('/api/avisos/prueba',{method:'POST',body:JSON.stringify(suscripcion.toJSON())});
      salida.textContent = 'Aviso de prueba enviado.';
    } catch (error) { salida.textContent = error.message; }
    finally { prueba.disabled = false; }
  };
  rotulo();
  boton.onclick = async () => {
    boton.disabled = true;
    try {
      if (suscripcion) {
        await api('/api/avisos/dispositivo', {method:'DELETE', body:JSON.stringify({endpoint:suscripcion.endpoint})});
        await suscripcion.unsubscribe();
        suscripcion = null;
        salida.textContent = 'Avisos desactivados en este dispositivo.';
      } else {
        const permiso = await Notification.requestPermission();
        if (permiso !== 'granted') throw new Error('Permite los avisos en los ajustes de este navegador.');
        const {clave} = await api('/api/avisos/clave');
        const binario = atob(clave.replace(/-/g, '+').replace(/_/g, '/'));
        const nueva = await registro.pushManager.subscribe({
          userVisibleOnly:true, applicationServerKey:Uint8Array.from(binario, c => c.charCodeAt(0))
        });
        try {
          await api('/api/avisos/dispositivo', {method:'PUT', body:JSON.stringify(nueva.toJSON())});
        } catch (error) {
          await nueva.unsubscribe();
          throw error;
        }
        suscripcion = nueva;
        salida.textContent = 'Avisos activados en este dispositivo.';
      }
      rotulo();
    } catch (error) { salida.textContent = error.message; }
    finally { boton.disabled = false; }
  };
}
