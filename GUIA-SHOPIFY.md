# Conectar Shopify con el gestor de pedidos

Shopify ya no deja crear apps personalizadas desde el panel de la tienda: ahora se hacen en el **Dev Dashboard**. Son unos 10 minutos.

## 1. Crear la app
1. En el panel de Shopify ve a **Configuración → Apps → Desarrollar apps** y pulsa el enlace al **Dev Dashboard** (o entra directamente en dev.shopify.com con la cuenta de la tienda).
2. **Apps → Crear app → Empezar desde el Dev Dashboard**.
3. Nombre: `Gestor de pedidos Casi Tú 3D` → **Crear**.

## 2. Darle permisos
1. En la app, abre la **versión** y busca **Permisos de acceso (scopes)**.
2. En **Scopes** escribe estos tres, separados por comas:
   ```
   read_orders,read_merchant_managed_fulfillment_orders,write_merchant_managed_fulfillment_orders
   ```
   - `read_orders`: leer los pedidos.
   - Los otros dos: marcar el pedido como **enviado** en Shopify cuando lo marquéis en el panel (Shopify avisa al cliente con el número de seguimiento).
3. Si te aparece **Acceso a datos protegidos de clientes**, activa *nombre*, *email* y *dirección*. Los necesitamos para saber de quién es cada pedido. El cliente solo verá su nombre de pila.
4. Guarda y **publica la versión**.

## 3. Instalarla en la tienda
1. En la app pulsa **Instalar** y elige vuestra tienda.
2. Acepta los permisos.

## 4. Copiar las claves
1. En la app ve a **Configuración (Settings) → Credenciales**.
2. Necesitas el **Client ID** y el **Client secret**.
3. **No me las pegues en el chat.** Crea en la carpeta del proyecto un archivo llamado `.env` (copia `.env.example`) y rellénalo:
   ```
   SHOPIFY_TIENDA=xxxx.myshopify.com
   SHOPIFY_CLIENT_ID=...
   SHOPIFY_CLIENT_SECRET=...
   ```
   El `xxxx.myshopify.com` lo ves en Configuración → Dominios.

## 5. Probar
Reinicia la app, entra en el panel y pulsa **Traer pedidos de Shopify**. Aparecerán todos los pedidos abiertos sin enviar, con las fotos, instrucciones y color de base de cada figura.

Al pasar un pedido a **Enviado** en el panel, te pedirá el número de seguimiento y lo marcará como preparado en Shopify. Si Shopify fallara, el pedido queda guardado igualmente y en su ficha aparece el botón **Marcar como enviado en Shopify** para reintentarlo.

## 6. Pedidos automáticos (cuando esté en Railway)
Los pedidos nuevos entran solos mediante un aviso (webhook). Shopify necesita una dirección pública, así que se activa al subir la app:
```
python -m app.shopify webhooks https://produccion.casitu3d.com/webhooks/shopify
```
Mientras tanto, el botón **Traer pedidos de Shopify** hace lo mismo a mano.

## Edición de pedidos desde el taller

La versión de la app de Shopify debe tener `write_orders` para cambiar correo y dirección, `read_order_edits` y `write_order_edits` para calcular y confirmar cantidades, y `read_products` para buscar variantes del catálogo. Conserva los permisos de lectura y preparación ya instalados. Publica la versión en el Dev Dashboard y aprueba el acceso en la tienda con la cuenta propietaria de la app. El gestor usa un token temporal y detecta los permisos concedidos. Si aún conserva el token anterior, reinicia el servicio en Railway.

La vista previa de productos muestra el nuevo total antes de confirmar. Shopify conserva el control del cobro o del reembolso pendiente y aplica sus reglas a los pedidos que se pueden editar.
