"""Crea o cambia la contraseña de un socio.

Uso:  python -m app.crear_usuario jose "José"
Pide la contraseña sin mostrarla en pantalla.
"""
import getpass
import sys

from . import auth, db


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    usuario = sys.argv[1]
    nombre = sys.argv[2] if len(sys.argv) > 2 else usuario.capitalize()
    clave = getpass.getpass("Contraseña nueva: ")
    if len(clave) < 10:
        sys.exit("Usa al menos 10 caracteres.")
    if clave != getpass.getpass("Repítela: "):
        sys.exit("No coinciden.")
    db.iniciar()
    db.crear_usuario(usuario, nombre, auth.cifrar(clave))
    print(f"Usuario '{usuario}' listo.")


if __name__ == "__main__":
    main()
