"""Fit local narration to absolute subtitle times and mux it with a clean stem."""

import math
import pathlib
import shutil
import tempfile
from dataclasses import dataclass

from engine import check_cancel, duration, probe, render_srt, run_ffmpeg, timestamp, validate_bundle
from review_render import _publish


SAMPLE_RATE = 48_000
SAMPLE_BYTES = 2
MAX_VOICE_SPEED = 1.75
BACKGROUND_TOLERANCE = .5
MP4_COPY_CODECS = {'h264', 'hevc', 'av1', 'vp9', 'mpeg4'}
SILENCE_BLOCK = bytes(1024 * 1024)


@dataclass(frozen=True)
class _Line:
    start: float
    end: float
    voice: pathlib.Path
    text: str


def _format_samples(seconds):
    return round(seconds * SAMPLE_RATE)


def _lines(lines, total, cancel):
    prepared = []
    previous_end = 0.0
    for index, line in enumerate(lines, 1):
        check_cancel(cancel)
        start, end = line.start, line.end
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= total + .02):
            raise ValueError(f'Câu {index}: mốc thoại phải nằm trong thời lượng video.')
        if start < previous_end - 1e-7:
            raise ValueError(f'Câu {index}: chồng mốc với câu trước hoặc thứ tự thời gian không đúng.')
        start = max(start, previous_end)
        end = min(end, total)
        if start >= end or timestamp(start) == timestamp(end):
            raise ValueError(f'Câu {index}: khoảng thoại quá ngắn.')
        text = '\n'.join(row.strip() for row in line.text.splitlines() if row.strip())
        if not text or not line.voice:
            raise ValueError(f'Câu {index}: cần cả lời thoại và file giọng đọc.')
        voice = pathlib.Path(line.voice).resolve()
        if not voice.is_file():
            raise ValueError(f'Câu {index}: không tìm thấy file giọng đọc.')
        prepared.append(_Line(start, end, voice, text))
        previous_end = end
    if not prepared:
        raise ValueError('Cần ít nhất một câu thoại để lồng tiếng.')
    return prepared


def _raw_input(path):
    return ['-f', 's16le', '-sample_rate', SAMPLE_RATE, '-ch_layout', 'mono', '-i', path]


def _fit_voice(voice, capacity, index, folder, cancel):
    raw = folder / 'line.pcm'
    trim = 'silenceremove=start_periods=1:start_duration=0.02:start_threshold=-55dB:start_silence=0.01'
    run_ffmpeg(['-i', voice, '-map', '0:a:0', '-vn', '-ac', 1, '-ar', SAMPLE_RATE, '-af', f'{trim},areverse,{trim},areverse',
                '-f', 's16le', raw], capacity / SAMPLE_RATE, cancel, lambda _: None)
    samples = raw.stat().st_size // SAMPLE_BYTES
    if not samples:
        raise ValueError(f'Câu {index}: file giọng đọc không có dữ liệu âm thanh.')
    if samples <= capacity:
        return raw

    required = samples / capacity
    if required <= MAX_VOICE_SPEED:
        fitted = folder / 'fitted.pcm'
        # The filter works by audio frames. Leave room for small output-length variation.
        for headroom in (1.02, 1.06):
            rate = min(MAX_VOICE_SPEED, required * headroom)
            run_ffmpeg([*_raw_input(raw), '-af', f'atempo={rate:.9f}', '-f', 's16le', fitted],
                       capacity / SAMPLE_RATE, cancel, lambda _: None)
            fitted_samples = fitted.stat().st_size // SAMPLE_BYTES
            if 0 < fitted_samples <= capacity:
                return fitted
            if rate == MAX_VOICE_SPEED:
                break
    raise ValueError(f'Câu {index}: giọng đọc dài {samples / SAMPLE_RATE:.2f} giây, khoảng thoại dài '
                     f'{capacity / SAMPLE_RATE:.2f} giây. Hãy rút ngắn lời hoặc nới mốc thoại.')


def _write_silence(track, end_sample, cancel):
    remaining = end_sample * SAMPLE_BYTES - track.tell()
    while remaining > 0:
        check_cancel(cancel)
        block = min(remaining, len(SILENCE_BLOCK))
        track.write(SILENCE_BLOCK[:block])
        remaining -= block


def _write_narration(lines, total_samples, folder, cancel, progress):
    narration = folder / 'narration.pcm'
    with narration.open('xb') as track:
        for index, line in enumerate(lines, 1):
            check_cancel(cancel)
            start = _format_samples(line.start)
            capacity = _format_samples(line.end) - start
            voice = _fit_voice(line.voice, capacity, index, folder, cancel)
            _write_silence(track, start, cancel)
            with voice.open('rb') as clip:
                shutil.copyfileobj(clip, track)
            progress(.55 * index / len(lines))
        _write_silence(track, total_samples, cancel)
    return narration


def _video_output_options(video):
    codec = video.get('codec_name')
    if codec in MP4_COPY_CODECS:
        return ['-c:v', 'copy', '-tag:v', 'hvc1'] if codec == 'hevc' else ['-c:v', 'copy']
    odd_dimensions = any(video[key] % 2 for key in ('width', 'height'))
    return ['-c:v', 'libx264', '-preset', 'fast', '-crf', '19',
            '-pix_fmt', 'yuv444p' if odd_dimensions else 'yuv420p']


def render_dubbing(source, background, lines, output, cancel, progress, *, background_volume=1.0,
                   voice_volume=1.0):
    """Export an MP4 and Vietnamese SRT using the complete original video timeline."""
    check_cancel(cancel)
    validate_bundle()
    if not all(0 <= level <= 2 for level in (background_volume, voice_volume)):
        raise ValueError('Âm lượng phải nằm trong khoảng 0–2.')
    source, background = (pathlib.Path(path).resolve() for path in (source, background))
    if background == source:
        raise ValueError('Chọn file nền đã tách thoại, riêng với video nguồn.')
    output = pathlib.Path(output).absolute()
    if output.suffix.lower() != '.mp4':
        raise ValueError('File xuất lồng tiếng phải có đuôi .mp4.')
    subtitles = output.with_suffix('.srt')
    if output.exists() or subtitles.exists():
        raise FileExistsError('Đã có file MP4 hoặc SRT cùng tên. Hãy chọn tên xuất khác.')
    if not source.is_file() or not background.is_file():
        raise ValueError('Không tìm thấy video nguồn hoặc file nền đã tách.')
    source_info, background_info = probe(source), probe(background)
    video = next((stream for stream in source_info['streams'] if stream.get('codec_type') == 'video'
                  and not stream.get('disposition', {}).get('attached_pic')), None)
    if video is None:
        raise ValueError('Nguồn không có track hình video.')
    if not any(stream.get('codec_type') == 'audio' for stream in background_info['streams']):
        raise ValueError('File nền đã tách không có track âm thanh.')
    total = duration(source_info)
    if abs(duration(background_info) - total) > BACKGROUND_TOLERANCE:
        raise ValueError('File nền đã tách phải phủ hết thời lượng video và cùng mốc thời gian.')
    prepared = _lines(lines, total, cancel)
    total_samples = _format_samples(total)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.dub-', dir=output.parent) as temporary:
        folder = pathlib.Path(temporary)
        narration = _write_narration(prepared, total_samples, folder, cancel, progress)
        filters = (f'[1:a:0]aresample={SAMPLE_RATE}:async=1:first_pts=0,aformat=channel_layouts=stereo,'
                   f'volume={background_volume:.9f},apad,atrim=end_sample={total_samples}[bg];'
                   f'[2:a:0]aformat=channel_layouts=stereo,volume={voice_volume:.9f}[voice];'
                   '[bg][voice]amix=inputs=2:duration=first:normalize=0,'
                   'alimiter=limit=0.98:level=0:latency=1[dubbed]')
        mp4 = folder / 'dubbing.mp4'
        run_ffmpeg(['-i', source, '-i', background, *_raw_input(narration), '-filter_complex', filters,
                    '-map', f'0:{video["index"]}', '-map', '[dubbed]', *_video_output_options(video),
                    '-c:a', 'aac', '-b:a', '256k', '-metadata:s:a:0', 'language=vie',
                    '-movflags', '+faststart', mp4], total, cancel, lambda value: progress(.55 + .44 * value))
        srt = folder / 'dubbing.srt'
        srt.write_text(render_srt((line.start, line.end, line.text) for line in prepared), encoding='utf-8')
        _publish([(srt, subtitles), (mp4, output)], cancel)
    progress(1)
    return output
