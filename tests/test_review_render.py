import pathlib
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from captions import read_srt
from engine import duration, probe, run_ffmpeg, validate_bundle
from review_render import RenderScene, preview_review, render_review


class ReviewRenderTests(unittest.TestCase):
    def setUp(self):
        try:
            validate_bundle()
        except ValueError as exc:
            self.skipTest(str(exc))
        temporary = tempfile.TemporaryDirectory(prefix='review-test-')
        self.addCleanup(temporary.cleanup)
        self.folder = pathlib.Path(temporary.name)
        self.cancel = threading.Event()

    def ffmpeg(self, args, seconds=1):
        run_ffmpeg(args, seconds, self.cancel, lambda value: None)

    def tone(self, name, seconds):
        path = self.folder / name
        self.ffmpeg(['-f', 'lavfi', '-i', f'sine=frequency=440:sample_rate=48000:duration={seconds}', path], seconds)
        return path

    def center_pixel(self, movie, timestamp):
        path = self.folder / 'pixel.raw'
        self.ffmpeg(['-ss', timestamp, '-i', movie, '-vf', 'crop=2:2,scale=1:1,format=rgb24',
                     '-frames:v', 1, '-f', 'rawvideo', path])
        return path.read_bytes()[:3]

    def rms_audio(self, movie, timestamp):
        path = self.folder / 'audio.raw'
        self.ffmpeg(['-ss', timestamp, '-i', movie, '-t', '0.2', '-vn', '-ac', 1,
                     '-f', 'f32le', path])
        samples = [sample for (sample,) in struct.iter_unpack('<f', path.read_bytes())]
        return (sum(sample ** 2 for sample in samples) / len(samples)) ** .5

    def test_portrait_timeline_uses_scene_order_and_measured_narration(self):
        source = self.folder / 'bản gốc.mp4'
        self.ffmpeg(['-f', 'lavfi', '-i', 'color=red:s=320x180:r=24:d=1.5',
                     '-f', 'lavfi', '-i', 'color=blue:s=320x180:r=24:d=1.5',
                     '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0',
                     '-c:v', 'libx264', '-pix_fmt', 'yuv420p', source], 3)
        scenes = [RenderScene(2, 2.6, 'Mở đầu.', self.tone('first.wav', 1.1)),
                  RenderScene(0, .65, '', None),
                  RenderScene(.2, .7, 'Kết thúc.', self.tone('last.wav', .35))]
        output = self.folder / 'bản review.mp4'
        progress = []
        self.assertEqual(render_review(source, scenes, output, self.cancel, progress.append,
                                       music=self.tone('music.wav', .6)), output)
        info = probe(output)
        video, audio = info['streams']
        self.assertEqual((video['width'], video['height']), (1080, 1920))
        self.assertEqual(audio['codec_type'], 'audio')
        self.assertAlmostEqual(duration(info), 2.267, delta=.06)
        self.assertEqual(progress[-1], 1)
        red, _, blue = self.center_pixel(output, .9)
        self.assertGreater(blue, red + 100)  # narration extends the selected blue shot
        red, _, blue = self.center_pixel(output, 1.3)
        self.assertGreater(red, blue + 100)  # second edit jumps backwards to the red shot
        music_only = self.rms_audio(output, 1.35)
        self.assertGreater(music_only, .003)
        self.assertGreater(self.rms_audio(output, .35), 3 * music_only)
        cues = read_srt(output.with_suffix('.srt').read_text(encoding='utf-8'))
        self.assertEqual(cues, [(0, 1.1, 'Mở đầu.'), (1.767, 2.117, 'Kết thúc.')])

    def test_preview_and_existing_output_are_safe(self):
        source = self.folder / 'source.mp4'
        self.ffmpeg(['-f', 'lavfi', '-i', 'color=green:s=320x180:r=30:d=1',
                     '-c:v', 'libx264', '-pix_fmt', 'yuv420p', source])
        image = preview_review(source, 0, 1, self.folder / 'preview.png', self.cancel,
                               ratio='16:9', text='Thử phụ đề')
        self.assertTrue(image.read_bytes().startswith(b'\x89PNG'))
        output = self.folder / 'existing.mp4'
        output.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            render_review(source, [RenderScene(0, .5, '', None)], output, self.cancel, lambda value: None)
        self.assertEqual(output.read_bytes(), b'existing')


if __name__ == '__main__':
    unittest.main()
