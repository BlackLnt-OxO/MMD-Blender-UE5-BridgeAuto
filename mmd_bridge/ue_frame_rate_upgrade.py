"""Sparse Sequencer frame-rate upgrade: hold camera jumps and move existing keys.

No actor, animation, or per-frame camera baking. Tick times remain authoritative.
"""
from __future__ import annotations

import datetime
import json
import math
from fractions import Fraction

try:
    import unreal as u
except ImportError:
    u = None

VERSION = '2'


def rotation_quaternion(rotation):
    """UE Rotator convention, in channel order (roll, pitch, yaw), not xyz position."""
    if len(rotation) != 3 or not all(math.isfinite(v) for v in rotation):
        raise ValueError('相机旋转包含无效数值')
    sr, sp, sy = [math.sin(math.radians(v) / 2) for v in rotation]
    cr, cp, cy = [math.cos(math.radians(v) / 2) for v in rotation]
    return (cr*sp*sy - sr*cp*cy, -cr*sp*cy - sr*cp*sy,
            cr*cp*sy - sr*sp*cy, cr*cp*cy + sr*sp*sy)


def rotation_distance(a, b):
    """Compare physical orientations; q/-q and equivalent Euler branches agree."""
    qa, qb = rotation_quaternion(a), rotation_quaternion(b)
    dot = abs(sum(x*y for x, y in zip(qa, qb)))
    return 0. if dot > 1 - 1e-12 else math.degrees(2*math.acos(min(1., dot)))


def _euler_family(rotation, alternate):
    r, p, y = rotation
    return (r + 180., 180. - p, y + 180.) if alternate else tuple(rotation)


def plan_rotation_continuity(ticks, rotations, modes, cut_ticks, max_gap, *, alternate=True):
    """Repair dense canonical branch changes, preserving explicit winding and cuts.

    No key insertion or shortest-path rewrite of arbitrary animation. Curved,
    sparse or large ambiguous transitions must be reviewed before assets change.
    """
    if not (len(ticks) == len(rotations) == len(modes)) or any(b <= a for a, b in zip(ticks, ticks[1:])):
        raise ValueError('相机旋转关键帧时间必须唯一并递增')
    if not ticks:
        return [], []
    for rotation in rotations:
        rotation_quaternion(rotation)
    corrected = [tuple(rotations[0])]
    branch, offset, events = False, (0., 0., 0.), []
    cuts = sorted(cut_ticks)
    for i in range(1, len(ticks)):
        raw, previous_raw, previous = tuple(rotations[i]), rotations[i-1], corrected[-1]
        crossed_cut = any(ticks[i-1] < cut <= ticks[i] for cut in cuts)
        if crossed_cut or all(mode == 'constant' for mode in modes[i-1]):
            branch, offset = False, (0., 0., 0.)
            corrected.append(raw)
            continue
        base = tuple(v + shift for v, shift in zip(_euler_family(raw, branch), offset))
        candidates = []
        for family in ((False, True) if alternate else (False,)):
            values = _euler_family(raw, family)
            nearest = tuple(v + 360.*round((p-v)/360.) for p, v in zip(previous, values))
            candidates.append((max(abs(v-p) for v, p in zip(nearest, previous)),
                               sum((v-p)**2 for v, p in zip(nearest, previous)), family, nearest))
        _, _, family, best = min(candidates, key=lambda item: item[:2])
        base_cost = max(abs(v-p) for v, p in zip(base, previous))
        best_cost = max(abs(v-p) for v, p in zip(best, previous))
        changed_axes = [a for a in range(3) if abs(best[a]-base[a]) > 1e-6]
        explicit_winding = any(abs(r[a]) > 180. + 1e-6 for r in (raw, previous_raw) for a in changed_axes)
        if (changed_axes and not explicit_winding and base_cost > 180. and best_cost > 90.
            and base_cost-best_cost > 1e-6 and not all(modes[i-1][a] == 'constant' for a in changed_axes)):
            raise ValueError(f'相机旋转 tick {ticks[i-1]} → {ticks[i]} 存在大角度圈数歧义，需复核，未自动改写')
        if changed_axes and base_cost - best_cost >= 120. and not explicit_winding:
            label = f'tick {ticks[i-1]} → {ticks[i]}'
            if all(modes[i-1][a] == 'constant' for a in changed_axes):
                # A deliberately stepped rotation is not an interpolation defect.
                best, family = base, branch
            elif (rotation_distance(previous_raw, raw) < 1e-8
                  and any(abs(raw[a]-previous_raw[a]) >= 360.-1e-6 for a in changed_axes)):
                raise ValueError(f'相机旋转 {label} 的端点朝向相同但相差整圈，无法分辨跨界与有意转圈，需复核')
            elif (ticks[i]-ticks[i-1] > max_gap or rotation_distance(previous, raw) > 90.
                  or any(mode not in ('linear', 'constant') for mode in modes[i-1])
                  or any(modes[i-1][a] == 'constant' for a in changed_axes)):
                raise ValueError(f'相机旋转 {label} 存在稀疏、大角度或手调曲线歧义，需复核，未自动改写')
            else:
                branch = family
                offset = tuple(v-b for v, b in zip(best, _euler_family(raw, family)))
                events.append({'from_tick': ticks[i-1], 'to_tick': ticks[i],
                               'kind': 'euler_branch' if family else 'angle_wrap',
                               'orientation_delta_degrees': rotation_distance(previous, raw)})
                base = best
        if rotation_distance(raw, base) > 1e-5:
            raise ValueError('旋转连续化改变了原关键帧的真实朝向，已停止')
        corrected.append(base)
    return corrected, events


def rate(value):
    if isinstance(value, (list, tuple)):
        return Fraction(*value)
    if hasattr(value, 'numerator') and hasattr(value, 'denominator'):
        return Fraction(value.numerator, value.denominator)
    return Fraction(value)


def jump_plan(cut_frames, display_rate, tick_rate, original_fps=30, target_fps=60):
    """Cut is the first new pose. Only the preceding original frame is delayed."""
    display, ticks, original, target = map(rate, (display_rate, tick_rate, original_fps, target_fps))
    if min(display, ticks, original, target) <= 0 or target <= original:
        raise ValueError('目标帧率必须高于原始关键帧率')
    rows = []
    for frame in sorted(set(cut_frames)):
        cut = Fraction(frame) * ticks / display
        prior, delayed = cut - ticks / original, cut - ticks / target
        if any(t.denominator != 1 for t in (cut, prior, delayed)):
            raise ValueError(f'切点 {frame} 不能由当前 tick resolution 精确表示')
        rows.append({'cut_frame': frame, 'cut_tick': int(cut), 'prior_tick': int(prior),
                     'delayed_tick': int(delayed), 'target_cut_frame': float(cut / ticks * target),
                     'target_prior_frame': float(prior / ticks * target),
                     'target_delayed_frame': float(delayed / ticks * target)})
    return rows


def plan_key_moves(existing_ticks, jumps):
    """No missing-key insertion, neighbour deletion, or collision overwriting."""
    occupied = set(existing_ticks)
    moves = []
    for row in jumps:
        old, new = row['prior_tick'], row['delayed_tick']
        if old not in occupied:
            continue
        if new in occupied and new != old:
            raise ValueError(f'关键帧冲突：tick {old} 的目标 tick {new} 已有关键帧')
        moves.append((old, new))
    if len({new for old, new in moves}) != len(moves):
        raise ValueError('多个原关键帧指向同一目标时间')
    return moves


def _guid(binding):
    return binding.get_id().export_text()


def camera_bindings(sequence, world):
    cut_tracks = [t for t in sequence.get_tracks() if isinstance(t, u.MovieSceneCameraCutTrack)]
    sections = [s for t in cut_tracks for s in t.get_sections()]
    if len(sections) > 1:
        raise ValueError('Frame Rate Upgrade 需要未切分序列；请打开切分前的备份，现有分镜会保留')
    if not sections:
        raise ValueError('请先给原相机设置覆盖播放范围的一段 Camera Cut；升帧工具不会创建或切分相机段')
    selected = sections[0].get_camera_binding_id().get_editor_property('guid').export_text() if sections else None
    bindings = list(sequence.get_bindings())
    candidates = []
    parents = {}
    for b in bindings:
        parent = b.get_parent()
        if parent and parent.is_valid():
            parents[_guid(b)] = _guid(parent)
        if not any(isinstance(t, u.MovieScene3DTransformTrack) for t in b.get_tracks()):
            continue
        if any(isinstance(o, u.CameraActor) for o in sequence.locate_bound_objects(b, world)):
            candidates.append(b)
    selected_bindings = [b for b in candidates if _guid(b) in (selected, parents.get(selected))]
    if len(selected_bindings) != 1:
        raise ValueError('Camera Cut 未明确绑定可编辑的动画相机；请修复绑定后重试，不会猜选其它相机')
    root = selected_bindings[0]
    group = [root]
    for b in bindings:
        parent = b.get_parent()
        if parent and parent.is_valid() and _guid(parent) == _guid(root):
            group.append(b)
    return root, group


def _absolute(section):
    return 'Absolute' in section.get_blend_type().export_text()


def _channels(bindings):
    for binding in bindings:
        for track in binding.get_tracks():
            for section in track.get_sections():
                for channel in section.get_all_channels():
                    yield binding, track, section, channel


def _ticks(key):
    time = key.get_time(time_unit=u.MovieSceneTimeUnit.TICK_RESOLUTION)
    if abs(time.sub_frame) > 1e-6:
        raise ValueError('关键帧包含不能精确移动的分数 tick')
    return time.frame_number.value


def _rotation_mode(key):
    mode = key.get_interpolation_mode()
    if mode == u.RichCurveInterpMode.RCIM_LINEAR:
        return 'linear'
    if mode == u.RichCurveInterpMode.RCIM_CONSTANT:
        return 'constant'
    return 'curved'


def _rotation_actions(sequence, world, jumps, original_fps):
    """Read-only plan. Never edit Add tracks, defaults, or insert missing keys."""
    _, group = camera_bindings(sequence, world)
    cut_ticks = [row['cut_tick'] for row in jumps]
    max_gap = rate(sequence.get_tick_resolution()) / rate(original_fps)
    plans = []
    for binding in group:
        for track in binding.get_tracks():
            if not isinstance(track, u.MovieScene3DTransformTrack):
                continue
            for section in track.get_sections():
                if not _absolute(section):
                    continue
                channels = list(section.get_all_channels())[3:6]
                if len(channels) != 3:
                    raise ValueError('无法识别相机的三轴旋转通道，未改写')
                axes = [sorted(ch.get_keys(), key=_ticks) for ch in channels]
                animated = [keys for keys in axes if len(keys) > 1]
                if not animated:
                    continue
                label = f'{binding.get_name()} / {track.get_display_name()}'
                times = [[_ticks(key) for key in keys] for keys in axes]
                quaternion = bool(section.get_editor_property('use_quaternion_interpolation'))
                if quaternion:
                    bounds = [tick for values in times for tick in values]
                    if bounds and any(min(bounds) < cut <= max(bounds) for cut in cut_ticks):
                        raise ValueError(f'{label} 已启用四元数插值，无法用原有 Constant 方式保护跳切；需复核，未修改')
                    continue
                aligned = all([_ticks(key) for key in keys] == [_ticks(key) for key in animated[0]] for keys in animated)
                changes, events = [], []
                if aligned:
                    ticks = [_ticks(key) for key in animated[0]]
                    maps = [dict(zip(axis_times, keys)) for axis_times, keys in zip(times, axes)]
                    defaults = [float(keys[0].get_value()) if keys else float(ch.get_default())
                                for keys, ch in zip(axes, channels)]
                    raw = [tuple(float(axis[tick].get_value()) if tick in axis else default
                                 for axis, default in zip(maps, defaults)) for tick in ticks]
                    modes = [tuple(_rotation_mode(axis[tick]) if tick in axis and len(axis) > 1 else 'constant'
                                   for axis in maps) for tick in ticks]
                    fixed, events = plan_rotation_continuity(ticks, raw, modes, cut_ticks, max_gap)
                    for tick, before, after in zip(ticks, raw, fixed):
                        for axis in range(3):
                            if abs(before[axis]-after[axis]) <= 1e-6:
                                continue
                            key = maps[axis].get(tick)
                            if key is None:
                                raise ValueError(f'{label} 旋转等价解需要补入缺失的轴关键帧，需复核，未自动补键')
                            changes.append((key, before[axis], after[axis], tick, axis))
                else:
                    # A hand-added yaw key must not force pitch/roll key insertion.
                    # Independent +/-360 repairs are valid even on unequal grids.
                    for axis, keys in enumerate(axes):
                        raw = [tuple(float(key.get_value()) if a == axis else 0. for a in range(3)) for key in keys]
                        modes = [tuple(_rotation_mode(key) if a == axis else 'constant' for a in range(3)) for key in keys]
                        fixed, axis_events = plan_rotation_continuity(times[axis], raw, modes, cut_ticks, max_gap, alternate=False)
                        for i in range(1, len(keys)):
                            step = abs(raw[i][axis]-raw[i-1][axis])
                            if (120. <= step <= 180. and modes[i-1][axis] != 'constant'
                                and not any(times[axis][i-1] < cut <= times[axis][i] for cut in cut_ticks)
                                and max(abs(raw[i][axis]), abs(raw[i-1][axis])) <= 180.):
                                raise ValueError(f'{label} 三轴键不同步且存在大角度变化，需复核耦合旋转，未自动改写')
                        events.extend(axis_events)
                        changes.extend((key, before[axis], after[axis], _ticks(key), axis)
                                       for key, before, after in zip(keys, raw, fixed) if abs(before[axis]-after[axis]) > 1e-6)
                if changes and any(_rotation_mode(key) == 'curved' for keys in axes for key in keys):
                    raise ValueError(f'{label} 旋转含手调三次曲线，需复核切线，未自动改写')
                if changes:
                    plans.append({'label': label, 'section': section, 'channels': channels,
                                  'axes': axes, 'changes': changes, 'events': events})
    # A user may have compensated for the broken middle pose with an Add key.
    # Keeping that key while fixing the base would apply the correction twice.
    intervals = [(event['from_tick'], event['to_tick']) for plan in plans for event in plan['events']]
    for binding in group:
        for track in binding.get_tracks():
            if not isinstance(track, u.MovieScene3DTransformTrack):
                continue
            for section in track.get_sections():
                if _absolute(section):
                    continue
                for channel in list(section.get_all_channels())[3:6]:
                    for key in channel.get_keys():
                        tick = _ticks(key)
                        if any(left < tick < right for left, right in intervals):
                            raise ValueError(f'{binding.get_name()} 的修复段内存在手调 Add／相对旋转键（tick {tick}），需复核补偿关系，未自动改写')
    return plans


def _sample_rotation_ticks(sequence, channels, start, end):
    """Every integral Sequencer tick, including the key at the exclusive end-1."""
    ticks, display = rate(sequence.get_tick_resolution()), rate(sequence.get_display_rate())
    first = math.floor(Fraction(start)*display/ticks)
    last = math.ceil(Fraction(end)*display/ticks)
    sample_range = sequence.make_range(first, last-first)
    offset = start-math.floor(Fraction(first)*ticks/display)
    columns = [list(channel.evaluate_keys(sample_range, sequence.get_tick_resolution()))[offset:offset+end-start]
               for channel in channels]
    if any(len(column) != end-start for column in columns):
        raise ValueError('相机旋转子帧采样缺项，未完成验证')
    return list(zip(*columns))


def _linear_axis(curve, tick):
    """Reference only for the linear/constant channels accepted for repair."""
    from bisect import bisect_right
    ticks, values, modes, default = curve
    if not ticks:
        return default
    index = bisect_right(ticks, tick)-1
    if index < 0:
        return values[0]
    if index+1 == len(ticks) or modes[index] == 'constant':
        return values[index]
    alpha = (tick-ticks[index])/(ticks[index+1]-ticks[index])
    return values[index]*(1-alpha) + values[index+1]*alpha


def _apply_rotation_actions(sequence, plans, target_fps):
    """Read back native curves across repaired intervals and their exposure neighbours."""
    checked, key_count, reports = 0, 0, []
    padding = math.ceil(rate(sequence.get_tick_resolution()) / rate(target_fps))
    for plan in plans:
        axes, channels = plan['axes'], plan['channels']
        key_times = [[_ticks(key) for key in keys] for keys in axes]
        originals = {(_ticks(key), axis): float(key.get_value()) for axis, keys in enumerate(axes) for key in keys}
        modes = [[key.get_interpolation_mode() for key in keys] for keys in axes]
        for key, before, after, tick, axis in plan['changes']:
            key.set_value(after)
            if abs(float(key.get_value())-after) > 1e-6:
                raise ValueError(f'{plan["label"]} 旋转关键帧回读失败')
        for axis, keys in enumerate(axes):
            if [_ticks(key) for key in keys] != key_times[axis] or [key.get_interpolation_mode() for key in keys] != modes[axis]:
                raise ValueError('旋转修复改变了关键帧时间或插值类型，已停止')
        curves = [(times, [float(key.get_value()) for key in keys], [_rotation_mode(key) for key in keys], float(ch.get_default()))
                  for times, keys, ch in zip(key_times, axes, channels)]
        # Original keyed poses remain equivalent even when several axes change together.
        common = set.intersection(*(set(times) for times in key_times if times))
        for tick in common:
            before = tuple(originals.get((tick, a), float(channels[a].get_default())) for a in range(3))
            after = tuple(_linear_axis(curves[a], tick) for a in range(3))
            if rotation_distance(before, after) > 1e-5:
                raise ValueError('原关键帧机位发生改变，已停止')
        ranges = sorted({(event['from_tick']-padding, event['to_tick']+padding+1) for event in plan['events']})
        for start, end in ranges:
            native = _sample_rotation_ticks(sequence, channels, start, end)
            for tick, actual in zip(range(start, end), native):
                expected = tuple(_linear_axis(curves[a], tick) for a in range(3))
                if rotation_distance(actual, expected) > 1e-4:
                    raise ValueError(f'{plan["label"]} tick {tick} 的原生子帧朝向不符合连续曲线，未完成升帧')
            checked += len(native)
        key_count += len(plan['changes'])
        reports.append({'channel': plan['label'], 'edited_keys': len(plan['changes']),
                        'events': plan['events'], 'native_tick_ranges': ranges})
    return {'edited_keys': key_count, 'native_orientation_samples': checked, 'sections': reports,
            'quaternion_interpolation_changed': False,
            'scope': 'equivalent original key poses and native rotation channels, every tick near repaired intervals; MRQ rendered appearance is separate'}


def detect(sequence, world, baker, original_fps=30):
    """Read native channels at the original cadence, including already-60fps files."""
    root, group = camera_bindings(sequence, world)
    transform = [s for t in root.get_tracks() if isinstance(t, u.MovieScene3DTransformTrack)
                 for s in t.get_sections() if _absolute(s)]
    if not transform:
        raise ValueError('相机没有可读的原始变换轨道')
    base = max(transform, key=lambda s: max((len(c.get_keys()) for c in s.get_all_channels()), default=0))
    channels = list(base.get_all_channels())[:6]
    display = rate(sequence.get_display_rate())
    sample_range = sequence.make_range(sequence.get_playback_start(), sequence.get_playback_end() - sequence.get_playback_start())
    values = [list(ch.evaluate_keys(sample_range, u.FrameRate(original_fps, 1))) for ch in channels]
    focal = None
    for b, t, s, ch in _channels(group):
        if isinstance(t, u.MovieSceneFloatTrack) and str(t.get_property_name()) == 'CurrentFocalLength' and _absolute(s) and ch.get_keys():
            focal = list(ch.evaluate_keys(sample_range, u.FrameRate(original_fps, 1)))
            break
    count = min(map(len, values))
    if count < 2:
        return {'candidates': [], 'details': [], 'probe_count': count, 'original_fps': original_fps}
    positions, rotations, focals = [], [], []
    previous = None
    for i in range(count):
        positions.append(tuple(v[i] for v in values[:3]))
        current = baker.unwrap_rotator(previous, tuple(v[i] for v in values[3:6]))
        rotations.append(current)
        previous = current
        focals.append(focal[i] if focal is not None and i < len(focal) else 0.)
    pos = [baker.vector_delta(a, b) for a, b in zip(positions, positions[1:])]
    rot = [baker.rotator_delta(a, b) for a, b in zip(rotations, rotations[1:])]
    lens = [abs(a - b) for a, b in zip(focals, focals[1:])]
    cfg = {name: getattr(baker, name) for name in ('DETECT_WINDOW', 'DETECT_ABS_POS_CM', 'DETECT_ABS_ROT_DEG',
        'DETECT_ABS_FOCAL_MM', 'DETECT_REL_POS', 'DETECT_REL_ROT', 'DETECT_REL_FOCAL', 'DETECT_SUPPRESS')}
    start = int(Fraction(sequence.get_playback_start()) / display * original_fps)
    hits = baker.detect_candidates(pos, rot, lens, start, cfg)
    details = []
    for frame, score, detail in hits:
        native_frame = Fraction(frame) * display / original_fps
        if native_frame.denominator != 1:
            raise ValueError('跳切位置不是整数显示帧，请先设置可精确表示原帧率的显示帧率')
        details.append({'frame': int(native_frame), 'score': score, 'detail': detail})
    return {'candidates': [d['frame'] for d in details], 'details': details, 'probe_count': count,
            'original_fps': original_fps, 'display_rate': [display.numerator, display.denominator],
            'already_upgraded': bool(u.EditorAssetLibrary.get_metadata_tag(sequence, 'FrameRateUpgradeVersion')),
            'rotation_repair_available': u.EditorAssetLibrary.get_metadata_tag(sequence, 'FrameRateUpgradeVersion') in ('1', '2'),
            'camera_binding': _guid(root), 'read_only': True}


def _actions(sequence, world, cut_frames, original_fps, target_fps):
    root, group = camera_bindings(sequence, world)
    jumps = jump_plan(cut_frames, rate(sequence.get_display_rate()), rate(sequence.get_tick_resolution()), original_fps, target_fps)
    holds, moves, skipped = [], [], []
    camera_ids = {_guid(b) for b in group}
    for binding, track, section, channel in _channels(sequence.get_bindings()):
        keys = list(channel.get_keys())
        if not keys:
            continue
        by_tick = {_ticks(k): k for k in keys}
        label = f'{binding.get_name()} / {track.get_display_name()} / {channel.get_name()}'
        if _guid(binding) in camera_ids:
            is_base = isinstance(track, u.MovieScene3DTransformTrack) or (isinstance(track, u.MovieSceneFloatTrack) and str(track.get_property_name()) == 'CurrentFocalLength')
            if not is_base or not _absolute(section):
                continue
            for row in jumps:
                if row['prior_tick'] in by_tick and row['cut_tick'] in by_tick:
                    holds.append((by_tick[row['prior_tick']], label, row))
                elif row['cut_tick'] > max(by_tick):
                    skipped.append({'channel': label, 'cut': row['cut_frame'], 'reason': 'outside original camera key range'})
                else:
                    raise ValueError(f'{label} 的切点 {row["cut_frame"]} 缺少原始前后帧，未补键')
        else:
            try:
                for old, new in plan_key_moves(by_tick, jumps):
                    moves.append((by_tick[old], label, old, new))
            except ValueError as error:
                raise ValueError(f'{label}: {error}') from error
    return jumps, holds, moves, skipped


def _unique(path):
    candidate = path
    number = 2
    while u.EditorAssetLibrary.does_asset_exist(candidate):
        candidate = f'{path}_{number}'
        number += 1
    return candidate


def _duplicate_sequence(sequence, path):
    # UE duplicates channel data but does not retain package metadata tags.
    # Losing the upgrade marker would let a repaired copy be retimed a second time.
    metadata = dict(u.EditorAssetLibrary.get_metadata_tag_values(sequence))
    result = u.EditorAssetLibrary.duplicate_asset(sequence.get_path_name().split('.')[0], path)
    if result is not None:
        for key, value in metadata.items():
            u.EditorAssetLibrary.set_metadata_tag(result, str(key), value)
    return result


def _key_count(sequence):
    return sum(len(ch.get_keys()) for b, t, s, ch in _channels(sequence.get_bindings()))


def _cut_layout(sequence):
    return [(s.get_start_frame(), s.get_end_frame(), s.get_camera_binding_id().export_text())
            for t in sequence.get_tracks() if isinstance(t, u.MovieSceneCameraCutTrack) for s in t.get_sections()]


def protect_bounded_sections(sequence):
    helper = getattr(u, 'MMDBridgeViewportLibrary', None)
    fn = getattr(helper, 'protect_bounded_sequence_sections', None) if helper else None
    if fn is None:
        raise ValueError('Frame Rate Upgrade 需要新版 MMDBridgeViewport 原生插件；请安装本批桥接插件并重启 UE，以保留片尾定格区间的 MRQ 行为')
    count = fn(sequence)
    if count < 0:
        raise ValueError('无法保护 MRQ 有限区间，未完成升帧')
    return count


def set_frame_open(configuration, target_fps):
    configuration.find_or_add_setting_by_class(u.MoviePipelineCameraSetting).set_editor_property('shutter_timing', u.MoviePipelineShutterTiming.FRAME_OPEN)
    output = configuration.find_or_add_setting_by_class(u.MoviePipelineOutputSetting)
    output.set_editor_property('use_custom_frame_rate', True)
    output.set_editor_property('output_frame_rate', u.FrameRate(target_fps, 1))


def repair_rotation_copy(sequence, world):
    """Repair an already-upgraded result without repeating key moves or retiming."""
    version = u.EditorAssetLibrary.get_metadata_tag(sequence, 'FrameRateUpgradeVersion')
    if version not in ('1', '2'):
        raise ValueError('仅修复旋转用于已有升帧结果；原始序列请使用确认跳切帧并升帧')
    try:
        previous = json.loads(u.EditorAssetLibrary.get_metadata_tag(sequence, 'FrameRateUpgradeReport'))
        original_fps = rate(previous['original_fps'])
        jumps = previous['jumps']
        if original_fps <= 0 or not isinstance(jumps, list) or any(type(row['cut_tick']) is not int for row in jumps):
            raise ValueError()
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('已有升帧记录缺项，无法安全恢复切点和原始帧率') from error
    plans = _rotation_actions(sequence, world, jumps, original_fps)
    if not plans:
        raise ValueError('未发现可自动修复的旋转跨界，未创建或改写序列')
    source = sequence.get_path_name().split('.')[0]
    parent = source.rsplit('/', 1)[0]
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    backup = _duplicate_sequence(sequence, _unique(f'{parent}/_FrameRateBackups/{sequence.get_name()}_Rotation_{stamp}'))
    if not backup or not u.EditorAssetLibrary.save_loaded_asset(backup, False):
        raise ValueError('旋转修复前备份失败，未改动源序列')
    result = _duplicate_sequence(sequence, _unique(f'{parent}/{sequence.get_name()}_RotationFixed'))
    if result is None:
        raise ValueError('不能创建旋转修复副本')
    count, layout = _key_count(result), _cut_layout(result)
    fps = rate(result.get_display_rate())
    playback = (result.get_playback_start(), result.get_playback_end())
    report = _apply_rotation_actions(result, _rotation_actions(result, world, jumps, original_fps), fps)
    if (_key_count(result) != count or _cut_layout(result) != layout
        or rate(result.get_display_rate()) != fps or playback != (result.get_playback_start(), result.get_playback_end())):
        raise ValueError('仅修复旋转改变了序列时间或结构，已停止')
    info = {'source': source, 'sequence': result.get_path_name(), 'backup': backup.get_path_name(),
            'operation': 'repair_rotation', 'rotation_continuity': report,
            'key_count_before': count, 'key_count_after': _key_count(result), 'moved_keys': [],
            'display_rate': [fps.numerator, fps.denominator],
            'verification': {'pass': True, 'scope': report['scope']}}
    u.EditorAssetLibrary.set_metadata_tag(result, 'FrameRateRotationRepairVersion', VERSION)
    u.EditorAssetLibrary.set_metadata_tag(result, 'FrameRateRotationRepairReport', json.dumps(info, ensure_ascii=False))
    if not u.EditorAssetLibrary.save_loaded_asset(result, False):
        raise ValueError('旋转修复副本保存失败')
    jobs = u.get_editor_subsystem(u.MoviePipelineQueueSubsystem).get_queue().get_jobs()
    updated = []
    for job in jobs:
        if source + '.' + sequence.get_name() in job.get_editor_property('sequence').export_text():
            job.set_editor_property('sequence', u.SoftObjectPath(result.get_path_name()))
            if str(job.get_editor_property('job_name')) == sequence.get_name():
                job.set_editor_property('job_name', result.get_name())
            updated.append(job.get_path_name())
    info['mrq_jobs_updated'] = updated
    info['mrq_sampling_settings_changed'] = False
    return result, info


def upgrade(sequence, world, cut_frames, original_fps=30, target_fps=60):
    if u.EditorAssetLibrary.get_metadata_tag(sequence, 'FrameRateUpgradeVersion'):
        raise ValueError('当前序列已经升帧，未再次移动关键帧；请从原序列重新创建副本')
    # Preflight every destination before creating or modifying any result.
    jumps, holds, moves, skipped = _actions(sequence, world, cut_frames, original_fps, target_fps)
    _rotation_actions(sequence, world, jumps, original_fps)
    if cut_frames and not holds:
        raise ValueError('没有找到可处理的原始相机跳切键，未生成结果')
    source = sequence.get_path_name().split('.')[0]
    parent = source.rsplit('/', 1)[0]
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = _unique(f'{parent}/_FrameRateBackups/{sequence.get_name()}_{stamp}')
    backup = _duplicate_sequence(sequence, backup_path)
    if not backup or not u.EditorAssetLibrary.save_loaded_asset(backup, False):
        raise ValueError('序列备份失败，未改动源序列')
    output_path = _unique(f'{parent}/{sequence.get_name()}_{target_fps}fps')
    result = _duplicate_sequence(sequence, output_path)
    if result is None:
        raise ValueError('不能创建升帧副本')
    before = _key_count(result)
    cut_layout_before = _cut_layout(result)
    jumps, holds, moves, skipped = _actions(result, world, cut_frames, original_fps, target_fps)
    rotation_plans = _rotation_actions(result, world, jumps, original_fps)
    bounded = protect_bounded_sections(result)
    for key, label, row in holds:
        key.set_interpolation_mode(u.RichCurveInterpMode.RCIM_CONSTANT)
    for key, label, old, new in moves:
        key.set_time(u.FrameNumber(new), time_unit=u.MovieSceneTimeUnit.TICK_RESOLUTION)
    rotation_report = _apply_rotation_actions(result, rotation_plans, target_fps)
    assert all(key.get_interpolation_mode() == u.RichCurveInterpMode.RCIM_CONSTANT for key, label, row in holds)
    assert all(_ticks(key) == new for key, label, old, new in moves), '已有物体关键帧移动后回读失败'
    result.set_display_rate(u.FrameRate(target_fps, 1))
    assert _key_count(result) == before, '升帧不能增加或删除关键帧'
    # Display-frame ranges scale with fps; the serialized camera cut ticks do not.
    old_rate = rate(sequence.get_display_rate())
    cut_layout_after = _cut_layout(result)
    assert len(cut_layout_after) == len(cut_layout_before), '不能生成或切分 Camera Cuts'
    assert all(Fraction(a[0]) / old_rate == Fraction(b[0], target_fps) and
               Fraction(a[1]) / old_rate == Fraction(b[1], target_fps) and a[2] == b[2]
               for a, b in zip(cut_layout_before, cut_layout_after)), '原 Camera Cut 绑定或时长改变'
    info = {'source': source, 'sequence': result.get_path_name(), 'backup': backup.get_path_name(),
        'original_fps': original_fps, 'target_fps': target_fps, 'jumps': jumps,
        'hold_keys': len(holds), 'moved_keys': [{'channel': label, 'from_tick': old, 'to_tick': new} for key, label, old, new in moves],
        'skipped_camera_ranges': skipped, 'key_count_before': before, 'key_count_after': _key_count(result),
        'new_actors': 0, 'new_camera_cut_sections': 0, 'bounded_sections_protected': bounded,
        'rotation_continuity': rotation_report,
        'mrq_shutter_timing': 'FRAME_OPEN'}
    u.EditorAssetLibrary.set_metadata_tag(result, 'FrameRateUpgradeVersion', VERSION)
    u.EditorAssetLibrary.set_metadata_tag(result, 'FrameRateUpgradeReport', json.dumps(info, ensure_ascii=False))
    if not u.EditorAssetLibrary.save_loaded_asset(result, False):
        raise ValueError('升帧副本保存失败')
    # Update only jobs referring to the source. Saved user queue assets are never overwritten.
    subsystem = u.get_editor_subsystem(u.MoviePipelineQueueSubsystem)
    jobs_changed = []
    presets = []
    for job in subsystem.get_queue().get_jobs():
        if source + '.' + sequence.get_name() not in job.get_editor_property('sequence').export_text():
            continue
        if str(job.get_editor_property('job_name')) == sequence.get_name():
            job.set_editor_property('job_name', result.get_name())
        job.set_editor_property('sequence', u.SoftObjectPath(result.get_path_name()))
        set_frame_open(job.get_configuration(), target_fps)
        jobs_changed.append(job.get_path_name())
        preset_path = _unique(f'{parent}/MRQ_{result.get_name()}')
        preset_folder, preset_name = preset_path.rsplit('/', 1)
        preset = u.AssetToolsHelpers.get_asset_tools().create_asset(preset_name, preset_folder,
            u.MoviePipelinePrimaryConfig, u.MoviePipelinePrimaryConfigFactory())
        if preset is None:
            raise ValueError('升帧序列已保存，但独立 MRQ 预设创建失败')
        preset.copy_from(job.get_configuration())
        if not u.EditorAssetLibrary.save_loaded_asset(preset, False):
            raise ValueError('升帧序列已保存，但独立 MRQ 预设保存失败')
        presets.append(preset.get_path_name())
    info['mrq_jobs_updated'] = jobs_changed
    info['mrq_presets'] = presets
    info['verification'] = {'pass': True, 'scope': 'sparse key times, camera section structure and native rotation subframes; native MRQ visual review remains separate'}
    return result, info
