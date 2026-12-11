import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dubbing_language as language
from engine import Cancelled


def gemini_result(*rows):
    return {'steps': [{'type': 'model_output', 'content': [
        {'type': 'text', 'text': json.dumps({'translations': rows})},
    ]}]}


class DubbingLanguageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.cancel = threading.Event()
        self.cues = [(1.25, 3.1, '别动。'), (3.1, 4.75, '你是谁？')]

    def test_gb18030_srt_retains_time_and_overlap_for_dubbing(self):
        path = self.root / 'phụ đề.srt'
        path.write_bytes((
            '1\r\n00:00:00,100 --> 00:00:00,700\r\n【音乐】\r\n\r\n'
            '2\r\n00:00:01,250 --> 00:00:03,110\r\n<i>别动。</i>\r\n\r\n'
            '3\r\n00:00:03,100 --> 00:00:04,750\r\n<font color="#fff">你是谁？</font>\r\n'
        ).encode('gb18030'))
        self.assertEqual(language.load_dialogue_srt(path), [(1.25, 3.11, '别动。'), self.cues[1]])

    def test_uses_context_without_applying_it_as_extra_cues(self):
        result = gemini_result({'id': 2, 'text': 'Anh là ai?'}, {'id': 1, 'text': 'Đứng yên.'})
        with mock.patch.object(language, 'request_interaction', return_value=result) as request:
            translated = language.translate_dialogue(
                self.cues, 'test-key', self.cancel,
                previous=[(0.1, 1.2, '他来了。')], following=['小心！'],
            )
        self.assertEqual(translated, ['Đứng yên.', 'Anh là ai?'])
        payload = request.call_args.args[0]
        data = json.loads(payload['input'][1]['text'])
        self.assertEqual(data['previous'], ['他来了。'])
        self.assertEqual(data['following'], ['小心！'])
        self.assertEqual(data['batch'], [
            {'id': 1, 'seconds': 1.85, 'zh': '别动。'},
            {'id': 2, 'seconds': 1.65, 'zh': '你是谁？'},
        ])

    def test_invalid_translation_is_rejected_as_one_batch(self):
        for rows in (
            [{'id': 1, 'text': 'Đứng yên.'}],
            [{'id': 1, 'text': 'Đứng yên.'}, {'id': 1, 'text': 'Anh là ai?'}],
            [{'id': 1, 'text': 'Đứng yên.'}, {'id': 2, 'text': '你是谁？'}],
        ):
            with self.subTest(rows=rows), mock.patch.object(language, 'request_interaction', return_value=gemini_result(*rows)):
                with self.assertRaisesRegex(RuntimeError, 'Nhóm này chưa được lưu'):
                    language.translate_dialogue(self.cues, 'test-key', self.cancel)

    def test_cancelled_translation_has_no_remote_request(self):
        self.cancel.set()
        with mock.patch.object(language, 'request_interaction') as request:
            with self.assertRaises(Cancelled):
                language.translate_dialogue(self.cues, 'test-key', self.cancel)
        request.assert_not_called()


if __name__ == '__main__':
    unittest.main()
