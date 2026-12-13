"""Validate standalone camera exports at the DCC handoff and on resume."""
import hashlib
import json
import math
from pathlib import Path
from .core import read_json, file_hash


def sampling_key(data):
    cfg = data['settings']
    keys = ('fps', 'start', 'end', 'camera_offset', 'camera_scale', 'camera_offset_xyz', 'scale')
    return dict(version=1, job=data['id'], source=data['inputs'].get('camera'),
                settings={k:cfg.get(k) for k in keys})


def checkpoint(data, samples):
    digest = hashlib.sha256(json.dumps(samples, allow_nan=False, sort_keys=True).encode()).hexdigest()
    return dict(identity=sampling_key(data), samples=samples, sha256=digest)


def validate_samples(samples, start, end, partial=False):
    if not isinstance(samples, list) or not samples or end < start or len(samples) > end-start+1:
        raise ValueError('镜头采样数量无效，请重新采样')
    if not partial and len(samples) != end-start+1:
        raise ValueError('镜头采样帧数不足')
    for frame, row in enumerate(samples, start):
        if not isinstance(row,dict) or type(row.get('frame')) is not int or row.get('frame') != frame:
            raise ValueError(f'镜头采样在 {frame} 帧不连续')
        matrix = row.get('matrix')
        if (not isinstance(matrix,list) or len(matrix)!=4 or any(not isinstance(r,list) or len(r)!=4
            or any(type(v) not in (int,float) or not math.isfinite(v) for v in r) for r in matrix)):
            raise ValueError(f'镜头第 {frame} 帧矩阵无效')
        if not all(type(row.get(k)) in (int,float) and math.isfinite(row[k]) and row[k]>0
                   for k in ('lens','sensor_width','sensor_height')):
            raise ValueError(f'镜头第 {frame} 帧光学参数无效')


def validate_export(job, manifest, report=None):
    data = job.data
    cfg = data['settings']
    path = Path(manifest.get('camera_samples') or '').resolve()
    if manifest.get('job_id') != data['id'] or not path.is_relative_to(job.folder) or not path.is_file():
        raise ValueError('镜头采样文件缺失或任务身份不符，请重新采样')
    start, end = manifest['frame_range']
    expected = cfg['end'] or math.ceil(data['vmds']['camera']['max_frame'] * cfg['fps']/30)
    if start != cfg['start'] or end != expected or manifest['fps'] != cfg['fps']:
        raise ValueError('镜头帧范围或帧率与任务不一致')
    samples = read_json(path)
    validate_samples(samples, start, end)
    proof = manifest.get('camera_proof')
    if proof is not None:
        if proof != dict(identity=sampling_key(data), sha256=file_hash(path)):
            raise ValueError('镜头采样校验失败，请重新导出')
    elif data.get('camera_contract_version') or not (job.folder/'camera_checkpoint.json').is_file() or (
            read_json(job.folder/'camera_checkpoint.json').get('samples') != samples):
        raise ValueError('旧镜头采样缺少可复核的检查点，请重新采样')
    if report is not None:
        assets, checks = report.get('assets',{}), report.get('checks',{})
        if (report.get('job_id') != data['id'] or report.get('error') or not assets.get('sequence') or not assets.get('usd_camera')
                or checks.get('usd_camera_samples') != len(samples) or not checks.get('usd_camera_transforms')
                or any(f.get('stage') == 'camera' for f in report.get('failures',[]))):
            raise ValueError('UE 回执缺少有效镜头绑定或逐帧验证，不能参与装配')
    return samples
