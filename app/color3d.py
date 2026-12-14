"""Del GLB con textura de Meshy a un 3MF pintado para imprimir en color (Bambu Studio / OrcaSlicer).

Los programas de impresión no usan la textura (una imagen) del GLB: pintan cada triángulo con un filamento.
El 3MF que da Meshy trae solo la forma y un filamento blanco, por eso se ve todo blanco.
Aquí se mira el color de la textura en cada triángulo, se cambia por el filamento del taller más parecido
y se guarda como pintura multicolor de Bambu (atributo paint_color), con los colores ya puestos en el proyecto.

Prueba:  python -m app.color3d modelo.glb salida.3mf
"""
import io
import json
import struct
import sys
import threading
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

from . import config

ALTURA_MM = 75.0           # la misma altura que el 3MF de Meshy; en Bambu se escala a lo que haga falta
RETOQUES = 3               # pasadas para quitar motitas sueltas de un color dentro de otro
MINIMO = 0.003             # un filamento que pinta menos de esta parte de la figura se cambia por el siguiente más parecido
_cerrojo = threading.Lock()


def filamentos() -> list[dict]:
    """Filamentos del taller: FILAMENTOS="Blanco:#F2F2F2|#C0AC8A,Piel:#F3C9A8,…".
    Tras | van otros colores que también se imprimen con ese filamento (el rubio, con blanco);
    con * delante, los que solo se usan si encajan claramente."""
    lista = []
    for trozo in config.FILAMENTOS.split(","):
        nombre, _, colores = trozo.strip().partition(":")
        if colores:
            colores = [c.strip().upper() for c in colores.split("|")]
            lista.append({"nombre": nombre.strip().lstrip("*"), "color": colores[0], "parecidos": colores[1:],
                          "excepcion": nombre.strip().startswith("*")})
    return lista


# --- Leer el GLB -----------------------------------------------------------------
def _leer_glb(datos: bytes):
    """Devuelve (posiciones, triángulos, color de cada triángulo en RGB 0-255)."""
    if datos[:4] != b"glTF":
        raise ValueError("No es un archivo GLB")
    largo = struct.unpack_from("<I", datos, 12)[0]
    j = json.loads(datos[20:20 + largo])
    binario = 20 + largo + 8

    def accesor(i):
        a = j["accessors"][i]
        vista = j["bufferViews"][a["bufferView"]]
        tipo = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}[a["componentType"]]
        n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        inicio = binario + vista.get("byteOffset", 0) + a.get("byteOffset", 0)
        paso = vista.get("byteStride") or n * np.dtype(tipo).itemsize
        crudo = np.frombuffer(datos, np.uint8, (a["count"] - 1) * paso + n * np.dtype(tipo).itemsize, inicio)
        filas = np.lib.stride_tricks.as_strided(crudo, (a["count"], n * np.dtype(tipo).itemsize), (paso, 1))
        v = np.ascontiguousarray(filas).view(tipo).reshape(a["count"], n)
        if a.get("normalized") and tipo != np.float32:
            v = v / np.iinfo(tipo).max
        return v if n > 1 else v[:, 0]

    def imagen(indice_textura):
        img = j["images"][j["textures"][indice_textura]["source"]]
        vista = j["bufferViews"][img["bufferView"]]
        inicio = binario + vista.get("byteOffset", 0)
        return np.asarray(Image.open(io.BytesIO(datos[inicio:inicio + vista["byteLength"]])).convert("RGB"))

    posiciones, triangulos, colores, base = [], [], [], 0
    for nodo in j.get("nodes", []):
        if "mesh" not in nodo:
            continue
        matriz = np.array(nodo.get("matrix", np.eye(4).flatten()), float).reshape(4, 4).T
        for p in j["meshes"][nodo["mesh"]]["primitives"]:
            pos = accesor(p["attributes"]["POSITION"]).astype(float)
            pos = pos @ matriz[:3, :3].T + matriz[:3, 3]
            tri = (accesor(p["indices"]).astype(np.int64).reshape(-1, 3) if "indices" in p
                   else np.arange(len(pos)).reshape(-1, 3))
            material = j.get("materials", [{}])[p["material"]] if "material" in p else {}
            pbr = material.get("pbrMetallicRoughness", {})
            factor = np.array(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3])
            if "baseColorTexture" in pbr and "TEXCOORD_0" in p["attributes"]:
                tex = imagen(pbr["baseColorTexture"]["index"])
                uv = accesor(p["attributes"]["TEXCOORD_0"]).astype(float)[tri].mean(axis=1) % 1.0   # centro de cada triángulo
                alto, ancho = tex.shape[:2]
                c = tex[np.minimum((uv[:, 1] * alto).astype(int), alto - 1), np.minimum((uv[:, 0] * ancho).astype(int), ancho - 1)]
                c = c * factor
            elif "COLOR_0" in p["attributes"]:
                vc = accesor(p["attributes"]["COLOR_0"])[:, :3].astype(float)
                c = vc[tri].mean(axis=1) * (255 if vc.max() <= 1 else 1) * factor
            else:
                c = np.tile(factor * 255, (len(tri), 1))
            posiciones.append(pos)
            triangulos.append(tri + base)
            colores.append(c)
            base += len(pos)
    if not triangulos:
        raise ValueError("El GLB no tiene ninguna malla")
    return np.vstack(posiciones), np.vstack(triangulos), np.vstack(colores)


# --- Colores -------------------------------------------------------------------------
def _lab(rgb: np.ndarray) -> np.ndarray:
    """RGB 0-255 a CIELAB, donde la distancia se parece a la diferencia que ve el ojo."""
    c = np.asarray(rgb, float) / 255
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]]).T
    xyz /= [0.95047, 1.0, 1.08883]
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], axis=1)


def _rgb(hexa: str) -> list[int]:
    h = hexa.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def asignar(colores: np.ndarray, paleta: list[dict], maximo: int) -> np.ndarray:
    """Índice del filamento para cada color. Los de excepción solo ganan si encajan claramente,
    y si salen más filamentos que huecos en el AMS se quitan los que menos pintan."""
    lab = _lab(colores)

    def lejos(referencias):
        return np.linalg.norm(lab[:, None, :] - _lab([_rgb(c) for c in referencias])[None], axis=2).min(axis=1)
    distancia = np.stack([np.minimum(lejos([f["color"]]), lejos(f["parecidos"]) + 8.0 if f["parecidos"] else np.inf)
                          + (12.0 if f["excepcion"] else 0.0) for f in paleta], axis=1)
    activos = np.ones(len(paleta), bool)
    while True:
        d = np.where(activos, distancia, np.inf)
        etiqueta = d.argmin(axis=1)
        uso = np.bincount(etiqueta, minlength=len(paleta)) / len(etiqueta)
        candidatos = [i for i in np.argsort(uso) if activos[i] and (activos.sum() > maximo or uso[i] < MINIMO)]
        if not candidatos or activos.sum() == 1:
            return etiqueta
        activos[candidatos[0]] = False


def suavizar(triangulos: np.ndarray, etiqueta: np.ndarray, n: int, pasadas: int = RETOQUES) -> np.ndarray:
    """Cada triángulo toma el color mayoritario a su alrededor (quita puntitos sueltos que no se pueden imprimir)."""
    vertices = triangulos.max() + 1
    for _ in range(pasadas):
        votos = np.zeros((vertices, n), np.int32)
        for k in range(3):
            np.add.at(votos, (triangulos[:, k], etiqueta), 1)
        etiqueta = (votos[triangulos[:, 0]] + votos[triangulos[:, 1]] + votos[triangulos[:, 2]]).argmax(axis=1)
    return etiqueta


# --- Escribir el 3MF --------------------------------------------------------------------
def _pintura(extrusor: int) -> str:
    """Código de Bambu Studio / OrcaSlicer para un triángulo entero pintado con el filamento N (1-16)."""
    return {1: "4", 2: "8"}.get(extrusor) or f"{extrusor - 3:X}C"


_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""
_TIPOS = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""


def _ajustes(usados: list[dict]) -> str:
    n = len(usados)
    return json.dumps({
        "filament_colour": [f["color"] for f in usados],
        "filament_type": ["PLA"] * n,
        "filament_settings_id": ["Bambu PLA Basic @BBL X1C"] * n,
        "default_filament_profile": ["Bambu PLA Basic @BBL X1C"] * n,
        "flush_volumes_matrix": [("0" if i == k else "280") for i in range(n) for k in range(n)],
        "flush_volumes_vector": ["140"] * (2 * n),
        "enable_prime_tower": "1",
        "from": "project", "name": "project_settings", "version": "02.03.01.00",
    }, indent=1)


def _config_modelo(nombre: str, caras: int) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="2">
    <metadata key="name" value="{nombre}"/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="{nombre}"/>
      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>
      <mesh_stat face_count="{caras}" edges_fixed="0" degenerate_facets="0" facets_removed="0" facets_reversed="0" backwards_edges="0"/>
    </part>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
    <model_instance>
      <metadata key="object_id" value="2"/>
      <metadata key="instance_id" value="0"/>
    </model_instance>
  </plate>
</config>"""


def convertir(glb: Path, destino: Path, maximo: int | None = None) -> list[dict]:
    """Crea el 3MF pintado. Devuelve los filamentos usados (en el orden del AMS) con la parte que pinta cada uno."""
    maximo = maximo or config.MODELO_COLORES
    pos, tri, colores = _leer_glb(glb.read_bytes())
    # Unir vértices repetidos en las costuras de la textura: si no, la pieza queda abierta por esas costuras.
    pos, inverso = np.unique(np.round(pos, 6), axis=0, return_inverse=True)
    tri = inverso.reshape(-1)[tri]
    sanos = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    tri, colores = tri[sanos], colores[sanos]
    # glTF tiene el eje Y hacia arriba; las impresoras, el Z. Se pasa a milímetros, apoyada en Z = 0 y centrada.
    pos = np.stack([pos[:, 0], -pos[:, 2], pos[:, 1]], axis=1)
    pos -= [(pos[:, 0].min() + pos[:, 0].max()) / 2, (pos[:, 1].min() + pos[:, 1].max()) / 2, pos[:, 2].min()]
    pos *= ALTURA_MM / max(pos[:, 2].max(), 1e-9)

    paleta = filamentos()
    etiqueta = suavizar(tri, asignar(colores, paleta, maximo), len(paleta))
    uso = np.bincount(etiqueta, minlength=len(paleta))
    orden = [i for i in np.argsort(-uso) if uso[i]]               # el que más pinta, filamento 1
    nuevo = np.zeros(len(paleta), int)
    nuevo[orden] = np.arange(1, len(orden) + 1)
    extrusor = nuevo[etiqueta]
    usados = [{"nombre": paleta[i]["nombre"], "color": paleta[i]["color"], "parte": round(float(uso[i] / len(etiqueta)), 4)} for i in orden]

    temporal = destino.with_suffix(".tmp")
    with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("[Content_Types].xml", _TIPOS)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("Metadata/project_settings.config", _ajustes(usados))
        z.writestr("Metadata/model_settings.config", _config_modelo(destino.stem, len(tri)))
        with z.open("3D/3dmodel.model", "w", force_zip64=True) as f:
            f.write(('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
                     'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                     'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
                     ' <metadata name="Application">BambuStudio-02.03.01.00</metadata>\n'
                     ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
                     ' <metadata name="BambuStudio:MmPaintingVersion">1</metadata>\n'
                     ' <metadata name="Title">Casi Tú 3D</metadata>\n'
                     ' <resources>\n  <object id="2" type="model">\n   <mesh>\n    <vertices>\n').encode())
            for i in range(0, len(pos), 200_000):
                f.write("".join(f'     <vertex x="{x:.4f}" y="{y:.4f}" z="{z_:.4f}"/>\n'
                                for x, y, z_ in pos[i:i + 200_000].tolist()).encode())
            f.write(b"    </vertices>\n    <triangles>\n")
            codigos = [_pintura(k) for k in range(len(orden) + 1)]
            for i in range(0, len(tri), 200_000):
                f.write("".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}" paint_color="{codigos[e]}"/>\n'
                                for (a, b, c), e in zip(tri[i:i + 200_000].tolist(), extrusor[i:i + 200_000].tolist())).encode())
            f.write(b'    </triangles>\n   </mesh>\n  </object>\n </resources>\n <build>\n'
                    b'  <item objectid="2" transform="1 0 0 0 1 0 0 0 1 128 128 0" printable="1"/>\n </build>\n</model>\n')
    temporal.replace(destino)
    destino.with_suffix(".json").write_text(json.dumps(usados, ensure_ascii=False), encoding="utf-8")
    return usados


def asegurar(glb: Path) -> Path:
    """El 3MF pintado de un GLB; se crea la primera vez que se pide y queda guardado al lado."""
    destino = glb.with_name(glb.stem + "-color.3mf")
    with _cerrojo:                      # dos clics seguidos no lo crean dos veces a la vez
        if not destino.exists() or destino.stat().st_mtime < glb.stat().st_mtime:
            convertir(glb, destino)
    return destino


def filamentos_usados(glb: Path) -> list[dict]:
    resumen = glb.with_name(glb.stem + "-color.json")
    return json.loads(resumen.read_text(encoding="utf-8")) if resumen.exists() else []


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    for f in convertir(Path(sys.argv[1]), Path(sys.argv[2])):
        print(f"{f['nombre']:<12} {f['color']}  {f['parte']:.1%}")
