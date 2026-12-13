"""PMX-only tasks must never acquire dummy VMDs or relax old animation checks."""
from dataclasses import replace
from pathlib import Path

import pytest

from mmd_bridge import desktop_flow
from mmd_bridge.blender_validate import roundtrip_ready
from mmd_bridge.controller import Controller
from mmd_bridge.core import (Job, Settings, atomic_json, check_character_mode, file_hash,
                             model_only_job, recoverable_ue_asset_packages)
from mmd_bridge.orchestration import assembly_manifest, create_parent, module_settings


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv('MMDBRIDGE_HOME', str(tmp_path/'home'))
    for f in ['main.pmx', 'second.pmx', 'blender.exe']:
        (tmp_path/f).write_bytes(b'PMX ')
    return Settings(flow='character', model=str(tmp_path/'main.pmx'), blender=str(tmp_path/'blender.exe'),
                    character_backend='mmdbridge_fbx', character_output_dir=str(tmp_path))


def receipt(job):
    data = job.data
    model = job.folder/'model.fbx'
    model.write_bytes(b'mesh')
    identity = dict(job_id=data['id'], asset_id=data['asset_id'], model_only_version=1)
    doc = dict(identity, materials=[], fps=30, frame_range=[0,0],
               files={'model':dict(path=str(model),sha256=file_hash(model))})
    atomic_json(job.folder/'manifest.json', doc)
    atomic_json(job.folder/'blender_roundtrip.json', dict(identity, bones=2, meshes=1, success=True,
                                                        file_hashes={'model':file_hash(model)}))
    return doc


def test_direct_and_resumed_export_skip_bake(cfg, monkeypatch):
    launches = []
    monkeypatch.setattr('mmd_bridge.controller.ensure_blender_job_stopped', lambda _: None)
    monkeypatch.setattr(Controller, 'launch_blender', lambda self, mode: launches.append(mode))
    c = Controller()
    job = c.start(cfg)
    assert c.bake_thread is None and launches == ['character']
    assert model_only_job(job.data) and set(job.data['inputs']) == {'model'}
    assert job.data['vmds'] == {}
    c = Controller()
    c.resume(job.folder)
    assert launches == ['character', 'character'] and c.bake_thread is None
    m = receipt(job)
    assert c.exports_ready()
    c = Controller()
    c.resume(job.folder)
    assert c.exports_ready() and len(launches) == 2
    assert not any(x.endswith('AN_Motion') for x in recoverable_ue_asset_packages('/Game/Test', m, {}))
    assert not roundtrip_ready(job.folder, dict(m, job_id='other'))
    Path(m['files']['model']['path']).write_bytes(b'changed')
    assert not c.exports_ready()


def test_mode_is_explicit_and_bound_to_job(cfg,tmp_path):
    job = Job.create(tmp_path, cfg)
    data = job.data
    m = receipt(job)
    damaged = dict(data)
    del damaged['model_only_version']
    assert not model_only_job(damaged)
    with pytest.raises(ValueError):
        check_character_mode(damaged, m)
    for bad in (dict(m, files=dict(m['files'], animation={})), dict(m, asset_id='other')):
        with pytest.raises(ValueError):
            check_character_mode(data, bad)
    with pytest.raises(ValueError):
        model_only_job(dict(data, settings=dict(data['settings'], motion='extra.vmd')))
    atomic_json(job.folder/'blender_roundtrip.json', {'success': True})
    assert not roundtrip_ready(job.folder, m)


def test_mixed_preflight(cfg, tmp_path):
    cfg = replace(cfg, flow='auto', additional_characters=[
        dict(model=str(tmp_path/'second.pmx'), motion='missing.vmd')])
    planned = list(module_settings(cfg))
    assert [x[0] for x in planned] == ['character_0001','character_0002']
    checks = desktop_flow.preflight(cfg)
    assert checks[0][1] and not checks[1][1] and 'MikuMikuDance' in str(checks[1])
    cfg.additional_characters[0]['motion'] = ''
    assert all(item[1] for item in desktop_flow.preflight(cfg))
    with pytest.raises(ValueError, match='PMX 模型'):
        replace(cfg, model='', motion='missing.vmd').validate()


def test_parent_requires_model_only_ue_proof(cfg):
    parent = create_parent(replace(cfg,flow='auto'))
    child = Job.create(parent.folder/'modules',cfg)
    receipt(child)
    data = parent.data
    data['module_jobs'][0].update(job=str(child.folder),state='needs_review')
    atomic_json(parent.path,data)
    report = dict(job_id=child.data['id'], assets=dict(mesh='sk', skeleton='s',level='map'))
    path = child.folder/'ue_report.json'
    atomic_json(path,report)
    with pytest.raises(ValueError, match='仅模型'):
        assembly_manifest(parent)
    report.update(checks={'model_only_version':1})
    atomic_json(path,report)
    char = assembly_manifest(parent)['characters'][0]
    assert char['model_only_version']==1 and 'animation' not in char['reuse_assets']


def test_window_optional_motion(cfg,monkeypatch):
    from PySide6 import QtWidgets as W
    from mmd_bridge.app import Window
    app = W.QApplication.instance() or W.QApplication([])
    monkeypatch.setattr(Window,'scan',lambda self:None)
    w = Window()
    w.timer.stop()
    try:
        w.apply_settings(dict(model=cfg.model,blender=cfg.blender,character_backend=cfg.character_backend))
        w._update_main_start_button_state()
        assert '仅模型' in w.scope_summary.toolTip()
        assert w.start_button.isEnabled() and w.full_button.isEnabled()
        for mode in ('auto','character'):
            assert desktop_flow.preflight(w.flow_settings(mode))[0][1]
        w.apply_settings(dict(multi_character_mode=True,additional_characters=[
            dict(model=cfg.model,motion='motion.vmd')]))
        w._update_main_start_button_state()
        assert '1 个仅模型' in w.scope_summary.toolTip()
    finally:
        w.deleteLater()
        app.processEvents()


def test_geometry_approval_and_stale_motion_files(cfg, monkeypatch):
    from mmd_bridge.character_geometry import geometry_input_settings
    launches = []
    monkeypatch.setattr(Controller, 'launch_blender', lambda self, mode: launches.append(mode))
    monkeypatch.setattr(Controller, '_begin_geometry_review',
                        lambda self: self.job.status('geometry_review_ready', 'ok'))
    monkeypatch.setattr(Controller, '_geometry_review_current', lambda self: True)
    c = Controller()
    job = c.start(replace(cfg, character_geometry_mode='local_subdivision'))
    assert not launches
    atomic_json(job.folder/'effective.json', dict(effective_model='other.pmx',effective_motion='other.vmd'))
    result = geometry_input_settings(job.data['settings'], job.folder)
    assert result['model'] == cfg.model and not result['motion']
    c.poll()
    assert launches == ['character'] and c.bake_thread is None
