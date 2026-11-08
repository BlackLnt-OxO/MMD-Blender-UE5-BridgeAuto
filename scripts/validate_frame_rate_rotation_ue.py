"""UE-native rotation regression. Run only in an owned, isolated fixture project."""
import json
import math
from pathlib import Path
import sys
import traceback
import uuid

import unreal as u

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from mmd_bridge import ue_frame_rate_upgrade as upgrade

PROJECT = Path(u.Paths.project_dir()).resolve()
MARKER = PROJECT.parent / 'fixture.json'
assert MARKER.is_file(), 'Create an isolated fixture project first; never run on a production project.'
OPTIONS = json.loads(MARKER.read_text(encoding='utf-8'))
assert Path(OPTIONS['project']).parent.resolve() == PROJECT and OPTIONS['purpose'] == 'rotation_continuity_regression'
RUN = uuid.uuid4().hex[:10]
REPORT = PROJECT.parent / ('native_rotation_'+RUN+'.json')
report = {'status': 'running', 'engine': u.SystemLibrary.get_engine_version(), 'cases': []}


def write():
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def keyed_values(section):
    return [[(upgrade._ticks(key), float(key.get_value()), str(key.get_interpolation_mode()))
             for key in channel.get_keys()] for channel in section.get_all_channels()]


def quat_error(actual, expected):
    q = upgrade.rotation_quaternion(expected)
    dot = abs(sum(a*b for a, b in zip((actual.x,actual.y,actual.z,actual.w), q)))
    return 0. if dot > 1-1e-12 else math.degrees(2*math.acos(min(1.,dot)))


try:
    world = u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world()
    actors = u.get_editor_subsystem(u.EditorActorSubsystem)
    tools = u.AssetToolsHelpers.get_asset_tools()
    root = '/Game/MMDBridgeTests/RotationContinuity/Run_'+RUN
    assert u.EditorLoadingAndSavingUtils.save_map(world,root+'/Map')
    report['map'] = root+'/Map'
    # Match the pure-math convention against Unreal, including both Euler branches.
    for roll,pitch,yaw in ((0,0,0),(17,28,179),(-17,-88,-179),(180,89,180),(360,370,720)):
        actual = u.Rotator(pitch=pitch,yaw=yaw,roll=roll).quaternion()
        assert quat_error(actual,(roll,pitch,yaw)) < 1e-5

    cases = [
        ('wrap', [(7616,(0.,0.,179.)), (7618,(0.,0.,-179.)), (7620,(0.,0.,-177.))], [], False, 7.25),
        ('manual_half', [(7616,(0.,0.,-179.)), (7617,(0.,0.,180.)), (7618,(0.,0.,179.)), (7620,(0.,0.,177.))], [], True, 0.),
        ('gimbal', [(7616,(0.,89.,0.)), (7618,(180.,89.,180.)), (7620,(180.,88.,180.))], [], False, 0.),
        ('winding', [(7616,(0.,0.,0.)), (7618,(0.,0.,360.)), (7620,(0.,0.,720.))], [], False, 0.),
        ('cut', [(7616,(0.,0.,179.)), (7618,(0.,0.,-179.)), (7620,(0.,0.,-177.))], [7618], False, 0.),
    ]
    for name, points, cuts, unequal, add_yaw in cases:
        camera = actors.spawn_actor_from_class(u.CineCameraActor,u.Vector())
        source = tools.create_asset(name, root+'/'+name, u.LevelSequence,u.LevelSequenceFactoryNew())
        assert source
        source.set_display_rate(u.FrameRate(60,1))
        source.set_tick_resolution_directly(u.FrameRate(24000,1))
        source.set_playback_start(7614)
        source.set_playback_end(7624)
        binding = source.add_possessable(camera)
        track = binding.add_track(u.MovieScene3DTransformTrack)
        section = track.add_section()
        section.set_range(7614,7624)
        section.set_blend_type(u.MovieSceneBlendType.ABSOLUTE)
        channels = list(section.get_all_channels())
        for i,channel in enumerate(channels):
            channel.set_default(1. if i >= 6 else 0.)
        for frame,rotation in points:
            if name == 'manual_half' and frame == 7617:
                continue
            for axis,value in enumerate(rotation):
                if unequal and frame == 7617 and axis != 2:
                    continue
                channels[axis+3].add_key(u.FrameNumber(frame*400),value,
                    interpolation=u.MovieSceneKeyInterpolation.LINEAR,time_unit=u.MovieSceneTimeUnit.TICK_RESOLUTION)
        additive = track.add_section()
        additive.set_range(7614,7624)
        additive.set_blend_type(u.MovieSceneBlendType.ADDITIVE)
        for i,channel in enumerate(additive.get_all_channels()):
            channel.set_default(1. if i >= 6 else add_yaw if i == 5 else 0.)
        cut = source.add_track(u.MovieSceneCameraCutTrack).add_section()
        cut.set_range(7614,7624)
        cut.set_camera_binding_id(source.get_binding_id(binding))
        if name == 'manual_half':
            u.EditorAssetLibrary.set_metadata_tag(source,'FrameRateUpgradeVersion','1')
            u.EditorAssetLibrary.set_metadata_tag(source,'FrameRateUpgradeReport',json.dumps({'original_fps':30,'jumps':[]}))
        u.EditorAssetLibrary.set_metadata_tag(source,'UserTestNote','preserve manual metadata')
        assert u.EditorAssetLibrary.save_loaded_asset(source,False)
        source_file = PROJECT/'Content'/root.removeprefix('/Game/')/name/(name+'.uasset')
        source_bytes = source_file.read_bytes()
        if name == 'manual_half':
            channels[5].add_key(u.FrameNumber(7617*400),180.,interpolation=u.MovieSceneKeyInterpolation.LINEAR,
                                time_unit=u.MovieSceneTimeUnit.TICK_RESOLUTION)
        baseline = keyed_values(section)
        queue = u.get_editor_subsystem(u.MoviePipelineQueueSubsystem).get_queue()
        job = queue.allocate_new_job(u.MoviePipelineExecutorJob)
        job.set_editor_property('sequence',u.SoftObjectPath(source.get_path_name()))
        config = job.get_configuration()
        aa = config.find_or_add_setting_by_class(u.MoviePipelineAntiAliasingSetting)
        aa.set_editor_property('temporal_sample_count',4)
        aa.set_editor_property('spatial_sample_count',2)
        shutter = config.find_or_add_setting_by_class(u.MoviePipelineCameraSetting)
        shutter.set_editor_property('shutter_timing',u.MoviePipelineShutterTiming.FRAME_OPEN)
        result, info = (upgrade.repair_rotation_copy(source,world) if name == 'manual_half'
                        else upgrade.upgrade(source, world, cuts, 30,60))
        assert keyed_values(section) == baseline and source_file.read_bytes() == source_bytes
        assert info['key_count_before'] == info['key_count_after']
        assert upgrade._key_count(result) == upgrade._key_count(source)
        assert result.get_path_name() in job.get_editor_property('sequence').export_text()
        assert aa.temporal_sample_count == 4 and aa.spatial_sample_count == 2
        assert shutter.shutter_timing == u.MoviePipelineShutterTiming.FRAME_OPEN
        result_binding, _ = upgrade.camera_bindings(result, world)
        assert u.EditorAssetLibrary.get_metadata_tag(result,'UserTestNote') == 'preserve manual metadata'
        assert u.EditorAssetLibrary.get_metadata_tag(result,'FrameRateUpgradeVersion') == ('1' if name=='manual_half' else '2')
        backup = u.load_asset(info['backup'])
        assert u.EditorAssetLibrary.get_metadata_tag(backup,'UserTestNote') == 'preserve manual metadata'
        backup_binding,_ = upgrade.camera_bindings(backup,world)
        backup_base = next(s for t in backup_binding.get_tracks() if isinstance(t,u.MovieScene3DTransformTrack)
                           for s in t.get_sections() if upgrade._absolute(s))
        assert keyed_values(backup_base) == baseline
        result_sections = next(t for t in result_binding.get_tracks() if isinstance(t,u.MovieScene3DTransformTrack)).get_sections()
        result_base = next(s for s in result_sections if upgrade._absolute(s))
        result_add = next(s for s in result_sections if not upgrade._absolute(s))
        assert keyed_values(result_add) == keyed_values(additive)
        assert result_add.get_all_channels()[5].get_default() == add_yaw
        assert not result_base.get_editor_property('use_quaternion_interpolation')
        player, playback_actor = u.LevelSequencePlayer.create_level_sequence_player(world,result,u.MovieSceneSequencePlaybackSettings())
        maximum = 0.
        roundtrip_maximum = 0.
        worst = None
        for step in range(81):
            frame = 7616 + step/32.
            params = u.MovieSceneSequencePlaybackParams(
                frame=u.FrameTime(frame_number=u.FrameNumber(math.floor(frame)),sub_frame=frame-math.floor(frame)),
                position_type=u.MovieScenePositionType.FRAME,update_method=u.UpdatePositionMethod.JUMP)
            player.set_playback_position(params)
            if name == 'wrap':
                expected = (0.,0.,179.+(frame-7616)+add_yaw)
            elif name == 'manual_half':
                expected = (0.,0.,-179.-(frame-7616))
            elif name == 'gimbal':
                expected = (0.,89.+min(frame-7616,2.)+max(frame-7618,0.)/2.,0.)
            elif name == 'winding':
                expected = (0.,0.,(frame-7616)*180.)
            else:
                expected = (0.,0.,179. if frame < 7618 else -179.+(frame-7618))
            actual = camera.get_actor_transform().rotation
            error = quat_error(actual,expected)
            if error >= maximum:
                worst = {'frame':frame,'expected_euler':expected,'actual_quaternion':[actual.x,actual.y,actual.z,actual.w]}
            maximum = max(maximum,error)
            canonical = u.Rotator(roll=expected[0],pitch=expected[1],yaw=expected[2]).quaternion().rotator()
            roundtrip_maximum = max(roundtrip_maximum,quat_error(actual,(canonical.roll,canonical.pitch,canonical.yaw)))
        # UE snaps quaternion->Euler conversions close to +/-90 pitch (its
        # SINGULARITY_THRESHOLD is 0.4999995). Keep that native tolerance visible.
        assert maximum < (.1 if name == 'gimbal' else .002), (name,maximum,worst)
        assert roundtrip_maximum < .002, (name,roundtrip_maximum,worst)
        player.stop()
        actors.destroy_actor(playback_actor)
        report['cases'].append({'name':name,'sequence':result.get_path_name(),
            'runtime_subframe_samples':81,'maximum_quaternion_error_degrees':maximum,
            'maximum_error_against_ue_canonicalization_degrees':roundtrip_maximum,'worst_sample':worst,
            'source_unchanged':True,'add_unchanged':True,'metadata_preserved':True,
            'unsaved_manual_key_preserved':name=='manual_half','rotation_continuity':info['rotation_continuity']})
        write()
    assert u.EditorLoadingAndSavingUtils.save_map(world,root+'/Map')
    # A real saved stage copy is optional evidence; it is never bound to the production map.
    saved = u.load_asset('/Game/Scenes/A_Composite_final_01/Sequences/_CutBakerBackups/LS_MMD_Bake_20261029_120549_60fps')
    if saved:
        cut_track = next(t for t in saved.get_tracks() if isinstance(t,u.MovieSceneCameraCutTrack))
        camera_id = cut_track.get_sections()[0].get_camera_binding_id().get_editor_property('guid').export_text()
        saved_root = next(b for b in saved.get_bindings() if upgrade._guid(b) == camera_id)
        saved_base = max((s for t in saved_root.get_tracks() if isinstance(t,u.MovieScene3DTransformTrack)
                          for s in t.get_sections() if upgrade._absolute(s)),
                         key=lambda s:max(len(c.get_keys()) for c in s.get_all_channels()))
        saved_channels = list(saved_base.get_all_channels())[3:6]
        samples = upgrade._sample_rotation_ticks(saved,saved_channels,7616*400,7618*400+1)
        report['historical_stage_7616_7618'] = {'scope':'saved copy, not the currently edited sequence',
            'samples':{str(frame):samples[(frame-7616)*400] for frame in (7616,7617,7618)}}
        original_resolver = upgrade.camera_bindings
        def fixture_bindings(sequence, world):
            track = next(t for t in sequence.get_tracks() if isinstance(t,u.MovieSceneCameraCutTrack))
            selected = track.get_sections()[0].get_camera_binding_id().get_editor_property('guid').export_text()
            bindings = list(sequence.get_bindings())
            actor_binding = next(b for b in bindings if upgrade._guid(b) == selected)
            children = [b for b in bindings if b.get_parent() and b.get_parent().is_valid()
                        and upgrade._guid(b.get_parent()) == selected]
            return actor_binding,[actor_binding,*children]
        try:
            # Explicit fixture binding only; production actors and map remain unloaded.
            upgrade.camera_bindings = fixture_bindings
            fixed, fixed_info = upgrade.repair_rotation_copy(saved,world)
            fixed_root,_ = fixture_bindings(fixed,world)
            fixed_base = max((s for t in fixed_root.get_tracks() if isinstance(t,u.MovieScene3DTransformTrack)
                              for s in t.get_sections() if upgrade._absolute(s)),
                             key=lambda s:max(len(c.get_keys()) for c in s.get_all_channels()))
            fixed_samples = upgrade._sample_rotation_ticks(fixed,list(fixed_base.get_all_channels())[3:6],7616*400,7618*400+1)
            assert upgrade._key_count(saved) == upgrade._key_count(fixed)
            assert max(upgrade.rotation_distance(fixed_samples[0], pose) for pose in fixed_samples) < 1.
            assert max(upgrade.rotation_distance(a,b) for a,b in zip(fixed_samples,fixed_samples[1:])) < .01
            report['historical_stage_7616_7618']['after_samples'] = {str(frame):fixed_samples[(frame-7616)*400] for frame in (7616,7617,7618)}
            report['historical_stage_7616_7618']['repair_report'] = fixed_info
        finally:
            upgrade.camera_bindings = original_resolver
    report['status'] = 'passed'
except Exception:
    report.update(status='failed',error=traceback.format_exc())
    raise
finally:
    write()
    print(json.dumps({'status':report['status'],'report':str(REPORT)},ensure_ascii=True))
    u.SystemLibrary.quit_editor()
