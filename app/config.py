"""Configuración leída de variables de entorno (Railway) con valores por defecto para desarrollo."""
import os
import secrets
from pathlib import Path

BASE = Path(__file__).resolve().parent
RAIZ = BASE.parent

# En local se pueden poner las claves en un archivo .env (no se sube a git). En Railway van en Variables.
_env = RAIZ / ".env"
if _env.exists():
    for _linea in _env.read_text(encoding="utf-8").splitlines():
        if "=" in _linea and not _linea.lstrip().startswith("#"):
            _k, _v = _linea.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"'))
DATOS = Path(os.environ.get("DATOS_DIR", RAIZ / "datos"))
DATOS.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.environ.get("DB_PATH", DATOS / "casitu3d.db"))
# Railway define alguna de estas variables en sus servidores.
PRODUCCION = any(os.environ.get(v) for v in ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID"))


def _clave_secreta() -> str:
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    if PRODUCCION:
        raise RuntimeError("Falta la variable SECRET_KEY en Railway.")
    # En desarrollo se genera una y se guarda para que las sesiones sobrevivan a reinicios.
    f = DATOS / ".secret_key"
    if not f.exists():
        f.write_text(secrets.token_urlsafe(48))
    return f.read_text().strip()


SECRET_KEY = _clave_secreta()

# Usuario único del taller (lo crea la app al arrancar). El hash se genera con: python -m app.hash_clave
PANEL_USUARIO = os.environ.get("PANEL_USUARIO", "")
PANEL_NOMBRE = os.environ.get("PANEL_NOMBRE", "Casi Tú 3D")
PANEL_CLAVE_HASH = os.environ.get("PANEL_CLAVE_HASH", "")

# Shopify (app creada en el Dev Dashboard, instalada en la tienda)
SHOPIFY_TIENDA = os.environ.get("SHOPIFY_TIENDA", "")            # ejemplo: casitu3d.myshopify.com
SHOPIFY_CLIENT_ID = os.environ.get("SHOPIFY_CLIENT_ID", "")
SHOPIFY_CLIENT_SECRET = os.environ.get("SHOPIFY_CLIENT_SECRET", "")
SHOPIFY_API_VERSION = os.environ.get("SHOPIFY_API_VERSION", "2026-10")
ZONA_HORARIA = "Europe/Madrid"

# Meshy (boceto estilo Funko y modelo 3D)
MESHY_API_KEY = os.environ.get("MESHY_API_KEY", "")

MESHY_MODELO_IMAGEN = os.environ.get("MESHY_MODELO_IMAGEN", "nano-banana")   # boceto y cambios: nano-banana (3) o nano-banana-2 (6)
MESHY_MODELO_3D = os.environ.get("MESHY_MODELO_3D", "latest")                  # 3D con color: latest (30) o meshy-6-lite (15)
MESHY_AUTO = os.environ.get("MESHY_AUTO", "1") == "1"   # generar el boceto solo al entrar un pedido nuevo
# Filamentos del taller para pintar el 3MF de impresión en color. Tras | otros colores que se imprimen con ese
# filamento (pelo rubio -> blanco); con * los que solo se usan si encajan claramente.
FILAMENTOS = os.environ.get("FILAMENTOS", "Blanco:#F2F2F2|#C0AC8A,Piel:#F3C9A8,Negro:#1E1E1E,Marrón:#6B4226,"
                                          "*Rojo:#C8102E,*Azul marino:#1B2A4A,*Amarillo:#F5C400")
MODELO_COLORES = int(os.environ.get("MODELO_COLORES", "4"))    # máximo de filamentos a la vez (huecos del AMS)

# Zoho Mail (correos de ayuda@, pedidos@, administracion@)
ZOHO_CLIENT_ID = os.environ.get("ZOHO_CLIENT_ID", "")
ZOHO_CLIENT_SECRET = os.environ.get("ZOHO_CLIENT_SECRET", "")
ZOHO_REFRESH_TOKEN = os.environ.get("ZOHO_REFRESH_TOKEN", "")

# Gmail (casitu3d@gmail.com), conectado por OAuth: python -m app.gmail conectar
GMAIL_CLIENT_ID = os.environ.get("GMAIL_CLIENT_ID", "")
GMAIL_CLIENT_SECRET = os.environ.get("GMAIL_CLIENT_SECRET", "")
GMAIL_REFRESH_TOKEN = os.environ.get("GMAIL_REFRESH_TOKEN", "")

# IA que prepara los borradores de respuesta (Claude Haiku: la más barata)
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
MODELO_CORREOS = os.environ.get("MODELO_CORREOS", "claude-haiku-5-5")
CORREOS_CADA_MIN = int(os.environ.get("CORREOS_CADA_MIN", "5"))     # minutos (0 = nunca)
AVISO_SIN_MOVIMIENTO_DIAS = int(os.environ.get("AVISO_SIN_MOVIMIENTO_DIAS", "3"))

# Valores por defecto de los ajustes editables desde el panel.
AJUSTES_POR_DEFECTO = {
    "plazo_min": "10",          # días laborables de producción
    "plazo_max": "15",
    "transporte_min": "1",      # días laborables del transportista
    "transporte_max": "3",
    "transportista": "Correos Express",
}

# Sendcloud v3, etiqueta PDF de un bulto, con tarifa antes de anunciar el envío.
SENDCLOUD_PUBLIC_KEY = os.environ.get("SENDCLOUD_PUBLIC_KEY", "")
SENDCLOUD_SECRET_KEY = os.environ.get("SENDCLOUD_SECRET_KEY", "")
SENDCLOUD_REMITENTE = os.environ.get("SENDCLOUD_REMITENTE", "")
