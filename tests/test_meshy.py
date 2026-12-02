"""Flujo de Meshy con respuestas simuladas (no gasta créditos)."""
from datetime import date

import pytest

from app import config, db, meshy

from .conftest import entrar

FOTO = "https://cdn.shopify.com/s/files/1/0/uploads/foto.jpg"


class MeshyFalso:
    """Imita la API: cada tarea creada termina bien en la siguiente consulta."""
    def __init__(self, monkeypatch):
        self.creadas, self.n = [], 0
        monkeypatch.setattr(config, "MESHY_API_KEY", "msy_test")
        monkeypatch.setattr(meshy, "_pedir", self.pedir)
        monkeypatch.setattr(meshy, "_descargar", self.descargar)

    def pedir(self, metodo, url, **kw):
        if metodo == "POST":
            self.n += 1
            self.creadas.append((url.split("/openapi")[1], kw.get("json", {})))
            return {"result": f"tarea{self.n}"}
        if url.endswith("/balance"):
            return {"balance": 994}
        if "/build/" in url:
            return {"status": "SUCCEEDED", "progress": 100, "consumed_credits": 30,
                    "model_urls": {"glb": "https://assets.meshy.ai/m.glb"}, "thumbnail_url": "https://assets.meshy.ai/t.png"}
        return {"status": "SUCCEEDED", "progress": 100, "image_urls": ["https://assets.meshy.ai/i.png"]}

    def descargar(self, url, nombre):
        meshy.CARPETA.mkdir(parents=True, exist_ok=True)
        (meshy.CARPETA / nombre).write_bytes(b"PNG" if nombre.endswith(".png") else b"glTF")
        return nombre


def pedido_mixto():
    db.crear_pedido({"id": 7000, "nombre": "Dani", "creado": date(2026, 12, 1), "personalizado": 1, "fase": 0,
                     "modelo": "revisar", "envio_desde": date(2026, 12, 15), "envio_hasta": date(2026, 12, 22), "total": 64},
                    [{"producto": "Funko Pop personalizado desde foto", "variante": "Sin caja",
                      "atributos": {"Foto principal": FOTO, "Instrucciones": "Chaqueta negra"}},
                     {"producto": "Quevedo – El Baifo", "variante": "Con caja"}])
    return [l["id"] for l in db.obtener_pedido(7000)["lineas"]]


def test_sin_clave_avisa(cliente):
    personal, _ = pedido_mixto()
    entrar(cliente)
    assert cliente.get("/api/pedidos/7000/modelos").json()["configurado"] is False
    assert cliente.post(f"/api/pedidos/7000/lineas/{personal}/boceto").status_code == 400


def test_flujo_boceto_cambio_y_modelo(cliente, monkeypatch):
    m = MeshyFalso(monkeypatch)
    meshy.iniciar()
    personal, catalogo = pedido_mixto()
    entrar(cliente)

    # Catálogo: nunca se genera
    assert cliente.post(f"/api/pedidos/7000/lineas/{catalogo}/boceto").status_code == 400

    # 1. Boceto desde la foto principal (estilo vinilo cabezón)
    r = cliente.post(f"/api/pedidos/7000/lineas/{personal}/boceto").json()
    assert m.creadas[0] == ("/creative-lab/vinyl-figure/v1/prototype", {"image_url": FOTO, "name": "Pedido 7000"})
    assert r["pedido"]["modelo"] == "generando"
    r = cliente.get("/api/pedidos/7000/modelos").json()
    boceto = r["modelos"][0]
    assert boceto["estado"] == "SUCCEEDED" and boceto["archivo"].endswith(".png")
    assert r["pedido"]["modelo"] == "revisar"

    # 2. Cambio por chat: edita el boceto con las reglas de filamento y crea un boceto nuevo
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/cambio", json={"instrucciones": "pelo más corto"})
    ruta, cuerpo = m.creadas[1]
    assert ruta == "/v1/image-to-image" and cuerpo["ai_model"] == "nano-banana"
    assert "pelo más corto" in cuerpo["prompt"] and "Blond hair must be white" in cuerpo["prompt"]
    assert cuerpo["reference_image_urls"][0].startswith("data:image/png;base64,")
    cliente.get("/api/pedidos/7000/modelos")          # la edición termina y encadena un boceto nuevo
    assert m.creadas[2][0] == "/creative-lab/vinyl-figure/v1/prototype"
    cliente.get("/api/pedidos/7000/modelos")
    bocetos = [x for x in meshy.listar(7000) if x["tipo"] == "boceto" and x["archivo"]]
    assert len(bocetos) == 2 and bocetos[-1]["instrucciones"] == "pelo más corto"

    # 3. Modelo 3D desde el último boceto
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/modelo3d")
    assert m.creadas[3] == ("/creative-lab/vinyl-figure/v1/build", {"input_task_id": "tarea3", "name": "Pedido 7000"})
    modelos = cliente.get("/api/pedidos/7000/modelos").json()["modelos"]
    glb = [x for x in modelos if x["tipo"] == "modelo"][0]
    assert glb["archivo"].endswith(".glb")
    r = cliente.get(f"/api/modelos/{glb['id']}/archivo?descargar=1")
    assert r.status_code == 200 and r.content == b"glTF" and "attachment" in r.headers["content-disposition"]

    assert cliente.get("/api/meshy/saldo").json()["balance"] == 994
    textos = [a["texto"] for a in db.obtener_pedido(7000)["actividad"]]
    assert "Meshy terminó el modelo 3D" in textos


def test_archivos_piden_sesion(cliente):
    assert cliente.get("/api/modelos/1/archivo").status_code == 401


def test_pedido_nuevo_genera_boceto_solo(cliente, monkeypatch):
    m = MeshyFalso(monkeypatch)
    meshy.iniciar()
    from .test_shopify import PEDIDO, enviar
    enviar(cliente, PEDIDO)
    assert m.creadas and m.creadas[0][0].endswith("/prototype")
    assert db.obtener_pedido(1095)["modelo"] == "generando"


@pytest.fixture(autouse=True)
def _carpeta_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(meshy, "CARPETA", tmp_path / "modelos")
