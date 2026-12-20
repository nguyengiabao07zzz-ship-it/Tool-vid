"""Audio-derived subtitle timestamps, conservative transcript alignment and resume."""
import difflib, hashlib, json, math, pathlib, re, subprocess, tempfile, threading, unicodedata

def atomic_json(path, data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8');tmp.replace(path)

def read_srt(text):
    cues=[]
    for block in re.split(r'\n\s*\n',text.lstrip('\ufeff').strip().replace('\r','')):
        lines=block.splitlines()
        if not lines:continue
        if lines[0].strip().isdigit():lines=lines[1:]
        if len(lines)<2:raise ValueError('SRT thiếu mốc thời gian hoặc nội dung.')
        m=re.fullmatch(r'\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{3})\s*',lines[0])
        if not m:raise ValueError('Mốc SRT không hợp lệ: '+lines[0][:100])
        n=list(map(int,m.groups()))
        if any(n[i]>=60 for i in (1,2,5,6)):raise ValueError('Phút/giây trong SRT phải nhỏ hơn 60.')
        start=n[0]*3600+n[1]*60+n[2]+n[3]/1000;end=n[4]*3600+n[5]*60+n[6]+n[7]/1000
        if end<=start or (cues and start<cues[-1][0]):raise ValueError('SRT có mốc đảo ngược hoặc không tăng dần.')
        cues.append((start,end,'\n'.join(lines[1:])))
    if not cues:raise ValueError('SRT không có câu phụ đề.')
    return cues

def normalize(word):
    return ''.join(c for c in unicodedata.normalize('NFKC',word).casefold() if c.isalnum())

def align_text(text, anchors):
    """Assign API words to audio-recognized segments; never invent word timestamps."""
    reference=[];owners=[]
    for i,(_,_,label) in enumerate(anchors):
        for word in label.split():
            if normalize(word):reference.append(normalize(word));owners.append(i)
    words=text.split();tokens=[normalize(w) for w in words]
    matches={}
    for block in difflib.SequenceMatcher(None,reference,tokens,autojunk=False).get_matching_blocks():
        for k in range(block.size):matches[block.b+k]=owners[block.a+k]
    if not words:return []
    if not matches or len(matches)/len(words)<.55:
        raise ValueError('Transcript API khác quá nhiều so với tiếng nói local; chưa thể căn mốc đáng tin cậy. Transcript đã được lưu. Chọn chế độ Whisper local hoặc sửa SRT.')
    positions=sorted(matches);groups={}
    # Unmatched words inherit a nearby audio segment, not a duration by character count.
    import bisect
    previous=0
    for i,word in enumerate(words):
        j=bisect.bisect_left(positions,i);near=min(positions[max(0,j-1):min(len(positions),j+1)],key=lambda x:abs(x-i))
        owner=max(previous,matches.get(i,matches[near]));previous=owner;groups.setdefault(owner,[]).append(word)
    import textwrap
    return [(anchors[i][0],anchors[i][1],'\n'.join(textwrap.wrap(' '.join(parts),46))) for i,parts in groups.items()]

def local_cues(audio,scratch,language,cancel):
    from engine import ROOT,FLAGS,Cancelled,check_cancel,probe,duration,run_ffmpeg
    audio=pathlib.Path(audio).resolve();scratch=pathlib.Path(scratch).resolve()
    tools=ROOT/'tools'/'whisper';exe=tools/'whisper-cli.exe';model=tools/'ggml-base.bin';vad=tools/'ggml-silero-v5.1.2.bin';detector=tools/'vad-speech-segments.exe'
    if not all(p.is_file() for p in (exe,model,vad,detector)):raise ValueError('Thiếu Whisper local/model trong gói ứng dụng. Giải nén toàn bộ ZIP.')
    # Use ASCII basenames for the upstream Windows CLI, with Unicode-safe cwd.
    import os,shutil
    def stage(source,name,replace=False):
        target=scratch/name
        if replace and target.exists():target.unlink()
        if not target.exists():
            try:os.link(source,target)
            except OSError:shutil.copyfile(source,target)
        return name
    staged_audio=stage(audio,'input.wav',True);staged_model=stage(model,'model.bin');staged_vad=stage(vad,'vad.bin')
    def run(args):
        check_cancel(cancel)
        with tempfile.TemporaryFile() as log:
            proc=subprocess.Popen(list(map(str,args)),cwd=scratch,stdout=log,stderr=log,creationflags=FLAGS)
            try:
                while proc.poll() is None:
                    if cancel.wait(.15):
                        proc.terminate()
                        try:proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:proc.kill();proc.wait()
                        raise Cancelled('Đã dừng nhận giọng nói local.')
                log.seek(0);diagnostic=log.read().decode('utf8',errors='replace')
                if proc.returncode:raise RuntimeError('Whisper local lỗi: '+diagnostic[-1200:])
                return diagnostic
            finally:
                if proc.poll() is None:proc.kill();proc.wait()
    diagnostic=run([detector,'-f',staged_audio,'-vm',staged_vad,'--vad-min-speech-duration-ms','100','-vsd','350','-vp','120','-vmsd','8','-np'])
    if not re.search(r'Detected \d+ speech segments',diagnostic):raise RuntimeError('Bộ phát hiện giọng nói không trả dữ liệu hợp lệ: '+diagnostic[-600:])
    limit=duration(probe(audio));regions=[]
    # v1.8.2's standalone VAD prints 10 ms ticks (327.00 means 3.27 s).
    for a,b in re.findall(r'Speech segment \d+: start = ([0-9.]+), end = ([0-9.]+)',diagnostic):
        a=max(0,float(a)/100-.08);b=min(limit,float(b)/100+.08)
        if b<=a:continue
        if regions and a-regions[-1][1]<.85 and b-regions[-1][0]<=8:
            regions[-1]=(regions[-1][0],b)
        else:regions.append((a,b))
    if not regions:return []
    args=[exe,'-m',staged_model,'-l',language or 'auto','-otxt','-nt','-np','-t','4']
    prefixes=[]
    for i,(a,b) in enumerate(regions):
        clip=scratch/f'speech-{i}.wav';prefix=scratch/f'speech-{i}';prefixes.append(prefix)
        run_ffmpeg(['-ss',a,'-i',audio,'-t',b-a,'-ac',1,'-ar',16000,clip],b-a,cancel,lambda p:None)
        args+=['-f',clip.name,'-of',prefix.name]
    # One process/model load for every speech region in the five-minute chunk.
    run(args);cues=[]
    import textwrap
    for (a,b),prefix in zip(regions,prefixes):
        label=prefix.with_suffix('.txt').read_text(encoding='utf8').strip()
        if label and not re.fullmatch(r'\[[^\]]+\]',label):cues.append((a,b,'\n'.join(textwrap.wrap(label,width=46))))
    return cues

def chunk_bounds(seconds,silences,maximum=300):
    cuts=[0.0];candidates=sorted(x for x in silences if 0<x<seconds)
    while seconds-cuts[-1]>maximum:
        stop=cuts[-1]+maximum
        nearby=[x for x in candidates if stop-30<=x<=stop]
        cuts.append(nearby[-1] if nearby else stop)
    cuts.append(seconds)
    return list(zip(cuts,cuts[1:]))

def generate(source,output,settings,start,seconds,cancel,progress,key,recognizer,aligner=local_cues, *, cache_root=None):
    from engine import run_ffmpeg,check_cancel
    digest=hashlib.sha256()
    with source.open('rb') as f:
        for data in iter(lambda:f.read(1024*1024),b''):check_cancel(cancel);digest.update(data)
    identity={'version':3,'source_sha256':digest.hexdigest(),'start':start,'seconds':seconds,'language':settings.language,'provider':settings.provider,'model':settings.model,'mode':settings.caption_mode,'alignment':'whisper.cpp-1.8.2-base-vad-regions-v4'}
    fingerprint=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    cache=(output/'.caption-cache' if cache_root is None else cache_root)/fingerprint;cache.mkdir(parents=True,exist_ok=True);checkpoint=cache/'checkpoint.json'
    if checkpoint.exists():
        state=json.loads(checkpoint.read_text(encoding='utf8'))
        if state.get('identity')!=identity:raise ValueError('Checkpoint không khớp nguồn/thiết lập.')
    else:state={'identity':identity,'completed':{}}
    with tempfile.TemporaryDirectory(prefix='studio-captions-') as temp:
        scratch=pathlib.Path(temp)
        if 'bounds' not in state:
            # Detect quiet intervals locally; no API request has happened here.
            silence_log=scratch/'silence.log'
            run_ffmpeg(['-ss',start,'-i',source,'-t',seconds,'-vn','-af','silencedetect=noise=-35dB:d=0.45','-f','null','-'],seconds,cancel,lambda p:None,log_path=silence_log)
            quiet=[float(x) for x in re.findall(r'silence_start:\s*([0-9.]+)',silence_log.read_text(encoding='utf8',errors='replace'))]
            state['bounds']=chunk_bounds(seconds,quiet);atomic_json(checkpoint,state)
        cues=[];bounds=state['bounds']
        for i,(offset,end) in enumerate(bounds):
            check_cancel(cancel);entry=state['completed'].get(str(i));length=end-offset
            if entry is None:
                audio=scratch/'chunk.wav'
                run_ffmpeg(['-ss',start+offset,'-i',source,'-t',length,'-vn','-ac',1,'-ar',16000,'-c:a','pcm_s16le',audio],length,cancel,lambda p:None)
                local_file=cache/f'{i}.local.json'
                if local_file.exists():anchors=json.loads(local_file.read_text(encoding='utf8'))
                else:
                    anchors=aligner(audio,scratch,settings.language,cancel);atomic_json(local_file,anchors)
                # Silence needs no paid request. Preserve each local timestamp.
                if settings.caption_mode=='local' or not anchors:entry=anchors
                else:
                    transcript_file=cache/f'{i}.api.json'
                    if transcript_file.exists():text=json.loads(transcript_file.read_text(encoding='utf8'))['text']
                    else:
                        compressed=audio
                        if settings.provider!='meta':
                            compressed=scratch/'chunk.mp3'
                            run_ffmpeg(['-i',audio,'-c:a','libmp3lame','-b:a','64k',compressed],length,cancel,lambda p:None)
                        text=recognizer(compressed,key,settings.model,settings.language,cancel)
                        atomic_json(transcript_file,{'text':text})
                    entry=align_text(text,anchors)
            # Also clip old checkpoints, whose timestamps may include decoder padding.
            clipped = []
            for a, b, label in entry:
                if not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b <= length + .25):
                    raise ValueError('Whisper trả timestamp không hợp lệ.')
                if a < length:
                    clipped.append([a, min(b, length), label])
            if state['completed'].get(str(i)) != clipped:
                state['completed'][str(i)] = clipped
                atomic_json(checkpoint, state)
            for a, b, label in clipped:
                stop = min(b + offset, end, seconds)
                if a + offset < stop:
                    cues.append((a + offset, stop, label))
            progress(.7*(i+1)/len(bounds))
    return cues,checkpoint
