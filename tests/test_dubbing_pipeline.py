"""Verify the staged dubbing workflow, its resume behavior and selected voices."""

from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dubbing import export_dubbing, load_dub_project, save_dub_project, translated_project
from dataclasses import replace
from engine import probe, run_ffmpeg, validate_bundle


class DubbingPipelineTests(unittest.TestCase):
    def test_translate_edit_render_and_reuse_without_more_api_calls(self):
        try:
            validate_bundle()
        except ValueError as exc:
            self.skipTest(str(exc))
        with TemporaryDirectory(prefix='studio-lồng-tiếng-') as temporary:
            root = Path(temporary)
            source, background, voice = (root / name for name in ('phim.mp4', 'nhạc.wav', 'giọng.wav'))
            srt, cache = root / 'trung.srt', root / '.dub-cache'
            cancel = Event()

            def quiet(_value):
                pass

            run_ffmpeg(['-f', 'lavfi', '-i', 'color=red:s=160x90:r=24', '-f', 'lavfi', '-i',
                        'sine=frequency=300:sample_rate=48000', '-t', 3, '-c:v', 'libx264', '-c:a', 'aac', source],
                       3, cancel, quiet)
            run_ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=200:sample_rate=48000', '-t', 3, '-ac', 2, background],
                       3, cancel, quiet)
            run_ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=550:sample_rate=24000', '-t', .4, voice],
                       .4, cancel, quiet)
            srt.write_text('1\n00:00:00,300 --> 00:00:01,100\n你好。\n\n2\n00:00:01,500 --> 00:00:02,500\n再见。\n',
                           encoding='utf-8')
            with patch('dubbing_language.translate_dialogue', return_value=['Xin chào.', 'Tạm biệt.']) as translate:
                translated = translated_project(source, srt, cache, 'fake', cancel, quiet, quiet, model='mock')
                uncached = translated_project(source, srt, cache, '', cancel, quiet, quiet, model='mock')
                self.assertEqual(translate.call_count, 1)
            self.assertEqual(uncached.lines, translated.lines)
            project = replace(translated, voice='Charon', lines=(translated.lines[0], replace(translated.lines[1], voice_name='Kore')))
            project_file = root / 'test.dub.json'
            save_dub_project(project, project_file)
            self.assertEqual(project, load_dub_project(project_file))

            def fake_tts(_text, output, _key, _cancel, **_options):
                shutil.copyfile(voice, output)

            def fake_separator(_source, output, _cancel, progress, **_options):
                shutil.copyfile(background, output)
                progress(1)

            with patch('review_ai.tts', side_effect=fake_tts) as tts, \
                 patch('dubbing_separation.separate_background', side_effect=fake_separator) as separate:
                result = export_dubbing(project, '', root / 'vi.mp4', cache, 'fake', cancel, quiet, quiet)
                export_dubbing(project, '', root / 'vi-2.mp4', cache, '', cancel, quiet, quiet)
                self.assertEqual([call.kwargs['voice'] for call in tts.call_args_list], ['Charon', 'Kore'])
                self.assertEqual(separate.call_count, 1)
            streams = probe(result)['streams']
            self.assertEqual([stream['codec_type'] for stream in streams], ['video', 'audio'])
            self.assertEqual(streams[1]['channels'], 2)
            self.assertIn('00:00:01,500 --> 00:00:02,500\nTạm biệt.', result.with_suffix('.srt').read_text(encoding='utf-8'))
