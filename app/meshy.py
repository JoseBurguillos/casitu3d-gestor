"""Meshy: de las fotos del cliente al boceto con el estilo de Casi Tú 3D y al modelo 3D.

Flujo por cada figura personalizada:
  1. boceto   -> Image to Image con: fotos del cliente + una figura nuestra como referencia de estilo
                 + instrucciones del cliente + prompt con nuestro estilo           (≈3 créditos)
  2. cambios  -> Image to Image sobre el último boceto con lo que pidáis en el chat  (≈3 créditos)
  3. modelo   -> Image to 3D desde el boceto aprobado: GLB, STL y 3MF                (30 créditos)
  4. color    -> el GLB se convierte aquí en un 3MF pintado con nuestros filamentos (gratis, ver color3d.py)

Los enlaces de Meshy caducan a los 3 días, así que cada resultado se descarga a DATOS/modelos.
"""
import base64
import logging
import mimetypes
import threading
from datetime import datetime
from pathlib import Path

import httpx

from . import color3d, config, db

log = logging.getLogger("casitu3d.meshy")
BASE = "https://api.meshy.ai/openapi"
CARPETA = config.DATOS / "modelos"
ESTILO = Path(__file__).resolve().parent / "estilo"      # figuras nuestras usadas como referencia
CREDITOS = {"boceto": 3, "edicion": 3, "modelo": 30}   # orientativo: al terminar se guarda lo que cobra Meshy
MODELOS_IMAGEN = ("nano-banana", "nano-banana-2-lite", "nano-banana-2", "nano-banana-2-1", "gpt-image-2")
MODELOS_3D = ("latest", "meshy-7.1", "meshy-6", "meshy-6-lite")
PENDIENTES = ("PENDING", "IN_PROGRESS")

# --- Prompts -------------------------------------------------------------------
ESTILO_PERSONA = """\
Create ONE front-facing 3D render of a custom collectible vinyl figure in EXACTLY the same art style as the \
LAST reference image (a figure made by our workshop). Style rules:
- Funko-Pop-like chibi proportions: oversized rounded head (about 40% of the total height), small simplified \
body, full body visible, standing.
- Eyes: large solid glossy black round eyes with one small white highlight; women have a few thick stylized \
eyelashes; thick sculpted eyebrows.
- Tiny simple nose, small simple mouth, smooth skin, no realistic details, no wrinkles, no pores.
- Hair sculpted in chunky smooth strands or curls like a vinyl toy, same hairstyle, length and color as the person.
- Clothes, shoes and accessories like in the customer photos, simplified into clean solid colors with soft folds; \
no tiny patterns and no small text.
- Smooth matte vinyl material, soft studio lighting, plain dark gray background, figure centered, nothing cropped.
- The figure stands on a round solid base{base}."""

ESTILO_MASCOTA = """\
Create ONE front-facing 3D render of a custom collectible figure of this pet in EXACTLY the same art style as \
the LAST reference image (a figure made by our workshop). Style rules:
- Cute chibi proportions: big rounded head, small body, sitting pose, whole animal visible.
- Large glossy round eyes with a colored iris like the pet's real eyes and one white highlight, tiny nose.
- Fur sculpted in soft chunky clumps like a vinyl toy, same colors and markings as the pet.
- Smooth matte vinyl material, soft studio lighting, plain dark gray background, centered, nothing cropped.
- The pet sits on a round solid base{base}."""

PARECIDO = """
The first {n} image(s) are photos sent by the customer. Keep their identity: face shape, hairstyle and hair \
color, skin tone, facial hair, glasses, clothing, accessories, pose and any objects they hold."""

INSTRUCCIONES = """
Customer instructions (in Spanish, follow them; if they ask for a name or phrase on the base, write it on a \
small nameplate on the front of the base): {texto}"""

CAMBIO = """\
Edit this figure image. Keep exactly the same character, art style, proportions, base, background and framing. \
Apply ONLY these changes requested by the workshop (in Spanish): {texto}"""


def tipo_figura(producto: str) -> str:
    p = producto.lower()
    if "mascota" in p:
        return "mascota"
    if "pareja" in p or "familia" in p:
        return "pareja"
    return "persona"


def cuellos_para(producto: str) -> int:
    if "familia" in producto.lower() and "pareja" not in producto.lower():
        return 0
    return 2 if "pareja" in producto.lower() else 1


def prompt_encaje(producto: str) -> str:
    cuellos = cuellos_para(producto)
    if not cuellos:
        return "\nShow all the requested family members side by side on one base."
    composicion = ("Show exactly TWO figures, side by side on a shared base; leave a clean visible gap between "
                   "their heads and necks, with both necks visible from the front."
                   if cuellos == 2 else "Show exactly ONE subject in the reference render.")
    return ("\n" + composicion + " Industrial 3D-print reference, straight-on and level, no foreshortening. "
            "Keep each head attached to its own body through a visible, solid, straight, wide neck with enough "
            "material above and below a horizontal neck cut. Leave hair, hands, collars and accessories clear of "
            "the neck seam. The workshop will cut each head at the neck and add a coaxial peg and clearance socket. "
            "Keep the model assembled and aligned. Do not show detached pieces, holes, pegs or an exploded view.")


def _atributo(atributos: dict, empieza: str) -> str:
    return next((str(v).strip() for k, v in atributos.items() if k.lower().startswith(empieza)), "")


def prompt_boceto(producto: str, atributos: dict, n_fotos: int) -> str:
    color = _atributo(atributos, "color de la base")
    base = f" in {color} color" if color else ""
    estilo = ESTILO_MASCOTA if tipo_figura(producto) == "mascota" else ESTILO_PERSONA
    render = estilo.format(base=base)
    if cuellos_para(producto) != 1:
        render = render.replace("of a custom collectible vinyl figure", "of custom collectible vinyl figures")
    texto = render + PARECIDO.format(n=n_fotos)
    instr = _atributo(atributos, "instrucc")
    if instr:
        texto += INSTRUCCIONES.format(texto=instr[:900])
    return texto + prompt_encaje(producto)


def fotos_cliente(linea: dict) -> list[str]:
    """Fotos subidas por el cliente, con la principal primero (máximo 4: Meshy admite 5 con la de estilo)."""
    fotos = [(k, str(v)) for k, v in linea["atributos"].items() if str(v).startswith("http") and "/uploads/" in str(v)]
    fotos.sort(key=lambda kv: 0 if kv[0].lower().startswith("foto principal") else 1)
    return [v for _, v in fotos][:4]


def foto_principal(linea: dict) -> str:
    return (fotos_cliente(linea) or [""])[0]


# --- Conexión ------------------------------------------------------------------
def configurado() -> bool:
    return bool(config.MESHY_API_KEY)


def _pedir(metodo: str, url: str, **kw) -> dict:
    r = httpx.request(metodo, url, headers={"Authorization": f"Bearer {config.MESHY_API_KEY}"}, timeout=60, **kw)
    if r.status_code >= 400:
        try:
            detalle = r.json().get("message") or r.text
        except ValueError:
            detalle = r.text
        raise RuntimeError(f"Meshy respondió {r.status_code}: {str(detalle)[:200]}")
    return r.json() if r.content else {}


def saldo() -> dict:
    return _pedir("GET", f"{BASE}/v1/balance")


# --- Base de datos de modelos -----------------------------------------------
ESQUEMA = """
CREATE TABLE IF NOT EXISTS modelos (
    id INTEGER PRIMARY KEY,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
    linea_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,                 -- boceto (imagen) | modelo (3D)
    meshy_id TEXT DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'PENDING',
    progreso INTEGER DEFAULT 0,
    instrucciones TEXT DEFAULT '',      -- cambio pedido en el chat (vacío en el primer boceto)
    archivo TEXT DEFAULT '',            -- PNG del boceto o GLB del modelo, guardado en DATOS/modelos
    miniatura TEXT DEFAULT '',
    extra TEXT DEFAULT '',              -- STL del modelo
    mf3 TEXT DEFAULT '',                -- 3MF del modelo (con color)
    ai_model TEXT DEFAULT '',
    error TEXT DEFAULT '',
    creditos INTEGER DEFAULT 0,
    origen_id INTEGER,
    creado TEXT NOT NULL
);
"""


def iniciar():
    with db.conectar() as con:
        con.executescript(ESQUEMA)
        cols = {r["name"] for r in con.execute("PRAGMA table_info(modelos)")}
        for col in ("extra", "mf3", "ai_model"):
            if col not in cols:
                con.execute(f"ALTER TABLE modelos ADD COLUMN {col} TEXT DEFAULT ''")


def _insertar(pedido_id, linea_id, tipo, meshy_id, instrucciones="", origen_id=None, ai_model="") -> int:
    with db.conectar() as con:
        cur = con.execute("INSERT INTO modelos (pedido_id, linea_id, tipo, meshy_id, instrucciones, creditos, origen_id, "
                          "ai_model, creado) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (pedido_id, linea_id, tipo, meshy_id, instrucciones, CREDITOS[tipo], origen_id, ai_model,
                           datetime.now().isoformat(timespec="seconds")))
        return cur.lastrowid


def _actualizar(mid: int, **campos):
    with db.conectar() as con:
        con.execute(f"UPDATE modelos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), mid))


def listar(pedido_id: int) -> list[dict]:
    with db.conectar() as con:
        return [dict(r) for r in con.execute("SELECT * FROM modelos WHERE pedido_id = ? ORDER BY id", (pedido_id,))]


def obtener(mid: int) -> dict | None:
    with db.conectar() as con:
        r = con.execute("SELECT * FROM modelos WHERE id = ?", (mid,)).fetchone()
        return dict(r) if r else None


def ultimo_boceto(pedido_id: int, linea_id: int) -> dict | None:
    with db.conectar() as con:
        r = con.execute("SELECT * FROM modelos WHERE pedido_id = ? AND linea_id = ? AND tipo IN ('boceto', 'edicion') "
                        "AND estado = 'SUCCEEDED' AND archivo != '' ORDER BY id DESC LIMIT 1",
                        (pedido_id, linea_id)).fetchone()
        return dict(r) if r else None


# --- Acciones -----------------------------------------------------------------
def _data_uri(ruta: Path) -> str:
    tipo = mimetypes.guess_type(ruta.name)[0] or "image/png"
    return f"data:{tipo};base64,{base64.b64encode(ruta.read_bytes()).decode()}"


def generar_boceto(pedido_id: int, linea: dict, ai_model: str | None = None) -> int:
    ai_model = ai_model or config.MESHY_MODELO_IMAGEN
    fotos = fotos_cliente(linea)
    if not fotos:
        raise ValueError("Este producto no tiene fotos del cliente")
    referencia = _data_uri(ESTILO / f"{tipo_figura(linea['producto'])}.png")
    r = _pedir("POST", f"{BASE}/v1/image-to-image", json={
        "ai_model": ai_model,
        "prompt": prompt_boceto(linea["producto"], linea["atributos"], len(fotos)),
        "reference_image_urls": fotos + [referencia],
        "aspect_ratio": "3:4" if ai_model.startswith("gpt") else "1:1"})
    return _insertar(pedido_id, linea["id"], "boceto", r["result"], ai_model=ai_model)


def pedir_cambio(pedido_id: int, linea_id: int, instrucciones: str, ai_model: str | None = None,
                 *, producto: str = "") -> int:
    ai_model = ai_model or config.MESHY_MODELO_IMAGEN
    base = ultimo_boceto(pedido_id, linea_id)
    if not base:
        raise ValueError("Todavía no hay un boceto terminado sobre el que pedir cambios")
    r = _pedir("POST", f"{BASE}/v1/image-to-image", json={
        "ai_model": ai_model, "prompt": CAMBIO.format(texto=instrucciones) + prompt_encaje(producto),
        "input_task_id": base["meshy_id"]})
    return _insertar(pedido_id, linea_id, "boceto", r["result"], instrucciones, base["id"], ai_model)


def crear_modelo(pedido_id: int, linea_id: int, ai_model: str | None = None) -> int:
    ai_model = ai_model or config.MESHY_MODELO_3D
    base = ultimo_boceto(pedido_id, linea_id)
    if not base:
        raise ValueError("Primero tiene que haber un boceto terminado")
    r = _pedir("POST", f"{BASE}/v1/image-to-3d", json={
        "input_task_id": base["meshy_id"], "ai_model": ai_model, "should_texture": True, "texture_resolution": "2k",
        "target_formats": ["glb", "stl", "3mf"], "origin_at": "bottom", "thumbnail_resolution": 1024})
    return _insertar(pedido_id, linea_id, "modelo", r["result"], origen_id=base["id"], ai_model=ai_model)


def _descargar(url: str, nombre: str) -> str:
    CARPETA.mkdir(parents=True, exist_ok=True)
    r = httpx.get(url, timeout=180, follow_redirects=True)
    r.raise_for_status()
    (CARPETA / nombre).write_bytes(r.content)
    return nombre


def _preparar_color(glb: str):
    """Crea ya el 3MF para imprimir en color, para que al descargarlo no haya que esperar."""
    try:
        color3d.asegurar(CARPETA / glb)
    except Exception as e:
        log.warning("No se pudo preparar el 3MF en color de %s: %s", glb, e)


def archivo_color(m: dict) -> Path:
    return color3d.asegurar(CARPETA / m["archivo"])


def filamentos(m: dict) -> list[dict]:
    return color3d.filamentos_usados(CARPETA / m["archivo"]) if m["tipo"] == "modelo" and m["archivo"] else []


def _url_estado(m: dict) -> str:
    return f"{BASE}/v1/{'image-to-3d' if m['tipo'] == 'modelo' else 'image-to-image'}/{m['meshy_id']}"


def actualizar_pendientes(pedido_id: int) -> list[dict]:
    """Consulta en Meshy las tareas sin terminar del pedido y descarga lo que esté listo."""
    for m in [x for x in listar(pedido_id) if x["estado"] in PENDIENTES]:
        try:
            t = _pedir("GET", _url_estado(m))
        except Exception as e:
            log.warning("No se pudo consultar Meshy (%s): %s", m["meshy_id"], e)
            continue
        estado, progreso = t.get("status", m["estado"]), int(t.get("progress") or 0)
        try:
            if estado == "SUCCEEDED" and m["tipo"] == "modelo":
                urls = t.get("model_urls") or {}
                pre = f"pedido{pedido_id}-modelo{m['id']}"
                archivo = _descargar(urls["glb"], pre + ".glb")
                stl = _descargar(urls["stl"], pre + ".stl") if urls.get("stl") else ""
                mf3 = _descargar(urls["3mf"], pre + ".3mf") if urls.get("3mf") else ""
                mini = _descargar(t["thumbnail_url"], pre + ".png") if t.get("thumbnail_url") else ""
                _actualizar(m["id"], estado=estado, progreso=100, archivo=archivo, extra=stl, mf3=mf3, miniatura=mini,
                            creditos=t.get("consumed_credits", m["creditos"]))
                db.anotar(pedido_id, "Meshy terminó el modelo 3D", "Meshy")
                threading.Thread(target=_preparar_color, args=(archivo,), daemon=True).start()
            elif estado == "SUCCEEDED":
                archivo = _descargar(t["image_urls"][0], f"pedido{pedido_id}-boceto{m['id']}.png")
                _actualizar(m["id"], estado=estado, progreso=100, archivo=archivo,
                            creditos=t.get("consumed_credits", m["creditos"]))
                db.anotar(pedido_id, "Boceto listo para revisar" if not m["instrucciones"]
                          else f"Boceto con el cambio listo: {m['instrucciones']}", "Meshy")
            elif estado in ("FAILED", "CANCELED"):
                err = t.get("task_error")
                err = (err or {}).get("message", estado) if isinstance(err, dict) else estado
                _actualizar(m["id"], estado=estado, error=str(err)[:300], creditos=0)
                db.anotar(pedido_id, f"Meshy no pudo terminar el {m['tipo']}: {err}", "Meshy")
            else:
                _actualizar(m["id"], estado=estado, progreso=progreso)
        except Exception as e:
            log.warning("No se pudo guardar el resultado de Meshy (%s): %s", m["meshy_id"], e)
    return listar(pedido_id)


def resumen(pedido_id: int) -> str | None:
    """Estado del pedido para el campo 'modelo': generando | revisar | None."""
    ms = listar(pedido_id)
    if not ms:
        return None
    return "generando" if any(m["estado"] in PENDIENTES for m in ms) else "revisar"
