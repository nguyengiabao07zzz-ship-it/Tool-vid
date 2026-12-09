"""Render an edited review from movie ranges and local narration files."""

import math
import pathlib
import tempfile
from dataclasses import dataclass

from engine import check_cancel, duration, probe, render_srt, run_ffmpeg, validate_bundle
from subtitle_layout import plain, reflow, render_ass


RESOLUTIONS = {'9:16': (1080, 1920), '16:9': (1920, 1080)}
FPS = 30
MAX_VOICE_OVERRUN = 3.0


@dataclass(frozen=True)
class RenderScene:
    start: float
    end: float
    text: str
    voice: pathlib.Path | None


@dataclass(frozen=True)
class _TimedScene:
    scene: RenderScene
    length: float
    voice_length: float


def _has_stream(info, kind):
    return any(stream.get('codec_type') == kind for stream in info['streams'])


def _framing(width, height):
    return (f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,'
            f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1')


def preview_review(source, start, end, destination, cancel, *, ratio='9:16', text=''):
    """Render a representative frame using the review's framing and caption style."""
    check_cancel(cancel)
    if ratio not in RESOLUTIONS or not (math.isfinite(end) and 0 <= start < end):
        raise ValueError('Mốc cảnh hoặc tỉ lệ khung hình không hợp lệ.')
    width, height = RESOLUTIONS[ratio]
    source = pathlib.Path(source).resolve()
    destination = pathlib.Path(destination).resolve()
    with tempfile.TemporaryDirectory(prefix='review-preview-') as temporary:
        filters = _framing(width, height)
        if plain(text):
            (pathlib.Path(temporary) / 'preview.ass').write_text(
                render_ass([(0, 1, text)], width, height), encoding='utf-8')
            filters += ',ass=filename=preview.ass'
        filters += ',scale=480:500:force_original_aspect_ratio=decrease'
        run_ffmpeg(['-ss', (start + end) / 2, '-i', source, '-vf', filters,
                    '-frames:v', 1, '-an', destination], 1, cancel, lambda value: None, cwd=temporary)
    if not destination.is_file():
        raise ValueError('Không tìm thấy khung hình tại mốc đã chọn.')
    return destination


def _prepare_scenes(scenes, source_length, cancel):
    prepared = []
    for index, scene in enumerate(scenes, 1):
        check_cancel(cancel)
        start, end = scene.start, min(scene.end, source_length)
        if not (math.isfinite(scene.end) and 0 <= start < end and scene.end <= source_length + .05):
            raise ValueError(f'Cảnh {index}: mốc cắt nằm ngoài video hoặc không hợp lệ.')
        if end - start < 1 / FPS:
            raise ValueError(f'Cảnh {index}: cần ít nhất một khung hình (1/30 giây).')
        voice = pathlib.Path(scene.voice).resolve() if scene.voice else None
        text = plain(scene.text)
        if bool(text) != bool(voice):
            raise ValueError(f'Cảnh {index}: cần cả lời kể và file giọng đọc, hoặc để trống cả hai.')
        voice_length = 0.0
        if voice:
            if not voice.is_file():
                raise ValueError(f'Cảnh {index}: không tìm thấy file giọng đọc.')
            info = probe(voice)
            if not _has_stream(info, 'audio'):
                raise ValueError(f'Cảnh {index}: file giọng đọc không có track tiếng.')
            voice_length = duration(info)
            if voice_length > end - start + MAX_VOICE_OVERRUN:
                raise ValueError(f'Cảnh {index}: giọng đọc dài {voice_length:.1f} giây, cảnh dài {end - start:.1f} '
                                 'giây. Hãy rút ngắn lời kể hoặc kéo dài cảnh.')
        length = math.ceil(max(end - start, voice_length) * FPS - 1e-7) / FPS
        prepared.append(_TimedScene(RenderScene(start, end, text, voice), length, voice_length))
    if not prepared:
        raise ValueError('Thêm ít nhất một cảnh để xuất video.')
    return prepared


def _render_scene(source, timed, size, has_source_audio, burn, folder, cancel, progress):
    scene = timed.scene
    source_length = scene.end - scene.start
    width, height = size
    video = (f'[0:v:0]trim=duration={source_length:.9f},setpts=PTS-STARTPTS,'
             f'fps={FPS},{_framing(width, height)},'
             f'tpad=stop_mode=clone:stop_duration={max(0, timed.length - source_length) + 1 / FPS:.9f},'
             f'trim=duration={timed.length:.9f}')
    if burn and scene.voice:
        (folder / 'scene.ass').write_text(render_ass([(0, timed.voice_length, scene.text)], width, height),
                                         encoding='utf-8')
        video += ',ass=filename=scene.ass'
    video += '[video]'

    silence = 'anullsrc=r=48000:cl=stereo'
    source_audio = (f'[0:a:0]aresample=48000:async=1:first_pts=0,atrim=duration={source_length:.9f},'
                    'aformat=channel_layouts=stereo,apad' if has_source_audio else silence)
    voice_audio = ('[1:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad'
                   if scene.voice else silence)
    filters = ';'.join([video,
                        f'{voice_audio},atrim=duration={timed.length:.9f}[voice]',
                        f'{source_audio},atrim=duration={timed.length:.9f}[original]'])
    inputs = ['-ss', f'{scene.start:.9f}', '-i', source]
    if scene.voice:
        inputs += ['-i', scene.voice]
    run_ffmpeg([*inputs, '-filter_complex_threads', '2', '-filter_complex', filters,
                '-map', '[video]', '-map', '[voice]', '-map', '[original]',
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p', '-threads:v', '4',
                '-c:a', 'pcm_s16le', '-t', f'{timed.length:.9f}', folder / 'scene.mkv'],
               timed.length, cancel, progress, cwd=folder)


def _mux_review(folder, length, music, volumes, cancel, progress):
    source_volume, music_volume, narration_volume = volumes
    # A relative manifest also avoids URL-style processing of '#', '%' and Unicode
    # in the absolute destination path when concat resolves part filenames.
    inputs = ['-f', 'concat', '-safe', '1', '-i', 'timeline.ffconcat']
    filters = [f'[0:a:0]volume={narration_volume}[voice_scaled]', f'[0:a:1]volume={source_volume}[source]']
    background = '[source]'
    if music and music_volume:
        inputs += ['-stream_loop', '-1', '-i', music]
        filters += [f'[1:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,'
                    f'volume={music_volume}[music]',
                    '[source][music]amix=inputs=2:duration=first:normalize=0[background]']
        background = '[background]'
    filters += ['[voice_scaled]asplit=2[voice][sidechain]',
                f'{background}[sidechain]sidechaincompress=threshold=0.025:ratio=6:attack=12:release=220[ducked]',
                '[voice][ducked]amix=inputs=2:duration=first:normalize=0,'
                'alimiter=limit=0.95:level=0:latency=1[mix]']
    run_ffmpeg([*inputs, '-filter_complex', ';'.join(filters), '-map', '0:v:0', '-map', '[mix]',
                '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
                '-t', f'{length:.9f}', folder / 'review.mp4'], length, cancel, progress, cwd=folder)


def _publish(files, cancel):
    reserved = []
    try:
        for _, target in files:
            with target.open('xb'):
                reserved.append(target)
        check_cancel(cancel)
        for staging, target in files:
            staging.replace(target)
    except BaseException:
        for target in reserved:
            target.unlink(missing_ok=True)
        raise


def render_review(source, scenes, output, cancel, progress, *, ratio='9:16', music=None,
                  source_volume=.18, music_volume=.12, narration_volume=1.0, burn=True):
    """Return the published MP4 path; publish an SRT beside it when there is narration."""
    check_cancel(cancel)
    validate_bundle()
    if ratio not in RESOLUTIONS:
        raise ValueError('Tỉ lệ video phải là 9:16 hoặc 16:9.')
    volumes = (source_volume, music_volume, narration_volume)
    if not all(0 <= volume <= 2 for volume in volumes):
        raise ValueError('Âm lượng phải nằm trong khoảng 0–2.')
    source = pathlib.Path(source).resolve()
    output = pathlib.Path(output).absolute()
    if output.suffix.lower() != '.mp4':
        raise ValueError('File xuất review cần có đuôi .mp4.')
    if not source.is_file():
        raise ValueError('Không tìm thấy phim nguồn.')
    info = probe(source)
    if not _has_stream(info, 'video'):
        raise ValueError('Phim nguồn không có track hình.')
    timed_scenes = _prepare_scenes(scenes, duration(info), cancel)
    total = sum(timed.length for timed in timed_scenes)
    music = pathlib.Path(music).resolve() if music else None
    if music and (not music.is_file() or not _has_stream(probe(music), 'audio')):
        raise ValueError('Không tìm thấy track âm thanh trong file nhạc nền.')
    size = RESOLUTIONS[ratio]
    has_source_audio = source_volume > 0 and _has_stream(info, 'audio')
    subtitles = output.with_suffix('.srt')
    has_subtitles = any(timed.scene.voice for timed in timed_scenes)
    if output.exists() or (has_subtitles and subtitles.exists()):
        raise FileExistsError('Đã có file MP4 hoặc SRT cùng tên. Hãy chọn tên xuất khác.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.review-', dir=output.parent) as temporary:
        folder = pathlib.Path(temporary)
        cues = []
        manifest = ['ffconcat version 1.0']
        offset = 0.0
        for index, timed in enumerate(timed_scenes):
            check_cancel(cancel)
            _render_scene(source, timed, size, has_source_audio, burn, folder, cancel,
                          lambda value: progress(.92 * (offset + timed.length * value) / total))
            name = f'part-{index:04d}.mkv'
            (folder / 'scene.mkv').replace(folder / name)
            manifest += [f"file '{name}'", f'duration {timed.length:.9f}']
            if timed.scene.voice:
                cues.append((offset, offset + timed.voice_length, timed.scene.text))
            offset += timed.length
        (folder / 'timeline.ffconcat').write_text('\n'.join(manifest) + '\n', encoding='ascii')
        _mux_review(folder, total, music, volumes, cancel, lambda value: progress(.92 + .07 * value))
        files = []
        if cues:
            srt = folder / 'review.srt'
            srt.write_text(render_srt(reflow(cues, *size)), encoding='utf-8')
            files.append((srt, subtitles))
        files.append((folder / 'review.mp4', output))
        _publish(files, cancel)
    progress(1)
    return output
