"""Editable review projects and resumable voice generation."""
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import tempfile

from engine import check_cancel, duration, probe


@dataclass(frozen=True)
class Scene:
    start: float
    end: float
    text: str = ''
    voice: str = ''

    def __post_init__(self):
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in (self.start, self.end)):
            raise ValueError('Mốc cảnh phải là số giây hữu hạn.')
        if not 0 <= self.start < self.end or self.end - self.start < .2:
            raise ValueError('Điểm cuối phải sau điểm đầu ít nhất 0,2 giây.')
        if not isinstance(self.text, str) or len(self.text) > 3000 or not isinstance(self.voice, str):
            raise ValueError('Lời kể mỗi cảnh được tối đa 3.000 ký tự.')
        if self.voice and not self.text.strip():
            raise ValueError('Nhập lời kể để tạo phụ đề khớp với tệp giọng đọc.')


@dataclass(frozen=True)
class ReviewProject:
    source: str
    scenes: tuple[Scene, ...] = ()
    ratio: str = '9:16'
    music: str = ''
    source_volume: float = .18
    music_volume: float = .12
    burn: bool = True

    def __post_init__(self):
        if not isinstance(self.source, str) or not isinstance(self.music, str):
            raise ValueError('Đường dẫn nguồn và nhạc nền không hợp lệ.')
        if self.ratio not in ('9:16', '16:9') or type(self.burn) is not bool:
            raise ValueError('Thiết lập khung hình/phụ đề không hợp lệ.')
        if len(self.scenes) > 30:
            raise ValueError('Một video review hỗ trợ tối đa 30 cảnh.')
        if any(type(n) not in (int, float) or not 0 <= n <= 1 for n in (self.source_volume, self.music_volume)):
            raise ValueError('Âm lượng phim và nhạc phải từ 0 đến 1.')


def save_project(project, path):
    path = Path(path).resolve()
    data = {'version': 1, **asdict(project)}
    for field in ('source', 'music'):
        if data[field]:
            data[field] = str(Path(data[field]).resolve())
    for scene in data['scenes']:
        if scene['voice']:
            scene['voice'] = str(Path(scene['voice']).resolve())
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def write_atomic(path, content):
    path = Path(path)
    partial = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, prefix='.studio-', delete=False) as stream:
            partial = Path(stream.name)
            stream.write(content)
        partial.replace(path)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def load_project(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or type(data.get('version')) is not int or data.pop('version') != 1:
        raise ValueError('Tệp dự án review không đúng phiên bản.')

    def resolve_media(value):
        if not isinstance(value, str):
            raise ValueError('Đường dẫn media phải là văn bản.')
        return str((path.parent / value).resolve()) if value else ''

    try:
        data['source'] = resolve_media(data['source'])
        data['music'] = resolve_media(data.get('music', ''))
        scenes = data.pop('scenes')
        if not isinstance(scenes, list) or len(scenes) > 30:
            raise ValueError('Danh sách cảnh không hợp lệ hoặc có hơn 30 cảnh.')
        data['scenes'] = tuple(Scene(**{**row, 'voice': resolve_media(row.get('voice', ''))}) for row in scenes)
        return ReviewProject(**data)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError('Tệp dự án review chứa trường không hợp lệ.') from exc


def source_duration(source):
    if not source or not Path(source).is_file():
        raise ValueError('Chọn tệp video nguồn có trên máy.')
    info = probe(source)
    if not any(s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic') for s in info['streams']):
        raise ValueError('Tệp nguồn cần có hình ảnh video.')
    return duration(info)


def export_review(project, output, key, cancel, progress, status, *, model, voice):
    from review_ai import tts
    from review_render import render_review

    check_cancel(cancel)
    total = source_duration(project.source)
    if not project.scenes or not any(scene.text.strip() for scene in project.scenes):
        raise ValueError('Thêm ít nhất một cảnh có lời kể trước khi xuất.')
    if any(scene.start >= total or scene.end > total + .05 for scene in project.scenes):
        raise ValueError(f'Có cảnh nằm ngoài video nguồn ({total:.2f} giây).')
    if sum(s.end - s.start for s in project.scenes) > 180:
        raise ValueError('Tổng độ dài cảnh tối đa 180 giây cho một review.')
    output = Path(output).resolve()
    if output.suffix.lower() != '.mp4':
        raise ValueError('File xuất review cần có đuôi .mp4.')
    if output.exists() or output.with_suffix('.srt').exists() or output == Path(project.source).resolve():
        raise ValueError('Chọn tên đầu ra mới để giữ nguyên các tệp đã có.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=output.parent):
        pass

    for path in (project.music, *(scene.voice for scene in project.scenes)):
        if path:
            if not Path(path).is_file() or not any(s.get('codec_type') == 'audio' for s in probe(path)['streams']):
                raise ValueError('Tệp không có track âm thanh hoặc đã bị di chuyển: ' + str(path))

    voices = output.parent / '.review-voices'
    tasks = []
    for scene in project.scenes:
        if scene.text.strip() and not scene.voice:
            signature = json.dumps(['gemini-tts-v1', model, voice, scene.text.strip()], ensure_ascii=False)
            asset = voices / (hashlib.sha256(signature.encode()).hexdigest() + '.wav')
            tasks.append((scene, asset))
        else:
            tasks.append((scene, None))
    if any(asset and not asset.is_file() for _, asset in tasks) and not key.strip():
        raise ValueError('Nhập Gemini API key để tạo giọng, hoặc chọn tệp giọng đọc cho mỗi cảnh có lời.')

    prepared = []
    for index, (scene, asset) in enumerate(tasks, 1):
        check_cancel(cancel)
        if asset:
            if not asset.is_file():
                voices.mkdir(exist_ok=True)
                status(f'Tạo giọng đọc cho cảnh {index}/{len(tasks)}…')
                with tempfile.TemporaryDirectory(dir=voices) as temporary:
                    wav = Path(temporary) / 'voice.wav'
                    tts(scene.text.strip(), wav, key, cancel, model=model, voice=voice)
                    check_cancel(cancel)
                    wav.replace(asset)
            scene = replace(scene, voice=str(asset))
        prepared.append(scene)
        progress(.45 * index / len(tasks))

    status('Đang ghép cảnh, giọng đọc và phụ đề…')
    return render_review(project.source, prepared, output, cancel, lambda n: progress(.45 + .55 * n),
                         ratio=project.ratio, music=project.music or None, source_volume=project.source_volume,
                         music_volume=project.music_volume, burn=project.burn)
