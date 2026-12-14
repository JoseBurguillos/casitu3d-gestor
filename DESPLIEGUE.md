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
2. Railway detecta Python y usa `railway.json`. El primer despliegue fallará por falta de variables: es normal.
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
