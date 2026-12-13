"""Blender worker. Run via scripts/blender_entry.py, not desktop Python."""
import math
import traceback
from contextlib import contextmanager
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mmd_tools.compat.action_compat import get_action_fcurves, new_fcurve, assign_action_to_datablock

from .core import Job, SCHEMA, MMD_VERSION, atomic_json, stable_id, desktop_path, validate_fbx, check_stop, Cancelled, file_hash, read_json
from .blender_materials import Materials
from .effective_inputs import read_effective_inputs, resolve_character_inputs
from .blender_fbx_precision import animation_scale_precision

FBX_DEFAULTS = dict(use_selection=True, global_scale=1.0, apply_unit_scale=True,
    apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Y", axis_up="Z",
    use_space_transform=True, bake_space_transform=False, add_leaf_bones=False,
    use_armature_deform_only=False, use_mesh_modifiers=False, mesh_smooth_type="FACE",
    bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
    bake_anim_use_all_actions=False, bake_anim_force_startend_keying=True,
    bake_anim_step=1.0, bake_anim_simplify_factor=0.0, path_mode="RELATIVE")


@contextmanager
def fbx_frame_progress(job, kind):
    if kind != 'animation':
        yield
        return
    scene = bpy.context.scene
    start, end = scene.frame_start, scene.frame_end
    last = [start - 100]
    def sampled(current, *_):
        frame = current.frame_current
        if start <= frame <= end and frame > last[0] and (frame - last[0] >= 100 or frame == end):
            last[0] = frame
            job.status('exporting', f'FBX 动画采样 {frame}/{end}',
                       progress=(frame-start)/max(1,end-start))
    bpy.app.handlers.frame_change_post.append(sampled)
    try:
        yield
    finally:
        if sampled in bpy.app.handlers.frame_change_post:
            bpy.app.handlers.frame_change_post.remove(sampled)


def select(objects):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.hide_set(False)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0] if objects else None


def all_actions():
    return list(bpy.data.actions)


def shift_actions(actions, scale=1.0, offset=0):
    for action in actions:
        for curve in get_action_fcurves(action):
            for key in curve.keyframe_points:
                for point in (key.co, key.handle_left, key.handle_right):
                    point.x = point.x * scale + offset
            curve.update()


def enable_mmd():
    import mmd_tools
    actual=getattr(mmd_tools,'MMD_TOOLS_VERSION','.'.join(map(str,getattr(mmd_tools,'bl_info',{}).get('version',()))))
    if actual!=MMD_VERSION:
        raise RuntimeError(f'当前会话已载入 mmd_tools {actual}，此适配器需要 {MMD_VERSION}；请由桌面工具启动独立 Blender 会话')
    if not hasattr(bpy.types.Object, "mmd_type"):
        import addon_utils
        addon_utils.enable('mmd_tools',default_set=True,persistent=False)
    preferences=bpy.context.preferences.addons.get('mmd_tools')
    if preferences:
        preferences.preferences.shared_toon_folder=str(Path(mmd_tools.__file__).parent/'externals/MikuMikuDance')
    return mmd_tools


def export_options(kind):
    return {**FBX_DEFAULTS, "object_types": {"CAMERA"} if kind == "camera" else {"MESH", "ARMATURE"},
            "bake_anim": kind != "model"}


class Character:
    def __init__(self, job):
        self.job = job
        self.data = job.data
        from .core import model_only_job
        from .character_geometry import geometry_input_settings
        self.model_only = model_only_job(self.data)
        if self.model_only:
            job.verify_inputs()
        self.cfg = geometry_input_settings(self.data["settings"], job.folder, self.data)
        effective_note = ''
        effective = {}
        if not self.model_only:
            _, _, effective_note = resolve_character_inputs(self.data["settings"], job.folder)
            effective = read_effective_inputs(job.folder)
            if "effective_lipsync" in effective:
                self.cfg["lipsync"] = effective["effective_lipsync"]
        self.mode1_fbx = self.cfg.get("character_backend") == "mmdbridge_fbx"
        motion_merge = None
        if self.cfg.get('supplementary_motions'):
            from .motion_inputs import prepare_motion_inputs
            # Reuse exactly the task-local merge used by Mode 1. Legacy FBX
            # imports the same merged source directly, with its own main offset.
            merged, _, motion_merge = prepare_motion_inputs(self.data['settings'], job.folder)
            if not self.mode1_fbx:
                self.cfg.update(motion=merged, lipsync='')
        needs_bake = self.mode1_fbx and not self.model_only
        if needs_bake and not effective:
            raise RuntimeError("MMDBridge 任务缺少有效输入回执，不能直接导入原始 VMD")
        if needs_bake and not Path(self.cfg["model"]).resolve().is_relative_to((job.folder / "input").resolve()):
            raise RuntimeError("MMDBridge 输入模型不是本任务修复后的 PMX")
        if needs_bake and effective.get("expected_bone_count", 0):
            proof_path = job.folder / "mmd_full" / "attempt.json"
            proof = read_json(proof_path) if proof_path.is_file() else {}
            vmd = proof.get("vmd", {})
            baked = Path(self.cfg["motion"]).resolve()
            if (not proof.get("validated") or not baked.is_relative_to((job.folder / "mmd_full" / "vmd").resolve())
                    or Path(vmd.get("path", "")).resolve() != baked
                    or vmd.get("sha256") != file_hash(baked)):
                raise RuntimeError("MMDBridge 全段烘焙回执与 Blender 输入 VMD 不一致")
        elif needs_bake:
            if (effective.get("mmm_skipped_reason") != "zero_physics_bones"
                    or not Path(self.cfg["motion"]).resolve().is_relative_to((job.folder / "input").resolve())):
                raise RuntimeError("MMDBridge 任务缺少物理烘焙或零物理骨回执")
        if needs_bake:
            print(f"MMDBridge 原始模型: {effective['source_model']}\n"
                  f"MMDBridge 原始动作: {effective['source_vmd']}\n"
                  f"MMDBridge 输入模型: {self.cfg['model']}\n"
                  f"MMDBridge 输入动作: {self.cfg['motion']}", flush=True)
        self.effective_note = effective_note
        self.out = Path(self.cfg["character_output_dir"]) if self.cfg.get("character_output_dir") else Path(self.cfg["output_override"]) if self.cfg["output_override"] else (
            Path(bpy.data.filepath).parent if bpy.data.filepath else desktop_path())
        self.out.mkdir(parents=True, exist_ok=True)
        self.prefix = "MMD_" + self.data["asset_id"][:10] + "_" + self.data["id"]
        self.bundle = self.out / (self.prefix + "_Data")
        self.bundle.mkdir(exist_ok=True)
        self.materials = Materials(self.bundle, self.cfg["model"])
        self.manifest = {"schema": SCHEMA, "job_id": self.data["id"], "asset_id": self.data["asset_id"],
            "blender_version": bpy.app.version_string, "mmd_tools_version": MMD_VERSION,
            "units": {"blender_meters": 1.0, "ue_centimeters": 100.0, "fbx_forward": "-Y", "fbx_up": "Z"},
            "fps": self.cfg["fps"], "warnings": [], "files": {}, "bones": [], "morphs": [], "materials": []}
        if self.model_only:
            self.manifest['model_only_version'] = 1
        if motion_merge:
            self.manifest['motion_merge'] = motion_merge
        self.index = 0
        self.kinds = ["model"] if self.model_only else ["model", "animation"]
        if self.cfg["camera"] and not self.mode1_fbx:
            self.kinds.append("camera")
        self.armature = None
        self.meshes = []
        self.camera = None
        self.manual = False
        self.finished = False
        self.last_command = None

    def prepare(self):
        checkpoint = self.job.folder / 'character_checkpoint.json'
        if checkpoint.is_file():
            saved = read_json(checkpoint)
            from .character_geometry import check_geometry_checkpoint
            saved_manifest = read_json(self.job.folder / 'manifest.json')
            from .character_texture_review import check_checkpoint
            from .core import check_character_mode
            check_character_mode(self.data, saved_manifest)
            check_checkpoint(self.data['settings'], saved_manifest)
            check_geometry_checkpoint(saved, self.cfg, saved_manifest.get('character_geometry', {}))
            library = self.job.folder / 'Character.blend'
            if file_hash(library) != saved['sha256']:
                raise ValueError('角色还原点损坏，请新建任务')
            enable_mmd()
            bpy.ops.wm.open_mainfile(filepath=str(library), load_ui=False, use_scripts=False)
            self.armature = bpy.data.objects[saved['armature']]
            self.meshes = [bpy.data.objects[name] for name in saved['meshes']]
            self.camera = bpy.data.objects.get(saved.get('camera', ''))
            self.manifest = saved_manifest
            from .character_profiles import ALPHA_VERSION
            from .blender_character_materials import prepare_alpha
            for record in self.manifest.get('materials', []):
                note = record.get('character_material', {})
                if note.get('profile') and note.get('alpha_mode_version') != ALPHA_VERSION:
                    self.job.status('preparing', '升级材质透明分类: ' + record['name'])
                    prepare_alpha(self, record)
            self.save_manifest()
            self.index = 0
            self.job.status('preparing', '恢复角色采样还原点；已完成的 FBX 将复用')
            return
        from .discovery import blender_supported
        if not blender_supported(bpy.app.version, character=True):
            raise RuntimeError("角色适配器支持 Blender 4.3.x、5.2.x 和 5.3.x，请选择对应版本")
        self.job.status("preparing", "仅导入 PMX，保留骨架和表情" if self.model_only else "正在导入 PMX、动作和口型")
        check_stop(self.job)
        existing_actions=set(all_actions())
        enable_mmd()
        scene = bpy.context.scene
        scene.unit_settings.system = "METRIC"
        scene.unit_settings.scale_length = 1.0
        scene.render.fps, scene.render.fps_base = 30, 1.0
        scene.frame_set(0)
        before = set(bpy.data.objects)
        result = bpy.ops.mmd_tools.import_model(filepath=self.cfg["model"], scale=self.cfg["scale"],
            types={"MESH", "ARMATURE", "MORPHS", "DISPLAY"}, rename_bones=False,
            clean_model=False, remove_doubles=False, save_log=False, log_level="WARNING")
        if "FINISHED" not in result:
            raise RuntimeError("PMX 导入未完成")
        created = set(bpy.data.objects) - before
        root = next(o for o in created if getattr(o, "mmd_type", "") == "ROOT")
        self.armature = next(o for o in created if o.type == "ARMATURE")
        self.meshes = [o for o in created if o.type == "MESH" and o.find_armature() == self.armature]
        if not self.model_only:
            select([root])
            bpy.ops.mmd_tools.import_vmd(filepath=self.cfg["motion"], scale=self.cfg["scale"], margin=0,
                bone_mapper="PMX", create_new_action=True, use_nla=False, update_scene_settings=False,
                save_log=False, log_level="WARNING")
            shift_actions(set(all_actions())-existing_actions, 1.0, self.cfg["motion_offset"] * 30 / self.cfg["fps"])
        if self.cfg["lipsync"]:
            # Isolate new lip actions then merge by channel: replace complete matching curves.
            previous = {}
            for obj in self.meshes:
                keys = obj.data.shape_keys
                if keys:
                    previous[keys] = keys.animation_data.action if keys.animation_data else None
                    if keys.animation_data:
                        keys.animation_data.action = None
            select(self.meshes)
            bpy.ops.mmd_tools.import_vmd(filepath=self.cfg["lipsync"], scale=self.cfg["scale"], margin=0,
                create_new_action=False, update_scene_settings=False, save_log=False, log_level="WARNING")
            for keys, old in previous.items():
                new = keys.animation_data.action if keys.animation_data else None
                if new:
                    shift_actions([new], 1.0, self.cfg["lipsync_offset"] * 30 / self.cfg["fps"])
                    if old:
                        paths = {(f.data_path, f.array_index) for f in get_action_fcurves(new)}
                        for curve in get_action_fcurves(old):
                            if (curve.data_path, curve.array_index) not in paths:
                                dest = new_fcurve(new, curve.data_path, index=curve.array_index, id_type='KEY')
                                dest.keyframe_points.add(len(curve.keyframe_points))
                                for a, b in zip(curve.keyframe_points, dest.keyframe_points):
                                    b.co, b.interpolation = a.co, a.interpolation
                                    b.handle_left, b.handle_right = a.handle_left, a.handle_right
                elif old:
                    assign_action_to_datablock(keys, old)
        if self.cfg["camera"]:
            camera_data = bpy.data.cameras.new("MMD_SourceCamera")
            self.camera = bpy.data.objects.new("MMD_SourceCamera", camera_data)
            scene.collection.objects.link(self.camera)
            select([self.camera])
            before_actions = set(bpy.data.actions)
            bpy.ops.mmd_tools.import_vmd(filepath=self.cfg["camera"], scale=self.cfg["scale"], margin=0,
                update_scene_settings=False, save_log=False, log_level="WARNING")
            shift_actions(set(bpy.data.actions)-before_actions, 1.0, self.cfg["camera_offset"] * 30 / self.cfg["fps"])
        shift_actions(set(all_actions())-existing_actions, self.cfg["fps"] / 30)
        scene.render.fps = self.cfg["fps"]
        scene.render.resolution_x, scene.render.resolution_y = self.cfg["width"], self.cfg["height"]
        maximum = max((v["max_frame"] * self.cfg["fps"] / 30 +
                      self.cfg.get('lipsync_offset' if k.startswith('supplementary_motion_') else k+"_offset", 0)
                      for k, v in self.data["vmds"].items()), default=self.cfg["start"])
        scene.frame_start = self.cfg["start"]
        scene.frame_end = self.cfg["end"] or math.ceil(max(maximum,
            (0 if self.model_only else self.data.get('shared_bake_end', 0)) * self.cfg['fps'] / 30))
        self.manifest["frame_range"] = [scene.frame_start, scene.frame_end]
        self.manifest["resolution"] = [self.cfg["width"], self.cfg["height"]]
        if scene.rigidbody_world:
            scene.rigidbody_world.enabled = False
        source_bones = {b.mmd_bone.name_j for b in self.armature.pose.bones}
        source_morphs = {k.name for o in self.meshes if o.data.shape_keys for k in o.data.shape_keys.key_blocks}
        for role, info in self.data["vmds"].items():
            for kind, available in (("bone", source_bones), ("morph", source_morphs)):
                missing = sorted(set(info["names"].get(kind, [])) - available)
                if missing:
                    self.manifest["warnings"].append(f"{role} 未匹配 {kind}: {', '.join(missing)}")
        for collection in ("bone_morphs", "material_morphs", "uv_morphs", "group_morphs"):
            morphs = getattr(root.mmd_root, collection, [])
            if morphs:
                self.manifest["warnings"].append(f"{collection}: {len(morphs)} 项不作为独立 UE Morph Target 导出")
        # Preserve readable MMD names in metadata; export stable ASCII names through FBX.
        for i, bone in enumerate(list(self.armature.data.bones)):
            original = bone.name
            exported = f"b_{i:04d}_{stable_id(original)[:8]}"
            bone.name = exported
            self.manifest["bones"].append({"original": original, "exported": exported})
        self.armature.name = "MMD_Rig"
        from .character_custom_materials import uses_custom_editor, inspect_model as inspect_custom, model_entry
        custom_sources = None
        source_settings = self.data['settings']
        if self.data.get('custom_material_binding_version') == 1 and uses_custom_editor(source_settings):
            snapshot = inspect_custom(source_settings['model'])
            if model_entry(source_settings.get('character_custom_materials', {}), snapshot['sha256'], source_settings):
                custom_sources = {r['pmx_index']: r for r in snapshot['materials']}
            elif self.data.get('custom_material_binding_version') == 1:
                raise ValueError('请先在角色材质分析中读取 UE 母材质参数并保存映射；未指定的贴图可保持默认')
        for obj in self.meshes:
            if obj.data.shape_keys:
                for i, key in enumerate(list(obj.data.shape_keys.key_blocks)[1:]):
                    old = key.name
                    key.name = "m_" + stable_id(old)
                    self.manifest["morphs"].append({"original": old, "exported": key.name})
            for i, mat in enumerate(obj.data.materials):
                if mat:
                    if custom_sources is not None:
                        from .blender_custom_materials import prepare_record
                        record = prepare_record(source_settings, custom_sources[i], self.bundle)
                        mat.name = record['asset_name']
                        record['slot_name'] = mat.name
                        self.materials.records[record['id']] = record
                        continue
                    from .character_texture_review import apply_source_bindings
                    mappings = apply_source_bindings(mat, self.data['settings'], self.data['settings']['model'], i)
                    if self.cfg.get('character_material_profile') in ('character_pbr', 'builtin_cel') or (
                            self.mode1_fbx and self.cfg.get('export_validation_policy', 'strict') == 'review'):
                        # The source-record recovery also preserves hidden PMX
                        # slots for non-PBR shaders; shader selection happens below.
                        from .blender_character_pbr import analyze as analyze_pbr
                        analyze_pbr(self.materials, mat, i)
                    else:
                        self.materials.analyze(mat, pmx_index=i)
                    if mappings:
                        record = next(r for r in self.materials.records.values() if r.get('pmx_index') == i)
                        record['manual_source_texture_bindings'] = mappings
        from .character_texture_review import binding_signature
        self.manifest['character_texture_overrides_signature'] = binding_signature(self.data['settings'])
        if self.mode1_fbx:
            from .blender_character_materials import prepare as prepare_character_materials
            prepare_character_materials(self)
        for record in self.materials.records.values():
            for semantic, binding in record.get('manual_source_texture_bindings', {}).items():
                record.setdefault('character_material', {}).setdefault('sources', {})[semantic] = {
                    'kind':'manual_override', 'path':binding['path'], 'sha256':binding['sha256']}
        self.manifest["materials"] = list(self.materials.records.values())
        self.manifest["warnings"] += self.materials.warnings
        # Duplicate the hierarchy: constraint evaluation stays on the source rig.
        source_arm = self.armature
        source_meshes = self.meshes
        export_arm = source_arm.copy()
        export_arm.data = source_arm.data.copy()
        export_arm.name = "MMD_ExportRig"
        export_arm.parent = None
        export_arm.matrix_world = source_arm.matrix_world.copy()
        export_arm.animation_data_clear()
        scene.collection.objects.link(export_arm)
        for bone in export_arm.pose.bones:
            for constraint in list(bone.constraints):
                bone.constraints.remove(constraint)
        export_meshes = []
        for source in source_meshes:
            obj = source.copy()
            obj.data = source.data.copy()
            scene.collection.objects.link(obj)
            obj.parent = export_arm
            obj.matrix_world = source.matrix_world.copy()
            obj.animation_data_clear()
            if obj.data.shape_keys:
                obj.data.shape_keys.animation_data_clear()
            for mod in list(obj.modifiers):
                if mod.type == "ARMATURE":
                    mod.object = export_arm
                else:
                    obj.modifiers.remove(mod)
            export_meshes.append(obj)
        # Ensure one skeletal root for UE without changing source bindings.
        roots = [b for b in export_arm.data.bones if b.parent is None]
        select([export_arm])
        bpy.ops.object.mode_set(mode="EDIT")
        for bone in export_arm.data.edit_bones:
            # Evaluated IK may move a connected control bone away from its parent tail.
            # FBX bones do not encode Blender's connected-head constraint.
            bone.use_connect = False
        if len(roots) > 1:
            root_bone = export_arm.data.edit_bones.new("MMD_Root")
            root_bone.head, root_bone.tail = (0, 0, 0), (0, 0, 0.1)
            for b in export_arm.data.edit_bones:
                if b != root_bone and b.parent is None:
                    b.parent = root_bone
        bpy.ops.object.mode_set(mode="OBJECT")
        for bone in export_arm.data.bones:
            # FBX/UE use ordinary parent inheritance. Re-solve all sampled local poses
            # against that convention (MMD IK controls often disable inheritance).
            bone.use_inherit_rotation = True
            bone.inherit_scale = "FULL"
            bone.use_local_location = True
        samples = []
        frame_samples = {scene.frame_start, (scene.frame_start+scene.frame_end)//2, scene.frame_end}
        camera_samples = []
        camera_export = None
        if self.camera:
            camera_export = bpy.data.objects.new("MMD_Camera", self.camera.data.copy())
            camera_export.data.animation_data_clear()
            scene.collection.objects.link(camera_export)
        sample_frames = range(scene.frame_start, scene.frame_end+1) if not self.model_only or camera_export else range(0)
        if sample_frames:
            self.job.status("baking_animation", "采样镜头" if self.model_only else "采样 IK、骨骼、表情与镜头（不含物理）")
        frames = np.arange(sample_frames.start, sample_frames.stop, dtype=np.float32)
        targets = [] if self.model_only else [b for b in export_arm.pose.bones if b.name in source_arm.pose.bones]
        poses = np.empty((len(targets), len(frames), 10), dtype=np.float32)
        morph_pairs = [] if self.model_only else [(source, target) for source,target in zip(source_meshes,export_meshes) if source.data.shape_keys]
        morph_values = [np.empty((len(target.data.shape_keys.key_blocks)-1,len(frames)), dtype=np.float32) for source,target in morph_pairs]
        camera_values = np.empty((len(frames),7), dtype=np.float32) if camera_export else None
        previous_euler = None
        for frame_index, frame in enumerate(sample_frames):
            scene.frame_set(frame)
            deps = bpy.context.evaluated_depsgraph_get()
            evaluated = source_arm.evaluated_get(deps)
            for bone_index, target in enumerate(targets):
                src = evaluated.pose.bones[target.name]
                # Solve local basis against the evaluated SOURCE parent, not the partially
                # updated target pose (which compounds errors down long MMD bone chains).
                basis = target.bone.convert_local_to_pose(
                    src.matrix, target.bone.matrix_local,
                    parent_matrix=src.parent.matrix if src.parent else (target.parent.bone.matrix_local if target.parent else Matrix.Identity(4)),
                    parent_matrix_local=target.parent.bone.matrix_local if target.parent else Matrix.Identity(4),
                    invert=True)
                loc,quat,scale = basis.decompose()
                if frame_index and np.dot(poses[bone_index,frame_index-1,3:7],quat) < 0:
                    quat.negate()
                poses[bone_index,frame_index] = (*loc,*quat,*scale)
            for pair_index,(source,target) in enumerate(morph_pairs):
                evaluated_mesh = source.evaluated_get(deps)
                for key_index,key in enumerate(list(target.data.shape_keys.key_blocks)[1:]):
                    morph_values[pair_index][key_index,frame_index] = evaluated_mesh.data.shape_keys.key_blocks[key.name].value
            if camera_export:
                camera = self.camera.evaluated_get(deps)
                transform = camera.matrix_world.copy()
                transform.translation = transform.translation * self.cfg["camera_scale"] + Vector(self.cfg["camera_offset_xyz"])
                euler = transform.to_euler('XYZ', previous_euler) if previous_euler else transform.to_euler('XYZ')
                previous_euler = euler.copy()
                camera_values[frame_index] = (*transform.translation,*euler,camera.data.lens)
                camera_samples.append({"frame": frame, "matrix": [list(r) for r in transform],
                    "lens": camera.data.lens, "sensor_width": camera.data.sensor_width,
                    "sensor_height": camera.data.sensor_height, "sensor_fit": camera.data.sensor_fit,
                    "projection": camera.data.type, "ortho_scale": camera.data.ortho_scale})
            if not self.model_only and frame in frame_samples:
                samples.append({"frame": frame, "bones": {b.name: [list(r) for r in b.matrix] for b in evaluated.pose.bones},
                    "morphs": {k.name: k.value for o in source_meshes if o.data.shape_keys for k in o.data.shape_keys.key_blocks}})
            if frame % 100 == 0:
                self.job.status("baking_animation", f"采样动画 {frame}/{scene.frame_end}")
                check_stop(self.job)
        # Bulk curves avoid quadratic key insertion and reevaluating the growing export rig.
        def curve(id_data,path,index,values):
            animation = id_data.animation_data_create()
            if not animation.action:
                animation.action = bpy.data.actions.new(id_data.name + '_Sampled')
            fcurve = new_fcurve(animation.action, path, index=index, id_type=id_data.id_type)
            assign_action_to_datablock(id_data, animation.action)
            fcurve.keyframe_points.add(len(frames))
            fcurve.keyframe_points.foreach_set('co',np.column_stack((frames,values)).ravel())
            for key in fcurve.keyframe_points:
                key.interpolation = 'LINEAR'
            fcurve.update()
        for bone_index,target in enumerate(targets):
            target.rotation_mode = 'QUATERNION'
            for prop_name,offset,count in (('location',0,3),('rotation_quaternion',3,4),('scale',7,3)):
                for component in range(count):
                    curve(export_arm,target.path_from_id(prop_name),component,poses[bone_index,:,offset+component])
        for pair_index,(source,target) in enumerate(morph_pairs):
            for key_index,key in enumerate(list(target.data.shape_keys.key_blocks)[1:]):
                curve(target.data.shape_keys,key.path_from_id('value'),0,morph_values[pair_index][key_index])
        self.manifest['animated_morphs'] = sorted({key.name for pair_index, (_, target) in enumerate(morph_pairs)
            for key_index, key in enumerate(list(target.data.shape_keys.key_blocks)[1:])
            if np.ptp(morph_values[pair_index][key_index]) > 1e-5})
        if camera_export:
            camera_export.rotation_mode = 'XYZ'
            for component in range(3):
                curve(camera_export,'location',component,camera_values[:,component])
                curve(camera_export,'rotation_euler',component,camera_values[:,3+component])
            curve(camera_export.data,'lens',0,camera_values[:,6])
        from .character_geometry import prepare_character_geometry, resolved_geometry_signature
        export_meshes, geometry_receipt = prepare_character_geometry(export_meshes, self.manifest['materials'], self.cfg)
        from .blender_character_pbr import append_skin_library
        append_skin_library(export_meshes, self.manifest['materials'])
        self.manifest['character_geometry'] = geometry_receipt
        self.armature, self.meshes, self.camera = export_arm, export_meshes, camera_export
        if not self.model_only:
            atomic_json(self.bundle / "reference_samples.json", samples)
            self.manifest["reference_samples"] = str(self.bundle / "reference_samples.json")
        if camera_samples:
            camera_path = self.job.folder / "camera_samples.json" if self.mode1_fbx else self.bundle / "camera.json"
            atomic_json(camera_path, camera_samples)
            self.manifest["camera_samples"] = str(camera_path)
        for obj in created:
            obj.hide_set(True)
        self.set_kind("model")
        self.save_manifest()
        library = self.job.folder / 'Character.blend'
        temporary = self.job.folder / 'Character.partial.blend'
        bpy.ops.wm.save_as_mainfile(filepath=str(temporary), check_existing=False, copy=True)
        temporary.replace(library)
        atomic_json(self.job.folder / 'character_checkpoint.json', {
            'geometry_policy': geometry_receipt['geometry_policy'],
            'geometry_resolved_sha256': resolved_geometry_signature(geometry_receipt),
            'sha256': file_hash(library), 'armature': self.armature.name,
            'meshes': [mesh.name for mesh in self.meshes], 'camera': self.camera.name if self.camera else ''})

    def set_kind(self, kind):
        self.armature.data.pose_position = "REST" if kind == "model" else "POSE"
        # Shape keys must be zero for the reference mesh; preserve the animation action.
        for mesh in self.meshes:
            keys = mesh.data.shape_keys
            if keys and keys.animation_data:
                for curve in get_action_fcurves(keys.animation_data.action):
                    curve.mute = kind == "model"
            if keys and kind == "model":
                for key in keys.key_blocks:
                    key.value = 0
        bpy.context.scene.frame_set(bpy.context.scene.frame_start)
        select([self.camera] if kind == "camera" else [self.armature] + self.meshes)

    def path_for(self, kind):
        return self.out / (self.prefix + "_" + {"model": "Model", "animation": "Animated", "camera": "Camera"}[kind] + ".fbx")

    def record(self, kind, path, options, *, transform_precision=None):
        from .blender_validate import inspect_export
        from .export_quality import QualityMismatch
        try:
            validation = inspect_export(path,kind,self.manifest,self.armature)
        except QualityMismatch as exc:
            if self.cfg.get('export_validation_policy', 'strict') != 'review':
                raise
            issue = kind + ' FBX: ' + str(exc)
            self.manifest.setdefault('quality_issues', []).append(issue)
            validation = {'status': 'needs_review', 'reason': str(exc)}
            self.job.status('warning', issue + '；已继续，需复核', severity='warning')
        self.manifest["files"][kind] = {**validate_fbx(path), 'validation':validation, "options": {k: sorted(v) if isinstance(v, set) else v for k, v in options.items() if isinstance(v,(str,int,float,bool,set,list,tuple)) or v is None}}
        if transform_precision is not None:
            self.manifest['files'][kind]['transform_precision'] = dict(transform_precision)
        self.save_manifest()

    def save_manifest(self):
        self.manifest['export_validation_policy'] = self.cfg.get('export_validation_policy', 'strict')
        proof = self.job.folder/'validation.json'
        if proof.is_file():
            issues = read_json(proof).get('quality_issues', [])
            self.manifest['quality_issues'] = list(dict.fromkeys([*self.manifest.get('quality_issues', []), *issues]))
        atomic_json(self.job.folder / "manifest.json", self.manifest)
        atomic_json(self.bundle / "manifest.json", self.manifest)

    def export_all(self):
        for kind in self.kinds[self.index:]:
            check_stop(self.job)
            saved = self.manifest['files'].get(kind, {})
            if saved.get('path') and Path(saved['path']).is_file() and file_hash(saved['path']) == saved.get('sha256'):
                self.job.status('exporting', f'复用已完成 {kind} FBX')
                self.index += 1
                continue
            self.job.status("exporting", f"导出 {kind}")
            self.set_kind(kind)
            opts = export_options(kind)
            with animation_scale_precision(kind) as precision, fbx_frame_progress(self.job, kind):
                bpy.ops.export_scene.fbx(filepath=str(self.path_for(kind)), **opts)
            self.record(kind, self.path_for(kind), opts, transform_precision=precision)
            self.index += 1
        self.complete()

    def complete(self):
        check_stop(self.job)
        self.armature.data.pose_position = "REST" if self.model_only else "POSE"
        if self.mode1_fbx or self.model_only:
            import subprocess
            self.job.status("exporting", "Blender 正在回读模型 FBX" if self.model_only else "Blender 正在回读模型与动画 FBX")
            script = Path(__file__).resolve().parents[1] / "scripts" / "validate_blender_fbx.py"
            result = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--disable-autoexec",
                                     "--python-exit-code", "1", "--python", str(script), "--", str(self.job.folder)],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            (self.job.folder / "blender_roundtrip.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(f"FBX 回读失败，退出码 {result.returncode}；详见 blender_roundtrip.log")
            proof = read_json(self.job.folder / 'blender_roundtrip.json')
            from .blender_validate import roundtrip_ready
            if not roundtrip_ready(self.job.folder, self.manifest):
                raise RuntimeError('FBX 回读缺少可用回执')
            self.manifest.setdefault('quality_issues', []).extend(proof.get('quality_issues', []))
            self.manifest['roundtrip_warnings'] = proof.get('warnings', [])
            self.manifest['warnings'] = list(dict.fromkeys([*self.manifest['warnings'], *proof.get('warnings', [])]))
            self.save_manifest()
            for warning in proof.get('warnings', []):
                self.job.status('warning', f'{Path(self.data["settings"]["model"]).stem}: {warning}', severity='warning')
            check_stop(self.job)
        self.finished = True
        if self.mode1_fbx:
            self.job.status("character_done", "模型 FBX 导出完成，等待 UE 导入" if self.model_only else "MMDBridge 角色双 FBX 导出完成，等待 UE 导入",
                            manifest=str(self.job.folder / "manifest.json"))
        else:
            self.job.status("character_done", "角色导出完成", manifest=str(self.job.folder / "manifest.json"))


ACTIVE = None


def export_camera(job):
    """Sample a VMD camera without loading a PMX or a Blender scene."""
    cfg = job.data["settings"]
    job.status("camera_export", "独立导入 VMD 镜头并逐帧采样")
    enable_mmd()
    scene = bpy.context.scene
    camera = bpy.data.objects.new("MMD_SourceCamera", bpy.data.cameras.new("MMD_SourceCamera"))
    scene.collection.objects.link(camera)
    select([camera])
    before = set(bpy.data.actions)
    bpy.ops.mmd_tools.import_vmd(filepath=cfg["camera"], scale=cfg["scale"], margin=0,
                                 update_scene_settings=False, save_log=False, log_level="WARNING")
    shift_actions(set(bpy.data.actions) - before, cfg["fps"] / 30,
                  cfg["camera_offset"])
    end = cfg["end"] or math.ceil(job.data["vmds"]["camera"]["max_frame"] * cfg["fps"] / 30)
    progress_path = job.folder / 'camera_checkpoint.json'
    from .camera_contract import checkpoint, validate_samples
    try:
        saved = read_json(progress_path) if progress_path.exists() else {}
        samples = saved.get('samples', [])
        if samples:
            if saved != checkpoint(job.data, samples):
                raise ValueError('镜头检查点身份不符')
            validate_samples(samples, cfg['start'], end, partial=True)
    except (ValueError, AttributeError, TypeError, OverflowError) as exc:
        from shutil import copyfile
        from uuid import uuid4
        copyfile(progress_path, job.folder / f'camera_invalid_{uuid4().hex}.json')
        job.status('camera_export', f'保留了异常检查点，从首帧重新采样。{exc}')
        samples = []
    if samples:
        job.status('camera_export', f'恢复镜头采样还原点 {samples[-1]["frame"]}/{end}')
    for frame in range(samples[-1]['frame'] + 1 if samples else cfg["start"], end + 1):
        check_stop(job)
        scene.frame_set(frame)
        evaluated = camera.evaluated_get(bpy.context.evaluated_depsgraph_get())
        matrix = evaluated.matrix_world.copy()
        matrix.translation = matrix.translation * cfg["camera_scale"] + Vector(cfg["camera_offset_xyz"])
        data = evaluated.data
        samples.append({"frame": frame, "matrix": [list(row) for row in matrix],
                        "lens": data.lens, "sensor_width": data.sensor_width,
                        "sensor_height": data.sensor_height, "sensor_fit": data.sensor_fit,
                        "projection": data.type, "ortho_scale": data.ortho_scale})
        if frame % 100 == 0:
            atomic_json(progress_path, checkpoint(job.data, samples))
            job.status("camera_export", f"采样镜头 {frame}/{end}")
    if not samples:
        raise RuntimeError("镜头没有可导出的帧")
    atomic_json(progress_path, checkpoint(job.data, samples))
    from .camera_contract import sampling_key
    from .core import file_hash
    validate_samples(samples, cfg['start'], end)
    camera_path = job.folder / "camera_samples.json"
    atomic_json(camera_path, samples)
    atomic_json(job.folder / "manifest.json", {
        "schema": SCHEMA, "job_id": job.data["id"], "asset_id": job.data["asset_id"],
        "fps": cfg["fps"], "frame_range": [cfg["start"], end], "files": {},
        "materials": [], "warnings": [], "camera_samples": str(camera_path),
        "camera_proof": dict(identity=sampling_key(job.data), sha256=file_hash(camera_path))})
    job.status("scene_done", f"镜头采样完成：{len(samples)} 帧；等待 UE 导入")


def main(args):
    global ACTIVE
    job = Job(args[0])
    mode = args[1] if len(args) > 1 else "character"
    try:
        if mode == 'material_repair':
            from .blender_material_repair import export
            export(job,job.folder/'MaterialRepairs'/job.data['material_repair']['batch'])
            return
        if mode == 'reference':
            from .scene_reference import render_blender
            render_blender(job.folder)
            return
        if mode == "camera":
            export_camera(job)
            return
        if mode == "scene":
            from .blender_scene import export_scene
            export_scene(job)
            return
        if mode == 'scene_import':
            from .usd_scene_optimizer import prepare_import_compaction
            prepare_import_compaction(job)
            return
        ACTIVE = Character(job)
        ACTIVE.prepare()
        if bpy.app.background or ACTIVE.cfg["unattended"]:
            ACTIVE.export_all()
        else:
            from .blender_ui import register, open_export
            register()
            bpy.app.timers.register(open_export, first_interval=0.5)
    except Cancelled as exc:
        job.status('stopped',str(exc))
    except Exception:
        job.status("failed", traceback.format_exc())
        traceback.print_exc()
        if bpy.app.background:
            raise
