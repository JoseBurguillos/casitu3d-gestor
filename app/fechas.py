"""Cálculo de fechas de envío y llegada en días laborables (lunes a viernes, sin festivos).

La fecha límite de los pedidos de Shopify es la suya ("Preparar antes de"); este cálculo
solo se usa cuando Shopify no la da y para estimar la llegada.
"""
from datetime import date, timedelta

from .fases import ENVIADO, POR_ENVIAR

# Festivos nacionales. El 7 de diciembre de 2026 también lo salta Shopify (el 6 cae en domingo).
FESTIVOS = {date.fromisoformat(f) for f in (
    "2026-01-01", "2026-01-06", "2026-04-03", "2026-05-01", "2026-08-15", "2026-10-12",
    "2026-12-07", "2026-12-08", "2026-12-25",
    "2027-01-01", "2027-01-06", "2027-03-26", "2027-10-12", "2027-11-01", "2027-12-06",
    "2027-12-08",
)}


def es_laborable(d: date) -> bool:
    return d.weekday() < 5 and d not in FESTIVOS


def sumar_laborables(d: date, n: int) -> date:
    while n > 0:
        d += timedelta(days=1)
        if es_laborable(d):
            n -= 1
    return d


def primer_laborable(d: date) -> date:
    """El propio día si es laborable; si no, el siguiente laborable."""
    while not es_laborable(d):
        d += timedelta(days=1)
    return d


def rango_envio(creado: date, plazo_min: int, plazo_max: int) -> tuple[date, date]:
    """Fechas prometidas al hacer el pedido: entre plazo_min y plazo_max días laborables."""
    return sumar_laborables(creado, plazo_min), sumar_laborables(creado, plazo_max)


def estimacion(fase: int, envio_desde: date, envio_hasta: date, enviado_el: date | None,
               hoy: date, t_min: int, t_max: int) -> dict:
    """Rango de envío y de llegada que se enseña al cliente según cómo va el pedido.

    fase: ver app/fases.py (REVISAR … ENVIADO).
    """
    if fase >= ENVIADO and enviado_el:
        desde = hasta = enviado_el
    elif fase == POR_ENVIAR:
        # Ya está empaquetado: sale el próximo día laborable.
        desde = hasta = primer_laborable(hoy)
    else:
        desde, hasta = envio_desde, envio_hasta
        if hoy > hasta:            # va con retraso: no prometer una fecha pasada
            desde = hasta = sumar_laborables(hoy, 1)
        elif hoy > desde:
            desde = primer_laborable(hoy)
    return {
        "envio_desde": desde, "envio_hasta": hasta,
        "llegada_desde": sumar_laborables(desde, t_min),
        "llegada_hasta": sumar_laborables(hasta, t_max),
    }
