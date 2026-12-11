"""Optional local MRX dialogue, music and effects separation for dubbing.

MRX: Petermann, Wichern, Wang and Le Roux, ICASSP 2022 (MERL, MIT).
ONNX export and compaction: audiojs, https://huggingface.co/audiojs/mrx.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import wave

from engine import FLAGS, ROOT, check_cancel, duration, probe, run_ffmpeg


MODEL_FILE = 'mrx.int8.onnx'
MODEL_SHA256 = 'd876c92d224f5d8cd2207d528b23369da895a6de71fb24132416fcb16f9f8424'
MODEL_URL = (
    'https://huggingface.co/audiojs/mrx/resolve/'
    'dedc823a0bea2ed085d19e8b7f32589d35169ee8/mrx.int8.onnx'
)
PACKAGES = ('numpy==2.3.5', 'onnxruntime==1.23.2')
SAMPLE_RATE = 44100
FINAL_RATE = 48000
WINDOW_SIZES = (1024, 2048, 8192)
HOP = 256
CHUNK = 8 * SAMPLE_RATE
OVERLAP = 2 * SAMPLE_RATE


def _data_dir():
    base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / '.local' / 'share'))
    return base / 'VideoStudio' / 'separation'


def _venv_python(folder):
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def _file_digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def _find_python(separator=''):
    if separator:
        return Path(separator).expanduser().resolve()
    return _venv_python(_data_dir() / 'venv')


def separator_ready(separator=''):
    """Cheap availability check for the GUI; hashes are checked before inference."""
    folder = _data_dir()
    return (
        _find_python(separator).is_file()
        and (folder / MODEL_FILE).is_file()
        and (bool(separator) or (folder / 'ready').is_file())
    )


def _command(args, cancel, *, on_progress=None, environment=None):
    check_cancel(cancel)
    process = subprocess.Popen(
        [str(arg) for arg in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace',
        creationflags=FLAGS, env=environment,
    )
    stopped = threading.Event()

    def stop_process():
        while not stopped.is_set():
            if cancel.wait(.15):
                if process.poll() is None:
                    try:
                        process.terminate()
                    except OSError:
                        pass
                return

    monitor = threading.Thread(target=stop_process, daemon=True)
    monitor.start()
    try:
        recent = []
        with process.stdout:
            for line in process.stdout:
                line = line.strip()
                if line.startswith('PROGRESS ') and on_progress is not None:
                    on_progress(float(line.split()[1]))
                elif line:
                    recent = (recent + [line])[-8:]
        exit_code = process.wait()
        check_cancel(cancel)
        if exit_code:
            detail = '\n'.join(recent)[-1800:] or f'Mã thoát {exit_code}.'
            raise RuntimeError(detail)
    finally:
        stopped.set()
        if process.poll() is None:
            process.kill()
            process.wait()


def _setup_python(separator):
    if separator:
        path = _find_python(separator)
        if path.is_file():
            return [path]
        raise ValueError('Không tìm thấy Python được chọn.')
    launcher = shutil.which('py')
    if launcher and os.name == 'nt':
        return [launcher, '-3.12']
    if not getattr(sys, 'frozen', False) and sys.version_info[:2] == (3, 12):
        return [sys.executable]
    python = shutil.which('python')
    if python:
        return [python]
    raise ValueError('Cài Python 3.12 x64 từ python.org, sau đó bấm Cài bộ tách nền hoặc chọn python.exe.')


def _download_model(model, cancel, progress):
    request = urllib.request.Request(MODEL_URL, headers={'User-Agent': 'Tool-vid local separator'})
    partial = None
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            with tempfile.NamedTemporaryFile(dir=model.parent, suffix='.partial', delete=False) as output:
                partial = Path(output.name)
                read = 0
                while True:
                    check_cancel(cancel)
                    block = response.read(512 * 1024)
                    if not block:
                        break
                    read += len(block)
                    if read > 40 * 1024 * 1024:
                        raise RuntimeError('Tệp MRX lớn hơn kích thước hỗ trợ.')
                    output.write(block)
                    progress(.70 + .25 * min(1, read / 31_300_000))
        if _file_digest(partial) != MODEL_SHA256:
            raise RuntimeError('Checksum của mô hình MRX không khớp. Hãy thử tải lại.')
        check_cancel(cancel)
        os.replace(partial, model)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def install_separator(cancel, progress, *, separator=''):
    """Install a Windows Python 3.12 venv and the pinned MRX weights for this user."""
    folder = _data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    python = _find_python()
    model = folder / MODEL_FILE
    ready = folder / 'ready'
    check_cancel(cancel)
    try:
        if not ready.is_file() or not python.is_file():
            ready.unlink(missing_ok=True)
            launcher = _setup_python(separator)
            _command([*launcher, '-c', 'import struct, sys; assert sys.version_info[:2] == (3, 12) '
                      'and struct.calcsize("P") == 8, "Use Python 3.12 x64"'], cancel)
            progress(.05)
            _command([*launcher, '-m', 'venv', folder / 'venv'], cancel)
            progress(.20)
            _command([python, '-m', 'pip', '--disable-pip-version-check', 'install',
                      '--only-binary=:all:', *PACKAGES], cancel)
            _command([python, '-c', 'import numpy, onnxruntime'], cancel)
        progress(.70)
        if not model.is_file() or _file_digest(model) != MODEL_SHA256:
            _download_model(model, cancel, progress)
    except OSError as exc:
        raise RuntimeError('Không thể cài bộ tách nền. Kiểm tra quyền ghi và kết nối mạng.') from exc
    check_cancel(cancel)
    ready.write_text(MODEL_SHA256 + '\n', encoding='ascii')
    progress(1)
    return python


def _decoded_loudness(log):
    # Use the final ebur128 summary, which measures the original stereo mix once.
    matches = re.findall(r'\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS', log.read_text(encoding='utf-8', errors='replace'))
    return float(matches[-1]) if matches else -70.0


def separate_background(source, destination, cancel, progress, *, separator=''):
    """Estimate the original music and effects as a stereo 48 kHz PCM WAV."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if source == destination or destination.suffix.lower() != '.wav':
        raise ValueError('Chọn một tệp đầu ra WAV khác tệp nguồn.')
    check_cancel(cancel)
    if not separator_ready(separator):
        raise ValueError('Chưa cài bộ tách nền MRX. Chạy “py -3.12 dubbing_separation.py --install” hoặc chọn tệp nền có sẵn.')
    python = _find_python(separator)
    model = _data_dir() / MODEL_FILE
    if _file_digest(model) != MODEL_SHA256:
        raise ValueError('Mô hình MRX không khớp checksum. Hãy cài lại bộ tách nền.')
    info = probe(source)
    if not any(stream.get('codec_type') == 'audio' for stream in info.get('streams', [])):
        raise ValueError('Tệp nguồn không có luồng âm thanh để tách.')
    seconds = duration(info)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dubbing-separation-', dir=destination.parent) as scratch:
        scratch = Path(scratch)
        original, measured = scratch / 'source.wav', scratch / 'loudness.log'
        run_ffmpeg(
            ['-i', source, '-map', '0:a:0', '-vn', '-ac', 2, '-ar', SAMPLE_RATE, '-af',
             'aresample=async=1:first_pts=0,ebur128=framelog=verbose', '-c:a', 'pcm_s16le', original],
            seconds, cancel, lambda value: progress(.1 * value), log_path=measured,
        )
        measured_lu = _decoded_loudness(measured)
        # Prevent raising near-silence to the training level.
        gain_db = max(-24, min(24, -27 - measured_lu)) if measured_lu > -60 else 0
        separated = scratch / 'separated.wav'
        child_env = dict(os.environ, PYTHONUTF8='1', PYTHONNOUSERSITE='1')
        try:
            _command([python, '-u', ROOT / 'dubbing_separation.py', '--worker', model, original,
                      separated, str(gain_db)], cancel,
                     on_progress=lambda value: progress(.10 + .82 * value), environment=child_env)
        except RuntimeError as exc:
            raise RuntimeError(f'Tách nền MRX thất bại. {exc}') from exc
        with wave.open(str(original), 'rb') as inp, wave.open(str(separated), 'rb') as out:
            if out.getparams()[:4] != inp.getparams()[:4] or not out.getnframes():
                raise RuntimeError('Tệp nền không khớp với thời lượng và định dạng của tiếng nguồn.')
        staged = scratch / 'final.wav'
        run_ffmpeg(['-i', separated, '-map', '0:a:0', '-ac', 2, '-ar', FINAL_RATE, '-c:a', 'pcm_s16le', staged],
                   seconds, cancel, lambda value: progress(.92 + .08 * value))
        check_cancel(cancel)
        os.replace(staged, destination)
    progress(1)
    return destination


def _spectrogram(np, signal, window):
    width = len(window)
    half = width // 2
    mode = 'reflect' if len(signal) > 1 else 'constant'
    centered = np.pad(signal, (half, half), mode)
    frames = np.lib.stride_tricks.sliding_window_view(centered, width)[::HOP]
    spectrum = np.fft.rfft(frames * window, axis=1, norm='ortho')
    return spectrum.T.copy()


def _resynthesize(np, estimate, window, samples):
    width = len(window)
    reconstructed = np.fft.irfft(estimate.T, n=width, axis=1, norm='ortho') * window
    length = (len(reconstructed) - 1) * HOP + width
    waveform = np.zeros(length, np.float32)
    weights = np.zeros(length, np.float32)
    window_power = window ** 2
    for i, frame in enumerate(reconstructed):
        offset = i * HOP
        waveform[offset:offset + width] += frame
        weights[offset:offset + width] += window_power
    center = slice(width // 2, width // 2 + samples)
    return waveform[center] / np.maximum(weights[center], 1e-8)


def _music_and_effects(np, session, signal, gain, windows):
    estimated = np.empty_like(signal)
    for channel in range(2):
        mono = signal[:, channel] * gain
        if not np.any(mono):
            estimated[:, channel] = 0
            continue
        specs = [_spectrogram(np, mono, window) for window in windows]
        features = {f'mag_{len(window)}': np.ascontiguousarray(np.abs(spec)[None], dtype=np.float32)
                    for spec, window in zip(specs, windows)}
        masks = session.run([f'mask_{size}' for size in WINDOW_SIZES], features)
        background = np.zeros(len(mono), np.float32)
        for window, spec, mask in zip(windows, specs, masks):
            # Model stem order: music, speech, effects. Drop the speech mask.
            background += _resynthesize(np, spec * (mask[0, 0] + mask[0, 2]), window, len(mono))
        estimated[:, channel] = background / gain
    if not np.isfinite(estimated).all():
        raise RuntimeError('ONNX trả giá trị âm thanh không hữu hạn.')
    return estimated


def _pcm_write(np, stream, audio):
    stream.writeframesraw((np.clip(audio, -1, 32767 / 32768) * 32768).astype('<i2').tobytes())


def _worker(model, source, output, gain_db):
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError('Python tách nền cần NumPy và ONNX Runtime. Hãy cài lại bộ tách nền.') from exc
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=options, providers=['CPUExecutionProvider'])
    windows = [np.hanning(size + 1)[:-1].astype(np.float32) for size in WINDOW_SIZES]
    gain = math.pow(10, gain_db / 20)
    fade = np.linspace(0, 1, OVERLAP, dtype=np.float32)[:, None]
    with wave.open(str(source), 'rb') as inp, wave.open(str(output), 'wb') as out:
        if (inp.getnchannels(), inp.getsampwidth(), inp.getframerate()) != (2, 2, SAMPLE_RATE):
            raise ValueError('Đầu vào MRX phải là PCM16 stereo 44,1 kHz.')
        total = inp.getnframes()
        if not total:
            raise ValueError('Luồng âm thanh nguồn trống.')
        out.setparams(inp.getparams())
        previous = None
        for offset in range(0, total, CHUNK - OVERLAP):
            inp.setpos(offset)
            raw = inp.readframes(min(CHUNK, total - offset))
            samples = np.frombuffer(raw, dtype='<i2').astype(np.float32).reshape(-1, 2) / 32768
            background = _music_and_effects(np, session, samples, gain, windows)
            if previous is not None:
                background[:OVERLAP] = previous * (1 - fade) + background[:OVERLAP] * fade
            end = offset + len(background)
            final = end == total
            write = len(background) if final else len(background) - OVERLAP
            _pcm_write(np, out, background[:write])
            print(f'PROGRESS {(offset + write) / total:.6f}', flush=True)
            if final:
                break
            previous = background[write:]


def _main():
    parser = argparse.ArgumentParser(description='Cài hoặc chạy bộ tách nền MRX cục bộ.')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--worker', nargs=4, metavar=('MODEL', 'SOURCE', 'OUTPUT', 'GAIN_DB'))
    args = parser.parse_args()
    if args.install:
        python = install_separator(threading.Event(), lambda value: print(f'{value:.0%}', flush=True))
        print(f'Đã cài bộ tách nền MRX: {python}')
    else:
        model, source, output, gain = args.worker
        _worker(model, source, output, float(gain))


if __name__ == '__main__':
    _main()
