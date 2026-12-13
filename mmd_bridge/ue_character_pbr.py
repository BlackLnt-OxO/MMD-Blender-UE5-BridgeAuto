"""Editable native UE character PBR material family and isolated instances."""
from pathlib import Path
import math
import json

import unreal as u

from .character_pbr import (VERSION, DEFAULTS, PARAMETERS, W5_DRY, W5_RAIN, W5_PRESETS, W5_DRY_DEFAULTS, WARM_SKIN_PRESETS,
                            Y3_SHEER, Y3_TOE, base_color_tint, detail_map_names, SKIN_SCATTERING,
                            skin_highlight_profile)
from .character_profiles import fingerprint
from .realistic import NYLON, DEFAULTS as REAL_SURFACES
from .core import file_hash, resource_root, stable_id
from .ue_character_materials import enable_character_usage


def configure_soft_shadows(actor_sub, tag, report, targets=(), *, has_scene=False):
    """Configure only lights in this newly generated import world."""
    checks = report.setdefault('checks', {})
    rows = []
    if has_scene:
        for actor in actor_sub.get_all_level_actors():
            if 'MMDBridge' not in [str(value) for value in actor.tags]:
                continue
            for component in actor.get_components_by_class(u.LightComponent):
                if isinstance(component, u.DirectionalLightComponent):
                    values = {'light_source_angle': 7.}
                elif isinstance(component, u.RectLightComponent):
                    values = {'source_width': 30., 'source_height': 30.}
                elif isinstance(component, u.PointLightComponent):
                    values = {'source_radius': 3.}
                else:
                    continue
                before = {key: float(component.get_editor_property(key)) for key in values}
                for key, minimum in values.items():
                    component.set_editor_property(key, max(before[key], minimum))
                rows.append({'actor': actor.get_path_name(), 'component': component.get_path_name(),
                             'before': before, 'after': {key: float(component.get_editor_property(key)) for key in values},
                             'intensity_preserved': float(component.get_editor_property('intensity'))})
        checks['character_soft_shadows'] = {'enabled': True, 'mode': 'soften_imported_lights', 'lights': rows,
                                            'source_intensities_and_transforms_preserved': True}
        return
    centers = []
    for component, character in targets:
        bone = next((row['exported'] for row in character.get('bones', []) if row['original'] in ('頭','头','head','Head')), None)
        centers.append(component.get_socket_location(bone) if bone else component.get_owner().get_actor_location()+u.Vector(0,0,140))
    target = (sum(centers, u.Vector()) / len(centers) if centers else u.Vector(0,0,140)) + u.Vector(0,0,-1)
    sun = tag(actor_sub.spawn_actor_from_class(u.DirectionalLight, u.Vector(0,0,300)), 'Preview Soft Key')
    sun.set_actor_rotation(u.Rotator(pitch=-25., yaw=145., roll=0.), False)
    sun.light_component.set_editor_property('light_source_angle', 7.)
    sun.light_component.set_intensity(6.)
    sky = tag(actor_sub.spawn_actor_from_class(u.SkyLight, u.Vector()), 'Preview Soft Ambient')
    sky.light_component.set_editor_property('source_type', u.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
    sky.light_component.set_editor_property('cubemap', u.load_asset('/Engine/MapTemplates/Sky/DaylightAmbientCubemap'))
    sky.light_component.set_editor_property('real_time_capture', False)
    sky.light_component.set_intensity(.65)
    location = target + u.Vector(100., -66.67, 25.)
    fill = tag(actor_sub.spawn_actor_from_class(u.RectLight, location), 'Preview Soft Fill')
    fill.set_actor_rotation(u.MathLibrary.find_look_at_rotation(location, target), False)
    component = fill.light_component; component.set_mobility(u.ComponentMobility.MOVABLE)
    span = max((abs(center.y-target.y) for center in centers), default=0.)
    width = max(100., span*2.)
    for key, value in {'intensity_units': u.LightUnits.LUMENS, 'intensity': 12.*width/100.,
                       'source_width': width, 'source_height': 140., 'attenuation_radius': max(1000., span*3.)}.items():
        component.set_editor_property(key, value)
    checks['character_soft_shadows'] = {'enabled': True, 'mode': 'character_preview_rig',
        'sun_lux': 6., 'source_angle_degrees': 7., 'sky_intensity': .65,
        'fill_lumens': 12.*width/100., 'fill_size_cm': [width, 140.],
        'actors': [actor.get_path_name() for actor in (sun, sky, fill)]}


def signature(record):
    pbr = record.get('character_material', {}).get('pbr', {})
    hashes = {key: file_hash(spec['path']) for key, spec in record.get('textures', {}).items()
              if spec.get('path') and Path(spec['path']).is_file()}
    values = [*_record_versions(pbr), pbr, record.get('mmd', {}), hashes, 'explicit_color_compression_1']
    if pbr.get('type') == 'glass' and pbr.get('alpha_mode') == 'translucent':
        values.append('explicit_refraction_ior_1')
    if pbr.get('surface_preset') in WARM_SKIN_PRESETS:
        values.append(['warm_film_reconstruction_2', _blendable_substrate()])
    return fingerprint(values)


def _record_versions(pbr):
    # Records prepared before the skin-surface revision retain their original
    # graph, defaults and binding identity when the live defaults advance.
    return (pbr.get('version', VERSION), pbr.get('shading_version', 9),
            pbr.get('defaults_version', 3))


def _lerp(m, a, b, alpha):
    node = m.node('LinearInterpolate')
    for source, pin in ((a, 'A'), (b, 'B'), (alpha, 'Alpha')):
        m.connect(source, node, pin)
    return node


def _vector(m, name, values):
    return m.node('VectorParameter', parameter_name=name,
                  default_value=u.LinearColor(*(list(values)+[1])[:4]))


def _sample(m, semantic, *, normal=False, data=False, coordinates=None, builtin=None):
    if builtin:
        path = resource_root()/'resources/character_materials/Character_PBR'/builtin
        texture = m.texture({'id': stable_id(path.name, file_hash(path)), 'path': str(path),
                             'asset_name': 'T_PBR_'+path.stem,
                             'color_space': 'Non-Color'}, normal=normal, data=data)
    elif data:
        if not hasattr(m, '_pbr_neutral_data'):
            m._pbr_neutral_data = m.texture({'id': 'PBR_NeutralData_v1',
                'path': str(resource_root()/'resources/character_materials/Character_PBR/neutral_data.png'),
                'color_space': 'Non-Color'}, data=True)
        texture = m._pbr_neutral_data
    elif normal:
        # Engine DefaultNormal is a textured relief map, not a neutral normal.
        if not hasattr(m, '_pbr_flat_normal'):
            m._pbr_flat_normal = m.texture({'id': 'PBR_FlatNormal_v2',
                'path': str(resource_root()/'resources/character_materials/Character_PBR/flat_normal.png'),
                'color_space': 'Non-Color'}, normal=True)
        texture = m._pbr_flat_normal
    else:
        texture = u.load_asset('/Engine/EngineResources/WhiteSquareTexture')
    node = m.node('TextureSampleParameter2D', parameter_name=semantic+'_Tex', texture=texture,
                  sampler_type=(u.MaterialSamplerType.SAMPLERTYPE_NORMAL if normal else
                                u.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR if data else u.MaterialSamplerType.SAMPLERTYPE_COLOR))
    # Repeatable microstructure and neutral data can share wrapping samplers
    # on the forward translucency path, where separate slots exceed SM5 limits.
    if getattr(m, '_share_fabric_samplers', False) and (builtin or data):
        node[0].set_editor_property('sampler_source', u.SamplerSourceMode.SSM_WRAP_WORLD_GROUP_SETTINGS)
    if coordinates:
        m.connect(coordinates, node, 'Coordinates')
    return node


def _channel(m, sample, semantic):
    rgb = m.op('DotProduct', (sample[0], 'RGB'), _vector(m, semantic+'_Channel', [1, 0, 0, 0]))
    value = _lerp(m, rgb, (sample[0], 'A'), m.scalar(semantic+'_UseAlpha', 0))
    return _lerp(m, value, m.op('OneMinus', value), m.scalar(semantic+'_Invert', 0))


def _property(m, source, pin):
    shader = getattr(m, '_pbr_shader', None)
    inputs = {'MP_BASE_COLOR': 'BaseColor', 'MP_METALLIC': 'Metallic',
              'MP_SPECULAR': 'Specular', 'MP_ROUGHNESS': 'Roughness',
              'MP_NORMAL': 'Normal', 'MP_TANGENT': 'Tangent', 'MP_ANISOTROPY': 'Anisotropy',
              'MP_EMISSIVE_COLOR': 'EmissiveColor', 'MP_SUBSURFACE_COLOR': 'SubSurfaceColor',
              'MP_CUSTOM_DATA0': 'ClearCoat', 'MP_CUSTOM_DATA1': 'ClearCoatRoughness',
              'MP_OPACITY': 'Opacity'}
    channels = getattr(m, '_pbr_slab_channels', None)
    if channels is not None and pin in inputs:
        channels[inputs[pin]] = source
        return
    if shader and pin in inputs:
        target = inputs[pin]
        if shader[0].get_editor_property('shading_model_override') == u.MaterialShadingModel.MSM_CLOTH:
            target = {'MP_CUSTOM_DATA0': 'Fuzz Amount', 'MP_SUBSURFACE_COLOR': 'Fuzz Color'}.get(pin, target)
        m.connect(source, shader, target)
        return
    if not m.lib.connect_material_property(source[0], source[1], getattr(u.MaterialProperty, pin)):
        raise RuntimeError('角色PBR输出连接失败: ' + pin)


def _profile(m, kind, scattering='legacy_v8', *, highlight=None, material_id=None, warm_scale=None):
    name = 'SSP_Character_PBR_'+kind+'_v'+str(VERSION)
    if scattering != 'legacy_v8':
        name += '_Balanced1'
    if warm_scale is not None:
        name += '_WarmWet1_'+stable_id(warm_scale)[:8]
    if highlight is not None:
        name += '_HL11_'+stable_id(material_id, highlight)[:12]
    path = m.root+'/Materials/'+name
    profile = u.load_asset(path)
    if profile:
        m.verify_asset(profile)
        return profile
    profile = m.create(name, u.SubsurfaceProfile, u.SubsurfaceProfileFactory())
    settings = profile.get_editor_property('settings')
    preset = SKIN_SCATTERING[scattering]
    values = {'surface_albedo': u.LinearColor(*preset['surface_albedo'], 1),
                       'mean_free_path_color': u.LinearColor(*preset['mean_free_path_color'], 1),
                       # Explicit flags prevent legacy profile upgrade from replacing
                       # these distances on first render or reload. Units are cm.
                       'enable_burley': True, 'enable_mean_free_path': True,
                       'mean_free_path_distance': .18 if kind == 'face' else .32,
                       'world_unit_scale': 1.,
                       'roughness0': .75, 'roughness1': 1.2, 'lobe_mix': .7}
    if highlight is not None:
        values.update(highlight)
    if warm_scale is not None:
        values.update(surface_albedo=u.LinearColor(.552011, .258183, .250158, 1),
                      mean_free_path_color=u.LinearColor(1, .43, .24, 1),
                      mean_free_path_distance=max(.0001, warm_scale),
                      roughness0=1., roughness1=1., lobe_mix=.5)
    for key, value in values.items():
        settings.set_editor_property(key, value)
    profile.set_editor_property('settings', settings)
    u.EditorAssetLibrary.save_loaded_asset(profile)
    m.protect_asset(profile)
    return profile


def _rotate_xy(m, value, turns):
    cosine, sine = m.node('Cosine'), m.node('Sine')
    m.connect(turns, cosine, 'Input'); m.connect(turns, sine, 'Input')
    x = m.op('DotProduct', value, m.constant([1, 0]))
    y = m.op('DotProduct', value, m.constant([0, 1]))
    pair = m.node('AppendVector')
    m.connect(m.op('Subtract', m.op('Multiply', x, cosine), m.op('Multiply', y, sine)), pair, 'A')
    m.connect(m.op('Add', m.op('Multiply', x, sine), m.op('Multiply', y, cosine)), pair, 'B')
    return pair


def _face_scattering(m):
    """Keep generated nose masks away from zero without altering authored masks."""
    sample = _channel(m, _sample(m, 'sss_mask', data=True), 'sss_mask')
    floor = m.op('Multiply', m.scalar('GeneratedSSSMask', 0), m.scalar('SSSMaskFloor', PARAMETERS['SSSMaskFloor'][2]))
    sample = _lerp(m, floor, m.constant(1), m.op('Saturate', sample))
    strength = m.op('Multiply', m.scalar('Use_sss_mask', 0), m.scalar('SSSDetailPreservation', 1.))
    mask = _lerp(m, m.constant(1), sample, strength)
    return m.op('Multiply', m.scalar('SSSStrength', .3), mask)


def _hosiery_opacity(m, opacity, uv, *, y3=False, knit=None, interlock=False, strain=None):
    # Keep the angle-dependent knit at the standard thickness, then scale its
    # coverage linearly. Putting thickness in the transmission exponent left
    # thick presets visibly sheer in front and capped by the source PMX alpha.
    if knit is None:
        knit_uv = m.op('Multiply', uv, m.scalar('DetailTiling', 135))
        sample = _sample(m, 'hosiery_mask', data=True, coordinates=knit_uv, builtin='hosiery_mask.png')
        knit = m.op('Multiply', m.op('Subtract', (sample[0], 'R'), m.constant(.5)),
                    m.constant(.62 if y3 else .32))
    else:
        knit = m.op('Multiply', knit, m.constant(1.12 if interlock else .82))
    density = m.scalar('HosieryCoverage', .5)
    if strain is not None:
        density = m.op('Saturate', m.op('Multiply', density, strain))
    amplitude = m.op('Multiply', density, m.op('Subtract', m.constant(1), density))
    variation = m.op('Multiply', knit, amplitude)
    coverage = m.op('Saturate', m.op('Add', density, variation))
    cosine = m.op('Abs', m.op('DotProduct', m.node('VertexNormalWS'), m.node('CameraVectorWS')))
    path = m.op('Divide', m.constant(1), m.op('Max', cosine, m.constant(.15)))
    path = _lerp(m, m.constant(1), path, m.scalar('HosieryEdgeDensity', 1))
    transmission = m.node('Power')
    m.connect(m.op('Max', m.op('Subtract', m.constant(1), coverage), m.constant(1e-5)), transmission, 'Base')
    m.connect(path, transmission, 'Exp')
    thickness = m.scalar('HosieryThickness', 1)
    for key, value in {'group': u.Name('Hosiery'), 'slider_min': 0., 'slider_max': 3.,
                       'sort_priority': 0,
                       'desc': 'Continuous thickness 0-3. Linear opacity scale, clamped at full coverage; 0 hides the stocking layer.'}.items():
        thickness[0].set_editor_property(key, value)
    coverage = m.op('Multiply', opacity, m.op('Subtract', m.constant(1), transmission))
    # Source alpha remains multiplicative, including deliberately hidden slots.
    return m.op('Saturate', m.op('Multiply', coverage, thickness))


def _y3_slab(m, channels, recipe, *, fine=False):
    """Build nylon reflection and dyed transmission from the same knit coverage."""
    surface = m.node('SubstrateSlabBSDF', sub_surface_type=u.MaterialSubSurfaceType.MSS_SIMPLE_VOLUME)
    metalness = m.node('SubstrateMetalnessToDiffuseAlbedoF0')
    for pin in ('BaseColor', 'Metallic', 'Specular'):
        m.connect(channels[pin], metalness, pin)
    m.connect((metalness[0], 'DiffuseAlbedo'), surface, 'Diffuse Albedo')
    m.connect((metalness[0], 'F0'), surface, 'F0')
    for pin in ('Roughness', 'Normal', 'Tangent', 'Anisotropy', 'EmissiveColor'):
        m.connect(channels[pin], surface, pin)
    if fine:
        m.connect(m.scalar('HosierySheenWidth', .245), surface, 'Second Roughness')
        m.connect(m.constant(.285), surface, 'Second Roughness Weight')
    elif recipe >= 4:
        m.connect(m.op('Max', m.constant(.055), m.op('Multiply', channels['Roughness'], m.constant(.34))),
                  surface, 'Second Roughness')
        m.connect(m.constant(.31), surface, 'Second Roughness Weight')
    opacity = channels['Opacity']
    # Preserve the stocking's presence control and filter transmitted skin light
    # with a slightly cool dye. A hidden or zero-thickness shell also loses its sheen.
    weight = m.op('Saturate', m.op('Multiply', opacity, m.constant(3)))
    neutral = m.op('Max', m.op('OneMinus', opacity), m.constant(.0001))
    transmission = []
    dye = (1.43, 1.16, 1.055) if recipe >= 4 else (1.42, 1.035, .995) if recipe == 3 else (1.52, 1.04, .96)
    if fine:
        # Near-neutral light transport on white yarn. Keep the wider lobe
        # available in transmitted highlights without adding energy via emission.
        dye = (1.86, 1.65, 1.54)
    for exponent in dye:
        channel = m.node('Power')
        m.connect(neutral, channel, 'Base')
        factor = m.constant(exponent)
        if fine:
            factor = _lerp(m, factor, m.constant(1.), m.scalar('HosieryWhite', 0.))
        m.connect(factor, channel, 'Exp')
        transmission.append(channel)
    transmit_rg = m.op('AppendVector', transmission[0], transmission[1])
    transmit = m.op('AppendVector', transmit_rg, transmission[2])
    absorption = m.op('Saturate', m.op('Divide', m.op('OneMinus', transmit),
                                      m.op('Max', weight, m.constant(.0001))))
    mfp = m.node('SubstrateTransmittanceToMFP')
    m.connect(m.op('OneMinus', absorption), mfp, 'TransmittanceColor')
    m.connect(mfp, surface, 'SSS MFP')
    weighted = m.node('SubstrateWeight')
    m.connect(surface, weighted, 'A')
    m.connect(weight, weighted, 'Weight')
    return weighted


def _warm_mask(m, semantic, parameter):
    sample = _channel(m, _sample(m, semantic, data=True), semantic)
    return m.op('Saturate', _lerp(m, m.scalar(parameter, 0), sample, m.scalar('Use_'+semantic, 0)))


def _warm_noise(m, uv, scale_x, scale_y):
    scaled = m.op('Multiply', uv, m.constant([scale_x, scale_y]))
    xyz = m.node('AppendVector')
    m.connect(scaled, xyz, 'A')
    m.connect(m.constant(0), xyz, 'B')
    noise = m.node('Noise', scale=1., levels=3, output_min=0., output_max=1.)
    m.connect(xyz, noise, 'World Position')
    return noise


def _warm_normal(m, normal, variation, strength):
    pair = m.node('AppendVector')
    for axis, name in (('DDX', 'A'), ('DDY', 'B')):
        gradient = m.node(axis)
        m.connect(variation, gradient, 'Value')
        m.connect(m.op('Multiply', gradient, m.constant(-strength)), pair, name)
    offset = m.node('AppendVector')
    m.connect(pair, offset, 'A')
    m.connect(m.constant(0), offset, 'B')
    return m.op('Normalize', m.op('Add', normal, offset))


def _blendable_substrate():
    return u.SystemLibrary.get_console_variable_int_value('r.Substrate.ProjectGBufferFormat') == 0


def _warm_film(m, uv, recipe_version):
    pattern = _warm_noise(m, uv, 24*8.6, 24*1.33)
    variation = m.op('Multiply', m.op('Subtract', pattern, m.constant(.5)), m.constant(.081))
    roughness = m.op('Saturate', m.op('Add', m.scalar('WetRoughness', .1275), variation))
    coverage = m.op('Saturate', m.op('Multiply', _warm_mask(m, 'skin_film_mask', 'FilmMask'), m.scalar('WetAmount', .88)))
    f0 = m.constant(((1.333-1)/(1.333+1))**2)
    if recipe_version >= 2:
        f0 = m.op('Multiply', f0, m.scalar('WetReflection', 1.))
    return pattern, roughness, coverage, f0


def _water_layer(m, bottom, normal, roughness, coverage, f0, opacity=None):
    if opacity is not None:
        coverage = m.op('Multiply', coverage, opacity)
    coat = m.node('SubstrateSlabBSDF', sub_surface_type=u.MaterialSubSurfaceType.MSS_SIMPLE_VOLUME)
    mfp = m.node('SubstrateTransmittanceToMFP')
    m.connect(m.constant([1, 1, 1]), mfp, 'TransmittanceColor')
    for value, pin in ((m.constant(0), 'Diffuse Albedo'), (f0, 'F0'),
                       (roughness, 'Roughness'), (mfp, 'SSS MFP'), (normal, 'Normal')):
        m.connect(value, coat, pin)
    weight = m.node('SubstrateWeight')
    m.connect(coat, weight, 'A')
    m.connect(coverage, weight, 'Weight')
    layer = m.node('SubstrateVerticalLayering', use_parameter_blending=False)
    m.connect(weight, layer, 'Top')
    m.connect(bottom, layer, 'Bottom')
    return layer


def master(m, record, white=False):
    pbr = record['character_material']['pbr']
    kind = 'white' if white else pbr['type']
    blend = pbr.get('alpha_mode', 'opaque')
    side = bool(record.get('mmd', {}).get('two_sided', True))
    classification_version, shading_version, defaults_version = _record_versions(pbr)
    refined_skin = kind in ('skin', 'face') and shading_version >= 10
    surface = pbr.get('surface_preset') if not white else None
    warm_skin = surface in WARM_SKIN_PRESETS
    rain = surface in W5_PRESETS
    blendable_wet = warm_skin and _blendable_substrate()
    y3 = surface == Y3_SHEER
    toe = surface == Y3_TOE
    recipe = pbr.get('surface_recipe_version', 1)
    interlock = y3 and recipe >= 4
    key = f'{kind}_{blend}_{"Two" if side else "One"}_v{classification_version}'
    key += '_S'+str(shading_version)
    key += '_D'+str(defaults_version)
    if kind in ('skin', 'face') and pbr.get('skin_scattering', 'legacy_v8') != 'legacy_v8':
        key += '_Balanced1'
    if kind == 'glass' and blend == 'translucent':
        key += '_IOR1'
    alpha_graph_version = pbr.get('alpha_graph_version', 0)
    if alpha_graph_version:
        key += '_AM'+str(alpha_graph_version)
    if surface:
        graph_surface = W5_RAIN if rain else surface
        key += f'_{graph_surface}_{pbr["surface_recipe_version"]}'
        if warm_skin:
            key += '_Film2B' if blendable_wet else '_Film2A'
    name = 'M_CharacterPBR_'+key
    path = m.root+'/Materials/'+name
    material = u.load_asset(path)
    if material:
        if u.EditorAssetLibrary.get_metadata_tag(material, 'MMDBridge.Owner') != m.owner:
            raise RuntimeError('PBR母材质归属冲突: ' + path)
        if path in m._created_this_pass:
            if u.EditorAssetLibrary.get_metadata_tag(material, 'MMDBridge.BuildState') != 'complete':
                raise RuntimeError('本轮PBR母材质构建未完成: ' + path)
            return material
        m.verify_asset(material)
        return material
    real = surface in REAL_SURFACES
    fine = surface == NYLON
    colored_nylon = blend == 'translucent' and (fine or (y3 and recipe >= 2))
    material = m.create(name, u.Material, u.MaterialFactoryNew())
    previous = m.material
    previous_shader = getattr(m, '_pbr_shader', None)
    previous_channels = getattr(m, '_pbr_slab_channels', None)
    m.material = material
    m._share_fabric_samplers = real
    try:
        # Substrate exposes clear-coat/cloth inputs directly. The corresponding
        # legacy CustomData MaterialProperty values are hidden from UE Python.
        shading = u.MaterialShadingModel.MSM_DEFAULT_LIT
        if not white:
            if kind in ('skin', 'face') and blend != 'translucent':
                shading = u.MaterialShadingModel.MSM_SUBSURFACE_PROFILE
            elif kind in ('iris', 'sclera', 'eye_highlight', 'plastic', 'glass', 'teeth') and blend != 'translucent':
                shading = u.MaterialShadingModel.MSM_CLEAR_COAT
            elif kind == 'cloth':
                shading = u.MaterialShadingModel.MSM_CLOTH
        shader = None if colored_nylon else m.node('SubstrateShadingModels', shading_model_override=shading)
        m._pbr_shader = shader
        m._pbr_slab_channels = {} if colored_nylon else None
        blend_mode = {'opaque': u.BlendMode.BLEND_OPAQUE, 'masked': u.BlendMode.BLEND_MASKED,
                      'translucent': u.BlendMode.BLEND_TRANSLUCENT}[blend]
        if colored_nylon:
            blend_mode = u.BlendMode.BLEND_TRANSLUCENT_COLORED_TRANSMITTANCE
        material.set_editor_property('blend_mode', blend_mode)
        material.set_editor_property('two_sided', side)
        material.set_editor_property('shading_model', u.MaterialShadingModel.MSM_DEFAULT_LIT)
        if rain:
            material.set_editor_property('tangent_space_normal', False)
        if blend == 'translucent':
            material.set_editor_property('translucency_lighting_mode', u.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
            if kind == 'glass':
                material.set_editor_property('refraction_method', u.RefractionMode.RM_INDEX_OF_REFRACTION)
        base = _sample(m, 'base_color')
        uv = m.node('TextureCoordinate', coordinate_index=0)
        knit = None
        stretch = None
        if fine:
            from .ue_character_nylon import fine_knit, strain
            knit = fine_knit(m, uv, recipe=recipe)
            stretch = strain(m)
        elif (y3 and recipe >= 3) or toe:
            from .ue_character_nylon import sample
            knit = sample(m, uv, interlock=interlock, ribbed=toe)
        # Iris parallax is gated by an explicitly supplied iris mask.
        if kind == 'iris':
            iris = _channel(m, _sample(m, 'iris_mask', data=True), 'iris_mask')
            camera = m.node('CameraVectorWS')
            tangent = m.node('Transform', transform_source_type=u.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_WORLD,
                             transform_type=u.MaterialVectorCoordTransform.TRANSFORM_TANGENT)
            m.connect(camera, tangent, 'Input')
            xy = m.node('ComponentMask', r=True, g=True)
            m.connect(tangent, xy, 'Input')
            offset = m.op('Multiply', xy, m.op('Multiply', iris, m.scalar('IrisDepth', 0)))
            m.connect(m.op('Subtract', uv, offset), base, 'Coordinates')
        color = m.op('Multiply', (base[0], 'RGB'), _vector(m, 'BaseColorTint', [1, 1, 1, 1]))
        eye_emission_color = color
        opacity = m.op('Multiply', (base[0], 'A'), m.scalar('Opacity', 1))
        separate = _channel(m, _sample(m, 'opacity', data=True), 'opacity')
        opacity = m.op('Multiply', opacity, _lerp(m, m.constant(1), separate, m.scalar('Use_opacity', 0)))
        if kind == 'hosiery' and blend == 'translucent' and not toe:
            opacity = _hosiery_opacity(m, opacity, uv, y3=y3, knit=knit[0] if knit is not None else None,
                                       interlock=interlock, strain=stretch)
        if alpha_graph_version:
            # Coverage belongs to the final material output. Keep it wired even
            # for Opaque parents so an instance's Masked override can use it.
            _property(m, opacity, 'MP_OPACITY_MASK')
            if blend == 'translucent':
                _property(m, opacity, 'MP_OPACITY')
        else:
            _property(m, opacity, 'MP_OPACITY_MASK' if blend == 'masked' else 'MP_OPACITY')
        if white:
            _property(m, m.constant([1, 1, 1]), 'MP_BASE_COLOR')
            _property(m, m.constant(.8), 'MP_ROUGHNESS')
        else:
            smooth_dry = kind == 'skin' and surface == W5_DRY and recipe >= 4
            detail_names = detail_map_names(kind)
            wet = kind in ('skin', 'face') and not warm_skin
            wet_alpha = wet_control = wet_normal = wet_rotation = None
            if wet:
                wet_control = m.op('Multiply', m.scalar('WetEnabled', 0), m.scalar('WetAmount', 1.))
                wet_rotation = m.op('Multiply', m.scalar('WetRotation', 0), m.constant(1/360))
                wet_uv = _rotate_xy(m, m.op('Multiply', uv, m.scalar('WetTiling', 8)), wet_rotation)
                water = _sample(m, 'wet_mask', data=True, coordinates=wet_uv, builtin='wet_mask.png')
                mask = (water[0], 'R')
                # A thin film is subtle; individual drops and trails stay smooth.
                wet_alpha = m.op('Multiply', wet_control,
                    m.op('Add', m.constant(.5), m.op('Multiply', mask, m.constant(.5))))
                wet_normal = _sample(m, 'wet_normal', normal=True, coordinates=wet_uv, builtin='wet_normal.png')
            # MatCap samples the view-space final normal; it remains optional.
            view = m.node('Transform', transform_source_type=u.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_WORLD,
                          transform_type=u.MaterialVectorCoordTransform.TRANSFORM_VIEW)
            m.connect(m.node('PixelNormalWS'), view, 'Input')
            xy = m.node('ComponentMask', r=True, g=True)
            m.connect(view, xy, 'Input')
            cap_uv = m.op('Add', m.op('Multiply', xy, m.constant([.5, -.5])), m.constant([.5, .5]))
            cap = _sample(m, 'sphere', coordinates=cap_uv)
            strength = m.op('Multiply', m.scalar('UseMatCap', 0), m.scalar('MatCapStrength', 1))
            multiplied = m.op('Multiply', color, _lerp(m, m.constant([1, 1, 1]), (cap[0], 'RGB'), strength))
            added = m.op('Add', color, m.op('Multiply', (cap[0], 'RGB'), strength))
            color = _lerp(m, multiplied, added, m.scalar('MatCapAdd', 0))
            if warm_skin:
                color = _lerp(m, color, _vector(m, 'FlushTint', [.386429, .109462, .168269, 1]),
                              _warm_mask(m, 'skin_flush_mask', 'FlushMask'))
                if smooth_dry:
                    # Sample the mip-filtered skin field in UV space. Large procedural
                    # roughness changes show through sheer fabrics in grazing light.
                    detail_uv = m.op('Multiply', uv, m.scalar('DetailTiling', 45))
                    micro = _sample(m, 'detail_roughness', data=True, coordinates=detail_uv,
                                    builtin=detail_names['detail_roughness'])
                    dry_noise = (micro[0], 'R')
                else:
                    dry_noise = _warm_noise(m, uv, 166, 166)
                if rain:
                    from .ue_character_rain import field
                    water_f0 = m.op('Multiply', m.constant(((1.333-1)/(1.333+1))**2),
                                    m.scalar('WetReflection', 1.24))
                    film, drops, rain_glint = field(m, _warm_mask(m, 'skin_film_mask', 'FilmMask'), water_f0)
                    tint = _lerp(m, m.constant(.95), m.constant(.71), drops)
                    color = m.op('Multiply', color, _lerp(m, m.constant(1), tint, film[2]))
                    # Toon highlight shapes live in lit color and disappear in shadow.
                    color = _lerp(m, color, m.constant([.92, .96, 1.]), rain_glint)
                else:
                    film = _warm_film(m, uv, pbr.get('surface_recipe_version', 1))
            elif kind in ('skin', 'face'):
                # A gentle chromatic tint preserves painted facial details and
                # luminance variation. It adds no emission or extra scattering.
                rosy = m.op('Multiply', color, _vector(m, 'SkinRosyTint',
                    [1.04, .25, .5, 1] if refined_skin else [1.04, .82, .96, 1]))
                color = _lerp(m, color, rosy, m.scalar('SkinRosiness', .35 if defaults_version >= 6 else .3))
            if wet:
                color = m.op('Multiply', color, _lerp(m, m.constant(1), m.constant(.98), wet_alpha))
            if fine:
                # Keep printed patterns, authored colour differences and alpha.
                # The reference swatch is measured only on this material's UVs.
                dye = _vector(m, 'HosieryDye', [.022, .021, .024, 1.])
                swatch = _vector(m, 'HosieryGround', [.022, .021, .024, 1.])
                residual = m.op('Subtract', color, swatch)
                target = m.op('Saturate', m.op('Add', dye, residual))
                color = _lerp(m, color, target, m.scalar('HosieryDyeAmount', 0.))
                if not colored_nylon:
                    weight = m.op('Saturate', m.scalar('HosieryThickness', 1.))
                    knit = tuple(m.op('Multiply', v, weight) for v in knit)
                    cover = _hosiery_opacity(m, m.constant(1), uv, knit=knit[0], strain=stretch)
                    edge = m.op('Subtract', cover, m.scalar('HosieryCoverage', .5))
                    direction = _lerp(m, m.constant(-.42), m.constant(.28), m.scalar('HosieryWhite', 0.))
                    color = m.op('Multiply', color, m.op('Add', m.constant(1.),
                                 m.op('Multiply', weight, m.op('Multiply', edge, direction))))
                grain = m.op('Multiply', knit[0], m.constant(.15))
                color = m.op('Saturate', m.op('Multiply', color, m.op('Add', m.constant(1.), grain)))
            elif toe:
                color = m.op('Multiply', color, m.op('Add', m.constant(1.),
                             m.op('Multiply', knit[0], m.constant(1.15))))
            elif knit is not None:
                # Light scattered from the yarn surface supplements the specular
                # lobe. The open parts still show the dyed skin transmission.
                fiber = m.op('Max', knit[0], m.constant(0.))
                tint = [.094, .094, .092] if interlock else [.145, .143, .139]
                color = m.op('Add', color, m.op('Multiply', fiber, m.constant(tint)))
            _property(m, color, 'MP_BASE_COLOR')
            for semantic, parameter, default, output in (
                ('roughness', 'Roughness', .55, 'MP_ROUGHNESS'),
                ('metallic', 'Metallic', 0, 'MP_METALLIC'),
                ('ao', 'AO', 1, 'MP_AMBIENT_OCCLUSION')):
                sample = _channel(m, _sample(m, semantic, data=True), semantic)
                value = _lerp(m, m.scalar(parameter, default), sample, m.scalar('Use_'+semantic, 0))
                if semantic == 'roughness':
                    if warm_skin:
                        amount = m.constant(.023 if smooth_dry else .125)
                        if smooth_dry:
                            amount = m.op('Multiply', amount, m.op('Divide', m.scalar('DetailStrength', .038),
                                                                   m.constant(.038)))
                        variation = m.op('Multiply', m.op('Subtract', dry_noise, m.constant(.5)), amount)
                        value = m.op('Saturate', m.op('Add', value, variation))
                        if blendable_wet:
                            # Blendable packs one effective surface. Keep the authored film's
                            # local roughness contrast when two independent lobes cannot fit.
                            value = _lerp(m, value, film[1], film[2])
                    elif surface == 'real_metal':
                        # Satin-finished hardware. The tangent-aligned fine scratches
                        # and rolled finish converge to mean roughness in the distance.
                        grain = m.custom_expression('Brushed finish', '''
float2 p = UV*Tiling;
float x = 11.*p.x + .08*sin(.46*p.y);
float keep = 1.-smoothstep(.22,.75,fwidth(x));
float2 key = floor(x)+float2(0.,1.);
float2 noise = frac((key*.1031)*frac(key*.11369+19.19)*197.53);
float scratch = lerp(noise.x, noise.y, smoothstep(.15,.85,frac(x)))-.5;
float matte = sin(41.9*p.x+13.13*p.y)*sin(25.6*p.y-11.73*p.x);
return .53*scratch*keep+.105*matte*(1.-smoothstep(.08,.22,length(fwidth(p))));
''', (('UV',uv), ('Tiling',m.scalar('DetailTiling',67.))), u.CustomMaterialOutputType.CMOT_FLOAT1)
                        amount = m.scalar('FabricRoughnessVariation',.095)
                        value = m.op('Saturate', m.op('Add', value, m.op('Multiply',grain,amount)))
                    elif 'detail_roughness' in detail_names:
                        detail_uv = m.op('Multiply', uv, m.scalar('DetailTiling', 45))
                        grain = _sample(m, 'detail_roughness', data=True, coordinates=detail_uv,
                                        builtin=detail_names['detail_roughness'])
                        amount = m.scalar('FabricRoughnessVariation', .22) if real or kind in ('cloth', 'satin') or knit is not None or y3 else m.constant(.12)
                        variation = m.op('Multiply', m.op('Subtract', (grain[0], 'R'), m.constant(.5)), amount)
                        value = m.op('Saturate', m.op('Add', value, variation))
                    if wet:
                        value = _lerp(m, value, m.scalar('WetRoughness', .04), wet_alpha)
                    if fine and not colored_nylon:
                        width = m.scalar('HosierySheenWidth', .245)
                        value = _lerp(m, value, width, m.op('Multiply', weight, m.constant(.4)))
                    if knit is not None:
                        value = m.op('Saturate', m.op('Subtract', value, m.op('Multiply', knit[0], m.constant(.16))))
                _property(m, value, output)
            specular = m.scalar('Specular', .4)
            if warm_skin:
                # Principled IOR Level 0.5 gives dielectric F0 at the source IOR.
                specular = m.op('Multiply', specular, m.constant(2*((1.44-1)/(1.44+1))**2/.08))
                if blendable_wet:
                    specular = _lerp(m, specular, m.op('Multiply', film[3], m.constant(1/.08)), film[2])
            elif wet:
                # UE's water dielectric F0 is approximately 0.02 (Specular .255).
                specular = _lerp(m, specular, m.constant(.255), wet_alpha)
            if fine:
                modulation = m.op('Add', m.op('Multiply', knit[0], m.constant(2.4)),
                                  m.op('Multiply', knit[2], m.constant(1.9)))
                modulation = m.op('Multiply', modulation, m.scalar('HosieryFiberReflection', .46))
                specular = m.op('Saturate', m.op('Multiply', m.op('Multiply', specular,
                    m.scalar('HosierySheen', 1.)), m.op('Add', m.constant(1.), modulation)))
            elif knit is not None and not toe:
                modulation = 4.25 if interlock else .30 if toe else 3.05
                fiber_reflection = m.op('Max', m.constant(.20 if interlock else .28),
                                       m.op('Add', m.constant(1), m.op('Multiply', knit[0], m.constant(modulation))))
                if interlock:
                    fiber_reflection = m.op('Add', fiber_reflection, m.op('Multiply', knit[2], m.constant(2.8)))
                specular = m.op('Saturate', m.op('Multiply', specular, fiber_reflection))
            _property(m, specular, 'MP_SPECULAR')
            normal = _sample(m, 'normal', normal=True)
            detail_uv = m.op('Multiply', uv, m.scalar('DetailTiling', 45))
            detail = _sample(m, 'detail_normal', normal=True, coordinates=detail_uv,
                             builtin=detail_names['detail_normal'])
            # Add small XY perturbations, then normalize; never add two normal Zs.
            perturb = m.op('Multiply', m.op('Subtract', (detail[0], 'RGB'), m.constant([0, 0, 1])),
                           m.scalar('DetailStrength', .05))
            final_normal = m.op('Add', (normal[0], 'RGB'), perturb)
            if knit is not None:
                final_normal = m.op('Add', final_normal, m.op('Multiply', knit[1], m.constant(.165 if fine else .31)))
            if wet:
                xy = m.node('ComponentMask', r=True, g=True)
                m.connect((wet_normal[0], 'RGB'), xy, 'Input')
                rotated = _rotate_xy(m, xy, m.op('Multiply', wet_rotation, m.constant(-1)))
                xyz = m.node('AppendVector')
                m.connect(rotated, xyz, 'A'); m.connect((wet_normal[0], 'B'), xyz, 'B')
                water_perturb = m.op('Multiply', m.op('Subtract', xyz, m.constant([0, 0, 1])),
                    m.op('Multiply', wet_control, m.scalar('WetNormalStrength', 1.)))
                final_normal = m.op('Add', final_normal, water_perturb)
            if warm_skin:
                if rain and recipe >= 2 and not smooth_dry:
                    # At the reference strength, preserve the original dry microsurface.
                    strength = W5_DRY_DEFAULTS['DetailStrength']
                    relief = m.op('Divide', m.scalar('DetailStrength', strength), m.constant(strength))
                    dry_noise = m.op('Multiply', dry_noise, relief)
                if smooth_dry:
                    dry_normal = m.op('Normalize', m.op('Add', (normal[0], 'RGB'),
                                                       m.op('Multiply', perturb, m.constant(.38))))
                else:
                    dry_normal = _warm_normal(m, (normal[0], 'RGB'), dry_noise, .008)
                if rain:
                    from .ue_character_rain import coat_normal
                    world_normal = m.node('Transform', transform_source_type=u.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_TANGENT,
                                          transform_type=u.MaterialVectorCoordTransform.TRANSFORM_WORLD)
                    m.connect(dry_normal, world_normal, 'Input')
                    dry_normal = m.op('Normalize', world_normal)
                    water_normal = coat_normal(m, dry_normal, film[0])
                else:
                    water_normal = _warm_normal(m, (normal[0], 'RGB'), film[0], .018)
                final_normal = _lerp(m, dry_normal, water_normal, film[2]) if blendable_wet else dry_normal
            _property(m, m.op('Normalize', final_normal), 'MP_NORMAL')
            emission = _sample(m, 'emission')
            emission_color = (emission[0], 'RGB')
            if kind in ('iris', 'sclera', 'eye_highlight'):
                # Retain the painted iris, pupil and highlight contrast. Explicit
                # emission maps still take priority over this subtle colour fill.
                emission_color = _lerp(m, eye_emission_color, emission_color, m.scalar('Use_emission', 0))
            mask = _channel(m, _sample(m, 'emission_mask', data=True), 'emission_mask')
            mask = _lerp(m, m.constant(1), mask, m.scalar('Use_emission_mask', 0))
            emissive = m.op('Multiply', emission_color, _vector(m, 'EmissiveColor', [1, 1, 1, 1]))
            emissive = m.op('Multiply', emissive, m.op('Multiply', mask,
                m.scalar('EmissiveStrength', DEFAULTS.get(kind, {}).get('EmissiveStrength', 0))))
            if interlock:
                emissive = m.op('Add', emissive, m.op('Multiply', knit[2], m.constant([.014, .015, .017])))
            _property(m, m.op('Multiply', emissive, opacity), 'MP_EMISSIVE_COLOR')
            if kind in ('face', 'skin') and blend != 'translucent':
                material.set_editor_property('shading_model', u.MaterialShadingModel.MSM_SUBSURFACE_PROFILE)
                material.set_editor_property('subsurface_profile', _profile(m, kind, pbr.get('skin_scattering', 'legacy_v8'),
                                                                             warm_scale=.38 if warm_skin else None))
                _property(m, _face_scattering(m) if kind == 'face' and not warm_skin else m.scalar('SSSStrength', .4), 'MP_OPACITY')
                _property(m, _vector(m, 'SubsurfaceTint', [1, .42, .28, 1]), 'MP_SUBSURFACE_COLOR')
            if kind in ('iris', 'sclera', 'eye_highlight', 'plastic', 'glass', 'teeth') and blend != 'translucent':
                material.set_editor_property('shading_model', u.MaterialShadingModel.MSM_CLEAR_COAT)
                _property(m, m.scalar('ClearCoat', 1), 'MP_CUSTOM_DATA0')
                _property(m, m.scalar('CoatRoughness', .08), 'MP_CUSTOM_DATA1')
            if kind == 'cloth':
                material.set_editor_property('shading_model', u.MaterialShadingModel.MSM_CLOTH)
                # Black dyed fabric still has a dielectric fiber sheen. Its
                # tint is adjustable independently of the dark base texture.
                fiber = _lerp(m, color, m.constant([1, 1, 1]), m.scalar('FuzzBrightness', .08))
                _property(m, m.op('Multiply', fiber, m.constant(.35)), 'MP_SUBSURFACE_COLOR')
                _property(m, m.scalar('Fuzz', .7), 'MP_CUSTOM_DATA0')
            if kind in ('satin', 'hosiery'):
                _property(m, m.scalar('Anisotropy', .5), 'MP_ANISOTROPY')
                angle = m.op('Multiply', m.scalar('FabricDirection', 90), m.constant(1/360))
                cosine, sine = m.node('Cosine'), m.node('Sine')
                m.connect(angle, cosine, 'Input'); m.connect(angle, sine, 'Input')
                pair, tangent = m.node('AppendVector'), m.node('AppendVector')
                m.connect(cosine, pair, 'A'); m.connect(sine, pair, 'B')
                m.connect(pair, tangent, 'A'); m.connect(m.constant(0), tangent, 'B')
                _property(m, tangent, 'MP_TANGENT')
            if kind == 'hair':
                _property(m, m.scalar('Anisotropy', .7), 'MP_ANISOTROPY')
                angle = m.op('Multiply', m.scalar('HairDirection', 90), m.constant(1/360))
                cosine, sine = m.node('Cosine'), m.node('Sine')
                m.connect(angle, cosine, 'Input'); m.connect(angle, sine, 'Input')
                pair = m.node('AppendVector')
                m.connect(cosine, pair, 'A'); m.connect(sine, pair, 'B')
                tangent = m.node('AppendVector')
                m.connect(pair, tangent, 'A'); m.connect(m.constant(0), tangent, 'B')
                flow = _sample(m, 'direction', data=True)
                decoded = m.op('Subtract', m.op('Multiply', (flow[0], 'RGB'), m.constant(2)), m.constant([1, 1, 1]))
                # A flow map's neutral rotation is 90 degrees, matching the V-axis fallback.
                flow_angle = m.op('Subtract', angle, m.constant(.25))
                fc, fs = m.node('Cosine'), m.node('Sine')
                m.connect(flow_angle, fc, 'Input'); m.connect(flow_angle, fs, 'Input')
                x = m.op('DotProduct', decoded, m.constant([1, 0, 0]))
                y = m.op('DotProduct', decoded, m.constant([0, 1, 0]))
                rotated = m.node('AppendVector')
                m.connect(m.op('Subtract', m.op('Multiply', x, fc), m.op('Multiply', y, fs)), rotated, 'A')
                m.connect(m.op('Add', m.op('Multiply', x, fs), m.op('Multiply', y, fc)), rotated, 'B')
                rotated3 = m.node('AppendVector')
                m.connect(rotated, rotated3, 'A'); m.connect(m.constant(0), rotated3, 'B')
                tangent = m.op('Normalize', _lerp(m, tangent, rotated3, m.scalar('Use_direction', 0)))
                _property(m, tangent, 'MP_TANGENT')
        if shader is not None:
            shader[0].set_editor_property('shading_model_override', material.get_editor_property('shading_model'))
            if kind in ('face', 'skin') and blend != 'translucent':
                shader[0].set_editor_property('subsurface_profile', material.get_editor_property('subsurface_profile'))
        front = shader
        if colored_nylon:
            front = _y3_slab(m, m._pbr_slab_channels, recipe, fine=fine)
        elif warm_skin and not blendable_wet:
            front = _water_layer(m, shader, water_normal, *film[1:], opacity if blend == 'translucent' else None)
        if not m.lib.connect_material_property(front[0], front[1], u.MaterialProperty.MP_FRONT_MATERIAL):
            raise RuntimeError('角色PBR Substrate输出连接失败')
        for usage in (u.MaterialUsage.MATUSAGE_SKELETAL_MESH, u.MaterialUsage.MATUSAGE_MORPH_TARGETS):
            m.lib.set_material_usage(material, usage)
        # Usage changes can compile the graph. Connect refraction afterwards so
        # UE 5.8 never reads a new root pin against the preceding expression cache.
        if kind == 'glass' and blend == 'translucent':
            _property(m, m.scalar('IOR', 1.45), 'MP_REFRACTION')
        if fine:
            from .ue_character_nylon import describe
            describe(m)
        errors = m.lib.recompile_material(material)
        if errors:
            raise RuntimeError('PBR母材质编译失败: ' + str(errors))
        m.lib.layout_material_expressions(material)
        for tag, value in {'PBRVersion': str(classification_version), 'ShadingAlgorithmVersion': str(shading_version),
                           'PBRDefaultsVersion': str(defaults_version),
                           'AlphaGraphVersion': str(alpha_graph_version),
                           'MaterialRoute': 'character_pbr', 'BuildState': 'complete'}.items():
            u.EditorAssetLibrary.set_metadata_tag(material, 'MMDBridge.'+tag, value)
        if not u.EditorAssetLibrary.save_loaded_asset(material):
            raise RuntimeError('PBR母材质保存失败')
        m.protect_asset(material)
        return material
    finally:
        m._pbr_shader = previous_shader
        m._share_fabric_samplers = False
        m._pbr_slab_channels = previous_channels
        m.material = previous


def build(m, record):
    pbr = record.get('character_material', {}).get('pbr')
    if not pbr:
        raise ValueError('角色缺少PBR准备数据，请重新生成角色')
    white = pbr.get('status') == 'white'
    try:
        parent = master(m, record, white)
        return instance(m, record, parent, white)
    except Exception as exc:
        # Ownership conflicts protect user assets and must never be swallowed.
        if any(word in str(exc) for word in ('归属', '覆盖', '用户', '未登记', '冲突')):
            raise
        pbr.setdefault('issues', []).append(str(exc))
        pbr['status'] = 'white'
        return instance(m, record, master(m, record, True), True)


def instance(m, record, parent, white=False):
    pbr = record['character_material']['pbr']
    binding = signature(record)
    result = m.create('MI_'+record.get('asset_name', record['id']), u.MaterialInstanceConstant,
                      u.MaterialInstanceConstantFactoryNew(), record=record)
    m.lib.set_material_instance_parent(result, parent)
    if not white and pbr['type'] in ('skin', 'face') and _record_versions(pbr)[1] >= 11 and pbr.get('alpha_mode') != 'translucent':
        warm_wet = pbr.get('surface_preset') in WARM_SKIN_PRESETS
        profile = _profile(m, pbr['type'], pbr.get('skin_scattering', 'legacy_v8'),
            highlight=None if warm_wet else skin_highlight_profile(pbr['params']),
            warm_scale=pbr['params']['SSSScaleCm'] if warm_wet else None,
            material_id=(pbr.get('model_sha256'), record['pmx_index'], record['id']))
        result.set_editor_property('override_subsurface_profile', True)
        result.set_editor_property('subsurface_profile', profile)
        u.EditorAssetLibrary.set_metadata_tag(result, 'MMDBridge.SkinHighlightProfile', profile.get_path_name())
    elif u.EditorAssetLibrary.get_metadata_tag(result, 'MMDBridge.SkinHighlightProfile'):
        result.set_editor_property('override_subsurface_profile', False)
        result.set_editor_property('subsurface_profile', None)
        u.EditorAssetLibrary.set_metadata_tag(result, 'MMDBridge.SkinHighlightProfile', '')
    scalar_names = {str(n) for n in m.lib.get_scalar_parameter_names(parent)}
    texture_names = {str(n) for n in m.lib.get_texture_parameter_names(parent)}
    def scalar(name, value):
        if name in scalar_names:
            m.lib.set_material_instance_scalar_parameter_value(result, name, float(value))
    params = dict(pbr.get('params', {}))
    if white:
        params['EmissiveStrength'] = 0.
    for name, value in params.items():
        scalar(name, value)
    for semantic, spec in record.get('textures', {}).items():
        parameter = semantic+'_Tex'
        if parameter not in texture_names:
            continue
        if white and semantic not in ('base_color', 'opacity'):
            continue
        normal = semantic in ('normal', 'detail_normal', 'wet_normal')
        data = semantic not in ('base_color', 'sphere', 'emission') and not normal
        try:
            texture = m.texture(spec, normal=normal, data=data)
        except Exception:
            if white:
                continue
            raise
        m.lib.set_material_instance_texture_parameter_value(result, parameter, texture)
        scalar('Use_'+semantic, 1.)
        binding_info = pbr.get('textures', {}).get(semantic, {})
        channel = binding_info.get('channel', 'r')
        scalar(semantic+'_UseAlpha', channel == 'a')
        scalar(semantic+'_Invert', binding_info.get('invert', False))
        if channel in ('r', 'g', 'b'):
            m.lib.set_material_instance_vector_parameter_value(result, semantic+'_Channel',
                u.LinearColor(float(channel == 'r'), float(channel == 'g'), float(channel == 'b'), 0))
    m.lib.set_material_instance_vector_parameter_value(result, 'BaseColorTint',
                                                       u.LinearColor(*base_color_tint(record, white=white), 1.))
    if not white and pbr.get('surface_preset') == NYLON:
        dye = pbr.get('hosiery_color', 'source')
        light = dye == 'white'
        scalar('HosieryWhite', light)
        scalar('HosieryDyeAmount', dye in ('white','black') and (not pbr.get('printed_hosiery') or pbr.get('manual_dye')))
        ground = pbr.get('hosiery_ground', base_color_tint(record))
        target = (.75,.735,.70) if light else (.022,.021,.025)
        for key, rgb in (('HosieryGround', ground), ('HosieryDye', target)):
            m.lib.set_material_instance_vector_parameter_value(result, key, u.LinearColor(*rgb, 1.))
    matcap = pbr.get('matcap', {})
    scalar('UseMatCap', not white and matcap.get('enabled', False))
    scalar('MatCapAdd', matcap.get('mode') == 2)
    # Explicitly reset unused maps on rebuilding an existing instance.
    for semantic in ('opacity', 'roughness', 'metallic', 'ao', 'direction', 'emission', 'emission_mask', 'sss_mask',
                     'skin_flush_mask', 'skin_film_mask'):
        scalar('Use_'+semantic, semantic in pbr.get('textures', {}))
    scalar('GeneratedSSSMask', pbr.get('textures', {}).get('sss_mask', {}).get('kind') == 'generated')
    enable_character_usage(result)
    m.lib.update_material_instance(result)
    for tag, value in {'PBRBinding': binding, 'MaterialRoute': 'character_pbr',
                       'SourceMaterial': record['id'], 'BuildState': 'complete',
                       'PBRRecord': json.dumps(record, ensure_ascii=False),
                       'PBRRoot': m.root}.items():
        u.EditorAssetLibrary.set_metadata_tag(result, 'MMDBridge.'+tag, value)
    u.EditorAssetLibrary.save_loaded_asset(result)
    m.protect_asset(result)
    m.assets[record['id']] = result.get_path_name()
    m.report.setdefault('material_routes', {})[record['id']] = {
        'route': 'character_pbr', 'type': pbr['type'], 'parent': parent.get_path_name(),
        'alpha_mode': pbr.get('alpha_mode'), 'matcap': matcap, 'binding_hash': binding, 'white': white}
    if pbr.get('surface_preset'):
        m.report['material_routes'][record['id']]['surface_preset'] = pbr['surface_preset']
    if pbr.get('missing_effects'):
        m.report.setdefault('needs_review_materials', []).append({'material_id': record['id'],
            'name': record['name'], 'missing_effects': pbr['missing_effects'],
            'reasons': pbr.get('issues', []), 'base_color_preserved': not white})
    elif (pbr.get('surface_preset') or pbr.get('realistic_analysis')) and pbr.get('status') == 'needs_review':
        m.report.setdefault('needs_review_materials', []).append({'material_id': record['id'],
            'name': record['name'], 'reasons': pbr.get('issues', []), 'base_color_preserved': not white})
    if white:
        record['material_error'] = '; '.join(pbr.get('issues', ['PBR转换失败']))
        m.report.setdefault('failures', []).append({'material_id': record['id'], 'error': record['material_error']})
        m.report.setdefault('white_materials', []).append({'material_id': record['id'], 'name': record['name'], 'reasons': pbr.get('issues', [])})
    return result


def reuse(m, record, instance):
    if not instance or u.EditorAssetLibrary.get_metadata_tag(instance, 'MMDBridge.PBRBinding') != signature(record):
        return False
    m.verify_asset(instance)
    m.verify_asset(instance.get_editor_property('parent'))
    verify_skin_profile(m, instance)
    m.assets[record['id']] = instance.get_path_name()
    pbr = record['character_material']['pbr']
    m.report.setdefault('material_routes',{})[record['id']]={
        'route':'character_pbr','type':pbr['type'],'parent':instance.get_editor_property('parent').get_path_name(),
        'alpha_mode':pbr.get('alpha_mode'),'binding_hash':signature(record),'reused':True}
    if pbr.get('surface_preset'):
        m.report['material_routes'][record['id']]['surface_preset'] = pbr['surface_preset']
    if pbr.get('missing_effects') or ((pbr.get('surface_preset') or pbr.get('realistic_analysis')) and pbr.get('status') == 'needs_review'):
        items = m.report.setdefault('needs_review_materials', [])
        if not any(item['material_id'] == record['id'] for item in items):
            items.append({'material_id': record['id'], 'name': record['name'],
                          'missing_effects': pbr.get('missing_effects', []), 'reasons': pbr.get('issues', []),
                          'base_color_preserved': pbr.get('status') != 'white'})
    return True


def verify_skin_profile(m, instance):
    expected = u.EditorAssetLibrary.get_metadata_tag(instance, 'MMDBridge.SkinHighlightProfile')
    if not expected:
        return
    profile = instance.get_editor_property('subsurface_profile')
    if not instance.get_editor_property('override_subsurface_profile') or not profile or profile.get_path_name() != expected:
        raise RuntimeError('保留用户修改的皮肤高光配置，请使用新的材质修订')
    m.verify_asset(profile)
