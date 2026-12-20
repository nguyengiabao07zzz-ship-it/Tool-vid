import sys,pathlib,threading,dataclasses,json,unittest,urllib.error,io,struct
from unittest import mock
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import engine as e
import tempfile, shutil

def setUpModule():
 global ROOT, cancel
 folder = tempfile.TemporaryDirectory(prefix='studio-tests-')
 unittest.addModuleCleanup(folder.cleanup)
 ROOT = pathlib.Path(folder.name)
 cancel = threading.Event()
 for source in (pathlib.Path(__file__).parent/'fixtures').glob('*.wav'):
  shutil.copyfile(source, ROOT/source.name)

class MediaTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  try:
   e.validate_bundle()
  except ValueError as exc:
   raise unittest.SkipTest(str(exc))
  e.run_ffmpeg(['-f','lavfi','-i','testsrc=size=320x240:rate=24','-f','lavfi','-i','sine=frequency=440:sample_rate=44100','-t','3','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',ROOT/'nguồn.video có dấu.mp4'],3,cancel,lambda p:None)
  e.run_ffmpeg(['-f','lavfi','-i','sine=frequency=220:sample_rate=44100','-t','1','-c:a','pcm_s16le',ROOT/'nhạc.wav'],1,cancel,lambda p:None)
  (ROOT/'tiếng Việt.srt').write_text('1\n00:00:00,000 --> 00:00:01,800\nXin chào Việt Nam!\n',encoding='utf8')
 def require_whisper(self):
  try:
   e.validate_bundle(True)
  except ValueError as exc:
   self.skipTest(str(exc))
 def run_job(self,settings,recognizer=e.transcribe,aligner=None):
  return e.process_media(ROOT/'nguồn.video có dấu.mp4',ROOT/'exports',settings,cancel,lambda p:None,'fake-test-key',recognizer,aligner)
 def test_trim_mute(self):
  paths=self.run_job(e.Settings(start=.5,end=2,mute=True));info=e.probe(paths[-1]);self.assertAlmostEqual(e.duration(info),1.5,delta=.15);self.assertFalse(any(s['codec_type']=='audio' for s in info['streams']));self.assertIn('nguồn.video có dấu-',pathlib.Path(paths[-1]).stem)
 def test_mp3_and_wav(self):
  for op in ['mp3','wav']:
   path=self.run_job(e.Settings(operation=op))[0];info=e.probe(path);self.assertTrue(any(s['codec_type']=='audio' for s in info['streams']));self.assertFalse(any(s['codec_type']=='video' for s in info['streams']))
 def test_music_subtitles(self):
  path=self.run_job(e.Settings(music=str(ROOT/'nhạc.wav'),subtitles=str(ROOT/'tiếng Việt.srt')))[0];info=e.probe(path);self.assertAlmostEqual(e.duration(info),3,delta=.15);self.assertEqual(len(info['streams']),2)
 def test_generated_srt_and_burn(self):
  self.require_whisper()
  calls=[]
  def fake(audio,key,model,language,cancel):calls.append(pathlib.Path(audio).stat().st_size);return 'Xin chào, đây là phụ đề thử nghiệm.'
  paths=self.run_job(e.Settings(operation='srt',burn_generated=True),fake,lambda *a:[(.5,2.5,'Xin chào, đây là phụ đề thử nghiệm.')]);self.assertLessEqual(len(calls),1);self.assertEqual(len(paths),2);self.assertIn('00:00:02,500',pathlib.Path(paths[0]).read_text(encoding='utf8'));self.assertAlmostEqual(e.duration(e.probe(paths[-1])),3,delta=.15)
 def test_short_generated_burn(self):
  self.require_whisper()
  from captions import read_srt
  words = 'xin chào ' * 32
  srt, video = self.run_job(e.Settings(operation='srt', caption_mode='local', burn_generated=True),
                            aligner=lambda *args: [(1, 1.001, words)])
  self.assertEqual(read_srt(pathlib.Path(srt).read_text(encoding='utf8')), [(1, 1.001, words.strip())])
  self.assertAlmostEqual(e.duration(e.probe(video)), 3, delta=.15)
 def test_creator_saves_video(self):
  from creator_api import _media_type
  from creator_queue import _save_asset
  spec = dict(output=str(ROOT), prompt='test', kind='video')
  data = (ROOT/'nguồn.video có dấu.mp4').read_bytes()
  self.assertEqual(_media_type(data), 'video/mp4')
  self.assertEqual(_save_asset(spec, 'sample', data, '.mp4').read_bytes(), data)
 def test_invalid_range(self):
  with self.assertRaises(ValueError):self.run_job(e.Settings(start=4))
 def test_cancel(self):
  flag=threading.Event();flag.set()
  with self.assertRaises(e.Cancelled):e.process_media(ROOT/'nguồn.video có dấu.mp4',ROOT/'exports',e.Settings(),flag,lambda p:None)
 def test_no_overwrite(self):
  a=self.run_job(e.Settings(mute=True))[0];b=self.run_job(e.Settings(mute=True))[0];self.assertNotEqual(a,b);self.assertTrue(pathlib.Path(a).exists())
 def test_audio_burn_rejected_before_api(self):
  self.require_whisper()
  recognize=mock.Mock(side_effect=AssertionError('API must not run'))
  with self.assertRaisesRegex(ValueError,'chỉ có âm thanh'):
   e.process_media(ROOT/'nhạc.wav',ROOT/'exports',e.Settings(operation='srt',burn_generated=True),cancel,lambda p:None,'fake',recognize)
  recognize.assert_not_called()
 def test_odd_dimensions(self):
  source=ROOT/'odd.mkv'
  e.run_ffmpeg(['-f','lavfi','-i','color=red:s=322x242,format=rgb24,crop=321:241','-t',.5,'-c:v','ffv1',source],.5,cancel,lambda p:None)
  path=e.process_media(source,ROOT/'exports',e.Settings(),cancel,lambda p:None)[0]
  video=next(s for s in e.probe(path)['streams'] if s['codec_type']=='video');self.assertEqual((video['width'],video['height']),(322,242))
 def test_loud_mix_limited(self):
  source=ROOT/'loud.wav'
  e.run_ffmpeg(['-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-af','volume=8','-t',3,source],3,cancel,lambda p:None)
  path=self.run_job(e.Settings(music=str(source),music_volume=2))[0]
  raw=ROOT/'mix.f32'
  e.run_ffmpeg(['-i',path,'-vn','-ac',1,'-ar',48000,'-f','f32le',raw],3,cancel,lambda p:None)
  peak=max(abs(x[0]) for x in struct.iter_unpack('<f',raw.read_bytes()));self.assertLess(peak,1.001)
 def test_local_whisper_real_speech(self):
  self.require_whisper()
  path=e.process_media(ROOT/'speech.wav',ROOT/'local-exports',e.Settings(operation='srt',caption_mode='local',language='en'),cancel,lambda p:None)[0]
  text=pathlib.Path(path).read_text(encoding='utf8');self.assertIn('-->',text);self.assertIn('subtitle',text.lower())
 def test_real_leading_and_middle_silence(self):
  self.require_whisper()
  from captions import local_cues
  with tempfile.TemporaryDirectory() as scratch:
   cues=local_cues(ROOT/'speech-gap.wav',pathlib.Path(scratch),'en',cancel)
  self.assertGreaterEqual(len(cues),2);self.assertGreater(cues[0][0],1.5)
  self.assertTrue(any(right[0]-left[1]>2 for left,right in zip(cues,cues[1:])))
  self.assertIn('second sentence',' '.join(t for a,b,t in cues).replace('\n',' ').lower())

class CaptionTests(unittest.TestCase):
 def test_alignment_keeps_silence_gap(self):
  from captions import align_text
  cues=align_text('Hello world. This is another sentence.',[(1,2,'Hello world.'),(7,9,'This is another sentence.')]);self.assertEqual([(a,b) for a,b,t in cues],[(1,2),(7,9)])
 def test_alignment_rejects_unrelated_text(self):
  from captions import align_text
  with self.assertRaises(ValueError):align_text('completely different words',[(1,2,'Xin chào Việt Nam')])
 def test_invalid_srt(self):
  from captions import read_srt
  with self.assertRaises(ValueError):read_srt('1\n00:00:03,000 --> 00:00:02,000\nWrong')
 def test_api_retry_and_quota(self):
  audio=ROOT/'request.mp3';audio.write_bytes(b'test');flag=mock.Mock();flag.is_set.return_value=False;flag.wait.return_value=False
  response=mock.MagicMock();response.__enter__.return_value=io.StringIO('{"text":"hello"}')
  error=urllib.error.HTTPError('https://api.openai.com',429,'rate',{'Retry-After':'1'},io.BytesIO(b'{"error":{"code":"rate_limit_exceeded"}}'))
  with mock.patch('urllib.request.urlopen',side_effect=[error,response]) as request:self.assertEqual(e.transcribe(audio,'fake','gpt-transcribe','en',flag),'hello');self.assertEqual(request.call_count,2)
  quota=urllib.error.HTTPError('https://api.openai.com',429,'quota',{},io.BytesIO(b'{"error":{"code":"insufficient_quota"}}'))
  with mock.patch('urllib.request.urlopen',side_effect=quota) as request:
   with self.assertRaisesRegex(RuntimeError,'số dư'):e.transcribe(audio,'fake','gpt-transcribe','en',flag)
   self.assertEqual(request.call_count,1)
 def test_resume_completed_chunks(self):
  from captions import generate
  source=ROOT/'resume.wav';source.write_bytes(b'identity-resume-test-v02')
  settings=e.Settings(operation='srt',language='en',model='test-resume-v02')
  calls=[]
  def recognize(*a):
   calls.append(1)
   if len(calls)==2:raise RuntimeError('Network failed')
   return 'hello world'
  def fake_run(args,seconds,cancel,progress,cwd=None,log_path=None):
   if log_path:pathlib.Path(log_path).write_text('silence_start: 295\n')
   elif args[-1]!='-':pathlib.Path(args[-1]).write_bytes(b'audio')
  with mock.patch.object(e,'run_ffmpeg',side_effect=fake_run):
   with self.assertRaises(RuntimeError):generate(source,ROOT/'resume-output',settings,0,310,cancel,lambda p:None,'fake',recognize,lambda *a:[(1,2,'hello world')])
   cues,_=generate(source,ROOT/'resume-output',settings,0,310,cancel,lambda p:None,'fake',recognize,lambda *a:[(1,2,'hello world')]);self.assertEqual(len(calls),3);self.assertEqual(cues[1][:2],(296,297))
if __name__=='__main__':unittest.main(verbosity=2)
