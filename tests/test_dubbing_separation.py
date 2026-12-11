from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dubbing_separation as separation
from engine import Cancelled


class SeparationPrerequisiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='test-mrx-')
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.cancel = threading.Event()
        patch = mock.patch.object(separation, '_data_dir', return_value=self.folder)
        patch.start()
        self.addCleanup(patch.stop)

    def test_missing_model_does_not_replace_existing_output(self):
        destination = self.folder / 'existing.wav'
        destination.write_bytes(b'prior export')
        with self.assertRaisesRegex(ValueError, 'Chưa cài'):
            separation.separate_background(self.folder / 'movie.mp4', destination, self.cancel, lambda _: None)
        self.assertEqual(destination.read_bytes(), b'prior export')

    def test_unverified_weights_rejected_before_media_processing(self):
        (self.folder / separation.MODEL_FILE).write_bytes(b'incorrect weights')
        with mock.patch.object(separation, 'probe') as probe, self.assertRaisesRegex(ValueError, 'checksum'):
            separation.separate_background(self.folder / 'movie.mp4', self.folder / 'out.wav', self.cancel,
                                           lambda _: None, separator=sys.executable)
        probe.assert_not_called()

    def test_cancelled_request_does_not_start_worker(self):
        self.cancel.set()
        with mock.patch.object(separation, '_command') as command, self.assertRaises(Cancelled):
            separation.separate_background(self.folder / 'movie.mp4', self.folder / 'out.wav', self.cancel,
                                           lambda _: None)
        command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
