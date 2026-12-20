import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_providers
import app
import captions
import dubbing_ui
import engine
import review_cli
import review_project
import review_ui
import subtitle_layout
from dubbing import DialogueLine


class StudioRegressions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_subtitle_round_trip(self):
        words = 'xin chào ' * 32
        for end in (1.0001, 1.001, 1.04):
            cues = [(1, end, words)]
            blocks = subtitle_layout.reflow(cues, 320, 240)
            result = captions.read_srt(engine.render_srt(blocks))
            self.assertEqual(' '.join(t for _, _, t in result).split(), words.split())
            self.assertEqual(result[-1][1], max(1.001, end))
            self.assertTrue(all(a[1] == b[0] for a, b in zip(result, result[1:])))
            if end == 1.04:
                self.assertGreater(len(result), 1)
        self.assertEqual(captions.read_srt(engine.render_srt([(0, .0001, 'a')])), [(0, .001, 'a')])
        ass = subtitle_layout.render_ass([(1, 1.001, words)], 320, 240)
        self.assertIn('Dialogue: 0,0:00:01.00,0:00:01.01,', ass)

    def test_clip_padding_for_new_and_cached_chunks(self):
        source = self.folder / 'movie.mp4'
        source.write_bytes(b'fixture')
        aligner = mock.Mock(side_effect=[
            [(299.9, 300.15, 'a'), (300, 300.12, 'padding')],
            [(.8, 1.1, 'b'), (1.02, 1.2, 'padding')],
        ])
        settings = engine.Settings(operation='srt', caption_mode='local')
        args = (source, self.folder, settings, 0, 301, threading.Event(), mock.Mock(), '', None, aligner)

        def ffmpeg(*args, log_path=None):
            if log_path:
                log_path.write_text('', encoding='utf8')

        with mock.patch('engine.run_ffmpeg', side_effect=ffmpeg):
            cues, checkpoint = captions.generate(*args)
        self.assertEqual(cues, [(299.9, 300, 'a'), (300.8, 301, 'b')])
        state = json.loads(checkpoint.read_text(encoding='utf8'))
        state['completed']['1'] = [[.8, 1.1, 'b'], [1.02, 1.2, 'padding']]
        captions.atomic_json(checkpoint, state)
        with mock.patch('engine.run_ffmpeg') as run:
            self.assertEqual(captions.generate(*args)[0], cues)
            run.assert_not_called()
        self.assertEqual(json.loads(checkpoint.read_text(encoding='utf8'))['completed']['1'], [[.8, 1, 'b']])

    def test_review_veto_leaves_dubbing_running(self):
        root = mock.Mock(running=False, busy=False, creator_window=None)
        dub, review = root.dubbing_window, root.review_window
        dub.closing = review.closing = False
        dub.confirm_discard.return_value = True
        review.confirm_discard.return_value = False
        app.App.close(root)
        dub.close.assert_not_called()
        review.close.assert_not_called()
        root.destroy.assert_not_called()
        review.confirm_discard.return_value = True
        app.App.close(root)
        dub.close.assert_called_once_with(confirmed=True)
        review.close.assert_called_once_with(confirmed=True)

    @mock.patch('app.messagebox.showerror')
    def test_invalid_preset_has_no_side_effects(self, error):
        path = self.folder / 'preset.json'
        path.write_text(json.dumps({'version': 2, 'settings': {'caption_mode': 'local'}}), encoding='utf8')
        root = mock.Mock()
        with mock.patch('app.filedialog.askopenfilename', return_value=str(path)):
            app.App.load_preset(root)
        error.assert_called_once()
        self.assertEqual(root.mock_calls, [])

    @mock.patch('app.messagebox.showerror')
    def test_output_and_preset_errors_are_shown(self, error):
        root = mock.Mock()
        root.output.get.return_value = '  '
        app.App.open_output(root)
        error.assert_called_once()
        root.settings.return_value = engine.Settings()
        with mock.patch('app.filedialog.asksaveasfilename', return_value='preset.json'), \
                mock.patch('review_project.write_atomic', side_effect=PermissionError('denied')):
            app.App.save_preset(root)
        self.assertEqual(error.call_count, 2)
        self.assertIn('denied', error.call_args.args)

    def test_editors_accept_decimal_comma(self):
        for editor in (review_ui.SceneDialog, dubbing_ui.DialogueEditor):
            dialog = mock.Mock()
            dialog.line.chinese = '你好'
            dialog.start.get.return_value = '1,5'
            dialog.end.get.return_value = '2.5'
            dialog.voice.get.return_value = ''
            dialog.text.get.return_value = 'Xin chào'
            self.assertTrue(editor.validate(dialog))
            self.assertEqual((dialog.result.start, dialog.result.end), (1.5, 2.5))

    def test_last_line_cannot_exceed_duration(self):
        line = DialogueLine(0, 1, '你好', 'Xin chào')
        window = mock.Mock(lines=[line], running=False)
        window.timeline.selection.return_value = ('0',)
        with mock.patch('dubbing_ui.DialogueEditor') as editor, mock.patch('dubbing_ui.source_timing', return_value=2):
            editor.return_value.result = DialogueLine(0, 2.5, '你好', 'Xin chào')
            dubbing_ui.DubbingWindow.edit_line(window)
            window.error.assert_called_once()
            self.assertEqual(window.lines, [line])
            editor.return_value.result = DialogueLine(0, 2, '你好', 'Xin chào')
            dubbing_ui.DubbingWindow.edit_line(window)
            self.assertEqual(window.lines[0].end, 2)

    def test_quota_message_on_last_attempt(self):
        cancel = mock.Mock()
        cancel.is_set.return_value = cancel.wait.return_value = False
        url = 'https://example.invalid/'
        errors = [urllib.error.HTTPError(url, 429, 'rate', {}, io.BytesIO(body))
                  for body in [b'{}', b'{}', b'{"error":{"code":"insufficient_quota"}}']]
        with mock.patch('urllib.request.urlopen', side_effect=errors) as send:
            with self.assertRaisesRegex(RuntimeError, 'số dư'):
                ai_providers.request_json(url, 'fake', b'{}', cancel)
        self.assertEqual(send.call_count, 3)

    def test_review_export_creates_folder(self):
        project = review_project.ReviewProject('movie.mp4', (review_project.Scene(0, 1, 'Xin chào'),))
        output = self.folder / 'a' / 'b' / 'review.mp4'
        with mock.patch('review_project.source_duration', return_value=2), \
                mock.patch('review_ai.tts', side_effect=lambda text, path, *a, **kw: path.write_bytes(b'voice')), \
                mock.patch('review_render.render_review') as render:
            review_project.export_review(project, output, 'fake', threading.Event(), mock.Mock(), mock.Mock(),
                                         model='test', voice='test')
        render.assert_called_once()
        self.assertTrue(output.parent.is_dir())

    def test_cli_serializes_vietnamese(self):
        with mock.patch('sys.argv', ['review_cli', 'analyze', 'movie.mp4']), \
                mock.patch('signal.signal'), mock.patch('sys.stdout', new_callable=io.StringIO) as out, \
                mock.patch('sys.stderr', new_callable=io.StringIO), \
                mock.patch('review_cli.propose_reviews', return_value=['Xin chào']):
            self.assertEqual(review_cli.main(), 0)
        self.assertIn('Xin chào', out.getvalue())
