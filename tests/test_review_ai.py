import base64
import io
import json
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import wave
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import engine
import review_ai


def response(*content):
    return {'status': 'completed', 'steps': [{'type': 'model_output', 'content': list(content)}]}


class ReviewAITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = pathlib.Path(directory.name)
        self.cancel = threading.Event()

    def test_long_range_uses_media_samples_and_maps_output_to_source(self):
        source = self.folder / 'phim.mp4'
        source.touch()
        samples = []

        def encode(args, seconds, cancel, progress):
            samples.append((args[1], seconds))
            self.assertIn('0:a:0?', args)
            args[-1].write_bytes(b'proxy-with-audio')
            progress(1)

        valid = {'title': 'Cuộc gặp bất ngờ', 'reason': 'Có nút thắt', 'scenes': [
            {'section': 2, 'start': 4.5, 'end': 12, 'text': 'Cánh cửa đột nhiên mở ra.'},
            {'section': 2, 'start': 18, 'end': 25, 'text': 'Người đứng sau cửa khiến cả phòng im lặng.'},
        ]}
        invalid = {'title': 'Ngoài khoảng', 'reason': 'Lỗi mốc', 'scenes': [
            {'section': 2, 'start': 99, 'end': 110, 'text': 'Không được dùng.'},
        ]}
        result = response({'type': 'text', 'text': json.dumps({'candidates': [invalid, valid]})})
        source_info = {'format': {'duration': 2000}, 'streams': [{'codec_type': 'video'}]}
        with mock.patch.object(review_ai, 'probe', return_value=source_info), \
                mock.patch.object(review_ai, 'run_ffmpeg', side_effect=encode), \
                mock.patch.object(review_ai, 'request_interaction', return_value=result) as request:
            found = review_ai.propose_reviews(source, 20, 1020, 60, 'test-key', self.cancel, lambda _: None)

        self.assertEqual(samples, [(20, 105), (467.5, 105), (915, 105)])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['scenes'][0]['start'], 472)
        self.assertEqual(found[0]['scenes'][0]['end'], 479.5)
        payload = request.call_args.args[0]
        self.assertNotIn('tools', payload)
        videos = [part for part in payload['input'] if part['type'] == 'video']
        self.assertEqual(len(videos), 3)
        self.assertEqual(base64.b64decode(videos[0]['data']), b'proxy-with-audio')

    def test_tts_only_publishes_verified_pcm(self):
        path = self.folder / 'giọng kể.wav'
        path.write_bytes(b'previous')
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wav:
            wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
            wav.writeframes(b'\x00\x00' * 240)
        invalid = response({'type': 'audio', 'data': base64.b64encode(b'RIFF-truncated').decode()})
        valid = response({'type': 'audio', 'mime_type': 'audio/wav', 'data': base64.b64encode(buffer.getvalue()).decode()})
        with mock.patch.object(review_ai, 'request_interaction', side_effect=[invalid, valid]) as request:
            with self.assertRaisesRegex(RuntimeError, 'WAV hợp lệ'):
                review_ai.tts('Xin chào.', path, 'test-key', self.cancel)
            self.assertEqual(path.read_bytes(), b'previous')
            self.assertEqual(review_ai.tts('Xin chào.', path, 'test-key', self.cancel), path)
        self.assertEqual(path.read_bytes(), buffer.getvalue())
        payload = request.call_args.args[0]
        self.assertEqual(payload['input'][0]['content'][0]['text'], 'Xin chào.')
        self.assertEqual(payload['response_format']['mime_type'], 'audio/wav')
        self.assertEqual(list(self.folder.glob('.narration-*')), [])

    def test_http_transport_never_reposts_an_ambiguous_failure(self):
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('timeout')) as urlopen:
            with self.assertRaisesRegex(RuntimeError, 'không tự gửi lại'):
                review_ai.request_interaction({'model': 'valid-model', 'input': 'Xin chào'}, 'secret', self.cancel)
        urlopen.assert_called_once()
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header('X-goog-api-key'), 'secret')
        self.assertNotIn('secret', request.full_url)
        self.assertNotIn(b'secret', request.data)
        self.assertFalse(json.loads(request.data)['store'])

    def test_tts_cancellation_preserves_completed_audio(self):
        path = self.folder / 'voice.wav'
        path.write_bytes(b'kept')
        self.cancel.set()
        with mock.patch.object(review_ai, 'request_interaction') as request:
            with self.assertRaises(engine.Cancelled):
                review_ai.tts('Xin chào.', path, 'test-key', self.cancel)
        request.assert_not_called()
        self.assertEqual(path.read_bytes(), b'kept')


if __name__ == '__main__':
    unittest.main()
