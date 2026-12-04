"""Ajudantes do Blender para o protótipo 3D: malhas arredondadas (estilo plástico de brinquedo), materiais e
curvas assadas quadro a quadro. Unidade = 1 "stud" do Roblox (boneco R6 tem ~6,3 de altura)."""
from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Euler, Quaternion, Vector

COL: bpy.types.Collection | None = None


def colecao() -> bpy.types.Collection:
    return COL or bpy.context.scene.collection


# ------------------------------------------------------------------------------------------------ cor
def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def cor(h, a: float = 1.0) -> tuple:
    """'#rrggbb' (sRGB) -> RGBA linear, que é o que o Blender usa."""
    if isinstance(h, (tuple, list)):
        return tuple(h[:3]) + (a,)
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return (_lin(int(h[0:2], 16) / 255), _lin(int(h[2:4], 16) / 255), _lin(int(h[4:6], 16) / 255), a)


_MATS: dict[str, bpy.types.Material] = {}


def material(nome: str, base, rough: float = 0.5, spec: float = 0.35, metal: float = 0.0, coat: float = 0.0,
             emit=None, emit_k: float = 1.0, alpha: float | None = None, relevo: float = 0.0,
             relevo_escala: float = 40.0, sombra: bool = True) -> bpy.types.Material:
    if nome in _MATS:
        return _MATS[nome]
    m = bpy.data.materials.new(nome)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = cor(base)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Specular IOR Level"].default_value = spec
    b.inputs["Metallic"].default_value = metal
    if coat:
        b.inputs["Coat Weight"].default_value = coat
        b.inputs["Coat Roughness"].default_value = 0.15
    if emit is not None:
        b.inputs["Emission Color"].default_value = cor(emit)
        b.inputs["Emission Strength"].default_value = emit_k
    if alpha is not None:
        b.inputs["Alpha"].default_value = alpha
        m.surface_render_method = "BLENDED"
    if relevo:
        tex = nt.nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = relevo_escala
        tex.inputs["Detail"].default_value = 4.0
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = relevo
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    if not sombra:
        m.use_transparent_shadow = True
    _MATS[nome] = m
    return m


def no_base(m: bpy.types.Material):
    return m.node_tree.nodes["Principled BSDF"]


# ------------------------------------------------------------------------------------------------ malhas
def _obj(nome: str, dado, parent=None, loc=(0, 0, 0), rot=(0, 0, 0), mat=None, escala=None) -> bpy.types.Object:
    ob = bpy.data.objects.new(nome, dado)
    colecao().objects.link(ob)
    if mat is not None and dado is not None:
        mats = mat if isinstance(mat, (list, tuple)) else [mat]
        for mm in mats:
            dado.materials.append(mm)
    ob.parent = parent
    ob.location = loc
    ob.rotation_euler = Euler([math.radians(a) for a in rot], "XYZ")
    if escala is not None:
        ob.scale = escala
    return ob


def _malha(bm: bmesh.types.BMesh, nome: str, suave: bool = True, angulo: float | None = None) -> bpy.types.Mesh:
    me = bpy.data.meshes.new(nome)
    bm.to_mesh(me)
    bm.free()
    if suave:
        me.shade_smooth()
        if angulo is not None:
            me.set_sharp_from_angle(angle=math.radians(angulo))
    return me


def _chanfro(bm, raio: float, segs: int = 3, arestas=None):
    if raio <= 0:
        return
    ed = arestas if arestas is not None else list(bm.edges)
    bmesh.ops.bevel(bm, geom=ed, offset=raio, segments=segs, affect="EDGES", profile=0.5, clamp_overlap=True)


def caixa(nome, dims, loc=(0, 0, 0), mat=None, chanfro=0.08, parent=None, rot=(0, 0, 0), segs=3, origem=(0, 0, 0),
          afina=None) -> bpy.types.Object:
    """Caixa de cantos arredondados. dims=(x, y, z); `origem` desloca a malha em relação ao pivô do objeto;
    `afina`=(fx, fy) escala a face de baixo (tronco de pirâmide: saia, abajur)."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    sx, sy, sz = dims
    for v in bm.verts:
        fx, fy = (afina if (afina and v.co.z < 0) else (1.0, 1.0))
        v.co = Vector((v.co.x * sx * fx + origem[0], v.co.y * sy * fy + origem[1], v.co.z * sz + origem[2]))
    _chanfro(bm, min(chanfro, 0.45 * min(dims)), segs)
    return _obj(nome, _malha(bm, nome, True, 50), parent, loc, rot, mat)


def cilindro(nome, r, h, loc=(0, 0, 0), mat=None, chanfro=0.0, segs=32, parent=None, rot=(0, 0, 0),
             origem=(0, 0, 0), r2=None, escala=None) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segs, radius1=r,
                          radius2=r if r2 is None else r2, depth=h)
    for v in bm.verts:
        v.co += Vector(origem)
    if chanfro > 0:
        bm.normal_update()
        ed = [e for e in bm.edges if len(e.link_faces) == 2
              and e.link_faces[0].normal.angle(e.link_faces[1].normal, 0) > math.radians(40)]
        _chanfro(bm, min(chanfro, 0.45 * min(r, h)), 4, ed)
    return _obj(nome, _malha(bm, nome, True, 50), parent, loc, rot, mat, escala)


def esfera(nome, r, loc=(0, 0, 0), mat=None, parent=None, escala=(1, 1, 1), segs=(32, 16), rot=(0, 0, 0),
           corta=None) -> bpy.types.Object:
    """Esfera (achatada por `escala`, aplicada na malha). `corta(co)->bool` apaga vértices (casca aberta)."""
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segs[0], v_segments=segs[1], radius=r)
    for v in bm.verts:
        v.co = Vector((v.co.x * escala[0], v.co.y * escala[1], v.co.z * escala[2]))
    if corta is not None:
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if corta(v.co)], context="VERTS")
    return _obj(nome, _malha(bm, nome, True), parent, loc, rot, mat)


def malha(nome, verts, faces, loc=(0, 0, 0), mat=None, parent=None, rot=(0, 0, 0), suave=False,
          uv=None) -> bpy.types.Object:
    me = bpy.data.meshes.new(nome)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    if uv is not None:
        lay = me.uv_layers.new(name="UVMap")
        for poly in me.polygons:
            for li in poly.loop_indices:
                lay.data[li].uv = uv[me.loops[li].vertex_index]
    me.update()
    if suave:
        me.shade_smooth()
    return _obj(nome, me, parent, loc, rot, mat)


def vazio(nome, loc=(0, 0, 0), parent=None, rot=(0, 0, 0)) -> bpy.types.Object:
    ob = _obj(nome, None, parent, loc, rot)
    ob.empty_display_size = 0.3
    return ob


# ------------------------------------------------------------------------------------------------ animação
def assar(id_, caminho: str, indice: int, quadros, valores, interp: str = "LINEAR"):
    """Grava um canal inteiro de uma vez (uma chave por quadro). Se o canal já existe, é substituído."""
    ad = id_.animation_data or id_.animation_data_create()
    if ad.action is None:
        ad.action = bpy.data.actions.new(f"{id_.name}_acao")
    fcs = ad.action.fcurves
    fc = fcs.find(caminho, index=indice)
    if fc is not None:
        fcs.remove(fc)
    fc = fcs.new(caminho, index=indice)
    kp = fc.keyframe_points
    kp.add(len(quadros))
    co = []
    for f, v in zip(quadros, valores, strict=False):
        co += (float(f), float(v))
    kp.foreach_set("co", co)
    for k in kp:
        k.interpolation = interp
    fc.update()
    return fc


def assar_vec(ob, caminho: str, quadros, vetores, n: int = 3, interp: str = "LINEAR"):
    for i in range(n):
        assar(ob, caminho, i, quadros, [v[i] for v in vetores], interp)


def mira(origem: Vector, alvo: Vector, rolagem: float = 0.0, extra: tuple = (0.0, 0.0)) -> Quaternion:
    """Rotação de câmera olhando para o alvo, com rolagem e desvio (pan, tilt) em graus no espaço da câmera."""
    d = Vector(alvo) - Vector(origem)
    q = d.to_track_quat("-Z", "Y")
    pan, tilt = extra
    q = q @ Quaternion((0, 1, 0), math.radians(pan)) @ Quaternion((1, 0, 0), math.radians(tilt))
    if rolagem:
        q = q @ Quaternion((0, 0, 1), math.radians(rolagem))
    return q
