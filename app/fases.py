"""Fases de producción de un pedido (el orden importa: se guardan como número)."""

REVISAR, POR_IMPRIMIR, IMPRIMIENDO, PINTANDO, POR_ENVIAR, ENVIADO = range(6)

NOMBRES = ["Revisar modelo", "Por imprimir", "Imprimiendo", "Pintando", "Por enviar", "Enviado"]

# Paso que ve el cliente en su página de seguimiento para cada fase interna.
PASO_CLIENTE = {
    REVISAR: "Diseñando tu figura",
    POR_IMPRIMIR: "Pedido recibido",        # en cola: para el cliente todavía no ha empezado la impresión
    IMPRIMIENDO: "Imprimiendo",
    PINTANDO: "Pintando",
    POR_ENVIAR: "Preparando el envío",
    ENVIADO: "Enviado",
}
