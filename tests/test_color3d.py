"""3MF para imprimir en color a partir del GLB con textura de Meshy (sin llamar a Meshy)."""
import io
import json
import re
import struct
import zipfile

import numpy as np
from PIL import Image

from app import color3d, meshy

from .conftest import entrar
from .test_meshy import pedido_mixto


def glb_de_prueba() -> bytes:
    """Tres triángulos de pie (eje Y hacia arriba, como los de Meshy) que miran a una textura de 3 colores:
    rojo, blanco y rubio (que se imprime en blanco)."""
    tex = Image.new("RGB", (3, 1))
    tex.putdata([(200, 16, 46), (250, 250, 250), (192, 172, 138)])
    png = io.BytesIO()
    tex.save(png, "PNG")
    pos, uv, idx = [], [], []
    for k in range(3):
        x = k * 2.0
        pos += [(x, 0, 0), (x + 1, 0, 0), (x, 2, 0)]
        u = (k + 0.5) / 3
        uv += [(u, 0.5)] * 3
        idx += [3 * k, 3 * k + 1, 3 * k + 2]
    bloques = [np.array(pos, np.float32).tobytes(), np.array(uv, np.float32).tobytes(),
               np.array(idx, np.uint32).tobytes(), png.getvalue()]
    vistas, binario = [], b""
    for b in bloques:
        vistas.append({"buffer": 0, "byteOffset": len(binario), "byteLength": len(b)})
        binario += b + b"\0" * (-len(b) % 4)
    j = {"asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
         "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
         "textures": [{"source": 0}], "images": [{"bufferView": 3, "mimeType": "image/png"}],
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": 9, "type": "VEC3"},
                       {"bufferView": 1, "componentType": 5126, "count": 9, "type": "VEC2"},
                       {"bufferView": 2, "componentType": 5125, "count": 9, "type": "SCALAR"}],
         "bufferViews": vistas, "buffers": [{"byteLength": len(binario)}]}
    js = json.dumps(j).encode()
    js += b" " * (-len(js) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(binario))
            + struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binario), b"BIN\0") + binario)


def test_codigos_de_pintura_de_bambu():
    assert [color3d._pintura(n) for n in (1, 2, 3, 4, 16)] == ["4", "8", "0C", "1C", "DC"]


def test_convierte_la_textura_en_filamentos(tmp_path):
    glb = tmp_path / "figura.glb"
    glb.write_bytes(glb_de_prueba())
    usados = color3d.convertir(glb, tmp_path / "figura-color.3mf")
    # El rubio va con el blanco: dos filamentos, el que más pinta es el 1
    assert [(f["nombre"], f["parte"]) for f in usados] == [("Blanco", 0.6667), ("Rojo", 0.3333)]
    z = zipfile.ZipFile(tmp_path / "figura-color.3mf")
    assert json.loads(z.read("Metadata/project_settings.config"))["filament_colour"] == ["#F2F2F2", "#C8102E"]
    modelo = z.read("3D/3dmodel.model").decode()
    assert re.findall(r'paint_color="(\w+)"', modelo) == ["8", "4", "4"]
    # De pie sobre la cama (Z hacia arriba) y con la altura de Meshy
    zs = [float(v) for v in re.findall(r'z="([-\d.]+)"', modelo)]
    assert min(zs) == 0 and max(zs) == color3d.ALTURA_MM
    assert color3d.filamentos_usados(glb) == usados


def test_descargar_3mf_en_color(cliente, monkeypatch, tmp_path):
    monkeypatch.setattr(meshy, "CARPETA", tmp_path)
    pedido_mixto()
    (tmp_path / "pedido1-modelo1.glb").write_bytes(glb_de_prueba())
    with meshy.db.conectar() as con:
        con.execute("INSERT INTO modelos (pedido_id, linea_id, tipo, estado, archivo, creado) "
                    "VALUES (7000, 1, 'modelo', 'SUCCEEDED', 'pedido1-modelo1.glb', '2026-12-14')")
    entrar(cliente)
    r = cliente.get("/api/modelos/1/color?descargar=1")
    assert r.status_code == 200 and r.headers["content-type"] == "model/3mf"
    assert "pedido1-modelo1-color.3mf" in r.headers["content-disposition"]
    assert zipfile.ZipFile(io.BytesIO(r.content)).read("3D/3dmodel.model").count(b"paint_color") == 3
    r = cliente.get("/api/modelos/1/archivo")
    assert r.headers["content-type"] == "model/gltf-binary" and r.content == glb_de_prueba()   # el mismo archivo, entero
    assert [f["nombre"] for f in cliente.get("/api/pedidos/7000/modelos").json()["modelos"][0]["filamentos"]] == ["Blanco", "Rojo"]
