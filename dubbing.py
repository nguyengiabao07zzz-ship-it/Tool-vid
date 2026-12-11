"""Prepare, edit and export Vietnamese dialogue without changing the picture timeline."""

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
import wave

from engine import check_cancel, duration, probe, validate_bundle
from review_ai import DEFAULT_VOICE
from review_project import write_atomic


VOICES = {
    'Kore': 'Rõ và chắc', 'Aoede': 'Thoáng, nhẹ', 'Leda': 'Trẻ trung', 'Zephyr': 'Tươi sáng',
    'Puck': 'Năng động', 'Charon': 'Điềm tĩnh', 'Fenrir': 'Mạnh mẽ', 'Orus': 'Dứt khoát',
    'Callirrhoe': 'Tự nhiên', 'Sulafat': 'Ấm áp',
}
TTS_MODELS = ('gemini-3.8-flash-lite-tts', 'gemini-3.8-flash-tts')
MAX_LINES = 5000
MAX_LINE_TEXT = 3000


@dataclass(frozen=True)
class DialogueLine:
    start: float
    end: float
    chinese: str
    text: str
    voice_name: str = ''

    def __post_init__(self):
        if not all(type(n) in (int, float) and math.isfinite(n) for n in (self.start, self.end)):
            raise ValueError('Mốc thoại phải là số giây hữu hạn.')
        if self.start < 0 or self.end - self.start < .05 - 1e-7:
            raise ValueError('Cuối câu phải sau đầu câu ít nhất 0,05 giây.')
        for value in (self.chinese, self.text):
            if not isinstance(value, str) or not value.strip() or len(value) > MAX_LINE_TEXT:
                raise ValueError('Câu tiếng Trung và tiếng Việt cần từ 1 đến 3.000 ký tự.')
        if self.voice_name not in ('', *VOICES):
            raise ValueError('Giọng đọc không có trong danh sách.')


@dataclass(frozen=True)
class DubProject:
    source: str
    lines: tuple[DialogueLine, ...]
    voice: str = DEFAULT_VOICE
    model: str = TTS_MODELS[0]

    def __post_init__(self):
        if not isinstance(self.source, str) or not self.source or not 1 <= len(self.lines) <= MAX_LINES:
            raise ValueError('Dự án cần có video nguồn và danh sách câu thoại.')
        if self.voice not in VOICES or self.model not in TTS_MODELS:
            raise ValueError('Chọn giọng và model đọc phù hợp trong danh sách.')


@dataclass(frozen=True)
class SpokenLine:
    start: float
    end: float
    text: str
    voice: Path


def save_dub_project(project, path):
    data = {'version': 1, **asdict(project)}
    data['source'] = str(Path(project.source).resolve())
    write_atomic(Path(path).resolve(), json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def load_dub_project(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    try:
        if not isinstance(data, dict) or type(data.get('version')) is not int or data.pop('version') != 1:
            raise ValueError('Tệp dự án không đúng phiên bản.')
        data['source'] = str((path.parent / data['source']).resolve())
        if not isinstance(data['lines'], list) or not 1 <= len(data['lines']) <= MAX_LINES:
            raise ValueError('Số câu thoại trong tệp dự án không hợp lệ.')
        data['lines'] = tuple(DialogueLine(**line) for line in data['lines'])
        return DubProject(**data)
    except (KeyError, TypeError) as exc:
        raise ValueError('Tệp dự án lồng tiếng chứa dữ liệu không hợp lệ.') from exc


def source_timing(source):
    validate_bundle()
    source = Path(source).resolve()
    if not source.is_file():
        raise ValueError('Chọn video phim có trên máy.')
    info = probe(source)
    video = next((s for s in info.get('streams', []) if s.get('codec_type') == 'video'
                  and not s.get('disposition', {}).get('attached_pic')), None)
    if video is None:
        raise ValueError('Nguồn cần có track hình.')
    if not any(s.get('codec_type') == 'audio' for s in info['streams']):
        raise ValueError('Nguồn cần có track âm thanh chứa thoại tiếng Trung.')
    return duration(info)


def normalized_dialogue(cues, seconds):
    """Merge simultaneously spoken captions into one slot for the dubbing track."""
    ordered = []
    for start, end, text in cues:
        start, end = round(max(0, start), 3), min(round(end, 3), seconds)
        if end - start >= .05 - 1e-7 and text.strip():
            ordered.append((start, end, text.strip()))
    merged = []
    for start, end, text in sorted(ordered, key=lambda row: (row[0], row[1])):
        if merged and start < merged[-1][1] - 1e-7:
            before, last, old = merged.pop()
            combined = old if text == old else f'{old}\n{text}'
            merged.append((before, max(last, end), combined))
        else:
            merged.append((start, end, text))
    if not merged:
        raise ValueError('Không có câu thoại hợp lệ. Hãy kiểm tra nguồn hoặc chọn tệp SRT tiếng Trung.')
    if len(merged) > MAX_LINES or any(len(text) > MAX_LINE_TEXT for _, _, text in merged):
        raise ValueError('Thoại quá dài. Hãy chia video hoặc sửa các câu chồng mốc trong SRT nguồn.')
    return merged


def _token(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _identity(path):
    file = Path(path).resolve()
    stat = file.stat()
    return [str(file), stat.st_size, stat.st_mtime_ns]


def translated_project(source, srt, cache, key, cancel, progress, status, *, model):
    from dubbing_language import TRANSLATION_BATCH_SIZE, load_dialogue_srt, transcribe_dialogue, translate_dialogue

    check_cancel(cancel)
    seconds = source_timing(source)
    cache = Path(cache).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    if srt:
        status('Đang đọc mốc và lời thoại từ SRT tiếng Trung…')
        cues = load_dialogue_srt(srt)
    else:
        status('Whisper đang nhận diện thoại tiếng Trung trên máy…')
        cues = transcribe_dialogue(source, cache, cancel, lambda n: progress(.45 * n))
    cues = normalized_dialogue(cues, seconds)

    lines = []
    for first in range(0, len(cues), TRANSLATION_BATCH_SIZE):
        check_cancel(cancel)
        last = first + TRANSLATION_BATCH_SIZE
        batch, previous, following = cues[first:last], cues[max(0, first - 4):first], cues[last:last + 4]
        path = cache / ('translate-' + _token(['dub-translation-v1', model, batch, previous, following]) + '.json')
        translations = None
        if path.is_file():
            try:
                saved = json.loads(path.read_text(encoding='utf-8'))
                if isinstance(saved, list) and len(saved) == len(batch) and all(isinstance(t, str) and 0 < len(t.strip()) <= MAX_LINE_TEXT for t in saved):
                    translations = saved
            except (OSError, ValueError):
                pass
        if translations is None:
            status(f'Dịch câu {first + 1}–{min(last, len(cues))} / {len(cues)} bằng Gemini…')
            translations = translate_dialogue(batch, key, cancel, model=model, previous=previous, following=following)
            write_atomic(path, json.dumps(translations, ensure_ascii=False))
        lines.extend(DialogueLine(start, end, chinese, text) for (start, end, chinese), text in zip(batch, translations, strict=True))
        progress(.45 + .55 * len(lines) / len(cues))
    return DubProject(str(Path(source).resolve()), tuple(lines))


def speech_style(seconds):
    return (f'Đọc đúng lời thoại tiếng Việt trong khoảng {seconds:.2f} giây, nhịp tự nhiên, '
            'phát âm rõ như nhân vật đang nói. Bắt đầu ngay, giữ khoảng ngừng ngắn và kết thúc gọn.')


def _cached_voice(path):
    try:
        with wave.open(str(path), 'rb') as wav:
            return wav.getnchannels() == 1 and wav.getnframes() > 0 and wav.getframerate() == 24000
    except (OSError, EOFError, wave.Error):
        return False


def export_dubbing(project, background, output, cache, key, cancel, progress, status, *, separator=''):
    from dubbing_render import render_dubbing
    from dubbing_separation import separate_background
    from review_ai import tts

    check_cancel(cancel)
    seconds = source_timing(project.source)
    output = Path(output).resolve()
    if output.suffix.lower() != '.mp4':
        raise ValueError('Chọn tệp xuất có đuôi MP4.')
    if output.exists() or output.with_suffix('.srt').exists():
        raise ValueError('Tệp MP4 hoặc SRT đã có. Chọn tên mới để tránh ghi đè.')
    previous_end = 0
    for index, line in enumerate(project.lines, 1):
        if line.start < previous_end - 1e-7 or line.start >= seconds or line.end > seconds + .02:
            raise ValueError(f'Câu {index} chồng mốc hoặc nằm ngoài video ({seconds:.3f} giây).')
        previous_end = line.end

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=output.parent):
        pass
    cache = Path(cache).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    if background:
        background = Path(background).resolve()
        if background == Path(project.source).resolve() or not background.is_file():
            raise ValueError('Chọn tệp âm thanh nền đã tách thoại, riêng với video nguồn.')
        info = probe(background)
        if not any(s.get('codec_type') == 'audio' for s in info['streams']) or abs(duration(info) - seconds) > .25:
            raise ValueError('Track nền phải có âm thanh, bắt đầu từ 0 và dài bằng video (sai tối đa 0,25 giây).')

    requests = []
    for line in project.lines:
        voice = line.voice_name or project.voice
        style = speech_style(line.end - line.start)
        path = cache / ('voice-' + _token(['dub-voice-v1', project.model, voice, line.text, style]) + '.wav')
        requests.append((line, voice, style, path))
    if not key.strip() and any(not _cached_voice(path) for _, _, _, path in requests):
        raise ValueError('Nhập Gemini API key để tạo giọng tiếng Việt.')

    if not background:
        status('Đang tách thoại Trung khỏi nhạc và hiệu ứng trên máy…')
        bg_id = ['dub-background-v1', _identity(project.source), _identity(separator) if separator and Path(separator).is_file() else separator]
        background = cache / ('background-' + _token(bg_id) + '.wav')
        if not background.is_file():
            separate_background(project.source, background, cancel, lambda n: progress(.35 * n), separator=separator)
    progress(.35)
    spoken = []
    for index, (line, voice, style, path) in enumerate(requests, 1):
        check_cancel(cancel)
        if not _cached_voice(path):
            status(f'Tạo giọng tiếng Việt cho câu {index}/{len(requests)} ({voice})…')
            tts(line.text, path, key, cancel, model=project.model, voice=voice, style=style)
        spoken.append(SpokenLine(line.start, line.end, line.text, path))
        progress(.35 + .45 * index / len(requests))

    status('Đang căn thời lượng từng câu và ghép với nhạc, hiệu ứng…')
    return render_dubbing(project.source, background, spoken, output, cancel, lambda n: progress(.8 + .2 * n))
