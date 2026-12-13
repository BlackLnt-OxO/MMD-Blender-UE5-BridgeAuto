"""Failure cases at the Qt / controller / UE boundaries. No real process is killed."""
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import pytest

from mmd_bridge import controller, desktop_flow
from mmd_bridge.bridge_protocol import TERMINAL, mailbox_lock, publish, receipt_for, claim
from mmd_bridge.camera_contract import sampling_key, validate_export
from mmd_bridge.controller import Controller, connection_folder
from mmd_bridge.core import Settings, Job, atomic_json, read_json, file_hash


def target(tmp_path):
    project = tmp_path/'Example.uproject'
    atomic_json(project, {'FileVersion':3})
    c = Controller(tmp_path/'home')
    c.job = Job(tmp_path/'job')
    cfg = Settings(project=str(project), unreal=str(tmp_path/'UnrealEditor.exe'), flow='camera',
                   camera='fixture.vmd', start=0, end=1)
    atomic_json(c.job.path, dict(settings=asdict(cfg), id='example', inputs={'camera':'abc'},
                                camera_contract_version=1))
    c.job.status('awaiting_ue','waiting')
    c.mailbox = connection_folder(c.home,project)
    return c, project


@pytest.mark.parametrize('state',sorted(TERMINAL))
def test_stop_is_read_only_for_finished_job(tmp_path,state):
    c,_ = target(tmp_path)
    c.job.status(state,'done')
    def snapshot():
        return {p.name:(p.stat().st_mtime_ns,p.read_bytes()) for p in c.job.folder.iterdir() if p.is_file()}
    before = snapshot()
    c.stop()
    c.stop()
    assert snapshot() == before and c.stop_started is None


def test_force_stop_checks_job_process_birth_and_latest_request(tmp_path,monkeypatch):
    c,project = target(tmp_path)
    c._send_ue_request()
    command = read_json(c.mailbox/'request.json')
    owner = dict(command,pid=31,birth=42)
    atomic_json(c.mailbox/'owner.json',owner)
    monkeypatch.setattr(controller,'running_projects',lambda:[dict(pid=i,path=project) for i in (30,31)])
    terminated = []
    def verify(pid,exe,*,birth,terminate=False):
        assert Path(exe).name=='UnrealEditor.exe'
        if terminate:
            terminated.append(pid)
        return 42 if birth == 42 else None
    monkeypatch.setattr(controller.process,'verified_windows_process',verify)
    c.stop()
    assert c.force_target() is None
    c.stop_started -= 16
    confirmed = c.force_target()
    assert confirmed[3] == 31 and c.poll()['force_available']
    for changes in (dict(id='other'),dict(job='other'),dict(birth=45),dict(project='another.uproject')):
        atomic_json(c.mailbox/'owner.json',dict(owner,**changes))
        with pytest.raises(ValueError):
            c.force_stop(confirmed)
    assert terminated == []
    atomic_json(c.mailbox/'owner.json',owner)
    c.force_stop(confirmed)
    assert terminated == [31]
    assert c.poll()['state']=='stopped'
    with pytest.raises(ValueError):
        c.force_stop(confirmed)


def test_manual_background_stop_retains_job_and_waits_for_exit(tmp_path,monkeypatch):
    c,_ = target(tmp_path)
    run = tmp_path/'render'
    run.mkdir()
    child = SimpleNamespace(poll=lambda:None)
    c.processes = [('standalone_render',child)]
    c.standalone_render = dict(active=True,run=run,process=child,log=(run/'log').open('w'),request={})
    prior = (c.job.folder/'status.json').read_bytes()
    monkeypatch.setattr(controller.process,'terminate_pid',lambda *a,**kw:pytest.fail('unexpected kill'))
    c.stop()
    assert c.poll()['state']=='stopping' and (run/'stop').exists()
    assert not (run/'result.json').exists()
    child.poll = lambda:0
    assert c.poll()['state']=='stopped'
    assert read_json(run/'result.json')['complete'] is False
    assert prior == (c.job.folder/'status.json').read_bytes()


@pytest.mark.parametrize('channel',['','render_','camera_cut_','material_surface_'])
def test_exclusive_mailbox_and_late_reader(tmp_path,channel):
    box = tmp_path/'box'
    old = publish(box,'',dict(id='one',job='one'))
    with pytest.raises(ValueError):
        publish(box,channel,dict(id='two',job='two'))
    with mailbox_lock(box),pytest.raises(ValueError):
        publish(box,'',dict(id='three',job='three'))
    assert read_json(box/'request.json') == old
    atomic_json(box/'response.json',dict(id='different',state='complete'))
    with pytest.raises(ValueError):
        publish(box,channel,dict(id='two',job='two'))
    atomic_json(box/'response.json',dict(id='one',state='failed'))
    publish(box,'',dict(id='next',job='next'))
    atomic_json(box/'response.json',dict(id='next',state='complete'))
    assert receipt_for(box,'','one')['state'] == 'failed'
    assert not claim(box,'',old,'example.uproject')


def test_camera_stopping_waits_for_matching_ack(tmp_path):
    c,project = target(tmp_path)
    c.job = None
    session = c.start_camera_cut(project)
    rid = c.camera_cut_command('probe')
    with pytest.raises(ValueError):
        c.start(Settings())
    c.stop_camera_cut()
    assert (session/'stop').exists()
    atomic_json(c.mailbox/'camera_cut_response.json',dict(id='stale',state='stopped'))
    assert c.poll_camera_cut()['state']=='stopping'
    atomic_json(c.mailbox/'camera_cut_response.json',dict(id=rid,state='stopped'))
    assert c.poll_camera_cut()['state']=='stopped'
    assert not c.camera_active()


def test_no_job_connection_is_read_only_and_unknown_process_blocks_launch(tmp_path,monkeypatch):
    c,project = target(tmp_path)
    before = project.read_bytes()
    other = Controller(tmp_path/'connection')
    assert other.connect(project)['state']=='not_installed'
    assert project.read_bytes()==before and other.job is None
    monkeypatch.setattr(controller,'running_projects',lambda:(_ for _ in ()).throw(OSError('WMI')))
    monkeypatch.setattr(controller.process,'popen',lambda *a,**kw:pytest.fail('duplicate launch'))
    monkeypatch.setattr(controller,'ensure_builtin_plugins',lambda _:False)
    monkeypatch.setattr(controller,'ensure_render_defaults',lambda _:None)
    c.launch_ue()
    assert read_json(c.job.folder/'status.json')['state']=='ue_process_unknown'
    c.connect(project)
    assert not c.ue_started


def test_preflight_reports_each_module_even_after_failure(monkeypatch):
    cfg = Settings(flow='auto',character_backend='mmdbridge_fbx',model='a',motion='b',
                   additional_characters=[dict(model='c')],scene='d',camera='e')
    def validate(self):
        if self.scene or self.model=='c':
            raise ValueError('missing')
        return self.flow
    monkeypatch.setattr(Settings,'validate',validate)
    assert [(name,ok) for name,ok,_ in desktop_flow.preflight(cfg)] == [
        ('场景',False),('角色 1',True),('角色 2',False),('镜头',True)]


@pytest.mark.parametrize('fault',['missing','frames','matrix','hash','range','task','binding','failures','count'])
def test_camera_export_rejects_invalid_proof_and_false_success(tmp_path,fault):
    c,_ = target(tmp_path)
    job = c.job
    path = job.folder/'camera_samples.json'
    samples = [dict(frame=i,lens=50,sensor_width=36,sensor_height=24,
                    matrix=[[float(x==y) for x in range(4)] for y in range(4)]) for i in range(2)]
    atomic_json(path,samples)
    manifest = dict(job_id='example',fps=job.data['settings']['fps'],frame_range=[0,1],
                    camera_samples=str(path),camera_proof=dict(identity=sampling_key(job.data),sha256=file_hash(path)))
    report = dict(job_id='example',assets=dict(level='level',sequence='seq',usd_camera='binding'),
                  checks=dict(usd_camera_samples=2,usd_camera_transforms={'passed':True}))
    assert validate_export(job,manifest,report)==samples
    if fault=='missing':
        manifest['camera_samples']=str(tmp_path/'absent')
    if fault=='frames':
        samples[1]['frame']=0
    if fault=='matrix':
        samples[0]['matrix']=[]
    if fault=='hash':
        samples[1]['lens']=45
    if fault=='range':
        manifest['frame_range']=[0,2]
    if fault=='task':
        manifest['job_id']='other'
    if fault=='binding':
        report['assets'].pop('usd_camera')
    if fault=='failures':
        report['failures']=[dict(stage='camera')]
    if fault=='count':
        report['checks']['usd_camera_samples']=1
    atomic_json(path,samples)
    if fault in ('frames','matrix'):
        manifest['camera_proof']['sha256']=file_hash(path)
    with pytest.raises(ValueError):
        validate_export(job,manifest,report)


def test_window_preserves_invalid_config_and_promotes_nonempty_rows(tmp_path,monkeypatch):
    from PySide6 import QtWidgets as W
    from mmd_bridge.app import Window
    app = W.QApplication.instance() or W.QApplication([])
    monkeypatch.setenv('MMDBRIDGE_HOME',str(tmp_path))
    monkeypatch.setattr(Window,'scan',lambda self:None)
    (tmp_path/'software.json').write_bytes(b'[')
    (tmp_path/'dialog_paths.json').write_bytes(b'not json')
    w = Window()
    w.timer.stop()
    try:
        assert len(w.startup_errors)>=2
        prior = w.settings()
        with pytest.raises(ValueError):
            w.apply_settings(dict(model='other',additional_characters=[None]))
        with pytest.raises(ValueError):
            w.apply_settings(dict(model='other',scene_format='broken'))
        with pytest.raises(ValueError):
            w.apply_settings(dict(model='other',character_material_overrides={'model':{'1':{'params':[]}}}))
        assert prior == w.settings()
        w.apply_settings(dict(multi_character_mode=True,additional_characters=[dict(model='demo',motion='dance')]))
        active = w.flow_settings('auto')
        assert (active.model,active.motion,active.additional_characters)==('demo','dance',[])
        w.apply_settings(dict(character_material_profile='builtin_cel'))
        w.lock(True)
        w.lock(False)
        assert not w.inputs['character_skin_material'].isEnabled()
        assert w.inputs['character_cel_color_mode'].isEnabled()
        assert w.log.document().maximumBlockCount()==5000
        assert (tmp_path/'dialog_paths.json').read_bytes()==b'not json'
        assert (tmp_path/'software.json').read_bytes()==b'['
    finally:
        w.close()
        app.processEvents()


def test_unknown_heartbeat_cannot_issue_unsafe_request(tmp_path):
    c,_ = target(tmp_path)
    atomic_json(c.mailbox/'heartbeat.json',dict(pid=1234))
    c._send_ue_request()
    assert not (c.mailbox/'request.json').exists()
    assert read_json(c.job.folder/'status.json')['state']=='ue_wait_restart'


def test_poll_waits_for_real_receipt_before_returning_terminal_state(tmp_path):
    c,_ = target(tmp_path)
    c._send_ue_request()
    c.job.status('needs_review','done')
    assert c.poll()['state']=='awaiting_receipt'
    atomic_json(c.mailbox/'response.json',dict(id=c.ue_request_id,state='needs_review'))
    assert c.poll()['state']=='needs_review'


def test_process_record_with_no_command_is_not_evidence_of_idle(monkeypatch):
    if controller.os.name != 'nt':
        pytest.skip('Windows process queries')
    monkeypatch.setattr(controller.process,'run',lambda *a,**kw:SimpleNamespace(
        returncode=0,stdout='{"ProcessId":31,"CommandLine":null}'))
    with pytest.raises(OSError):
        controller.running_projects()


def test_receipt_archive_reserves_space_for_atomic_writes(tmp_path):
    box = tmp_path / ('q' * max(1, 165-len(str(tmp_path))))
    identity = 'd'*32
    publish(box,'camera_cut_',dict(id=identity,session='session'))
    atomic_json(box/'camera_cut_response.json',dict(id=identity,state='camera_cut_complete'))
    publish(box,'camera_cut_',dict(id='next',session='session'))
    atomic_json(box/'camera_cut_response.json',dict(id='next',state='camera_cut_complete'))
    saved, = (box/'receipts').glob('*.json')
    assert len(saved.name) <= 40
    assert receipt_for(box,'camera_cut_',identity)['id']==identity
    atomic_json(saved,dict(id='other',state='stopped'))
    assert receipt_for(box,'camera_cut_',identity)=={}


@pytest.mark.parametrize('channel,state',[('render_','ue_render'),('material_surface_','running')])
def test_interrupted_side_effect_requires_confirmed_exit_and_owner(tmp_path,monkeypatch,channel,state):
    from mmd_bridge.bridge_protocol import retire_interrupted
    box = tmp_path/'mailbox'
    project = tmp_path/'example.uproject'
    command = publish(box,channel,dict(id='one',job='job',project=str(project)))
    response = box/(channel+'response.json')
    atomic_json(response,dict(id='one',state=state))
    atomic_json(box/(channel+'owner.json'),dict(command,pid=37))
    monkeypatch.setattr(controller.process,'process_exited',lambda pid:False)
    retire_interrupted(box,channel,command,project)
    assert read_json(response)['state']==state
    monkeypatch.setattr(controller.process,'process_exited',lambda pid:pid==37)
    retire_interrupted(box,channel,command,tmp_path/'other.uproject')
    assert read_json(response)['state']==state
    retire_interrupted(box,channel,command,project)
    assert read_json(response)['interrupted']
    publish(box,'',dict(id='next',job='next'))


def test_large_scene_overview_refreshes_off_gui_thread_once_per_revision(tmp_path,monkeypatch):
    from PySide6 import QtWidgets as W
    from mmd_bridge.app import Window
    from tests.test_desktop import _drain
    import threading
    app = W.QApplication.instance() or W.QApplication([])
    monkeypatch.setenv('MMDBRIDGE_HOME',str(tmp_path/'home'))
    monkeypatch.setattr(Window,'scan',lambda self:None)
    job = Job(tmp_path/'scene')
    atomic_json(job.path,{'settings':asdict(Settings())})
    atomic_json(job.folder/'manifest.json',{'scene':{'route':'usd_stage'},'extra':'x'*530000})
    calls = []
    summarize = desktop_flow.scene_summary
    def record(folder):
        calls.append(threading.get_ident())
        return summarize(folder)
    monkeypatch.setattr(desktop_flow,'scene_summary',record)
    w = Window()
    w.timer.stop()
    w.controller.job=job
    try:
        w.update_scene_actions()
        _drain(w)
        w.update_scene_actions()
        assert len(calls)==1 and calls[0]!=threading.get_ident()
        assert not w.background_render_button.isEnabled()
        atomic_json(job.folder/'ue_report.json',{'assets':{'level':'map','sequence':'seq'}})
        w.update_scene_actions()
        _drain(w)
        assert len(calls)==2 and w.background_render_button.isEnabled()
    finally:
        w.close()
        app.processEvents()


@pytest.mark.parametrize('confirm',[False,True])
def test_force_stop_needs_confirmation_and_runs_checks_off_gui(tmp_path,monkeypatch,confirm):
    from PySide6 import QtWidgets as W
    from mmd_bridge.app import Window
    from tests.test_desktop import _drain
    import threading
    monkeypatch.setenv('MMDBRIDGE_HOME',str(tmp_path/'home'))
    monkeypatch.setattr(Window,'scan',lambda self:None)
    app = W.QApplication.instance() or W.QApplication([])
    w=Window()
    w.timer.stop()
    calls=[]
    main=threading.get_ident()
    target=('job','','req',25,'editor.exe',42)
    def ask(parent,title,message,options,default):
        assert threading.get_ident()==main and default==W.QMessageBox.No
        assert 'PID 25' in message
        calls.append('confirm')
        return W.QMessageBox.Yes if confirm else W.QMessageBox.No
    def force(owner):
        assert owner==target and threading.get_ident()!=main
        calls.append('end')
    monkeypatch.setattr(W.QMessageBox,'warning',ask)
    monkeypatch.setattr(w.controller,'force_target',lambda:target)
    monkeypatch.setattr(w.controller,'force_stop',force)
    w.controller.stop_started=1
    try:
        w.confirm_force_stop()
        w.confirm_force_stop()
        _drain(w)
        _drain(w)
        assert calls==(['confirm','end'] if confirm else ['confirm'])
        assert not w.controller_transition and not w.workers
    finally:
        w.controller.stop_started=None
        w.close()
        app.processEvents()
