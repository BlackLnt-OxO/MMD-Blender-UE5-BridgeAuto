"""Pure input checks and snapshots shared by the desktop routes."""
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from .orchestration import module_settings, enabled


def validate_fields(data):
    if not isinstance(data, dict):
        raise ValueError('配置应为 JSON 对象')
    for key in ('character_pbr_options','character_material_overrides','character_geometry_overrides',
                'character_custom_materials'):
        if key in data and not isinstance(data[key],dict):
            raise ValueError(f'{key} 配置格式错误')
    from .character_custom_materials import validate as validate_custom
    from . import realistic
    realistic.validate(data.get('character_realistic',{}))
    from .character_pbr import validate_settings as validate_pbr
    from .character_geometry_roles import validate_overrides
    try:
        validate_custom(data.get('character_custom_materials',{}))
        validate_pbr(data.get('character_pbr_options',{}), data.get('character_material_overrides',{}))
        validate_overrides(data.get('character_geometry_overrides',{}))
    except (TypeError,KeyError,AttributeError,OverflowError) as exc:
        raise ValueError('配置中的角色材质或几何选项格式无效') from exc
    if data.get('character_geometry_candidate_scope','') not in ('','none','local','all'):
        raise ValueError('角色几何候选范围无效')
    for key in ('model','motion','lipsync','scene','camera','project','character_geometry_candidate_scope'):
        if key in data and not isinstance(data[key],str):
            raise ValueError(f'{key} 路径或选项格式错误')
    for key in ('paths','values'):
        if key in data and (not isinstance(data[key],dict) or not all(isinstance(v,str) for v in data[key].values())):
            raise ValueError(f'{key} 文件位置记录无效')
    if 'character_skin_color_version' in data and (type(data['character_skin_color_version']) is not int or
            data['character_skin_color_version'] not in (0,1)):
        raise ValueError('角色皮肤色彩版本无效')
    if 'multi_character_mode' in data and not isinstance(data['multi_character_mode'],bool):
        raise ValueError('多角色开关无效')
    if 'camera_offset_xyz' in data:
        values = data['camera_offset_xyz']
        if not isinstance(values,(tuple,list)) or len(values)!=3 or not all(
                type(v) in (int,float) and math.isfinite(v) for v in values):
            raise ValueError('镜头偏移需要三个有效数字')
    rows = data.get('additional_characters', [])
    if not isinstance(rows,list) or not all(isinstance(r,dict) for r in rows):
        raise ValueError('附加角色列表无效')
    for row in [data,*rows]:
        paths = row.get('supplementary_motions',[])
        if not isinstance(paths,list) or not all(isinstance(p,str) for p in paths):
            raise ValueError('补充动作列表无效')
        if not all(isinstance(row.get(k,''),str) for k in ('model','motion','lipsync')):
            raise ValueError('角色路径无效')


def preflight(settings):
    """Each input owns its diagnostics. No job or output files are created."""
    if enabled(settings):
        checks = list(module_settings(settings))
    else:
        checks = [('全部输入', settings)]
    if not checks:
        raise ValueError('请先选择角色、场景或镜头')
    result = []
    for name, cfg in checks:
        label = {'scene':'场景','camera':'镜头'}.get(name, name)
        if name.startswith('character_'):
            label = '角色 '+str(int(name.split('_')[1]))
        try:
            info = cfg.validate()
            from .realistic import DEFAULTS, needs_mesh
            if cfg.character_material_profile=='character_pbr' and cfg.model and needs_mesh(asdict(cfg)):
                from .character_pbr import inspect_model
                materials=inspect_model(cfg.model,asdict(cfg))['materials']
                info=dict(info,realistic={
                    'matched':sum(row['pbr'].get('surface_preset') in DEFAULTS for row in materials),
                    'review':[{'slot':row['pmx_index'],'name':row['name'],'reasons':row['pbr']['issues']}
                              for row in materials if row['pbr'].get('realistic_analysis',{}).get('reason')]})
            result.append((label, True, info))
        except (ValueError, OSError, TypeError, KeyError, OverflowError) as exc:
            result.append((label, False, str(exc)))
    return result


def inspect_textures(settings):
    from .character_texture_review import missing_sources
    from .character_pbr import inspect_model
    from .character_custom_materials import uses_custom_editor, inspect_model as custom_model, plan
    cfg = asdict(settings)
    reviews = []
    for model in dict.fromkeys([settings.model]+[row.get('model','') for row in settings.additional_characters]):
        if not model or not Path(model).is_file():
            continue
        try:
            if uses_custom_editor(cfg):
                snapshot = custom_model(model)
                try:
                    for row in snapshot['materials']:
                        plan(cfg,row)
                except ValueError:
                    reviews.append((model,snapshot,None))
            else:
                missing = missing_sources(model,cfg)
                if missing:
                    reviews.append((model,inspect_model(model,cfg),missing))
        except (OSError, ValueError):
            if not enabled(settings):
                raise
            # A failing module must not prevent other modules from exporting.
    return reviews


@dataclass(frozen=True)
class Operation:
    phase: str
    running: bool
    busy: bool
    camera: bool


def operation(*, locked, camera_stage, transition, working, stopping, state):
    camera = camera_stage not in (None,'stopped','failed','complete')
    running = locked or camera
    if stopping:
        phase = '停止中'
    elif transition or (working and not running):
        phase = '检查中'
    elif camera_stage == 'review' or state in ('awaiting_geometry_selection','ue_wait_save','awaiting_export'):
        phase = '等待确认'
    elif state in ('awaiting_ue','awaiting_project','ue_process_unknown','ue_bridge_wait','ue_wait_restart'):
        phase = '等待工程'
    elif running:
        phase = '运行中'
    else:
        phase = {'complete':'成功','failed':'失败','needs_review':'需复核','stopped':'已停止'}.get(state,'空闲')
    return Operation(phase, running, bool(running or working or transition or stopping), camera)


def scene_key(folder):
    def stamp(path):
        try:
            stat = path.stat()
        except FileNotFoundError:
            return (0,0,0)
        return stat.st_size,stat.st_mtime_ns,stat.st_ino
    return folder,stamp(folder/'manifest.json'),stamp(folder/'ue_report.json')


def scene_summary(folder):
    # These fields are only used for display. Mutating operations reload their inputs.
    from .bridge_protocol import optional
    from .material_workflow import white_materials
    scene = optional(folder/'manifest.json').get('scene',{})
    report = optional(folder/'ue_report.json')
    assets = report.get('assets',{})
    ready = bool(scene.get('route') == 'usd_stage' and scene.get('reference_camera'))
    repair = bool(assets.get('level') and white_materials({'scene':scene},report))
    return {k:assets[k] for k in ('level','sequence','render_preset','render_presets','memory_presets')
            if k in assets}, ready, repair


def verify_visual(path):
    from .core import read_json, file_hash
    if path.name == 'ue.png' and (path.parent/'ue_render.json').is_file():
        receipt = read_json(path.parent/'ue_render.json')
        if receipt.get('complete') is False or (receipt.get('image_sha256') and file_hash(path) != receipt['image_sha256']):
            raise ValueError('UE 图片与成功回执不匹配，请等待渲染完成或重新渲染')
    if path.name == 'comparison.png' and (path.parent/'difference.json').is_file():
        hashes = read_json(path.parent/'difference.json').get('image_hashes',{})
        if any(not (path.parent/(key+'.png')).is_file() or file_hash(path.parent/(key+'.png')) != digest
               for key,digest in hashes.items() if key in ('blender','ue')):
            raise ValueError('参考帧已更新，请重新生成对照与差分')
