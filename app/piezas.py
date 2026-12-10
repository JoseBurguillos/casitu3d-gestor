"""Corta un GLB unificado y genera conectores del mismo eje en milímetros."""
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import trimesh
from manifold3d import CrossSection, Error, Manifold, Mesh64


def _solido(origen: Path, altura: float) -> Manifold:
    try:
        escena = trimesh.load_scene(origen)
        malla = escena.to_geometry()
    except Exception as e:
        raise ValueError("No se pudo leer el modelo de Meshy") from e
    if not isinstance(malla, trimesh.Trimesh) or not len(malla.faces) or len(malla.faces) > 400_000:
        raise ValueError("Necesitas un GLB de hasta 400.000 triángulos. Reduce la malla desde Meshy.")
    # El GLB y el visor tienen Y hacia arriba. Los STL se entregan con Z hacia arriba.
    v = np.asarray(malla.vertices)[:, [0, 2, 1]].copy()
    v[:, 1] *= -1
    minimo, maximo = v.min(axis=0), v.max(axis=0)
    if not np.isfinite(v).all() or maximo[2] <= minimo[2]:
        raise ValueError("El modelo no tiene una altura válida")
    factor = altura / (maximo[2] - minimo[2])
    m = trimesh.Trimesh(vertices=(v - minimo) * factor, faces=malla.faces)
    if not m.is_volume:
        m.fix_normals(multibody=True)
    m.remove_unreferenced_vertices()
    solido = Manifold(Mesh64(m.vertices, np.asarray(m.faces, dtype=np.uint64)))
    if solido.status() != Error.NoError or solido.is_empty():
        raise ValueError("El GLB tiene huecos o caras superpuestas. Repara la malla antes de cortarla.")
    return solido


def _cilindro(x, y, z, longitud, radio, extremo=None):
    return Manifold.cylinder(longitud, radio, radio if extremo is None else extremo, 48).translate((x, y, z))


def _buscar_eje(cabeza, cuerpo, x, z, radio, profundidad, lado):
    _, ymin, _, _, ymax, _ = lado.bounding_box()
    if ymax <= ymin:
        raise ValueError("El cuello marcado no corta al modelo")
    secciones = [cabeza.slice(z + 0.1), cabeza.slice(z + profundidad / 2),
                 cabeza.slice(z + profundidad), cuerpo.slice(z - 0.1), cuerpo.slice(z - profundidad)]
    disco = CrossSection.circle(radio + 0.9, 48)
    candidatos = sorted(np.linspace(ymin, ymax, 61), key=lambda y: abs(y - (ymin + ymax) / 2))
    for desplazamiento in (0, -0.5, 0.5, -1.0, 1.0, -2.0, 2.0):
        for y in candidatos:
            cx = x + desplazamiento
            d = disco.translate((cx, y))
            if all((d - s).area() < 0.001 for s in secciones):
                # Verifica todo el volumen de la unión y el espesor alrededor del alojamiento.
                for pieza, fondo, longitud in ((cabeza, z, profundidad + 0.35),
                                               (cuerpo, z - profundidad, profundidad)):
                    prueba = _cilindro(cx, y, fondo, longitud, radio + 0.9)
                    if (prueba - pieza).volume() > 0.01:
                        break
                else:
                    return cx, y
    raise ValueError("El cuello es estrecho en ese punto. Ajusta el corte o reduce el diámetro de la espiga.")


def _stl(pieza):
    m = pieza.to_mesh64()
    return trimesh.Trimesh(vertices=m.vert_properties[:, :3], faces=m.tri_verts, process=False).export(file_type="stl")


def preparar(origen: Path, cortes: list[tuple[float, float]], altura: float,
             diametro: float, holgura: float, profundidad: float) -> bytes:
    solido = _solido(origen, altura)
    _, _, _, ancho, _, _ = solido.bounding_box()
    cortes_mm = sorted((x * ancho, y * altura) for x, y in cortes)
    if len(cortes_mm) == 2:
        if cortes_mm[1][0] - cortes_mm[0][0] < diametro + 2:
            raise ValueError("Marca un cuello distinto para cada figura, desde la vista frontal.")
        separacion = (cortes_mm[0][0] + cortes_mm[1][0]) / 2
        lados = solido.split_by_plane((1, 0, 0), separacion)[::-1]
    else:
        lados = (solido,)
    cabezas, cuerpo = [], solido
    for (x, z), lado in zip(cortes_mm, lados, strict=True):
        cabeza = lado.trim_by_plane((0, 0, 1), z)
        if cabeza.is_empty() or len(cabeza.decompose()) != 1:
            raise ValueError("El corte debe dejar una sola cabeza cerrada por figura. Ajusta la altura.")
        if len(lados) == 2:
            min_x, _, _, max_x, _, _ = cabeza.bounding_box()
            if min(abs(min_x - separacion), abs(max_x - separacion)) < 0.02:
                raise ValueError("Las cabezas se tocan o cruzan el centro. Sepáralas en el boceto.")
        cabezas.append(cabeza)
        cuerpo -= cabeza
    if cuerpo.is_empty():
        raise ValueError("El corte no deja un cuerpo imprimible.")
    radio = diametro / 2
    for i, ((x, z), cabeza, lado) in enumerate(zip(cortes_mm, cabezas, lados, strict=True)):
        cx, cy = _buscar_eje(cabeza, cuerpo, x, z, radio + holgura, profundidad, lado)
        base = _cilindro(cx, cy, z - 0.6, profundidad + 0.15, radio)
        punta_z = z + profundidad - 0.45
        punta = _cilindro(cx, cy, punta_z - 0.06, 0.51, radio, radio * 0.78)
        espiga = base + punta
        hueco = _cilindro(cx, cy, z - 0.05, profundidad + 0.4, radio + holgura)
        # Siempre se exporta la espiga en el cuerpo y su alojamiento en la cabeza.
        cuerpo += espiga
        cabezas[i] = cabeza - hueco
        if (cuerpo ^ cabezas[i]).volume() > 0.01 or len(cabezas[i].decompose()) != 1:
            raise ValueError("El encaje invade la figura. Revisa los cortes y las medidas.")
    partes_cuerpo = sorted(cuerpo.decompose(), key=lambda p: p.bounding_box()[0])
    if not 1 <= len(partes_cuerpo) <= len(cortes):
        raise ValueError("El corte dejó piezas sueltas en el cuerpo. Revisa el modelo.")
    salida = BytesIO()
    with ZipFile(salida, "w", ZIP_DEFLATED) as zip_:
        for i, p in enumerate(cabezas, 1):
            zip_.writestr(f"cabeza-{i}.stl", _stl(p))
        for i, p in enumerate(partes_cuerpo, 1):
            zip_.writestr(f"cuerpo-{i}.stl", _stl(p))
        zip_.writestr("medidas.txt", f"Unidades: mm\nAltura del modelo: {altura}\nDiámetro de espiga: {diametro}\n"
                      f"Holgura por lado: {holgura}\nProfundidad de encaje: {profundidad}\n"
                      "Mantén la misma escala para todas las piezas al laminar.\n")
    return salida.getvalue()
