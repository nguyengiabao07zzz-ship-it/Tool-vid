"""Independent media engine. No code or binaries from AutoMuse are used."""
from __future__ import annotations
import dataclasses, functools, json, math, os, pathlib, re, socket, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error, uuid

ROOT = pathlib.Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else pathlib.Path(__file__).resolve().parent
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

class Cancelled(Exception): pass

@dataclasses.dataclass(frozen=True)
class Settings:
    operation: str = 'video'
    start: float = 0
    end: float | None = None
    mute: bool = False
    music: str = ''
    music_volume: float = .2
    subtitles: str = ''
    font_size: int = 22
    burn_generated: bool = False
    language: str = 'vi'
    model: str = 'gpt-transcribe'
    caption_mode: str = 'api_aligned'
    provider: str = 'openai'
    subtitle_preset: str = 'auto'

def validate_bundle(captions=False):
    required=['tools/ffmpeg.exe','tools/ffprobe.exe']
    if captions:required+=['tools/whisper/'+name for name in ('whisper-cli.exe','vad-speech-segments.exe','ggml-base.bin','ggml-silero-v5.1.2.bin','whisper.dll','ggml.dll','ggml-base.dll','ggml-cpu.dll')]
    missing=[name for name in required if not (ROOT/name).is_file()]
    if missing:raise ValueError('Gói ứng dụng thiếu: '+', '.join(missing)+'. Hãy giải nén toàn bộ ZIP; không chép riêng EXE.')

def tool(name):
    path = ROOT / 'tools' / (name + ('.exe' if os.name == 'nt' else ''))
    if not path.is_file(): raise ValueError(f'Thiếu {path.name} trong thư mục tools.')
    return str(path)

def probe(path):
    p = subprocess.run([tool('ffprobe'), '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], capture_output=True, encoding='utf-8', errors='replace', creationflags=FLAGS, timeout=30)
    if p.returncode: raise ValueError('Không đọc được media: ' + p.stderr[-600:])
    return json.loads(p.stdout)

def duration(info):
    try: value = float(info['format']['duration'])
    except (KeyError, ValueError, TypeError): raise ValueError('Không xác định được thời lượng.')
    if not math.isfinite(value) or value <= 0: raise ValueError('Thời lượng không hợp lệ.')
    return value

def check_cancel(cancel):
    if cancel.is_set(): raise Cancelled('Đã dừng.')

def run_ffmpeg(args, seconds, cancel, progress, cwd=None, log_path=None):
    check_cancel(cancel)
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([tool('ffmpeg'), '-hide_banner', '-nostdin', '-y', '-progress', 'pipe:1', '-nostats', *map(str,args)], cwd=cwd, stdout=subprocess.PIPE, stderr=errors, creationflags=FLAGS)
        def stop():
            while process.poll() is None:
                if cancel.wait(.15):
                    try: process.terminate()
                    except OSError: pass
                    return
        monitor=threading.Thread(target=stop, daemon=True);monitor.start()
        try:
            for raw in process.stdout:
                line=raw.decode('utf-8',errors='replace').strip()
                if line.startswith('out_time_us='):
                    try: progress(min(.99,max(0,float(line.split('=',1)[1])/1_000_000/max(.01,seconds))))
                    except ValueError: pass
            code=process.wait()
            if log_path:
                errors.seek(0);pathlib.Path(log_path).write_bytes(errors.read())
            check_cancel(cancel)
            if code:
                errors.seek(0);message=errors.read().decode('utf-8',errors='replace')[-2200:]
                raise RuntimeError('FFmpeg không hoàn thành:\n'+message)
        finally:
            if process.poll() is None:
                process.kill();process.wait()
            process.stdout.close()
        progress(1)

def timestamp(seconds):
    ms=max(0,round(seconds*1000));hours,ms=divmod(ms,3600000);minutes,ms=divmod(ms,60000);secs,ms=divmod(ms,1000)
    return f'{hours:02}:{minutes:02}:{secs:02},{ms:03}'

def render_srt(cues):
    entries = []
    for i, (start, end, text) in enumerate(cues, 1):
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError('Mốc phụ đề không hợp lệ.')
        end_ms = max(round(start * 1000) + 1, round(end * 1000))
        entries.append(f'{i}\n{timestamp(start)} --> {timestamp(end_ms / 1000)}\n{text}')
    return '\n\n'.join(entries) + '\n'

def transcribe(audio,key,model,language,cancel):
    check_cancel(cancel)
    if not key.strip(): raise ValueError('Nhập OpenAI API key trong ứng dụng trước khi tạo phụ đề.')
    boundary='VideoStudio'+uuid.uuid4().hex
    fields={'model':model,'response_format':'json'}
    if language.strip(): fields['languages[]' if model=='gpt-transcribe' else 'language']=language.strip()
    data=bytearray()
    for name,value in fields.items(): data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n'.encode())
    data.extend(pathlib.Path(audio).read_bytes());data.extend(f'\r\n--{boundary}--\r\n'.encode())
    request=urllib.request.Request('https://api.openai.com/v1/audio/transcriptions',data=bytes(data),headers={'Authorization':'Bearer '+key.strip(),'Content-Type':'multipart/form-data; boundary='+boundary,'X-Client-Request-Id':str(uuid.uuid4())},method='POST')
    for attempt in range(3):
        check_cancel(cancel)
        try:
            with urllib.request.urlopen(request,timeout=60) as response: result=json.load(response)
            break
        except urllib.error.HTTPError as exc:
            quota=False
            try:quota=json.loads(exc.read(8192)).get('error',{}).get('code')=='insufficient_quota'
            except (ValueError,AttributeError):pass
            if quota:raise RuntimeError('API hết hạn mức/số dư. Đã giữ checkpoint; không tự gửi lại.') from None
            if exc.code not in (429,500,502,503,504) or attempt==2:
                raise RuntimeError(f'API trả HTTP {exc.code}. Checkpoint được giữ; kiểm tra key/quyền model/hạn mức.') from None
            try:delay=min(60,max(1,float(exc.headers.get('Retry-After',2**(attempt+1)))))
            except (ValueError,TypeError):delay=2**(attempt+1)
        except (urllib.error.URLError,TimeoutError,socket.timeout):
            # Response could have been lost after billing: require explicit retry.
            raise RuntimeError('Mạng/timeout: đã giữ checkpoint. Không tự gửi lại yêu cầu chưa rõ kết quả để tránh tính phí lặp; bấm Chạy để thử tiếp.') from None
        if cancel.wait(delay):raise Cancelled('Đã hủy trong lúc chờ API thử lại.')
    check_cancel(cancel)
    text=result.get('text')
    if not isinstance(text,str): raise RuntimeError('API không trả transcript hợp lệ.')
    return text.strip()

def process_media(source,output,settings,cancel,progress,key='',recognizer=None,aligner=None):
    source=pathlib.Path(source).resolve();output=pathlib.Path(output).resolve()
    if not source.is_file(): raise ValueError('Không tìm thấy file nguồn.')
    validate_bundle(settings.operation=='srt')
    check_cancel(cancel)
    if not all(math.isfinite(x) for x in [settings.start,settings.music_volume]): raise ValueError('Thông số phải là số hữu hạn.')
    info=probe(source);total=duration(info);start=settings.start;end=total if settings.end is None else settings.end
    if not math.isfinite(end) or not 0 <= start < end <= total+.1: raise ValueError(f'Khoảng cắt không hợp lệ. Video dài {total:.2f} giây.')
    seconds=end-start;has_audio=any(x.get('codec_type')=='audio' for x in info['streams']);has_video=any(x.get('codec_type')=='video' for x in info['streams'])
    if settings.operation not in ('video','mp3','wav','srt'): raise ValueError('Tác vụ không hợp lệ.')
    if settings.operation in ('mp3','wav','srt') and not has_audio: raise ValueError('File nguồn không có âm thanh.')
    if settings.caption_mode not in ('local','api_aligned'):raise ValueError('Chế độ phụ đề không hợp lệ.')
    from ai_providers import PROVIDERS
    from subtitle_layout import PRESETS,geometry,reflow,render_ass
    if settings.provider not in PROVIDERS:raise ValueError('Dịch vụ AI không hợp lệ.')
    if settings.subtitle_preset not in PRESETS:raise ValueError('Preset phụ đề không hợp lệ.')
    if recognizer is None:
        from ai_providers import transcribe as provider_transcribe
        recognizer=functools.partial(provider_transcribe,settings.provider)
    if settings.operation=='srt' and settings.caption_mode!='local' and not key.strip():raise ValueError('Chưa có API key; chưa gửi âm thanh.')
    if settings.operation=='srt' and settings.burn_generated and not has_video:raise ValueError('Nguồn chỉ có âm thanh, không thể gắn SRT vào MP4. Bỏ chọn gắn phụ đề; chưa gọi API.')
    if settings.operation=='video' and not has_video:raise ValueError('File nguồn không có hình ảnh.')
    if not 0<=settings.music_volume<=2 or not 10<=settings.font_size<=72:raise ValueError('Âm lượng/cỡ chữ không hợp lệ.')
    for extra in (settings.music,settings.subtitles):
        if extra and not pathlib.Path(extra).is_file():raise ValueError('Không tìm thấy file: '+extra)
    if settings.music and not any(s.get('codec_type')=='audio' for s in probe(settings.music)['streams']):raise ValueError('Nhạc nền không có track âm thanh; chưa gọi API.')
    if settings.subtitles and settings.operation=='video':
        from captions import read_srt
        read_srt(pathlib.Path(settings.subtitles).read_text(encoding='utf-8-sig'))
    output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryFile(dir=output):pass  # Fail on unwritable destination before any API call.
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',source.stem)[:100]
    tag=time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8];prefix=output/(name+'-'+tag);results=[]
    with tempfile.TemporaryDirectory(prefix='videostudio-') as scratch:
        scratch=pathlib.Path(scratch);subtitle=settings.subtitles
        if settings.operation=='srt':
            from captions import generate,local_cues
            cues,checkpoint=generate(source,output,settings,start,seconds,cancel,progress,key,recognizer,aligner or local_cues)
            check_cancel(cancel)
            if not cues:raise ValueError('Không nhận diện được lời nói; chưa tạo phụ đề.')
            original_cues=cues
            width,height=geometry(info) if has_video else (1920,1080)
            cues=reflow(cues,width,height,settings.subtitle_preset,settings.font_size)
            srt=pathlib.Path(str(prefix)+'.srt');srt.write_text(render_srt(cues),encoding='utf-8');results.append(str(srt));subtitle=str(srt)
            pathlib.Path(str(prefix)+'.transcript.json').write_text(json.dumps({'timing':'whisper speech regions; split cue timing estimated by text length','provider':settings.provider if settings.caption_mode!='local' else 'local','subtitle_preset':settings.subtitle_preset,'source':source.name,'clip_start':start,'checkpoint':str(checkpoint),'segments':[{'start':a,'end':b,'text':t} for a,b,t in original_cues]},ensure_ascii=False,indent=2),encoding='utf8')
            if not settings.burn_generated: progress(1);return results
        extension=settings.operation if settings.operation in ('mp3','wav') else 'mp4'
        target=pathlib.Path(str(prefix)+'.'+extension);partial=scratch/('render.'+extension)
        args=['-ss',start,'-i',source]
        if settings.music and extension=='mp4':args+=['-stream_loop','-1','-i',str(pathlib.Path(settings.music).resolve())]
        args+=['-t',seconds]
        if extension in ('mp3','wav'):
            args+=['-vn','-map','0:a:0','-c:a','libmp3lame' if extension=='mp3' else 'pcm_s16le']
            if extension=='mp3':args+=['-b:a','192k']
        else:
            args+=['-map','0:v:0']
            if settings.music:
                filters=f'[1:a:0]volume={settings.music_volume},atrim=duration={seconds},asetpts=PTS-STARTPTS[bg]'
                if has_audio and not settings.mute:filters+=';[0:a:0]asetpts=PTS-STARTPTS[orig];[orig][bg]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:level=0:latency=1[mix]';track='[mix]'
                else:filters+=';[bg]alimiter=limit=0.95:level=0:latency=1[limited]';track='[limited]'
                args+=['-filter_complex',filters,'-map',track,'-c:a','aac','-b:a','192k']
            elif settings.mute:args+=['-an']
            else:args+=['-map','0:a:0?','-c:a','aac','-b:a','192k']
            video_filters=['pad=ceil(iw/2)*2:ceil(ih/2)*2']
            if subtitle:
                # Fixed relative filename avoids FFmpeg filter path escaping issues.
                from captions import read_srt
                width,height=geometry(info)
                cues=read_srt(pathlib.Path(subtitle).read_text(encoding='utf-8-sig'))
                (scratch/'captions.ass').write_text(render_ass(cues,width,height,settings.subtitle_preset,settings.font_size),encoding='utf8')
                video_filters.append('ass=filename=captions.ass')
            args+=['-vf',','.join(video_filters)]
            args+=['-c:v','libx264','-preset','medium','-crf','20','-pix_fmt','yuv420p','-movflags','+faststart']
        args+=[partial]
        base=.7 if settings.operation=='srt' else 0
        run_ffmpeg(args,seconds,cancel,lambda x:progress(base+(1-base)*x),cwd=scratch)
        check_cancel(cancel)
        # Copy then atomically publish within the destination filesystem.
        import shutil
        staging=target.with_name(target.name+'.partial')
        try:shutil.copyfile(partial,staging);check_cancel(cancel);os.replace(staging,target)
        finally:
            if staging.exists():staging.unlink()
        results.append(str(target));progress(1);return results


def preview_subtitles(source,settings,destination,cancel):
    """Render the middle of the first cue using the exact export ASS pipeline."""
    from captions import read_srt
    from subtitle_layout import geometry,render_ass
    if not settings.subtitles:raise ValueError('Chọn SRT đã tạo hoặc SRT có sẵn để xem trước.')
    cues=read_srt(pathlib.Path(settings.subtitles).read_text(encoding='utf-8-sig'))
    if not cues:raise ValueError('SRT trống.')
    info=probe(source);width,height=geometry(info)
    point=(cues[0][0]+cues[0][1])/2
    if settings.start+point>=duration(info):raise ValueError('Mốc SRT nằm ngoài đoạn nguồn.')
    with tempfile.TemporaryDirectory(prefix='studio-preview-') as folder:
        folder=pathlib.Path(folder)
        (folder/'captions.ass').write_text(render_ass(cues,width,height,settings.subtitle_preset,settings.font_size),encoding='utf8')
        run_ffmpeg(['-ss',settings.start,'-i',pathlib.Path(source).resolve(),'-ss',point,'-frames:v',1,'-vf',"pad=ceil(iw/2)*2:ceil(ih/2)*2,ass=filename=captions.ass,scale=540:600:force_original_aspect_ratio=decrease",'-an',pathlib.Path(destination).resolve()],1,cancel,lambda p:None,cwd=folder)


def sample_frames(source,settings,folder,cancel):
    from subtitle_layout import geometry
    info=probe(source);width,height=geometry(info)
    end=duration(info) if settings.end is None else settings.end
    if not 0<=settings.start<end<=duration(info)+.1:raise ValueError('Khoảng cắt không hợp lệ.')
    images=[]
    for index,fraction in enumerate((.15,.5,.85)):
        path=pathlib.Path(folder)/f'frame-{index}.jpg'
        run_ffmpeg(['-ss',settings.start+(end-settings.start)*fraction,'-i',pathlib.Path(source).resolve(),'-frames:v',1,'-vf','scale=640:640:force_original_aspect_ratio=decrease','-q:v',4,'-an',path],1,cancel,lambda p:None)
        images.append(path)
    return images,width,height
