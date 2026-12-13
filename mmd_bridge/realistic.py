"""Opt-in PBR recipes. No editor or Qt dependencies in this module."""
from __future__ import annotations

from collections import defaultdict
from math import dist, floor, isfinite
import re
from statistics import median

NYLON = 'real_nylon'
NYLON_CONTROLS = {
    'HosierySheen': (0., 2., 1.),
    'HosierySheenWidth': (.08, .7, .245),
    'HosieryFiberReflection': (0., 1., .46),
    'HosieryPatternBlend': (0., 1., 1.),
    'HosieryStretch': (0., 1., .72),
}
NYLON_LABELS = {
    'HosieryThickness': '丝袜厚度', 'HosieryCoverage': '织物覆盖', 'HosieryEdgeDensity': '侧面加密',
    'HosierySheen': '丝光强度', 'HosierySheenWidth': '丝光宽度',
    'HosieryFiberReflection': '微纤维反射', 'HosieryPatternBlend': '花纹混合 · 圈纹到细纹',
    'HosieryStretch': '拉伸影响', 'HosieryKnitScale': '织纹大小',
    'HosieryKnitContrast': '织纹对比', 'FabricDirection': '纤维方向',
}
RECIPES = {
    'skin': ('real_skin','自然半哑光'),
    'hosiery': (NYLON, '写实尼龙'),
    'cloth': ('real_cloth','写实织物'),
    'satin': ('real_satin','写实丝绸'),
    'iris': ('real_iris','通透虹膜'),
    'leather': ('real_leather','写实皮革'),
    'metal': ('real_metal','写实金属'),
}
DEFAULTS = {
    'real_skin': dict(Roughness=.515, Specular=.305, SSSStrength=.185, SkinRosiness=0.,
                      DetailStrength=.015, SkinHighlightWidth=.74, SkinHighlightSoftness=.63,
                      SkinHighlightBlend=.64, FabricRoughnessVariation=.027),
    'real_cloth': dict(Roughness=.76, Specular=.255, DetailStrength=.225, Fuzz=.52,
                       FuzzBrightness=.105, FabricRoughnessVariation=.17),
    'real_satin': dict(Roughness=.325, Specular=.445, DetailStrength=.068, Anisotropy=.76,
                       FabricRoughnessVariation=.09),
    'real_iris': dict(Roughness=.455, ClearCoat=.86, CoatRoughness=.102, Specular=.22,
                      EmissiveStrength=0., IrisDepth=.003),
    'real_leather': dict(Roughness=.445, Specular=.365, DetailStrength=.175,
                         FabricRoughnessVariation=.235),
    'real_metal': dict(Roughness=.275, Metallic=1., DetailStrength=.045, DetailTiling=67.,
                       FabricRoughnessVariation=.07),
    NYLON: dict(Roughness=.49, Specular=.395, Anisotropy=.62, DetailStrength=.018,
                HosieryCoverage=.615, HosieryEdgeDensity=.84, FabricRoughnessVariation=.065,
                HosieryKnitContrast=.55, HosieryKnitScale=.43,
                **{key: v[2] for key, v in NYLON_CONTROLS.items()}),
}
# A single-slot edit on an imported V1 asset keeps the original baseline.
V1_DEFAULTS = {
    'real_skin': dict(DetailStrength=.047, FabricRoughnessVariation=.105),
    NYLON: dict(HosieryKnitContrast=.75, HosieryKnitScale=.54),
}
COLORS = {'auto':'自动识别黑丝／白丝', 'black':'黑丝', 'white':'白丝', 'source':'保留原色'}
WHITE = dict(Roughness=.575, Specular=.28, HosieryCoverage=.55, HosieryEdgeDensity=.76,
             HosierySheenWidth=.335, HosieryFiberReflection=.32, Anisotropy=.47)


def selected(kind, cfg, override):
    if 'surface_preset' in override:
        return override['surface_preset']
    scheme = cfg.get('character_realistic') or {}
    if kind in RECIPES and scheme.get('categories', {}).get(kind, scheme.get('suite', False)):
        return RECIPES[kind][0]
    return None


def validate(scheme):
    if not isinstance(scheme, dict) or scheme.keys() - {'version','suite','categories','hosiery_color'}:
        raise ValueError('写实材质配置格式错误')
    if not scheme:
        return
    if type(scheme.get('version')) is not int or scheme['version'] != 1:
        raise ValueError('未知写实方案版本')
    categories = scheme.get('categories', {})
    if (type(scheme.get('suite', False)) is not bool or not isinstance(categories, dict)
            or categories.keys() - RECIPES.keys() or any(type(v) is not bool for v in categories.values())
            or scheme.get('hosiery_color', 'auto') not in tuple(COLORS)):
        raise ValueError('写实分类或颜色无效')


def needs_mesh(cfg, digest=None):
    groups = cfg.get('character_material_overrides', {})
    entries = groups.values() if digest is None else (groups.get(digest, {}),)
    return bool(cfg.get('character_realistic')
                or cfg.get('character_pbr_options', {}).get('surface_preset') in DEFAULTS
                or any(o.get('surface_preset') in DEFAULTS for group in entries for o in group.values()))


def _srgb(v):
    v = max(0., min(1., v))
    return 12.92*v if v <= .0031308 else 1.055*v**(1/2.4)-.055


def _linear(c):
    return c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4


def statistics(pixels, diffuse):
    """Linear RGB in, robust displayed swatch and renderer-space ground out."""
    samples = [px[:3] for px in pixels if px[3] >= .03 and all(map(isfinite, px))]
    if not samples:
        return dict(samples=0)
    rgb = [tuple(_srgb(v*d) for v,d in zip(px, diffuse)) for px in samples]
    dark = light = 0
    for px in rgb:
        r,g,b = px
        if max(px)-min(px) > .085 or (r-b > .044 and r>g>b and r>.27):
            continue
        dark += max(px) <= .44
        light += min(px) >= .73
    n = len(rgb)
    winner = 'black' if dark >= n*.88 else 'white' if light >= n*.88 else None
    return dict(samples=n, color=winner, dark=round(dark/n,4), light=round(light/n,4),
                swatch='#' + ''.join('%02X' % round(255*median(c)) for c in zip(*rgb)),
                ground=[round(median(c),6) for c in zip(*samples)])


def read_pixels(path, uvs):
    """Use the host image decoder, always sampling PMX UV0 with top-left origin."""
    try:
        import bpy
    except ImportError:
        from PySide6.QtGui import QImage
        image = QImage(str(path))
        if image.isNull():
            raise ValueError('无法读取基础色')
        for x,y in uvs:
            r,g,b,a = image.pixelColor(int((x%1)*image.width()), int((y%1)*image.height())).getRgbF()
            yield _linear(r), _linear(g), _linear(b), a
        return
    import numpy as np
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        w,h = image.size
        if not w or not h:
            raise ValueError('无法读取基础色')
        # Byte images expose encoded samples on Blender 5.3. Work on a
        # disposable copy, request raw data and decode sRGB once on both hosts.
        encoded = not image.is_float
        if encoded:
            image.colorspace_settings.name = 'Non-Color'
        data = np.empty(w*h*4, np.float32)
        image.pixels.foreach_get(data)
        data = data.reshape((h,w,4))
        for x,y in uvs:
            r,g,b,a = map(float,data[h-1-int((y%1)*h), int((x%1)*w)])
            yield (_linear(r), _linear(g), _linear(b), a) if encoded else (r,g,b,a)
    finally:
        bpy.data.images.remove(image)


def _triangles(mesh, index):
    start = 0
    for material in mesh['materials']:
        end = start + material['surface_count']
        if material['pmx_index'] == index:
            return mesh['indices'][start:end]
        start = end
    return []


def _uv_samples(mesh, ids):
    # Interior stratified points. Never average the entire texture atlas.
    coords = mesh['uvs']
    step = 3*max(1,(len(ids)+3071)//3072)
    for i in range(0,len(ids),step):
        corners = [coords[k] for k in ids[i:i+3]]
        for weights in ((1,1,1),(4,1,1),(1,4,1),(1,1,4)):
            yield tuple(sum(a*b for a,b in zip(axis,weights))/sum(weights) for axis in zip(*corners))


def _underlay(mesh, index, ids, overrides):
    """Require a consistently inward second surface, not just an overlapping box."""
    from .character_pbr import classification_evidence
    points, normals = mesh['points'],mesh['normals']
    if not points or not ids:
        return 0.
    height = max(p[2] for p in points)-min(p[2] for p in points)
    cell = height*.006
    if cell <= 1.e-8:
        return 0.
    grid = defaultdict(list)
    for mat in mesh['materials']:
        other = mat['pmx_index']
        override = overrides.get(str(other), {})
        opacity = override.get('params', {}).get('Opacity', mat['diffuse'][3])
        if other == index or opacity <= 0 or 'opacity' in override.get('textures', {}):
            continue
        kind = override.get('type','auto')
        if kind == 'auto':
            kind = classification_evidence(dict(name=mat['name'],mmd=dict(name_e=mat['name_e'])))['type']
        if kind != 'skin':
            continue
        for j in set(_triangles(mesh,other)):
            grid[tuple(floor(v/cell) for v in points[j])].append(j)
    if not grid:
        return 0.
    def below(i):
        p = points[i]
        x,y,z = [floor(v/cell) for v in p]
        for a in range(x-1,x+2):
            for b in range(y-1,y+2):
                for c in range(z-1,z+2):
                    for j in grid.get((a,b,c),()):
                        d = dist(p,points[j])
                        if d > cell:
                            continue
                        depth = sum((s-t)*n for s,t,n in zip(p,points[j],normals[i]))
                        if depth > max(.00001*height,.25*d) and sum(s*t for s,t in zip(normals[i],normals[j])) > .68:
                            return True
        return False
    probes = sorted(set(ids))
    probes = probes[::max(1,len(probes)//384)]
    return round(sum(map(below,probes))/len(probes),4)


def measure(mesh, record, binding, overrides=None):
    index = record['pmx_index']
    geom = mesh['evidence'][index]
    info = {k:round(geom.get(k,0.),4) for k in ('near_leg_ratio','leg_weight_ratio','head_weight_ratio')}
    info['base_sha256'] = binding.get('sha256')
    ids = _triangles(mesh,index)
    info['backing'] = _underlay(mesh,index,ids,overrides or {})
    diffuse = record.get('mmd',{}).get('diffuse_color',(1.,1.,1.))[:3]
    if not binding:
        info.update(statistics([(*diffuse,1.)],(1.,1.,1.)))
    else:
        try:
            info.update(statistics(read_pixels(binding['path'],_uv_samples(mesh,ids)),diffuse))
        except (ImportError, RuntimeError, ValueError, OSError) as exc:
            info.update(samples=0, reason=str(exc))
        if info['samples'] < 12:
            info.pop('color',None)
    return info


def hosiery_name(record):
    text = ' '.join(str(s) for s in (record.get('name',''),record.get('mmd',{}).get('name_e','')))
    return re.search(r'ストッキング|タイツ|黑丝|白丝|黑絲|白絲|尼龙袜|尼龍襪',text,re.I) is not None


def decision(record, info, override, color, alpha):
    """Return a diagnostic instead of guessing from a bright or dark leg."""
    name = ' '.join(str(s) for s in (record.get('name',''),record.get('mmd',{}).get('name_e','')))
    forced = override.get('type') == 'hosiery'
    if not forced and re.search(r'shoes?|boots?|cotton|socks?|leggings|pants|鞋|靴|棉袜|棉襪|ズボン|ソックス',name,re.I):
        return '可能是鞋、裤装或普通袜，保留原材质'
    if not forced and (info.get('leg_weight_ratio',0)<.60 or info.get('near_leg_ratio',0)<.5):
        return '腿部权重或空间证据不足，保留原材质'
    if color == 'auto' and not info.get('color'):
        return '有效 UV 内颜色混合、偏彩或样本不足，保留原材质'
    if alpha == 'translucent' and info.get('backing',0)<.65 and override.get('alpha_mode','auto')=='auto':
        return '没有核实独立底层皮肤，保留原透明关系'
    return ''
