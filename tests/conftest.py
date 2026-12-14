import os
import sys
import tempfile
from pathlib import Path

import pytest

# Base de datos temporal: los tests nunca tocan la de verdad.
_tmp = Path(tempfile.mkdtemp())
os.environ["DATOS_DIR"] = str(_tmp)
os.environ["DB_PATH"] = str(_tmp / "test.db")
for _v in ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PROJECT_ID"):
    os.environ.pop(_v, None)
os.environ["SHOPIFY_CLIENT_SECRET"] = "secreto-de-test"
os.environ["CORREOS_CADA_MIN"] = "0"          # sin revisión automática en los tests
# Nunca usar las claves reales del .env en los tests (ni Shopify ni Meshy).
for _v in ("SHOPIFY_TIENDA", "SHOPIFY_CLIENT_ID", "MESHY_API_KEY", "ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET", "ZOHO_REFRESH_TOKEN", "ANTHROPIC_API_KEY",
           "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN"):
    os.environ[_v] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db  # noqa: E402
from app.main import app  # noqa: E402

CLAVE = "clave-de-test-123"


@pytest.fixture
def cliente():
    if os.path.exists(os.environ["DB_PATH"]):
        os.remove(os.environ["DB_PATH"])
    db.iniciar()
    db.crear_usuario("socio", "Socio", auth.cifrar(CLAVE))
    auth._fallos.clear()
    with TestClient(app) as c:
        yield c


def entrar(c):
    r = c.post("/api/login", json={"usuario": "socio", "clave": CLAVE})
    assert r.status_code == 200
