import base64
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import creator_api as api
from creator_queue import CreatorQueue, expand_prompts


PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf2kAAAAASUVORK5CYII='
)


class CreatorTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix='videostudio-creator-')
        self.addCleanup(sandbox.cleanup)
        self.folder = Path(sandbox.name)
        self.database = CreatorQueue(self.folder / 'creator.sqlite3')
        self.spec = {
            'kind': 'image', 'model': api.IMAGE_MODEL, 'ratio': '9:16', 'quality': '1K',
            'seconds': 0, 'prompt': 'Nhân vật đi dạo qua một khu phố', 'reference': '',
            'output': str(self.folder / 'ảnh sinh'),
        }

    def test_video_request_with_image_input(self):
        reference = self.folder / 'nhân vật.png'
        reference.write_bytes(PNG)
        body = api.generation_body(dict(self.spec, kind='video', model=api.VIDEO_MODEL,
                                        seconds=8, quality='720p', reference=str(reference)))
        self.assertEqual(body['response_format'], {'type': 'video', 'aspect_ratio': '9:16',
                                                   'resolution': '720p', 'duration': '8s'})
        self.assertTrue(body['background'])
        self.assertEqual(body['input'][0]['mime_type'], 'image/png')
        self.assertEqual(base64.b64decode(body['input'][0]['data']), PNG)

    def test_queue_resumes_after_pause_without_resubmitting(self):
        self.database.add([self.spec])
        stop = threading.Event()

        def submit(_body, _key, _stop):
            stop.set()
            return {'id': 'v1_test_resume', 'status': 'in_progress'}

        with mock.patch.object(api, 'submit', side_effect=submit) as submitted:
            self.database.run('secret-test-key', stop)
            submitted.assert_called_once()
        reloaded = CreatorQueue(self.database.path)
        self.assertEqual(reloaded.jobs()[0]['remote_id'], 'v1_test_resume')
        self.assertEqual(reloaded.jobs()[0]['state'], 'pending')
        complete = {'status': 'completed', 'steps': [{'type': 'model_output', 'content': [
            {'type': 'image', 'data': base64.b64encode(PNG).decode('ascii')},
        ]}]}
        stop.clear()
        with mock.patch.object(api, 'submit') as submitted, mock.patch.object(api, 'fetch', return_value=complete) as fetched:
            reloaded.run('secret-test-key', stop)
            submitted.assert_not_called()
            fetched.assert_called_once_with('v1_test_resume', 'secret-test-key', stop)
        job = reloaded.jobs()[0]
        self.assertEqual(job['state'], 'done')
        self.assertEqual(Path(job['detail']).read_bytes(), PNG)
        self.assertNotIn(b'secret-test-key', self.database.path.read_bytes())

    def test_missing_post_receipt_is_not_retried(self):
        ids = self.database.add([self.spec])
        flag = threading.Event()
        with mock.patch.object(api, 'submit', side_effect=api.UnclearResponse('Timeout')) as submit:
            self.database.run('fake-key', flag)
            self.assertEqual(self.database.jobs()[0]['state'], 'unknown')
            self.database.retry(ids)
            self.database.run('fake-key', flag)
            submit.assert_called_once()

    def test_expands_prompt_variants(self):
        self.assertEqual(expand_prompts('Phố {bien_the}', 'buổi chiều\n\nbuổi tối'),
                         ['Phố buổi chiều', 'Phố buổi tối'])
        self.assertEqual(expand_prompts('Phố', 'Góc máy rộng'), ['Phố\nGóc máy rộng'])
        with self.assertRaises(ValueError):
            expand_prompts('Phố {bien_the}')


if __name__ == '__main__':
    unittest.main()
