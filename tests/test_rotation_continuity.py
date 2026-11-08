import math
from types import SimpleNamespace as N

import pytest

from mmd_bridge import ue_frame_rate_upgrade as upgrade


def plan(values, *, ticks=None, modes=None, cuts=(), alternate=True):
    ticks = list(range(0, len(values)*800, 800)) if ticks is None else ticks
    modes = [('linear',)*3]*len(values) if modes is None else modes
    return upgrade.plan_rotation_continuity(ticks, values, modes, cuts, 800, alternate=alternate)


@pytest.mark.parametrize('axis', range(3))
@pytest.mark.parametrize('direction', [-1, 1])
def test_wrap_keeps_every_original_pose_and_subframes_follow_two_degree_path(axis, direction):
    before = [(0., 0., 0.), (0., 0., 0.)]
    before = [tuple(direction*v if a == axis else r[a] for a in range(3))
              for r, v in zip(before, (179., -179.))]
    fixed, events = plan(before)
    assert len(events) == 1
    assert fixed[1][axis] == pytest.approx(direction*181.)
    assert all(upgrade.rotation_distance(a, b) < 1e-5 for a, b in zip(before, fixed))
    for alpha in (0., .03125, .125, .25, .5, .75, .96875, 1.):
        sample = tuple(a*(1-alpha)+b*alpha for a, b in zip(*fixed))
        assert upgrade.rotation_distance(fixed[0], sample) == pytest.approx(2*alpha, abs=1e-5)
    wrong_middle = tuple((a+b)/2 for a, b in zip(*before))
    right_middle = tuple((a+b)/2 for a, b in zip(*fixed))
    assert upgrade.rotation_distance(wrong_middle, right_middle) == pytest.approx(180.)


@pytest.mark.parametrize('angles,expected', [
    ((179.,180.,-179.,-177.), (179.,180.,181.,183.)),
    ((-179.918,180.,179.970,179.9), (-179.918,-180.,-180.030,-180.1)),
])
def test_manual_half_frame_key_does_not_leave_a_spin_in_following_exposure(angles, expected):
    ticks = [7616*400, 7617*400, 7618*400, 7620*400]
    raw = [(0., 0., angle) for angle in angles]
    fixed, events = plan(raw, ticks=ticks)
    assert [row[2] for row in fixed] == pytest.approx(expected)
    assert events[0]['from_tick'] in (7616*400, 7617*400)
    assert events[0]['to_tick'] in (7617*400, 7618*400)
    assert ticks == [7616*400, 7617*400, 7618*400, 7620*400]


def test_joint_gimbal_branch_keeps_full_orientation_and_continuous_pitch():
    raw = [(0., 89., 0.), (180., 89., 180.), (180., 88., 180.)]
    fixed, events = plan(raw)
    assert fixed == [(0., 89., 0.), (0., 91., 0.), (0., 92., 0.)]
    assert events[0]['kind'] == 'euler_branch'
    for a, b in zip(raw, fixed):
        assert upgrade.rotation_distance(a, b) < 1e-5
    assert upgrade.rotation_distance((0., 90., 0.), tuple((a+b)/2 for a, b in zip(fixed[0], fixed[1]))) < 1e-5


@pytest.mark.parametrize('angles', [(0., 360., 720.), (0., 120., 240., 360.), (10., 370., 730.)])
def test_explicit_winding_is_not_shortened(angles):
    raw = [(0., 0., a) for a in angles]
    fixed, events = plan(raw)
    assert fixed == raw and not events


def test_unrelated_fixed_axis_outside_canonical_range_does_not_block_yaw_repair():
    fixed, events = plan([(360., 0., 179.), (360., 0., -179.)])
    assert fixed == [(360., 0., 179.), (360., 0., 181.)] and events


def test_identical_endpoints_separated_by_exactly_one_turn_are_ambiguous():
    with pytest.raises(ValueError, match='有意转圈'):
        plan([(0., 0., 180.), (0., 0., -180.)])


def test_real_cut_resets_unwinding_and_is_not_shortest_path_blended():
    raw = [(0., 0., 179.), (0., 0., -179.), (0., 0., -175.), (0., 0., 170.)]
    fixed, events = plan(raw, cuts=[1600])
    assert fixed[1][2] == 181.
    assert fixed[2][2] == -175.
    assert fixed[3][2] == -190.
    assert all(not row['from_tick'] < 1600 <= row['to_tick'] for row in events)


def test_deliberately_constant_rotation_is_preserved():
    raw = [(0., 0., 179.), (0., 0., -179.)]
    fixed, events = plan(raw, modes=[('constant',)*3, ('linear',)*3])
    assert fixed == raw and not events


@pytest.mark.parametrize('options', [
    {'ticks': [0, 1600]},
    {'modes': [('linear','curved','linear'), ('linear',)*3]},
])
def test_sparse_or_curved_ambiguous_repairs_stop_before_edits(options):
    raw = [(0., 0., 179.), (0., 0., -179.)]
    with pytest.raises(ValueError, match='需复核'):
        plan(raw, **options)
    assert raw[1][2] == -179.


def test_large_motion_with_ambiguous_winding_is_not_guessed():
    with pytest.raises(ValueError, match='大角度'):
        plan([(0., 0., 100.), (0., 0., -100.)])


@pytest.mark.parametrize('invalid', [math.nan, math.inf, -math.inf])
def test_invalid_rotation_is_rejected(invalid):
    with pytest.raises(ValueError, match='无效'):
        plan([(0., invalid, 0.)])


class Key:
    def __init__(self, tick, value, mode='linear'):
        self.tick, self.value, self.mode = tick, value, mode
    def get_time(self, **kwargs): return N(frame_number=N(value=self.tick), sub_frame=0.)
    def get_value(self): return self.value
    def set_value(self, value): self.value = value
    def get_interpolation_mode(self): return self.mode


class Channel:
    def __init__(self, points=(), default=0.):
        self.keys = [Key(*point) for point in points]
        self.default = default
    def get_keys(self): return self.keys
    def get_default(self): return self.default


class Section:
    def __init__(self, rotations, blend='Absolute', quaternion=False):
        self.channels = [Channel() for _ in range(3)] + rotations + [Channel(default=1.) for _ in range(3)]
        self.blend, self.quaternion = blend, quaternion
    def get_all_channels(self): return self.channels
    def get_blend_type(self): return N(export_text=lambda: self.blend)
    def get_editor_property(self, name):
        assert name == 'use_quaternion_interpolation'
        return self.quaternion


class TransformTrack:
    def __init__(self, sections): self.sections = sections
    def get_sections(self): return self.sections
    def get_display_name(self): return 'transform'


def scene(monkeypatch, sections):
    native = N(MovieScene3DTransformTrack=TransformTrack, MovieSceneTimeUnit=N(TICK_RESOLUTION='tick'),
               RichCurveInterpMode=N(RCIM_LINEAR='linear', RCIM_CONSTANT='constant'))
    monkeypatch.setattr(upgrade, 'u', native)
    camera = N(get_name=lambda: 'camera', get_tracks=lambda: [TransformTrack(sections)])
    monkeypatch.setattr(upgrade, 'camera_bindings', lambda *args: (camera, [camera]))
    return N(get_tick_resolution=lambda: 24000)


def test_native_plan_preserves_add_track_and_repairs_unequal_key_grids(monkeypatch):
    yaw = Channel([(0,179.), (400,180.), (800,-179.), (1600,-177.)])
    base = Section([Channel([(0,0.), (800,0.), (1600,0.)]), Channel(), yaw])
    additive = Section([Channel(), Channel(), Channel([(0,0.), (800,360.)])], blend='Additive')
    sequence = scene(monkeypatch, [base, additive])
    plans = upgrade._rotation_actions(sequence, None, [], 30)
    assert len(plans) == 1
    assert [(tick, axis, after) for key, before, after, tick, axis in plans[0]['changes']] == [(800,2,181.), (1600,2,183.)]
    assert [key.value for key in yaw.keys] == [179.,180.,-179.,-177.]
    assert [key.value for key in additive.channels[5].keys] == [0.,360.]


def test_hand_added_midframe_add_compensation_is_a_conflict_not_a_second_correction(monkeypatch):
    base = Section([Channel(), Channel(), Channel([(0,-179.),(800,179.)])])
    additive = Section([Channel(),Channel(),Channel([(400,180.)])],blend='Additive')
    sequence = scene(monkeypatch,[base,additive])
    with pytest.raises(ValueError, match='补偿关系'):
        upgrade._rotation_actions(sequence,None,[],30)
    assert [key.value for key in base.channels[5].keys] == [-179.,179.]
    assert additive.channels[5].keys[0].value == 180.


def test_default_axis_that_would_need_a_gimbal_branch_key_is_rejected(monkeypatch):
    base = Section([Channel(), Channel([(0,89.),(800,89.)]), Channel([(0,0.),(800,180.)])])
    sequence = scene(monkeypatch, [base])
    # This one is a genuine 180-degree yaw change, not an equivalent coupled branch.
    assert not upgrade._rotation_actions(sequence, None, [], 30)


def test_existing_quaternion_section_is_preserved_and_cannot_fake_a_constant_cut(monkeypatch):
    base = Section([Channel(), Channel(), Channel([(0,179.),(800,-179.)])], quaternion=True)
    sequence = scene(monkeypatch, [base])
    assert not upgrade._rotation_actions(sequence, None, [], 30)
    with pytest.raises(ValueError, match='四元数插值'):
        upgrade._rotation_actions(sequence, None, [{'cut_tick': 800}], 30)


def test_whole_section_with_curved_tangents_is_never_rewritten_automatically(monkeypatch):
    base = Section([Channel([(0,0.),(800,0.),(1600,0.,'curved')]), Channel(),
                    Channel([(0,179.),(800,-179.),(1600,-178.)])])
    sequence = scene(monkeypatch, [base])
    with pytest.raises(ValueError, match='三次曲线'):
        upgrade._rotation_actions(sequence, None, [], 30)


def test_native_readback_detects_wrong_subframe_curve(monkeypatch):
    base = Section([Channel(), Channel(), Channel([(0,179.),(800,-179.)])])
    sequence = scene(monkeypatch, [base])
    plans = upgrade._rotation_actions(sequence, None, [], 30)
    monkeypatch.setattr(upgrade, '_sample_rotation_ticks', lambda sequence, channels, start, end: [(0.,0.,0.)]*(end-start))
    with pytest.raises(ValueError, match='原生子帧朝向'):
        upgrade._apply_rotation_actions(sequence, plans, 60)


def test_rotation_key_times_and_scalar_defaults_are_preserved_on_apply(monkeypatch):
    yaw = Channel([(0,179.),(800,-179.),(1600,-178.)])
    base = Section([Channel(default=0.), Channel(default=3.), yaw])
    sequence = scene(monkeypatch, [base])
    plans = upgrade._rotation_actions(sequence, None, [], 30)
    def native_reference(sequence, channels, start, end):
        def value(tick):
            if tick <= 0: return 179.
            if tick <= 800: return 179.+tick/400.
            if tick <= 1600: return 181.+(tick-800)/800.
            return 182.
        return [(0.,3.,value(tick)) for tick in range(start, end)]
    monkeypatch.setattr(upgrade, '_sample_rotation_ticks', native_reference)
    report = upgrade._apply_rotation_actions(sequence, plans, 60)
    assert report['native_orientation_samples'] > 800
    assert [key.tick for key in yaw.keys] == [0,800,1600]
    assert [key.value for key in yaw.keys] == [179.,181.,182.]
    assert base.channels[4].get_default() == 3.


@pytest.mark.parametrize('version', ['', 'future-version'])
def test_rotation_only_repair_rejects_unknown_history_before_writing(monkeypatch, version):
    assets = N(get_metadata_tag=lambda *args: version,
               duplicate_asset=lambda *args: pytest.fail('Must not create an asset'))
    monkeypatch.setattr(upgrade,'u',N(EditorAssetLibrary=assets))
    with pytest.raises(ValueError, match='已有升帧结果'):
        upgrade.repair_rotation_copy(object(),None)


def test_rotation_only_repair_rejects_incomplete_history_before_writing(monkeypatch):
    assets = N(get_metadata_tag=lambda seq, key: '1' if key == 'FrameRateUpgradeVersion' else '{}',
               duplicate_asset=lambda *args: pytest.fail('Must not create an asset'))
    monkeypatch.setattr(upgrade,'u',N(EditorAssetLibrary=assets))
    with pytest.raises(ValueError, match='缺项'):
        upgrade.repair_rotation_copy(object(),None)
