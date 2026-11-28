import base64
import io
import json
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import ai_providers as ai
import subtitle_layout as layout
import engine


class LayoutTests(unittest.TestCase):
    def test_portrait_cannot_become_fullscreen_paragraph(self):
        text = 'Xin chào đây là phụ đề rất dài cần chia thành những cụm ngắn để không che hết màn hình video. ' * 5
        cues = layout.reflow([(2, 30, text)], 1080, 1920)
        self.assertGreater(len(cues), 2)
        self.assertTrue(all(len(t.splitlines()) <= 2 for a, b, t in cues))
        self.assertEqual(' '.join(t.replace('\n', ' ') for a, b, t in cues), text.strip())
        self.assertEqual((cues[0][0], cues[-1][1]), (2, 30))
        self.assertTrue(all(left[1] == right[0] for left, right in zip(cues, cues[1:])))
        self.assertEqual(layout.style(1080, 1920)['size'], 44)

    def test_resolution_and_rotation(self):
        self.assertEqual(layout.geometry({'streams': [{'codec_type': 'video', 'width': 1920, 'height': 1080, 'side_data_list': [{'rotation': -90}]}]}), (1080, 1920))
        ass = layout.render_ass([(1, 3, 'Hello')], 720, 1280)
        self.assertIn('PlayResX: 720', ass)
        self.assertIn('PlayResY: 1280', ass)

    def test_ass_cannot_inject_commands(self):
        ass = layout.render_ass([(1, 2, r'{\pos(0,0)}hello <b>world</b>')], 1080, 1920)
        self.assertNotIn(r'{\pos', ass)
        self.assertNotIn('<b>', ass)

    def test_preserve_silence_and_clamp_font(self):
        cues = layout.reflow([(1, 2, 'Hello'), (7, 8, 'World')], 1920, 1080)
        self.assertEqual([c[:2] for c in cues], [(1, 2), (7, 8)])
        self.assertEqual(layout.style(1080, 1920, font_size=72)['size'], 60)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audio = pathlib.Path(self.temp.name) / 'audio.wav'
        self.audio.write_bytes(b'RIFF-synthetic-audio')
        self.cancel = threading.Event()

    def test_meta_multipart_and_language(self):
        with mock.patch.object(ai, 'request_json', return_value={'transcript': 'Xin chào'}) as request:
            self.assertEqual(ai.transcribe('meta', self.audio, 'secret-meta', 'muse-voice-transcribe-1.0', 'vi', self.cancel), 'Xin chào')
        args = request.call_args.args
        self.assertEqual(args[0], 'https://api.meta.ai/v1/asr/transcribe')
        self.assertIn(b'"languageBias": ["Vietnamese"]', args[2])
        self.assertIn(b'name="audio"; filename="audio.wav"', args[2])
        self.assertIn(b'"mode": "ENDPOINTING"', args[2])

    def test_gemini_audio_and_request_key_header(self):
        response = mock.MagicMock()
        response.__enter__.side_effect = lambda: io.StringIO('{"candidates":[{"content":{"parts":[{"text":"Xin chào"}]}}]}')
        with mock.patch('urllib.request.urlopen', return_value=response) as request:
            self.assertEqual(ai.transcribe('gemini', self.audio, 'secret-google', 'gemini-3.8-flash', 'vi', self.cancel), 'Xin chào')
        req = request.call_args.args[0]
        self.assertTrue(req.full_url.startswith('https://generativelanguage.googleapis.com/'))
        self.assertEqual(req.get_header('X-goog-api-key'), 'secret-google')
        self.assertIsNone(req.get_header('Authorization'))
        self.assertNotIn('secret-google', req.full_url)
        blob = json.loads(req.data)['contents'][0]['parts'][1]['inlineData']['data']
        self.assertEqual(base64.b64decode(blob), self.audio.read_bytes())

    def test_layout_validation_and_no_automatic_commands(self):
        image = pathlib.Path(self.temp.name) / 'frame.jpg'
        image.write_bytes(b'JPEG')
        for text in ('{"preset":"top","font_size":22,"reason":"Tránh chữ cũ"}', '{"preset":"run.exe","font_size":999,"reason":"x"}'):
            result = {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]}
            with mock.patch.object(ai, 'request_json', return_value=result) as request:
                if 'run.exe' in text:
                    with self.assertRaises(RuntimeError):ai.suggest_layout('meta', 'secret', 'model', [image], 1080, 1920, self.cancel)
                else:
                    self.assertEqual(ai.suggest_layout('meta', 'secret', 'model', [image], 1080, 1920, self.cancel)['preset'], 'top')
                    payload = json.loads(request.call_args.args[2])
                    self.assertFalse(payload['store'])
                    self.assertNotIn('tools', payload)

    def test_provider_is_part_of_checkpoint_identity(self):
        from captions import generate
        def fake_run(args, seconds, cancel, progress, cwd=None, log_path=None):
            if log_path:pathlib.Path(log_path).write_text('')
            else:pathlib.Path(args[-1]).write_bytes(b'audio')
        recognize = mock.Mock(return_value='hello world')
        checkpoints=[]
        with mock.patch.object(engine, 'run_ffmpeg', side_effect=fake_run):
            for provider in ('meta', 'gemini'):
                settings=engine.Settings(operation='srt', provider=provider, model='same-name')
                _, checkpoint=generate(self.audio, pathlib.Path(self.temp.name)/'out', settings, 0, 3, self.cancel, lambda p:None, 'fake', recognize, lambda *a:[(1,2,'hello world')])
                checkpoints.append(checkpoint)
        self.assertNotEqual(checkpoints[0],checkpoints[1])
        self.assertEqual(recognize.call_count,2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
