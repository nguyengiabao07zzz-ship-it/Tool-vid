"""Video Studio Cá Nhân — native Windows UI, Python standard library only."""
import dataclasses,json,os,pathlib,queue,sys,threading,uuid
_source_root=pathlib.Path(__file__).resolve().parent
for _name,_folder in [('TCL_LIBRARY','tcl8.6'),('TK_LIBRARY','tk8.6')]:
    if (_source_root/'tcl'/_folder).is_dir():os.environ.setdefault(_name,str(_source_root/'tcl'/_folder))
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from engine import Settings,process_media,Cancelled,probe,duration,ROOT,validate_bundle
from version import __version__

class App(tk.Tk):
    def __init__(self):
        super().__init__();self.title(f'Video Studio Cá Nhân • {__version__}');self.geometry('1120x860');self.minsize(940,760)
        self.messages=queue.Queue();self.jobs=[];self.running=False;self.cancel=threading.Event();self.protocol('WM_DELETE_WINDOW',self.close);self.caption_mode=tk.StringVar(value='API + căn mốc Whisper local')
        self.output=tk.StringVar(value=str(ROOT/'exports'));self.operation=tk.StringVar(value='Xuất video MP4');self.start=tk.StringVar(value='0');self.end=tk.StringVar();self.music=tk.StringVar();self.subtitles=tk.StringVar();self.mute=tk.BooleanVar();self.volume=tk.StringVar(value='0.20');self.font=tk.StringVar(value='22');self.burn=tk.BooleanVar();self.key=tk.StringVar();self.language=tk.StringVar(value='vi');self.model=tk.StringVar(value='gpt-transcribe');self.status=tk.StringVar(value='Sẵn sàng • xử lý tại máy; API chỉ chạy khi chọn tạo phụ đề.')
        style=ttk.Style();style.theme_use('clam');style.configure('.',font=('Segoe UI',10));style.configure('TButton',padding=7);style.configure('Title.TLabel',font=('Segoe UI',21,'bold'));style.configure('Hint.TLabel',foreground='#586576');style.configure('Treeview',rowheight=30);style.configure('Accent.TButton',background='#2563eb',foreground='white');self.configure(bg='#f4f7fb')
        shell=ttk.Frame(self,padding=20);shell.pack(fill='both',expand=True)
        ttk.Label(shell,text='Video Studio Cá Nhân',style='Title.TLabel').pack(anchor='w');ttk.Label(shell,text='Cắt video · xử lý âm thanh · phụ đề · hàng đợi',style='Hint.TLabel').pack(anchor='w',pady=(2,14))
        bar=ttk.Frame(shell);bar.pack(fill='x');ttk.Button(bar,text='+ Thêm media',command=self.add).pack(side='left');ttk.Button(bar,text='Xóa mục đã chọn',command=self.remove).pack(side='left',padx=8);ttk.Button(bar,text='Xem / sửa SRT',command=self.edit_srt).pack(side='left');ttk.Button(bar,text='Mở thư mục xuất',command=self.open_output).pack(side='right')
        self.tree=ttk.Treeview(shell,columns=('name','state','progress'),show='headings',height=7,selectmode='extended')
        for name,label,width in [('name','Tệp nguồn',640),('state','Trạng thái',150),('progress','Tiến độ',100)]:self.tree.heading(name,text=label);self.tree.column(name,width=width)
        self.tree.pack(fill='both',expand=True,pady=10)
        notebook=ttk.Notebook(shell);notebook.pack(fill='x');edit=ttk.Frame(notebook,padding=14);api=ttk.Frame(notebook,padding=14);notebook.add(edit,text='Xuất & âm thanh');notebook.add(api,text='Phụ đề & API')
        edit.columnconfigure(1,weight=1)
        ttk.Label(edit,text='Tác vụ').grid(row=0,column=0,sticky='w');ttk.Combobox(edit,textvariable=self.operation,state='readonly',values=['Xuất video MP4','Tách âm thanh MP3','Tách âm thanh WAV','Tạo SRT bằng API']).grid(row=0,column=1,sticky='ew',pady=4)
        timing=ttk.Frame(edit);timing.grid(row=1,column=1,sticky='w',pady=4);ttk.Label(edit,text='Khoảng cắt (giây)').grid(row=1,column=0,sticky='w');ttk.Entry(timing,textvariable=self.start,width=9).pack(side='left');ttk.Label(timing,text='  đến  ').pack(side='left');ttk.Entry(timing,textvariable=self.end,width=9).pack(side='left');ttk.Label(timing,text='  Để trống điểm cuối = hết tệp',style='Hint.TLabel').pack(side='left')
        self.path_row(edit,2,'Nhạc nền',self.music,[('Âm thanh','*.mp3 *.wav *.m4a *.aac *.flac'),('Tất cả','*.*')]);self.path_row(edit,3,'Phụ đề SRT',self.subtitles,[('SubRip','*.srt')])
        opts=ttk.Frame(edit);opts.grid(row=4,column=0,columnspan=3,sticky='w',pady=7);ttk.Checkbutton(opts,text='Bỏ tiếng gốc',variable=self.mute).pack(side='left');ttk.Label(opts,text='    Âm lượng nhạc (0–2)').pack(side='left');ttk.Entry(opts,textvariable=self.volume,width=6).pack(side='left',padx=5);ttk.Label(opts,text='  Cỡ chữ').pack(side='left');ttk.Entry(opts,textvariable=self.font,width=5).pack(side='left',padx=5)
        ttk.Label(edit,text='SRT nhập vào cần khớp với đoạn video sau cắt. Chọn lại SRT cho từng nhóm tệp.',style='Hint.TLabel').grid(row=5,column=0,columnspan=3,sticky='w')
        api.columnconfigure(1,weight=1);ttk.Label(api,text='OpenAI API key').grid(row=0,column=0,sticky='w');ttk.Entry(api,textvariable=self.key,show='•',width=65).grid(row=0,column=1,sticky='ew',pady=5)
        ttk.Label(api,text='Model / ngôn ngữ').grid(row=1,column=0,sticky='w');row=ttk.Frame(api);row.grid(row=1,column=1,sticky='w');ttk.Entry(row,textvariable=self.model,width=30).pack(side='left');ttk.Entry(row,textvariable=self.language,width=7).pack(side='left',padx=8)
        ttk.Checkbutton(api,text='Gắn phụ đề vừa tạo vào video MP4',variable=self.burn).grid(row=2,column=0,columnspan=2,sticky='w',pady=8)
        ttk.Combobox(api,textvariable=self.caption_mode,state='readonly',values=['API + căn mốc Whisper local','Whisper local — không gọi API']).grid(row=3,column=0,columnspan=2,sticky='ew',pady=4)
        ttk.Label(api,text='Whisper xác định mốc từ âm thanh. Nếu dùng API: gửi đoạn tối đa 5 phút tới OpenAI, có phí.\nKey chỉ giữ trong phiên; tự lưu checkpoint để tiếp tục. Dùng Xem / sửa SRT để rà lại phụ đề.',style='Hint.TLabel').grid(row=4,column=0,columnspan=2,sticky='w')
        folder=ttk.Frame(shell);folder.pack(fill='x',pady=(12,6));ttk.Label(folder,text='Thư mục xuất  ').pack(side='left');ttk.Entry(folder,textvariable=self.output).pack(side='left',fill='x',expand=True);ttk.Button(folder,text='Chọn…',command=self.choose_output).pack(side='left',padx=6)
        action=ttk.Frame(shell);action.pack(fill='x');self.run_button=ttk.Button(action,text='▶ Chạy hàng đợi',style='Accent.TButton',command=self.start_queue);self.run_button.pack(side='left');ttk.Button(action,text='■ Dừng',command=self.stop).pack(side='left',padx=8);ttk.Button(action,text='Lưu thiết lập',command=self.save_preset).pack(side='right');ttk.Button(action,text='Mở thiết lập',command=self.load_preset).pack(side='right',padx=8)
        ttk.Label(shell,textvariable=self.status,wraplength=1020,style='Hint.TLabel').pack(anchor='w',pady=(10,0));self.after(100,self.pump)
        try:validate_bundle(True)
        except ValueError as exc:self.status.set(str(exc));self.run_button.configure(state='disabled')

    def edit_srt(self):
        from captions import read_srt
        path=filedialog.askopenfilename(initialdir=self.output.get(),filetypes=[('Phụ đề','*.srt')])
        if not path:return
        try:content=pathlib.Path(path).read_text(encoding='utf-8-sig')
        except Exception as exc:messagebox.showerror('Không đọc được SRT',str(exc));return
        window=tk.Toplevel(self);window.title('Xem / sửa phụ đề • '+pathlib.Path(path).name);window.geometry('860x650')
        text=tk.Text(window,wrap='word',font=('Consolas',12),undo=True);text.pack(fill='both',expand=True,padx=12,pady=12);text.insert('1.0',content)
        def save():
            try:read_srt(text.get('1.0','end-1c'))
            except ValueError as exc:messagebox.showerror('Kiểm tra SRT',str(exc),parent=window);return
            destination=filedialog.asksaveasfilename(parent=window,initialfile=pathlib.Path(path).name,defaultextension='.srt',filetypes=[('SubRip','*.srt')])
            if destination:
                try:pathlib.Path(destination).write_text(text.get('1.0','end-1c')+'\n',encoding='utf8');self.subtitles.set(destination)
                except OSError as exc:messagebox.showerror('Không lưu được',str(exc),parent=window)
        def preview():
            selected=self.tree.selection()
            if selected:
                job=next((j for j in self.jobs if j['id']==selected[0]),None)
                if job and os.name=='nt':os.startfile(job['source'])
            else:messagebox.showinfo('Xem video','Chọn một tệp trong hàng đợi rồi bấm mở video.',parent=window)
        ttk.Label(window,text='Mốc tính theo đoạn sau cắt. Lưu sẽ kiểm tra cú pháp và thứ tự thời gian.').pack(anchor='w',padx=12)
        ttk.Button(window,text='Lưu SRT…',command=save).pack(side='right',padx=12,pady=12);ttk.Button(window,text='Mở video đang chọn',command=preview).pack(side='left',padx=12,pady=12)

    def path_row(self,parent,row,label,var,types):
        ttk.Label(parent,text=label).grid(row=row,column=0,sticky='w');ttk.Entry(parent,textvariable=var).grid(row=row,column=1,sticky='ew',pady=4)
        frame=ttk.Frame(parent);frame.grid(row=row,column=2);ttk.Button(frame,text='Chọn',command=lambda:self.pick(var,types)).pack(side='left',padx=4);ttk.Button(frame,text='Bỏ',command=lambda:var.set('')).pack(side='left')
    def pick(self,var,types):
        value=filedialog.askopenfilename(filetypes=types)
        if value:var.set(value)
    def choose_output(self):
        value=filedialog.askdirectory()
        if value:self.output.set(value)
    def add(self):
        if self.running:return
        files=filedialog.askopenfilenames(filetypes=[('Video / âm thanh','*.mp4 *.mkv *.mov *.webm *.avi *.mp3 *.wav *.m4a *.flac'),('Tất cả','*.*')])
        existing={j['source'] for j in self.jobs}
        for path in files:
            if path in existing:continue
            ident=uuid.uuid4().hex;self.jobs.append({'id':ident,'source':path,'state':'Chờ'});existing.add(path);self.tree.insert('',tk.END,iid=ident,values=(pathlib.Path(path).name,'Chờ','0%'))
    def remove(self):
        if self.running:return
        selected=set(self.tree.selection());self.jobs=[j for j in self.jobs if j['id'] not in selected]
        for ident in selected:self.tree.delete(ident)
    def settings(self):
        return Settings(operation={'Xuất video MP4':'video','Tách âm thanh MP3':'mp3','Tách âm thanh WAV':'wav','Tạo SRT bằng API':'srt'}[self.operation.get()],start=float(self.start.get() or 0),end=float(self.end.get()) if self.end.get().strip() else None,mute=self.mute.get(),music=self.music.get().strip(),music_volume=float(self.volume.get()),subtitles=self.subtitles.get().strip(),font_size=int(self.font.get()),burn_generated=self.burn.get(),language=self.language.get().strip(),model=self.model.get().strip(),caption_mode='local' if self.caption_mode.get().startswith('Whisper') else 'api_aligned')
    def start_queue(self):
        if self.running:return
        pending=[j for j in self.jobs if j['state'] in ('Chờ','Lỗi','Đã dừng')]
        if not pending:messagebox.showinfo('Hàng đợi','Thêm media hoặc chọn nhóm mới trước khi chạy.');return
        try:
            settings=self.settings()
            if not self.output.get().strip():raise ValueError('Chọn thư mục xuất.')
            validate_bundle(settings.operation=='srt')
            if settings.operation=='srt' and settings.caption_mode!='local' and not self.key.get().strip():raise ValueError('Nhập API key hoặc chọn Whisper local.')
        except (ValueError,KeyError) as exc:messagebox.showerror('Kiểm tra thiết lập',str(exc));return
        # Snapshot UI values before crossing the Tk thread boundary.
        output=self.output.get();key=self.key.get();self.cancel.clear();self.running=True;self.run_button.configure(state='disabled');self.status.set('Đang xử lý…')
        threading.Thread(target=self.worker,args=(pending,settings,output,key),daemon=True).start()
    def worker(self,jobs,settings,output,key):
        try:
            for job in jobs:
                if self.cancel.is_set():break
                ident=job['id'];self.messages.put(('state',ident,'Đang chạy',0))
                try:
                    results=process_media(job['source'],output,settings,self.cancel,lambda n:self.messages.put(('progress',ident,n)),key)
                    self.messages.put(('state',ident,'Hoàn tất',1));self.messages.put(('status','Đã xuất: '+' | '.join(results)))
                except Cancelled:self.messages.put(('state',ident,'Đã dừng',0));break
                except Exception as exc:self.messages.put(('state',ident,'Lỗi',0));self.messages.put(('error',pathlib.Path(job['source']).name+': '+str(exc)))
        finally:self.messages.put(('finished',))
    def pump(self):
        try:
            while True:
                msg=self.messages.get_nowait()
                if msg[0]=='state':
                    _,ident,state,progress=msg
                    for job in self.jobs:
                        if job['id']==ident:job['state']=state
                    self.tree.set(ident,'state',state);self.tree.set(ident,'progress',f'{round(progress*100)}%')
                elif msg[0]=='progress':self.tree.set(msg[1],'progress',f'{round(msg[2]*100)}%')
                elif msg[0]=='status':self.status.set(msg[1])
                elif msg[0]=='error':self.status.set(msg[1]);messagebox.showerror('Tác vụ chưa hoàn thành',msg[1])
                elif msg[0]=='finished':
                    self.running=False;self.run_button.configure(state='normal')
                    if self.cancel.is_set():self.status.set('Đã dừng hàng đợi. Kết quả hoàn tất được giữ lại.')
        except queue.Empty:pass
        self.after(100,self.pump)
    def stop(self):
        self.cancel.set()
        if self.running:self.status.set('Đang dừng… Nếu đang gọi API, chờ yêu cầu hiện tại kết thúc (tối đa khoảng 60 giây).')
    def open_output(self):
        path=pathlib.Path(self.output.get());path.mkdir(parents=True,exist_ok=True)
        if os.name=='nt':os.startfile(str(path.resolve()))
    def save_preset(self):
        try:data=dataclasses.asdict(self.settings())
        except Exception as exc:messagebox.showerror('Thiết lập',str(exc));return
        path=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('Thiết lập','*.json')])
        if path:pathlib.Path(path).write_text(json.dumps({'version':1,'settings':data},ensure_ascii=False,indent=2),encoding='utf8')
    def load_preset(self):
        path=filedialog.askopenfilename(filetypes=[('Thiết lập','*.json')])
        if not path:return
        try:
            data=json.loads(pathlib.Path(path).read_text(encoding='utf8'));s=Settings(**data['settings'])
            self.caption_mode.set('Whisper local — không gọi API' if s.caption_mode=='local' else 'API + căn mốc Whisper local')
            if data.get('version')!=1:raise ValueError('Không hỗ trợ phiên bản thiết lập.')
            self.operation.set({'video':'Xuất video MP4','mp3':'Tách âm thanh MP3','wav':'Tách âm thanh WAV','srt':'Tạo SRT bằng API'}[s.operation]);self.start.set(str(s.start));self.end.set('' if s.end is None else str(s.end));self.music.set(s.music);self.subtitles.set(s.subtitles);self.mute.set(s.mute);self.volume.set(str(s.music_volume));self.font.set(str(s.font_size));self.burn.set(s.burn_generated);self.language.set(s.language);self.model.set(s.model)
        except Exception as exc:messagebox.showerror('Không mở được thiết lập',str(exc))
    def close(self):
        if self.running:
            self.stop();self.after(200,self.close_when_idle)
        else:self.destroy()
    def close_when_idle(self):
        if self.running:self.after(200,self.close_when_idle)
        else:self.destroy()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--self-test':
        import tempfile
        from engine import run_ffmpeg
        result={}
        try:
            validate_bundle(True)
            root=App();root.withdraw();root.update_idletasks();result['tk']=root.tk.call('info','patchlevel');root.destroy()
            with tempfile.TemporaryDirectory(prefix='studio-self-test-') as folder:
                folder=pathlib.Path(folder);source=folder/'sample.mp4';cancel=threading.Event()
                run_ffmpeg(['-f','lavfi','-i','color=c=blue:s=320x240:r=24','-f','lavfi','-i','sine=frequency=440:sample_rate=44100','-t',1,'-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',source],1,cancel,lambda p:None)
                paths=process_media(source,folder/'exports',Settings(start=.2,end=.8,mute=True),cancel,lambda p:None)
                info=probe(paths[0]);result['duration']=duration(info);result['has_audio']=any(s['codec_type']=='audio' for s in info['streams']);result['ok']=abs(result['duration']-.6)<.15 and not result['has_audio']
        except Exception as exc:result={'ok':False,'error':str(exc)}
        pathlib.Path(sys.argv[2]).write_text(json.dumps(result,indent=2),encoding='utf8');sys.exit(0 if result.get('ok') else 1)
    else:App().mainloop()
