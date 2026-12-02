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
        if "/image-to-3d/" in url:
            return {"status": "SUCCEEDED", "progress": 100, "consumed_credits": 30,
                    "model_urls": {"glb": "https://assets.meshy.ai/m.glb", "stl": "https://assets.meshy.ai/m.stl", "3mf": "https://assets.meshy.ai/m.3mf"},
                    "thumbnail_url": "https://assets.meshy.ai/t.png"}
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

    # 1. Boceto: fotos del cliente + nuestra figura de estilo + instrucciones + prompt
    r = cliente.post(f"/api/pedidos/7000/lineas/{personal}/boceto").json()
    ruta, cuerpo = m.creadas[0]
    assert ruta == "/v1/image-to-image" and cuerpo["ai_model"] == "nano-banana-2"
    assert cuerpo["reference_image_urls"][0] == FOTO
    assert cuerpo["reference_image_urls"][-1].startswith("data:image/png;base64,")      # estilo de la casa
    assert "LAST reference image" in cuerpo["prompt"] and "Chaqueta negra" in cuerpo["prompt"]
    assert r["pedido"]["modelo"] == "generando"
    r = cliente.get("/api/pedidos/7000/modelos").json()
    boceto = r["modelos"][0]
    assert boceto["estado"] == "SUCCEEDED" and boceto["archivo"].endswith(".png")
    assert r["pedido"]["modelo"] == "revisar"

    # 2. Cambio por chat sobre el último boceto
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/cambio", json={"instrucciones": "pelo más corto"})
    ruta, cuerpo = m.creadas[1]
    assert ruta == "/v1/image-to-image" and cuerpo["input_task_id"] == "tarea1"
    assert "pelo más corto" in cuerpo["prompt"]
    cliente.get("/api/pedidos/7000/modelos")
    bocetos = [x for x in meshy.listar(7000) if x["tipo"] == "boceto" and x["archivo"]]
    assert len(bocetos) == 2 and bocetos[-1]["instrucciones"] == "pelo más corto"

    # 3. Modelo 3D (GLB + STL) desde el último boceto
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/modelo3d")
    ruta, cuerpo = m.creadas[2]
    assert ruta == "/v1/image-to-3d" and cuerpo["input_task_id"] == "tarea2"
    assert "stl" in cuerpo["target_formats"] and cuerpo["origin_at"] == "bottom"
    modelos = cliente.get("/api/pedidos/7000/modelos").json()["modelos"]
    glb = [x for x in modelos if x["tipo"] == "modelo"][0]
    assert glb["archivo"].endswith(".glb") and glb["extra"].endswith(".stl")
    r = cliente.get(f"/api/modelos/{glb['id']}/archivo?descargar=1")
    assert r.status_code == 200 and r.content == b"glTF" and "attachment" in r.headers["content-disposition"]
    assert cliente.get(f"/api/modelos/{glb['id']}/extra?descargar=1").status_code == 200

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
    assert m.creadas and m.creadas[0][0] == "/v1/image-to-image"
    assert db.obtener_pedido(1095)["modelo"] == "generando"


@pytest.fixture(autouse=True)
def _carpeta_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(meshy, "CARPETA", tmp_path / "modelos")


def test_prompt_y_referencia_segun_producto():
    assert meshy.tipo_figura("Mascota 3D personalizada") == "mascota"
    assert meshy.tipo_figura("Pareja 3D personalizada") == "pareja"
    assert meshy.tipo_figura("Funko Pop personalizado desde foto") == "persona"
    p = meshy.prompt_boceto("Mascota 3D personalizada", {"Color de la base": "Negro", "Instrucciones": "Que ponga EROS"}, 2)
    assert "pet" in p and "in Negro color" in p and "EROS" in p and "first 2 image(s)" in p
    for t in ("persona", "mascota", "pareja"):
        assert (meshy.ESTILO / f"{t}.png").exists()


def test_elegir_modelo_barato_y_3mf(cliente, monkeypatch):
    m = MeshyFalso(monkeypatch)
    meshy.iniciar()
    personal, _ = pedido_mixto()
    entrar(cliente)
    assert cliente.post(f"/api/pedidos/7000/lineas/{personal}/boceto", json={"ai_model": "otro"}).status_code == 400
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/boceto", json={"ai_model": "nano-banana"})
    assert m.creadas[-1][1]["ai_model"] == "nano-banana"
    cliente.get("/api/pedidos/7000/modelos")
    cliente.post(f"/api/pedidos/7000/lineas/{personal}/modelo3d", json={"ai_model": "meshy-6-lite"})
    assert m.creadas[-1][1]["ai_model"] == "meshy-6-lite" and m.creadas[-1][1]["should_texture"] is True
    glb = [x for x in cliente.get("/api/pedidos/7000/modelos").json()["modelos"] if x["tipo"] == "modelo"][0]
    assert glb["mf3"].endswith(".3mf") and glb["ai_model"] == "meshy-6-lite"
    assert cliente.get(f"/api/modelos/{glb['id']}/mf3?descargar=1").status_code == 200
