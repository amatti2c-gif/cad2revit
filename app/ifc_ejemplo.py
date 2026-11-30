"""IFC de ejemplo (como el que exporta Bonsai): ejes, niveles, pilares, vigas y zapatas con sus perfiles. Sirve para
probar la pestaña de planos sin tener un modelo propio y para las pruebas automáticas."""

from __future__ import annotations

import numpy as np
import ifcopenshell
import ifcopenshell.api


def _matriz(origen, eje_z, eje_x=None):
    """Matriz 4×4 de colocación: eje Z local = eje_z (dirección de extrusión), eje X local = eje_x."""
    z = np.asarray(eje_z, float)
    z /= np.linalg.norm(z)
    if eje_x is None:
        eje_x = (1.0, 0.0, 0.0) if abs(z[0]) < 0.9 else (0.0, 1.0, 0.0)
    x = np.asarray(eje_x, float)
    x = x - (x @ z) * z
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, origen
    return m


def crear_ifc_ejemplo(ruta: str, luces_x=(5.0, 5.0, 5.0), luces_y=(4.0, 4.0), alturas=(3.0, 3.0)) -> str:
    run = ifcopenshell.api.run
    f = run("project.create_file", version="IFC4")
    proyecto = run("root.create_entity", f, ifc_class="IfcProject", name="Proyecto de ejemplo")
    run("unit.assign_unit", f)                                                   # metros
    modelo = run("context.add_context", f, context_type="Model")
    cuerpo = run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=modelo)
    eje_ctx = run("context.add_context", f, context_type="Model", context_identifier="Axis", target_view="GRAPH_VIEW", parent=modelo)
    sitio = run("root.create_entity", f, ifc_class="IfcSite", name="Terreno")
    edificio = run("root.create_entity", f, ifc_class="IfcBuilding", name="Edificio")
    run("aggregate.assign_object", f, relating_object=proyecto, products=[sitio])
    run("aggregate.assign_object", f, relating_object=sitio, products=[edificio])
    xs = np.concatenate([[0.0], np.cumsum(luces_x)])
    ys = np.concatenate([[0.0], np.cumsum(luces_y)])
    zs = np.concatenate([[0.0], np.cumsum(alturas)])
    from ifcopenshell.util import unit as _u0
    esc0 = _u0.calculate_unit_scale(f)
    nombres_niv = ["Fundaciones"] + [f"Nivel {k}" for k in range(1, len(alturas))] + ["Cubierta"]
    niveles = []
    for nombre, z in zip(nombres_niv, zs):
        n = run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=nombre)
        n.Elevation = float(z) / esc0                  # unidades del archivo
        run("geometry.edit_object_placement", f, product=n, matrix=_matriz((0, 0, z), (0, 0, 1)))
        run("aggregate.assign_object", f, relating_object=edificio, products=[n])
        niveles.append(n)
    # ejes
    grilla = run("root.create_entity", f, ifc_class="IfcGrid", name="Ejes")
    run("geometry.edit_object_placement", f, product=grilla, matrix=np.eye(4))
    run("spatial.assign_container", f, relating_structure=niveles[0], products=[grilla])
    m = 1.5
    for k, x in enumerate(xs):
        ax = run("grid.create_grid_axis", f, axis_tag=str(k + 1), uvw_axes="UAxes", grid=grilla)
        run("grid.create_axis_curve", f, grid_axis=ax, p1=np.array([x, -m, 0.0]), p2=np.array([x, ys[-1] + m, 0.0]))
    for k, y in enumerate(ys):
        ax = run("grid.create_grid_axis", f, axis_tag="ABCDEFGH"[k], uvw_axes="VAxes", grid=grilla)
        run("grid.create_axis_curve", f, grid_axis=ax, p1=np.array([-m, y, 0.0]), p2=np.array([xs[-1] + m, y, 0.0]))

    from ifcopenshell.util import unit as _unidad
    esc = _unidad.calculate_unit_scale(f)          # unidades del archivo por metro (mm por defecto)

    def perfil(clase, nombre, **kw):
        # medidas en metros → unidades del archivo
        p = f.create_entity(clase, ProfileType="AREA", ProfileName=nombre, **{k: v / esc for k, v in kw.items()})
        return p

    def tipo(clase_tipo, nombre, p):
        t = run("root.create_entity", f, ifc_class=clase_tipo, name=nombre)
        return t, p

    hss = perfil("IfcRectangleHollowProfileDef", "150x150x5", XDim=0.15, YDim=0.15, WallThickness=0.005)
    ipe = perfil("IfcIShapeProfileDef", "IN 25x14.6", OverallWidth=0.15, OverallDepth=0.25, WebThickness=0.006, FlangeThickness=0.008)
    zap = perfil("IfcRectangleProfileDef", "Zapata 1200x1200", XDim=1.2, YDim=1.2)
    ped = perfil("IfcRectangleProfileDef", "Pedestal 400x400", XDim=0.4, YDim=0.4)
    t_pil, _ = tipo("IfcColumnType", "PILAR HSS 150x150x5", hss)
    t_vig, _ = tipo("IfcBeamType", "VIGA IN 25x14.6", ipe)
    t_zap, _ = tipo("IfcFootingType", "ZAPATA 1200x1200x400", zap)
    t_ped, _ = tipo("IfcColumnType", "PEDESTAL 400x400", ped)

    def poner(clase, nombre, t, p, origen, eje_z, largo, nivel, eje_x=None):
        e = run("root.create_entity", f, ifc_class=clase, name=nombre)
        run("type.assign_type", f, related_objects=[e], relating_type=t)
        run("geometry.edit_object_placement", f, product=e, matrix=_matriz(origen, eje_z, eje_x))
        rep = run("geometry.add_profile_representation", f, context=cuerpo, profile=p, depth=float(largo))
        run("geometry.assign_representation", f, product=e, representation=rep)
        if clase in ("IfcColumn", "IfcBeam", "IfcMember"):
            ax_rep = run("geometry.add_axis_representation", f, context=eje_ctx, axis=[(0.0, 0.0, 0.0), (0.0, 0.0, float(largo))])
            run("geometry.assign_representation", f, product=e, representation=ax_rep)
        run("spatial.assign_container", f, relating_structure=nivel, products=[e])
        return e

    k = 0
    for x in xs:
        for y in ys:
            k += 1
            poner("IfcFooting", f"Z{k}", t_zap, zap, (x, y, -0.65), (0, 0, 1), 0.4, niveles[0])
            poner("IfcColumn", f"P{k}", t_ped, ped, (x, y, -0.25), (0, 0, 1), 0.25, niveles[0])
            for n_i in range(len(alturas)):
                poner("IfcColumn", f"C{k}-{n_i + 1}", t_pil, hss, (x, y, zs[n_i]), (0, 0, 1), zs[n_i + 1] - zs[n_i], niveles[n_i])
    for n_i in range(1, len(zs)):
        z = zs[n_i] - 0.125
        for y in ys:
            for x0, x1 in zip(xs[:-1], xs[1:]):
                poner("IfcBeam", f"VX{n_i}", t_vig, ipe, (x0, y, z), (1, 0, 0), x1 - x0, niveles[min(n_i, len(niveles) - 1)], eje_x=(0, 1, 0))
        for x in xs:
            for y0, y1 in zip(ys[:-1], ys[1:]):
                poner("IfcBeam", f"VY{n_i}", t_vig, ipe, (x, y0, z), (0, 1, 0), y1 - y0, niveles[min(n_i, len(niveles) - 1)], eje_x=(-1, 0, 0))
    f.write(ruta)
    return ruta


if __name__ == "__main__":
    import sys
    print(crear_ifc_ejemplo(sys.argv[1] if len(sys.argv) > 1 else "ejemplo.ifc"))
