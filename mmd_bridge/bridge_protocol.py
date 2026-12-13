"""Shared desktop/editor mailbox ownership and runtime identity."""
import contextlib
import os
import hashlib
import time
from pathlib import Path
from .core import atomic_json, file_hash, read_json

UE_CODE_MODULES=('character_material_preset.py','ue_character_material_preset.py','character_custom_materials.py','ue_custom_materials.py','ue_custom_material_edit.py','effective_inputs.py','pmx_binary.py','pmx_reader.py','pmx_model.py','export_quality.py','orchestration.py','ue_host.py','ue_reference.py','ue_materials.py','ue_appearance.py','ue_usd.py',
                 'ue_frame_rate_upgrade.py',
                 'fog_occlusion.py','ue_fog_occlusion.py','ue_fog_froxel.py','native_fog_candidate.py',
                  'ue_foliage.py','ue_render_policy.py','material_graph.py','material_contract.py','ocio_cache.py','ue_shader_data.py','material_policy.py','material_plan.py','material_workflow.py','material_results.py','material_repair.py','ue_material_repair.py','material_surface.py','ue_material_surface.py','process.py','core.py','character_cel.py','ue_character_cel.py','character_profiles.py','face_sdf.py','ue_character_materials.py','character_pbr.py','realistic.py','ue_character_pbr.py','ue_character_pbr_edit.py',
                  'ue_character_rain.py','ue_character_nylon.py',
                  'character_texture_review.py','character_geometry.py','character_geometry_roles.py','blender_contour.py','blender_validate.py','bridge_protocol.py','camera_contract.py','ue_camera_cut_baker.py')


INSTALL_MODULES = UE_CODE_MODULES + ('__init__.py','bake_cache.py','material_slots.py',
                                    'scene_appearance.py','ue_mmd2unreal.py','ue_standalone_render.py')
TERMINAL = frozenset(('complete', 'needs_review', 'failed', 'stopped', 'cancelled', 'upstream_blocked'))
RELEASED = TERMINAL | {'ue_wait_vram', 'ue_paused_gpu_crash', 'ue_paused_resource_limit', 'ue_wait_save',
                       'camera_cut_complete', 'camera_cut_existing', 'camera_cut_failed'}
CHANNELS = ('', 'render_', 'camera_cut_', 'material_surface_')


def runtime_hashes(directory):
    return {name: file_hash(directory / name) for name in UE_CODE_MODULES}


def optional(path):
    if not path.is_file():
        return {}
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f'无效的桥接记录 {path}')
    return value


@contextlib.contextmanager
def mailbox_lock(box):
    """OS releases the byte lock on exit, including abnormal process exit."""
    box.mkdir(parents=True, exist_ok=True)
    with (box / '.dispatch.lock').open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                for attempt in range(10):
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if attempt == 9:
                            raise
                        time.sleep(.01)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('其他窗口正在提交 UE 请求，请稍后重试') from exc
        try:
            yield
        finally:
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _archive(box, prefix, identity):
    # Leave space for the atomic writer's temporary suffix on Windows.
    # The exact id is still checked inside each receipt.
    key = hashlib.sha256(f'{prefix}:{identity}'.encode()).hexdigest()[:32]
    return box/'receipts'/(key+'.json')


def receipt_for(box, prefix, identity):
    current = optional(box/(prefix+'response.json'))
    if current.get('id') == identity:
        return current
    archived = optional(_archive(box, prefix, identity))
    return archived if archived.get('id') == identity else {}


def publish(box, channel, command, prepare=None):
    """Check all writers under a single lock. Only imports may be replayed."""
    if channel not in CHANNELS or not command.get('id'):
        raise ValueError('无效的桥接请求')
    replay = None
    with mailbox_lock(box):
        for prefix in CHANNELS:
            pending = optional(box / (prefix + 'request.json'))
            if not pending:
                continue
            reply = optional(box / (prefix + 'response.json'))
            if pending.get('id') and pending['id'] == reply.get('id') and reply.get('state') in RELEASED:
                # The prior GUI may not have polled its result yet.
                if prefix == channel:
                    atomic_json(_archive(box, prefix, pending['id']), reply)
                continue
            if prefix == channel == 'material_surface_' and pending.get('ue_pid') and pending.get('ue_pid') != command.get('ue_pid'):
                from .process import process_exited
                if process_exited(pending['ue_pid']):
                    # A dead editor cannot finish the previous operation. Keep its journal for undo.
                    continue
            if not prefix and not channel and pending.get('id') and all(
                    pending.get(k) == command.get(k) for k in ('job', 'action', 'batch', 'repair_action')):
                if pending.get('project') and pending.get('project') != command.get('project'):
                    raise ValueError('未完成请求的目标工程不匹配')
                replay = pending
                continue
            raise ValueError('该工程仍有未完成的 UE 请求，请等待回执或恢复原任务。')
        if replay:
            return replay
        if prepare:
            prepare()
        command = dict(command, protocol=2)
        atomic_json(box / (channel + 'request.json'), command)
        return command


def claim(box, prefix, command, project):
    """Record actual execution identity before touching the project."""
    from .process import process_exited, verified_windows_process
    import sys
    with mailbox_lock(box):
        current = optional(box / (prefix + 'request.json'))
        if current != command:
            return False
        receipt = optional(box / (prefix + 'response.json'))
        if receipt.get('id') == command['id'] and receipt.get('state') in RELEASED:
            return False
        owner = optional(box / (prefix + 'owner.json'))
        if owner.get('id') == command['id'] and owner.get('pid') != os.getpid():
            if not process_exited(owner.get('pid')):
                return False
        target = command.get('project')
        if target and Path(target).resolve() != Path(project).resolve():
            return False
        if prefix == 'camera_cut_':
            config = read_json(Path(command['session'])/'camera_cut.json')
            if Path(config['project']).resolve() != Path(project).resolve():
                return False
        atomic_json(box / (prefix + 'owner.json'), dict(id=command['id'], pid=os.getpid(),
                    project=str(Path(project).resolve()), job=command.get('job'), session=command.get('session'),
                    birth=verified_windows_process(os.getpid(), sys.executable)))
        return True


def retire_interrupted(box, prefix, command, project):
    """Release a dead editor's unfinished side effect without replaying it."""
    from .process import process_exited
    if prefix not in ('render_', 'material_surface_'):
        return
    with mailbox_lock(box):
        if optional(box/(prefix+'request.json')) != command:
            return
        path = box/(prefix+'response.json')
        response = optional(path)
        if response.get('id') != command['id'] or response.get('state') not in ('running','ue_render'):
            return
        owner = optional(box/(prefix+'owner.json'))
        if (owner.get('id') != command['id'] or owner.get('job') != command.get('job')
                or not owner.get('project') or Path(owner['project']).resolve() != Path(project).resolve()
                or not process_exited(owner.get('pid'))):
            return
        atomic_json(path, dict(id=command['id'], state='failed', interrupted=True,
                               error='原编辑器已经退出。请检查任务记录，确认后再重试。'))
