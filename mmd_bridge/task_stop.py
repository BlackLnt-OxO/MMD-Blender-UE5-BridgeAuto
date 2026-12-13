"""Cooperative cancellation. A force action always needs a fresh UI confirmation."""
import time
from pathlib import Path
from subprocess import TimeoutExpired
from . import process
from .bridge_protocol import TERMINAL, RELEASED, optional, mailbox_lock, receipt_for
from .core import atomic_json, read_json

GRACE_SECONDS = 15


class StopControl:
    def _module_controller(self):
        run = self.orchestrator
        return run.child if run and not run.assembling else None

    def stop(self):
        if self.camera_active():
            return self.stop_camera_cut()
        child = getattr(self, 'custom_texture_process', None)
        if child is not None and child.poll() is None:
            self.custom_edit_cancelled = True
            return
        if self.standalone_render and self.standalone_render.get('active'):
            return self.stop_background()
        if not self.job or self.stop_started is not None:
            return
        state = optional(self.job.folder / 'status.json').get('state')
        if state in TERMINAL:
            return
        folders = [self.job.folder]
        for value in self.job.data.get('character_jobs', []):
            path = Path(value).resolve()
            if not path.is_relative_to((self.job.folder / 'characters').resolve()):
                raise ValueError('角色目录不属于当前任务')
            folders.append(path)
        for folder in folders:
            (folder/'stop').touch()
        self.stop_started = time.monotonic()
        self.stopped = True
        child = self._module_controller()
        if child:
            child.stop()
        self.poll_stopping()

    def _pending_ue(self):
        if not self.mailbox or self._module_controller():
            return None
        for prefix, identity in (('render_', self.reference_request_id), ('', self.ue_request_id)):
            if not identity and (prefix or not self.ue_requested):
                continue
            req = optional(self.mailbox/(prefix+'request.json'))
            if req.get('job') != str(self.job.folder) or not req.get('id'):
                continue
            if identity and identity != req['id']:
                continue
            reply = receipt_for(self.mailbox,prefix,req['id'])
            if reply.get('id') == req['id'] and reply.get('state') in RELEASED:
                continue
            return prefix, req
        return None

    def poll_stopping(self):
        module = self._module_controller()
        waiting = False
        if module and getattr(module,'stop_started',None) is not None:
            module.poll()
            waiting = module.stop_started is not None
        self.processes = [(mode, p) for mode, p in self.processes if p.poll() is None]
        waiting = waiting or bool(self.processes) or any(t and t.is_alive() for t in
                                                         (self.bake_thread, self.geometry_thread))
        background = self.standalone_render and self.standalone_render.get('active')
        if background and not waiting:
            return self.finish_background_stop()
        if waiting or self._pending_ue():
            target = self.force_target()
            msg = '等待进程退出和 UE 停止回执…'
            if not target and time.monotonic()-self.stop_started >= GRACE_SECONDS:
                msg = '停止等待已超过 15 秒，无法核实可结束的进程。请检查 UE 连接和任务日志。'
            return dict(state='stopping', message=msg, force_available=target is not None)
        self.stop_started = None
        self.reference_request_id = None
        status = optional(self.job.folder/'status.json')
        if status.get('state') not in TERMINAL:
            self.job.status('stopped', '已安全停止，已完成检查点和输出保留')
            status = read_json(self.job.folder/'status.json')
        return status

    def force_target(self):
        if self.stop_started is None or time.monotonic()-self.stop_started < GRACE_SECONDS:
            return None
        module = self._module_controller()
        if module:
            return module.force_target()
        cfg = self.job.data['settings']
        if self.standalone_render and self.standalone_render.get('active'):
            session = self.standalone_render
            child = session['process']
            exe = str(Path(cfg['unreal']).with_name('UnrealEditor-Cmd.exe'))
            if child.poll() is None and getattr(child,'args',None) and Path(child.args[0]).resolve() == Path(exe).resolve():
                birth = process.verified_windows_process(child.pid, exe)
                if birth:
                    return (str(self.job.folder), 'background', str(session['run']), child.pid, exe, birth)
            return None
        pending = self._pending_ue()
        if pending:
            from .controller import running_projects
            prefix, req = pending
            owner = optional(self.mailbox/(prefix+'owner.json'))
            project = Path(cfg['project']).resolve()
            pid = owner.get('pid')
            if (not req.get('project') or Path(req['project']).resolve() != project
                    or req['id'] != (self.reference_request_id if prefix else self.ue_request_id)
                    or not owner.get('birth') or owner.get('id') != req['id'] or owner.get('job') != str(self.job.folder)
                    or Path(owner.get('project', '')).resolve() != project or not cfg.get('unreal')):
                return None
            try:
                records = running_projects()
            except (OSError,ValueError,TimeoutExpired):
                return None
            if not any(r['pid'] == pid and Path(r['path']).resolve() == project for r in records):
                return None
            exe = cfg['unreal']
            birth = process.verified_windows_process(pid, exe, birth=owner['birth'])
            if birth:
                return (str(self.job.folder), prefix, req['id'], pid, exe, birth)
        for mode, child in self.processes:
            args = getattr(child,'args',[])
            if child.poll() is not None or not args or str(self.job.folder) not in args:
                continue
            exe = args[0]
            if exe not in (cfg.get('blender'),cfg.get('character_blender')):
                continue
            birth = process.verified_windows_process(child.pid, exe)
            if birth:
                return (str(self.job.folder), 'blender', mode, child.pid, exe, birth)

    def force_stop(self, confirmed_target):
        module = self._module_controller()
        if module:
            return module.force_stop(confirmed_target)
        from contextlib import nullcontext
        if not confirmed_target:
            raise ValueError('未确认结束进程')
        _, prefix, identity, pid, exe, birth = confirmed_target
        editor = prefix not in ('blender','background')
        with mailbox_lock(self.mailbox) if editor and self.mailbox else nullcontext():
            if self.force_target() != confirmed_target or (editor and
                    receipt_for(self.mailbox,prefix,identity).get('state') in RELEASED):
                raise ValueError('无法核实进程归属或任务已变化，未结束任何进程')
            if not process.verified_windows_process(pid, exe, birth=birth, terminate=True):
                raise ValueError('目标进程已变化或无法结束')
            if editor:
                atomic_json(self.mailbox/(prefix+'response.json'), dict(id=identity, state='stopped', forced=True))
