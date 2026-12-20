import array
import math
import pathlib
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from captions import read_srt
from dubbing_render import render_dubbing
from engine import duration, probe, run_ffmpeg, validate_bundle


class DubbingRenderTests(unittest.TestCase):
    def setUp(self):
        try:
            validate_bundle()
        except ValueError as exc:
            self.skipTest(str(exc))
        work = tempfile.TemporaryDirectory(prefix='dub-test-')
        self.addCleanup(work.cleanup)
        self.folder = pathlib.Path(work.name)
        self.cancel = threading.Event()
        self.source = self.folder / 'phim #gốc.mp4'
        self.background = self.folder / 'nhạc nền sạch.wav'
        self.ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=30:d=3.2', '-f', 'lavfi', '-i',
                     'sine=frequency=1650:sample_rate=48000:duration=3.2', '-c:v', 'libx264',
                     '-c:a', 'aac', self.source])
        self.ffmpeg(['-f', 'lavfi', '-i', 'aevalsrc=0.12*sin(2*PI*350*t)|0.07*sin(2*PI*520*t):s=48000:d=3.2',
                     self.background])

    def ffmpeg(self, args):
        run_ffmpeg(args, 3.2, self.cancel, lambda _: None)

    def voice(self, name, frequency, seconds):
        voice = self.folder / f'{name}.wav'
        self.ffmpeg(['-f', 'lavfi', '-i', f'sine=frequency={frequency}:sample_rate=24000:duration={seconds}', voice])
        return voice

    @staticmethod
    def amplitude(samples, frequency, start, channel=0):
        frame = round(start * 48000)
        values = samples[frame * 2 + channel:(frame + 4800) * 2:2]
        angle = 2 * math.pi * frequency / 48_000
        x = sum(sample * math.cos(angle * index) for index, sample in enumerate(values))
        y = sum(sample * math.sin(angle * index) for index, sample in enumerate(values))
        return 2 * math.hypot(x, y) / len(values)

    def test_keeps_video_and_stereo_background_with_timed_vietnamese_narration(self):
        lines = [SimpleNamespace(start=.8, end=1.3, text='Lời thoại tiếng Việt thứ nhất.',
                                 voice=self.voice('first', 780, .65)),
                 SimpleNamespace(start=2, end=2.65, text='Lời thoại thứ hai.',
                                 voice=self.voice('second', 900, .25))]
        output = self.folder / 'phim lồng tiếng.mp4'
        reports = []
        self.assertEqual(render_dubbing(self.source, self.background, lines, output,
                                        self.cancel, reports.append), output)
        info = probe(output)
        video, audio = info['streams']
        self.assertEqual((video['width'], video['height'], video['codec_name']), (320, 180, 'h264'))
        self.assertEqual((audio['channels'], audio['tags']['language']), (2, 'vie'))
        self.assertAlmostEqual(duration(info), 3.2, delta=.04)
        self.assertEqual(reports[-1], 1)

        for movie, name in ((self.source, 'source'), (output, 'dubbed')):
            self.ffmpeg(['-i', movie, '-map', '0:v:0', '-c:v', 'copy', '-f', 'h264', self.folder / f'{name}.avc'])
        self.assertEqual((self.folder / 'source.avc').read_bytes(), (self.folder / 'dubbed.avc').read_bytes())

        raw = self.folder / 'mixed.raw'
        self.ffmpeg(['-i', output, '-map', '0:a:0', '-f', 'f32le', raw])
        samples = array.array('f')
        samples.frombytes(raw.read_bytes())
        for start in (.15, .9, 1.55, 2.05, 2.95):
            self.assertGreater(self.amplitude(samples, 350, start), .085)
            self.assertGreater(self.amplitude(samples, 520, start, channel=1), .045)
            self.assertLess(self.amplitude(samples, 1650, start), .004)
        self.assertLess(self.amplitude(samples, 780, .55), .005)
        self.assertGreater(self.amplitude(samples, 780, .9), .06)
        self.assertLess(self.amplitude(samples, 780, 1.35), .005)
        self.assertGreater(self.amplitude(samples, 900, 2.05), .06)
        self.assertLess(self.amplitude(samples, 900, 2.45), .005)
        self.assertEqual(read_srt(output.with_suffix('.srt').read_text(encoding='utf-8')),
                         [(line.start, line.end, line.text) for line in lines])

    def test_does_not_publish_when_speech_cannot_fit(self):
        lines = [SimpleNamespace(start=.8, end=1.0, text='Một câu thoại rất dài.',
                                 voice=self.voice('long', 780, 1.1))]
        output = self.folder / 'dub.mp4'
        with self.assertRaisesRegex(ValueError, 'Câu 1'):
            render_dubbing(self.source, self.background, lines, output, self.cancel, lambda _: None)
        self.assertFalse(output.exists())
        self.assertFalse(output.with_suffix('.srt').exists())

    def test_encodes_unsupported_source_codec_without_resizing(self):
        source = self.folder / 'odd.mkv'
        self.ffmpeg(['-f', 'lavfi', '-i', 'color=red:s=322x242:r=24:d=3.2',
                     '-vf', 'format=rgb24,crop=321:241', '-c:v', 'ffv1', source])
        lines = [SimpleNamespace(start=.8, end=1.3, text='Thử lồng tiếng.',
                                 voice=self.voice('short', 780, .3))]
        output = self.folder / 'dub-odd.mp4'
        render_dubbing(source, self.background, lines, output, self.cancel, lambda _: None)
        video = probe(output)['streams'][0]
        self.assertEqual((video['width'], video['height'], video['codec_name']), (321, 241, 'h264'))
