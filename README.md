# Casi Tú 3D — Gestor de pedidos

Panel de producción para los socios y página de seguimiento para el cliente.

- **Panel** (`/panel/`): tablero por fases, pendientes, calendario de entregas, ocultar pedidos entregados. Cada socio entra con su usuario.
- **Seguimiento** (`/seguimiento/1047`): el cliente pone su número de pedido y ve su nombre de pila, lo que pidió, en qué paso va y cuándo sale y llega. Sin apellidos, dirección, email ni fotos.
- **Plazos**: producción de 10 a 15 días laborables y transporte de 1 a 3, editables en la tabla de ajustes (`/api/ajustes`).

## En tu ordenador

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m app.demo          # pedidos de ejemplo + usuario de pruebas (datos/CREDENCIALES-DEV.txt)
npm --prefix web ci
npm --prefix web run build
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Abre http://localhost:8000. Tests: `.venv\Scripts\python -m pytest`.

Crear o cambiar la contraseña de un socio:

```powershell
.venv\Scripts\python -m app.crear_usuario jose "José"
```

## En Railway

1. Nuevo proyecto desde este repositorio. Railway compila el panel de Next.js y React con el `Dockerfile` y sirve la API y el panel desde FastAPI.
2. Añadir un **volumen** montado en `/data`.
3. Variables: `SECRET_KEY` (una cadena larga aleatoria), `DATOS_DIR=/data`.
4. Crear los usuarios desde la consola del servicio: `python -m app.crear_usuario jose "José"`.
5. Dominios: añadir `panel.casitu3d.com` y `seguimiento.casitu3d.com` en *Settings → Networking* y crear el CNAME que indique Railway en vuestro proveedor de dominio.

## Siguientes pasos
1. Webhook de Shopify para que los pedidos entren solos.
2. Meshy: boceto, chat de cambios, modelo 3D y descarga GLB.
3. Respuestas de correo con Ollama + RAG.
4. Servidor MCP.
