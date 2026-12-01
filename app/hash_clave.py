"""Genera el valor de PANEL_CLAVE_HASH para Railway a partir de la contraseña del taller.

Uso:  python -m app.hash_clave
Escribe la contraseña (no se ve en pantalla) y copia el resultado en la variable PANEL_CLAVE_HASH.
La contraseña nunca se guarda: solo su versión cifrada.
"""
import getpass
import sys

from . import auth


def main():
    clave = getpass.getpass("Contraseña del taller: ")
    if len(clave) < 10:
        sys.exit("Usa al menos 10 caracteres.")
    if clave != getpass.getpass("Repítela: "):
        sys.exit("No coinciden.")
    print("\nCopia esto en la variable PANEL_CLAVE_HASH de Railway:\n")
    print(auth.cifrar(clave))


if __name__ == "__main__":
    main()
