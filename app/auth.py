"""Contraseñas cifradas con scrypt (incluido en Python) y freno a intentos repetidos."""
import hashlib
import hmac
import secrets
import time

_N, _R, _P = 2 ** 14, 8, 1


def cifrar(clave: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=_N, r=_R, p=_P)
    return f"scrypt${sal.hex()}${h.hex()}"


def comprobar(clave: str, guardado: str) -> bool:
    try:
        _, sal, h = guardado.split("$")
    except ValueError:
        return False
    calc = hashlib.scrypt(clave.encode(), salt=bytes.fromhex(sal), n=_N, r=_R, p=_P)
    return hmac.compare_digest(calc.hex(), h)


# Máximo 5 intentos fallidos por IP cada 15 minutos.
_fallos: dict[str, list[float]] = {}
VENTANA, MAX_FALLOS = 15 * 60, 5


def bloqueado(ip: str) -> bool:
    ahora = time.time()
    _fallos[ip] = [t for t in _fallos.get(ip, []) if ahora - t < VENTANA]
    return len(_fallos[ip]) >= MAX_FALLOS


def fallo(ip: str):
    _fallos.setdefault(ip, []).append(time.time())


def limpiar(ip: str):
    _fallos.pop(ip, None)
