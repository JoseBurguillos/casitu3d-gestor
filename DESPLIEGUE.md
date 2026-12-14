# Subir el gestor a GitHub y Railway

## 1. GitHub (una vez)
1. En la cuenta de GitHub que vayáis a usar: **New repository**.
   - Nombre: `casitu3d-gestor`
   - **Private** (importante: es vuestro código).
   - No marques README ni .gitignore (el proyecto ya los tiene).
2. En la carpeta del proyecto, en PowerShell:
   ```powershell
   git remote add origin https://github.com/CUENTA/casitu3d-gestor.git
   git push -u origin main
   ```
   (cambia `CUENTA` por el usuario de GitHub). La primera vez te pedirá iniciar sesión en GitHub.

Desde entonces, cada vez que haya cambios basta con `git push` y Railway se actualiza solo.

## 2. Railway (cuenta de tu socio)
1. **New Project → Deploy from GitHub repo** → elegir `casitu3d-gestor`.
   Si no aparece, en Railway: *Configure GitHub App* y dar acceso a ese repositorio.
2. Railway compila Next.js y Python con el `Dockerfile` y usa `railway.json`. El primer despliegue fallará por falta de variables: es normal.
3. **Volumen** (para que los pedidos no se borren en cada actualización):
   en el servicio → clic derecho / **+ New → Volume** → *Mount path*: `/data`.
4. **Variables** (pestaña *Variables* → *Raw Editor*): copia el contenido de
   `datos/RAILWAY-VARIABLES.txt` (está en tu ordenador, no en GitHub) y completa:
   - `PANEL_CLAVE_HASH`: ejecuta `.venv\Scripts\python -m app.hash_clave`, escribe la contraseña del taller y pega el resultado.
   - `SHOPIFY_CLIENT_ID` y `SHOPIFY_CLIENT_SECRET`: del Dev Dashboard (si aún no los tenéis, déjalas vacías y añadidlas después).
5. **Settings → Networking → Generate Domain**. Te dará algo como `casitu3d-gestor-production.up.railway.app`.
6. Comprobar:
   - `https://ESE-DOMINIO/salud` debe decir `{"ok":true}`
   - `https://ESE-DOMINIO/panel/` → entrar con usuario `taller` y vuestra contraseña.

## 3. Cuando estén las claves de Shopify
1. Añadirlas en Variables (Railway reinicia solo).
2. En el panel: **Traer pedidos de Shopify**.
3. Activar los pedidos automáticos (desde tu ordenador, con el `.env` relleno):
   ```powershell
   .venv\Scripts\python -m app.shopify webhooks https://ESE-DOMINIO/webhooks/shopify
   ```

## 4. Dominios propios (cuando queráis)
En Railway → *Settings → Networking → Custom Domain*: añadir `panel.casitu3d.com` y `seguimiento.casitu3d.com`.
Railway os dará un registro **CNAME** para cada uno; se añade en el proveedor donde tenéis el dominio casitu3d.

**Importante:** con dominio propio, Railway redirige la dirección `*.up.railway.app` al dominio nuevo, y Shopify
**no sigue redirecciones**: los pedidos dejarían de entrar solos. Al cambiar de dominio, apuntad los avisos al nuevo
(hoy: `https://produccion.casitu3d.com/webhooks/shopify`). Comprobar a dónde apuntan:
```powershell
.venv\Scripts\python -c "from app import shopify; print(shopify.graphql('{webhookSubscriptions(first:20){nodes{topic uri}}}'))"
```

## Avisos móviles

La suscripción se activa en cada dispositivo desde el menú del taller. En iPhone, abre el panel en Safari y usa Compartir → Añadir a pantalla de inicio. Después abre el icono y pulsa Activar avisos. El botón Enviar aviso de prueba comprueba la entrega en ese dispositivo.

Los avisos de inactividad se activan al pasar tres días naturales en la misma fase. Puedes ajustar el plazo con `AVISO_SIN_MOVIMIENTO_DIAS`. El valor predeterminado de `CORREOS_CADA_MIN` es 5. El volumen persistente con la base del gestor conserva las suscripciones y la clave de firma.

## Etiquetas de envío

Para consultar tarifas y comprar una etiqueta de un bulto, configura una integración API de Sendcloud y las variables `SENDCLOUD_PUBLIC_KEY`, `SENDCLOUD_SECRET_KEY` y `SENDCLOUD_REMITENTE` en Railway. El remitente es un JSON con `name`, `address_line_1`, `postal_code`, `city` y `country_code`. Añade el número de calle en `house_number` si lo requiere el transportista. Debe haber un transportista activo con precios disponibles y un método de pago en Sendcloud.

El gestor muestra las opciones con precio para el bulto y pide confirmación antes de comprar. Los servicios que requieren punto de recogida se excluyen. Si el servicio pide aduanas, completa la factura, los datos fiscales aplicables y la información de cada artículo antes de confirmar la compra. Podrás abrir el PDF aduanero desde la ficha. La etiqueta PDF y el seguimiento se guardan en la ficha. Marcad el pedido como enviado al entregar el paquete al transportista.

Para destinos peninsulares, Desde **Expedición**, el enlace al pedido de Shopify permite comprar la etiqueta de Correos. Al volver a abrir la ficha, el gestor permite imprimir las etiquetas ya compradas allí. Para Canarias, Baleares, Ceuta, Melilla y destinos internacionales se muestra primero la consulta de tarifas de Sendcloud. En los demás destinos queda disponible como alternativa.

## Modelos 3D para imprimir en color

El botón **Para imprimir en color (3MF pintado)** convierte la textura del GLB de Meshy en un 3MF con cada zona
pintada de un filamento del taller, que Bambu Studio y OrcaSlicer abren ya en color (Archivo → Abrir proyecto).
Se prepara solo al terminar el modelo (unos 20 s y hasta ~800 MB de memoria en el servidor).
Variables opcionales en Railway:
- `FILAMENTOS`: `Nombre:#color` separados por comas. Tras `|`, otros colores que se imprimen con ese filamento
  (el rubio, con el blanco); con `*` delante, los que solo se usan si encajan claramente.
- `MODELO_COLORES`: máximo de filamentos a la vez (por defecto 4, los huecos del AMS).
