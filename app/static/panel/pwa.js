let instalacion;
let registroPush;
let tarjetaAvisos;
let suscripcionAvisos;
let claveAvisos;
const esIOS = /iPad|iPhone|iPod/.test(navigator.userAgent)
  || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const appInstalada = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

window.addEventListener('beforeinstallprompt', event => {
  event.preventDefault();
  instalacion = event;
});

function obtenerRegistroPush() {
  if (!registroPush) {
    registroPush = navigator.serviceWorker.register('/panel/sw.js')
      .then(registro => registro.active ? registro : navigator.serviceWorker.ready)
      .catch(error => {
        registroPush = null;
        throw error;
      });
  }
  return registroPush;
}

if ('serviceWorker' in navigator) obtenerRegistroPush().catch(() => {});

async function quitarAvisosLocales() {
  if (!('serviceWorker' in navigator)) return;
  const registro = await navigator.serviceWorker.getRegistration('/panel/');
  const suscripcion = await registro?.pushManager?.getSubscription();
  if (!suscripcion) return;
  await api('/api/avisos/dispositivo', {method:'DELETE',body:JSON.stringify({endpoint:suscripcion.endpoint})});
  await suscripcion.unsubscribe();
}

function controlesPwa() {
  const panel = document.getElementById('pwa-opciones');
  if (panel && !appInstalada()) {
    panel.innerHTML = '<button type="button" class="linkbtn">Instalar en el móvil</button><small id="pwa-mensaje" role="status"></small>';
    panel.querySelector('button').onclick = async () => {
      if (instalacion) {
        await instalacion.prompt();
        instalacion = null;
      } else {
        panel.querySelector('small').textContent = esIOS
          ? 'En Safari, toca Compartir y luego Añadir a pantalla de inicio.'
          : 'En el menú del navegador, elige Instalar aplicación o Añadir a pantalla de inicio.';
      }
    };
  }
  if (tarjetaAvisos) return;
  const main = document.getElementById('pwa-inicio');
  if (!main) return;

  tarjetaAvisos = document.createElement('section');
  tarjetaAvisos.className = 'pwa-inicio';
  tarjetaAvisos.setAttribute('aria-labelledby', 'pwa-inicio-titulo');
  tarjetaAvisos.innerHTML = '<div><h2 id="pwa-inicio-titulo">Avisos del taller</h2>'
    + '<p data-aviso-descripcion></p><p data-aviso-estado role="status"></p></div>'
    + '<div class="pwa-inicio-acciones"><button type="button" class="btn btn-accent"></button>'
    + '<button type="button" class="linkbtn" hidden>Desactivar avisos</button></div>';
  main.prepend(tarjetaAvisos);
  prepararAvisos();
}

function mostrarAvisos(descripcion, textoBoton, accion, desactivar) {
  tarjetaAvisos.querySelector('[data-aviso-descripcion]').textContent = descripcion;
  const principal = tarjetaAvisos.querySelector('.btn');
  principal.hidden = !textoBoton;
  principal.textContent = textoBoton || '';
  principal.disabled = !accion;
  principal.onclick = accion;
  const secundario = tarjetaAvisos.querySelector('.linkbtn');
  secundario.hidden = !desactivar;
  secundario.onclick = desactivar || null;
}

function mensajeAvisos(texto) {
  tarjetaAvisos.querySelector('[data-aviso-estado]').textContent = texto;
}

function mostrarPermisoBloqueado() {
  mostrarAvisos(esIOS
    ? 'Permite las notificaciones de Casi Tú 3D en Ajustes del dispositivo y vuelve al taller.'
    : 'Permite las notificaciones de este sitio en los ajustes del navegador y vuelve al taller.',
    'Comprobar permiso', prepararAvisos);
}

async function prepararAvisos() {
  mensajeAvisos('');
  if (esIOS && !appInstalada()) {
    mostrarAvisos('Para recibir avisos en iPhone o iPad, abre el panel en Safari, toca Compartir, añade la app a la pantalla de inicio y ábrela desde su icono.');
    return;
  }
  if (!('serviceWorker' in navigator) || !('Notification' in window) || !('PushManager' in window)) {
    mostrarAvisos('Abre el taller en un navegador compatible con notificaciones web.');
    return;
  }
  if (Notification.permission === 'denied') {
    mostrarPermisoBloqueado();
    return;
  }

  mostrarAvisos('Recibe avisos de correos, plazos y pedidos parados en este dispositivo.', 'Preparando avisos…');
  try {
    const [registro, {clave}] = await Promise.all([obtenerRegistroPush(), api('/api/avisos/clave')]);
    const binario = atob(clave.replace(/-/g, '+').replace(/_/g, '/'));
    claveAvisos = Uint8Array.from(binario, c => c.charCodeAt(0));
    suscripcionAvisos = await registro.pushManager.getSubscription();
    if (suscripcionAvisos && Notification.permission === 'granted') {
      const {activo} = await api('/api/avisos/estado', {
        method:'POST', body:JSON.stringify({endpoint:suscripcionAvisos.endpoint})
      });
      if (activo) {
        mostrarAvisosActivos();
        return;
      }
    }

    mostrarAvisos('Recibe avisos de correos, plazos y pedidos parados en este dispositivo.',
      'Activar avisos', () => activarAvisos(registro));
  } catch (error) {
    mostrarAvisos('No se pudieron preparar los avisos en este dispositivo.', 'Reintentar', prepararAvisos);
    mensajeAvisos(error.message);
  }
}

async function activarAvisos(registro) {
  const boton = tarjetaAvisos.querySelector('.btn');
  boton.disabled = true;
  mensajeAvisos('');
  try {
    // subscribe abre el permiso cuando hace falta. Se llama directamente desde el toque.
    const existente = Notification.permission === 'granted' ? suscripcionAvisos : null;
    const nueva = existente || await registro.pushManager.subscribe({
      userVisibleOnly:true, applicationServerKey:claveAvisos
    });
    suscripcionAvisos = nueva;
    await api('/api/avisos/dispositivo', {method:'PUT',body:JSON.stringify(nueva.toJSON())});
    mostrarAvisosActivos();
    mensajeAvisos('Avisos activados en este dispositivo.');
  } catch (error) {
    if (Notification.permission === 'denied') {
      mostrarPermisoBloqueado();
    } else if (error.name === 'AbortError' || error.name === 'NotSupportedError') {
      mensajeAvisos('El navegador no pudo conectar con su servicio de avisos. Revisa sus ajustes de notificaciones y vuelve a intentarlo.');
    } else {
      mensajeAvisos(error.name === 'NotAllowedError' ? 'Puedes tocar Activar avisos para volver a abrir el permiso.' : error.message);
    }
  } finally { boton.disabled = false; }
}

function mostrarAvisosActivos() {
  mostrarAvisos('Los avisos están activos en este dispositivo.', 'Enviar aviso de prueba',
    async () => {
      const boton = tarjetaAvisos.querySelector('.btn');
      boton.disabled = true;
      mensajeAvisos('');
      try {
        await api('/api/avisos/prueba',{method:'POST',body:JSON.stringify(suscripcionAvisos.toJSON())});
        mensajeAvisos('Aviso de prueba enviado.');
      } catch (error) { mensajeAvisos(error.message); }
      finally { boton.disabled = false; }
    },
    async event => {
      const boton = event.currentTarget;
      boton.disabled = true;
      try {
        await quitarAvisosLocales();
        suscripcionAvisos = null;
        await prepararAvisos();
        mensajeAvisos('Avisos desactivados en este dispositivo.');
      } catch (error) { mensajeAvisos(error.message); }
      finally { boton.disabled = false; }
    });
}
