"""Video Studio Cá Nhân — native Windows UI, Python standard library only."""
import dataclasses,json,os,pathlib,queue,sys,threading,uuid,tempfile
_source_root=pathlib.Path(__file__).resolve().parent
for _name,_folder in [('TCL_LIBRARY','tcl8.6'),('TK_LIBRARY','tk8.6')]:
    if (_source_root/'tcl'/_folder).is_dir():os.environ.setdefault(_name,str(_source_root/'tcl'/_folder))
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from engine import Settings,process_media,Cancelled,probe,duration,ROOT,validate_bundle
from version import __version__
from subtitle_layout import PRESETS
from ai_providers import PROVIDERS
from ui_numbers import parse_decimal

class App(tk.Tk):
    def __init__(self):
        super().__init__();self.title(f'Video Studio Cá Nhân • {__version__}');self.geometry('1120x860');self.minsize(940,760)
        self.messages=queue.Queue();self.jobs=[];self.running=False;self.cancel=threading.Event();self.protocol('WM_DELETE_WINDOW',self.close);self.caption_mode=tk.StringVar(value='API + căn mốc Whisper local')
        self.output=tk.StringVar(value=str(ROOT/'exports'));self.operation=tk.StringVar(value='Xuất video MP4');self.start=tk.StringVar(value='0');self.end=tk.StringVar();self.music=tk.StringVar();self.subtitles=tk.StringVar();self.mute=tk.BooleanVar();self.volume=tk.StringVar(value='0.20');self.font=tk.StringVar(value='22');self.burn=tk.BooleanVar();self.key=tk.StringVar();self.language=tk.StringVar(value='vi');self.model=tk.StringVar(value='gpt-transcribe');self.status=tk.StringVar(value='Sẵn sàng • xử lý tại máy; API chỉ chạy khi chọn tạo phụ đề.')
        self.review_window = None
        self.creator_window = None
        self.dubbing_window = None
        self.provider=tk.StringVar(value=PROVIDERS['openai'][0]);self.active_provider='openai';self.session_keys={};self.layout_model=tk.StringVar(value=PROVIDERS['openai'][2]);self.preset=tk.StringVar(value=PRESETS['auto']);self.preview_folder=tempfile.TemporaryDirectory(prefix='studio-ui-');self.busy=False
        style=ttk.Style();style.theme_use('clam');style.configure('.',font=('Segoe UI',10));style.configure('TButton',padding=7);style.configure('Title.TLabel',font=('Segoe UI',21,'bold'));style.configure('Hint.TLabel',foreground='#586576');style.configure('Treeview',rowheight=30);style.configure('Accent.TButton',background='#2563eb',foreground='white');self.configure(bg='#f4f7fb')
        shell=ttk.Frame(self,padding=20);shell.pack(fill='both',expand=True)
        ttk.Label(shell,text='Video Studio Cá Nhân',style='Title.TLabel').pack(anchor='w');ttk.Label(shell,text='Cắt video · xử lý âm thanh · phụ đề · hàng đợi',style='Hint.TLabel').pack(anchor='w',pady=(2,14))
        workspaces = ttk.Frame(shell)
        workspaces.pack(fill='x', pady=(0, 8))
        ttk.Button(workspaces, text='Review phim…', style='Accent.TButton', command=self.open_review).pack(side='left', padx=(0, 6))
        ttk.Button(workspaces, text='Tạo ảnh / video AI…', command=self.open_creator).pack(side='left')
        ttk.Button(workspaces, text='Lồng tiếng Việt…', command=self.open_dubbing).pack(side='left', padx=6)
        bar=ttk.Frame(shell);bar.pack(fill='x');ttk.Button(bar,text='+ Thêm media',command=self.add).pack(side='left');ttk.Button(bar,text='Xóa mục đã chọn',command=self.remove).pack(side='left',padx=8);ttk.Button(bar,text='Đưa về hàng chờ',command=self.reset_selected).pack(side='left',padx=(0,8));ttk.Button(bar,text='Xem / sửa SRT',command=self.edit_srt).pack(side='left');ttk.Button(bar,text='Mở thư mục xuất',command=self.open_output).pack(side='right')
        self.tree=ttk.Treeview(shell,columns=('name','preset','state','progress'),show='headings',height=6,selectmode='extended')
        for name,label,width in [('name','Tệp nguồn',440),('preset','Preset phụ đề',230),('state','Trạng thái',150),('progress','Tiến độ',100)]:self.tree.heading(name,text=label);self.tree.column(name,width=width)
        self.tree.pack(fill='both',expand=True,pady=10)
        styles=ttk.Frame(shell);styles.pack(fill='x',pady=(0,8));ttk.Combobox(styles,textvariable=self.preset,state='readonly',values=list(PRESETS.values()),width=24).pack(side='left');ttk.Button(styles,text='Áp dụng mục chọn',command=self.apply_preset).pack(side='left',padx=6);ttk.Button(styles,text='Xem trước phụ đề',command=self.preview).pack(side='left');ttk.Button(styles,text='AI đề xuất bố cục…',command=self.ai_layout).pack(side='left',padx=6)
        notebook=ttk.Notebook(shell);notebook.pack(fill='x');edit=ttk.Frame(notebook,padding=14);api=ttk.Frame(notebook,padding=14);notebook.add(edit,text='Xuất & âm thanh');notebook.add(api,text='Phụ đề & API')
        edit.columnconfigure(1,weight=1)
        ttk.Label(edit,text='Tác vụ').grid(row=0,column=0,sticky='w');ttk.Combobox(edit,textvariable=self.operation,state='readonly',values=['Xuất video MP4','Tách âm thanh MP3','Tách âm thanh WAV','Tạo phụ đề SRT']).grid(row=0,column=1,sticky='ew',pady=4)
        timing=ttk.Frame(edit);timing.grid(row=1,column=1,sticky='w',pady=4);ttk.Label(edit,text='Khoảng cắt (giây)').grid(row=1,column=0,sticky='w');ttk.Entry(timing,textvariable=self.start,width=9).pack(side='left');ttk.Label(timing,text='  đến  ').pack(side='left');ttk.Entry(timing,textvariable=self.end,width=9).pack(side='left');ttk.Label(timing,text='  Để trống điểm cuối = hết tệp',style='Hint.TLabel').pack(side='left')
        self.path_row(edit,2,'Nhạc nền',self.music,[('Âm thanh','*.mp3 *.wav *.m4a *.aac *.flac'),('Tất cả','*.*')]);self.path_row(edit,3,'Phụ đề SRT',self.subtitles,[('SubRip','*.srt')])
        opts=ttk.Frame(edit);opts.grid(row=4,column=0,columnspan=3,sticky='w',pady=7);ttk.Checkbutton(opts,text='Bỏ tiếng gốc',variable=self.mute).pack(side='left');ttk.Label(opts,text='    Âm lượng nhạc (0–2)').pack(side='left');ttk.Entry(opts,textvariable=self.volume,width=6).pack(side='left',padx=5);ttk.Label(opts,text='  Cỡ chữ').pack(side='left');ttk.Entry(opts,textvariable=self.font,width=5).pack(side='left',padx=5)
        ttk.Label(edit,text='SRT nhập vào cần khớp với đoạn video sau cắt. Chọn lại SRT cho từng nhóm tệp.',style='Hint.TLabel').grid(row=5,column=0,columnspan=3,sticky='w')
        api.columnconfigure(1,weight=1);ttk.Label(api,text='API key riêng').grid(row=0,column=0,sticky='w');keyrow=ttk.Frame(api);keyrow.grid(row=0,column=1,sticky='ew');providerbox=ttk.Combobox(keyrow,textvariable=self.provider,state='readonly',values=[v[0] for v in PROVIDERS.values()],width=22);providerbox.pack(side='left');providerbox.bind('<<ComboboxSelected>>',self.change_provider);ttk.Entry(keyrow,textvariable=self.key,show='•',width=40).pack(side='left',fill='x',expand=True,padx=5)
        ttk.Label(api,text='Model / ngôn ngữ').grid(row=1,column=0,sticky='w');row=ttk.Frame(api);row.grid(row=1,column=1,sticky='w');ttk.Entry(row,textvariable=self.model,width=30).pack(side='left');ttk.Entry(row,textvariable=self.language,width=7).pack(side='left',padx=8)
        ttk.Checkbutton(api,text='Gắn phụ đề vừa tạo vào video MP4',variable=self.burn).grid(row=2,column=0,columnspan=2,sticky='w',pady=8)
        ttk.Combobox(api,textvariable=self.caption_mode,state='readonly',values=['API + căn mốc Whisper local','Whisper local — không gọi API']).grid(row=3,column=0,columnspan=2,sticky='ew',pady=4)
        ttk.Label(api,text='Model bố cục AI').grid(row=4,column=0,sticky='w');ttk.Entry(api,textvariable=self.layout_model).grid(row=4,column=1,sticky='ew',pady=4)
        ttk.Label(api,text='API gửi âm thanh tới dịch vụ đã chọn, có thể tính phí. AI bố cục gửi 3 ảnh khi bạn bấm nút.\nKey chỉ giữ trong phiên. Tối đa 2 dòng; mốc chia câu là ước lượng, cần nghe và rà lại.',style='Hint.TLabel').grid(row=5,column=0,columnspan=2,sticky='w')
        folder=ttk.Frame(shell);folder.pack(fill='x',pady=(12,6));ttk.Label(folder,text='Thư mục xuất  ').pack(side='left');ttk.Entry(folder,textvariable=self.output).pack(side='left',fill='x',expand=True);ttk.Button(folder,text='Chọn…',command=self.choose_output).pack(side='left',padx=6)
        action=ttk.Frame(shell);action.pack(fill='x');self.run_button=ttk.Button(action,text='▶ Chạy hàng đợi',style='Accent.TButton',command=self.start_queue);self.run_button.pack(side='left');ttk.Button(action,text='■ Dừng',command=self.stop).pack(side='left',padx=8);ttk.Button(action,text='Lưu thiết lập',command=self.save_preset).pack(side='right');ttk.Button(action,text='Mở thiết lập',command=self.load_preset).pack(side='right',padx=8)
        ttk.Label(shell,textvariable=self.status,wraplength=1020,style='Hint.TLabel').pack(anchor='w',pady=(10,0));self.after(100,self.pump)
        try:validate_bundle(True)
        except ValueError as exc:self.status.set(str(exc));self.run_button.configure(state='disabled')

    def change_provider(self,event=None):
        self.session_keys[self.active_provider]=self.key.get()
        self.active_provider=next(k for k,v in PROVIDERS.items() if v[0]==self.provider.get())
        self.key.set(self.session_keys.get(self.active_provider,''));self.model.set(PROVIDERS[self.active_provider][1]);self.layout_model.set(PROVIDERS[self.active_provider][2])

    def open_review(self):
        from review_ui import ReviewWindow

        if self.review_window is not None and self.review_window.winfo_exists():
            self.review_window.lift()
            return
        try:
            source = self.selected_job()['source']
        except ValueError:
            source = ''
        self.review_window = ReviewWindow(self, source)

    def open_creator(self):
        from creator import open_creator

        self.creator_window = open_creator(self)

    def open_dubbing(self):
        from dubbing_ui import DubbingWindow

        if self.dubbing_window is not None and self.dubbing_window.winfo_exists():
            self.dubbing_window.deiconify()
            self.dubbing_window.lift()
            return
        try:
            source = self.selected_job()['source']
        except ValueError:
            source = ''
        self.dubbing_window = DubbingWindow(self, source)

    def apply_preset(self):
        if self.running or self.busy:return
        try:size=int(self.font.get())
        except ValueError:messagebox.showerror('Cỡ chữ','Nhập cỡ chữ dạng số.');return
        if not 10<=size<=72:messagebox.showerror('Cỡ chữ','Cỡ chữ từ 10 đến 72; bố cục giới hạn an toàn 14–30.');return
        preset=next(k for k,v in PRESETS.items() if v==self.preset.get())
        for job in self.jobs:
            if job['id'] in self.tree.selection():
                job['preset']=preset;job['font_size']=size;self.tree.set(job['id'],'preset',PRESETS[preset])

    def selected_job(self):
        selected=self.tree.selection()
        if len(selected)!=1:raise ValueError('Chọn đúng một video trong hàng đợi.')
        return next(j for j in self.jobs if j['id']==selected[0])

    def reset_selected(self):
        if self.running or self.busy:return
        for job in self.jobs:
            if job['id'] in self.tree.selection():
                job['state']='Chờ';self.tree.set(job['id'],'state','Chờ');self.tree.set(job['id'],'progress','0%')
        self.status.set('Mục đã chọn được đưa về hàng chờ; chọn tác vụ rồi bấm Chạy hàng đợi.')

    def job_settings(self,job,settings=None):
        settings=settings or self.settings()
        return dataclasses.replace(settings,subtitle_preset=job['preset'],font_size=job.get('font_size') or settings.font_size)

    def preview(self):
        if self.running or self.busy:return
        try:job=self.selected_job();settings=self.job_settings(job)
        except (ValueError,KeyError) as exc:messagebox.showerror('Xem trước',str(exc));return
        if not settings.subtitles:messagebox.showinfo('Xem trước','Chọn SRT tại tab Xuất & âm thanh. Bạn có thể tạo SRT trước rồi xem trước và xuất MP4.');return
        self.busy=True;self.cancel.clear();self.status.set('Đang dựng ảnh xem trước tại máy…')
        def work():
            try:
                from engine import preview_subtitles
                path=pathlib.Path(self.preview_folder.name)/(uuid.uuid4().hex+'.png');preview_subtitles(job['source'],settings,path,self.cancel);self.messages.put(('preview',str(path)))
            except Exception as exc:self.messages.put(('error',str(exc)))
            finally:self.messages.put(('aux_finished',))
        threading.Thread(target=work,daemon=True).start()

    def ai_layout(self):
        if self.running or self.busy:return
        try:
            job=self.selected_job();settings=self.job_settings(job);key=self.key.get().strip();model=self.layout_model.get().strip()
            if not key or not model:raise ValueError('Chọn dịch vụ, nhập API key và model bố cục tại tab Phụ đề & API.')
        except (ValueError,KeyError) as exc:messagebox.showerror('AI bố cục',str(exc));return
        # This dialog explains the concrete upload and its cost before the paid action.
        if not messagebox.askokcancel('AI đề xuất bố cục',f'Gửi 3 ảnh thu nhỏ của video tới {self.provider.get()} qua API (có thể tính phí). AI chỉ đề xuất preset và cỡ chữ; bạn xem trước rồi xuất. Tiếp tục?'):return
        self.busy=True;self.cancel.clear();self.status.set('Đang lấy đề xuất bố cục từ '+self.provider.get()+'…')
        def work():
            try:
                from engine import sample_frames
                from ai_providers import suggest_layout
                with tempfile.TemporaryDirectory(prefix='studio-layout-') as folder:
                    images,width,height=sample_frames(job['source'],settings,folder,self.cancel)
                    suggestion=suggest_layout(settings.provider,key,model,images,width,height,self.cancel)
                self.messages.put(('layout',job['id'],suggestion))
            except Exception as exc:self.messages.put(('error',str(exc)))
            finally:self.messages.put(('aux_finished',))
        threading.Thread(target=work,daemon=True).start()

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
        if self.running or self.busy:return
        files=filedialog.askopenfilenames(filetypes=[('Video / âm thanh','*.mp4 *.mkv *.mov *.webm *.avi *.mp3 *.wav *.m4a *.flac'),('Tất cả','*.*')])
        existing={j['source'] for j in self.jobs}
        for path in files:
            if path in existing:continue
            preset=next(k for k,v in PRESETS.items() if v==self.preset.get());ident=uuid.uuid4().hex;self.jobs.append({'id':ident,'source':path,'state':'Chờ','preset':preset,'font_size':None});existing.add(path);self.tree.insert('',tk.END,iid=ident,values=(pathlib.Path(path).name,PRESETS[preset],'Chờ','0%'))
    def remove(self):
        if self.running or self.busy:return
        selected=set(self.tree.selection());self.jobs=[j for j in self.jobs if j['id'] not in selected]
        for ident in selected:self.tree.delete(ident)
    def settings(self):
        return Settings(operation={'Xuất video MP4':'video','Tách âm thanh MP3':'mp3','Tách âm thanh WAV':'wav','Tạo phụ đề SRT':'srt'}[self.operation.get()],start=parse_decimal(self.start.get() or '0'),end=parse_decimal(self.end.get()) if self.end.get().strip() else None,mute=self.mute.get(),music=self.music.get().strip(),music_volume=parse_decimal(self.volume.get()),subtitles=self.subtitles.get().strip(),font_size=int(self.font.get()),burn_generated=self.burn.get(),language=self.language.get().strip(),model=self.model.get().strip(),caption_mode='local' if self.caption_mode.get().startswith('Whisper') else 'api_aligned',provider=self.active_provider,subtitle_preset=next(k for k,v in PRESETS.items() if v==self.preset.get()))
    def start_queue(self):
        if self.running or self.busy:return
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
                    results=process_media(job['source'],output,self.job_settings(job,settings),self.cancel,lambda n:self.messages.put(('progress',ident,n)),key)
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
                elif msg[0]=='aux_finished':self.busy=False
                elif msg[0]=='preview':
                    window=tk.Toplevel(self);window.title('Xem trước phụ đề • khung đầu tiên');photo=tk.PhotoImage(file=msg[1]);label=ttk.Label(window,image=photo);label.image=photo;label.pack(padx=12,pady=12);self.status.set('Ảnh dùng cùng bố cục với xuất MP4. Rà lại toàn bộ video sau khi xuất.')
                elif msg[0]=='layout':
                    job=next((j for j in self.jobs if j['id']==msg[1]),None)
                    if job:
                        s=msg[2];job['preset']=s['preset'];job['font_size']=s['font_size'];self.tree.set(job['id'],'preset',PRESETS[s['preset']]);self.preset.set(PRESETS[s['preset']]);self.font.set(str(s['font_size']));self.status.set('AI đề xuất: '+s['reason']+' • Bấm Xem trước để kiểm tra.')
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
        try:
            value = self.output.get().strip()
            if not value:
                raise ValueError('Chọn thư mục xuất.')
            path = pathlib.Path(value).resolve()
            path.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(path))
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror('Không mở được thư mục xuất', str(exc))
    def save_preset(self):
        from review_project import write_atomic
        try:
            data = dataclasses.asdict(self.settings())
            path = filedialog.asksaveasfilename(defaultextension='.json', filetypes=[('Thiết lập','*.json')])
            if path:
                write_atomic(path, json.dumps({'version': 1, 'settings': data}, ensure_ascii=False, indent=2))
        except (OSError, ValueError, KeyError, StopIteration, tk.TclError) as exc:
            messagebox.showerror('Không lưu được thiết lập', str(exc))
    def load_preset(self):
        path=filedialog.askopenfilename(filetypes=[('Thiết lập','*.json')])
        if not path:return
        try:
            data=json.loads(pathlib.Path(path).read_text(encoding='utf-8-sig'))
            if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
                raise ValueError('Không hỗ trợ phiên bản thiết lập.')
            s = Settings(**data['settings'])
            if s.caption_mode not in ('local', 'api_aligned'):
                raise ValueError('Chế độ phụ đề không hợp lệ.')
            provider = PROVIDERS[s.provider][0]
            preset = PRESETS[s.subtitle_preset]
            operation = {'video':'Xuất video MP4','mp3':'Tách âm thanh MP3','wav':'Tách âm thanh WAV','srt':'Tạo phụ đề SRT'}[s.operation]
            self.caption_mode.set('Whisper local — không gọi API' if s.caption_mode=='local' else 'API + căn mốc Whisper local')
            self.provider.set(provider);self.change_provider();self.preset.set(preset)
            self.operation.set(operation);self.start.set(str(s.start));self.end.set('' if s.end is None else str(s.end));self.music.set(s.music);self.subtitles.set(s.subtitles);self.mute.set(s.mute);self.volume.set(str(s.music_volume));self.font.set(str(s.font_size));self.burn.set(s.burn_generated);self.language.set(s.language);self.model.set(s.model)
        except Exception as exc:messagebox.showerror('Không mở được thiết lập',str(exc))
    def close(self):
        windows = [w for w in (self.dubbing_window, self.review_window)
                   if w is not None and w.winfo_exists() and not w.closing]
        # Collect every decision before stopping any worker or destroying a window.
        for window in windows:
            if not window.confirm_discard():
                return
        for window in windows:
            if window.winfo_exists():
                window.close(confirmed=True)
        if self.creator_window is not None and self.creator_window.winfo_exists():
            self.creator_window.close()
        if self.running or self.busy:
            self.stop()
        self.close_when_idle()
    def close_when_idle(self):
        windows = (self.review_window, self.creator_window, self.dubbing_window)
        if self.running or self.busy or any(window is not None and window.winfo_exists() for window in windows):
            self.after(200,self.close_when_idle)
        else:self.destroy()

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--self-test':
        import tempfile
        from engine import run_ffmpeg
        result={}
        try:
            validate_bundle(True)
            with tempfile.TemporaryDirectory(prefix='studio-self-test-') as folder:
                folder=pathlib.Path(folder);source=folder/'sample.mp4';cancel=threading.Event()
                os.environ['LOCALAPPDATA'] = str(folder / 'appdata')
                root = App()
                root.withdraw()
                try:
                    root.open_review()
                    root.review_window.withdraw()
                    root.open_creator()
                    root.creator_window.withdraw()
                    root.open_dubbing()
                    root.dubbing_window.withdraw()
                    root.update_idletasks()
                    result['tk'] = root.tk.call('info', 'patchlevel')
                    result['workspaces'] = [root.review_window.title(), root.creator_window.title(), root.dubbing_window.title()]
                finally:
                    root.destroy()
                run_ffmpeg(['-f','lavfi','-i','color=c=blue:s=320x240:r=24','-f','lavfi','-i','sine=frequency=440:sample_rate=44100','-t',1,'-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',source],1,cancel,lambda p:None)
                paths=process_media(source,folder/'exports',Settings(start=.2,end=.8,mute=True),cancel,lambda p:None)
                info=probe(paths[0]);result['duration']=duration(info);result['has_audio']=any(s['codec_type']=='audio' for s in info['streams']);result['ok']=abs(result['duration']-.6)<.15 and not result['has_audio']
        except Exception as exc:result={'ok':False,'error':str(exc)}
        pathlib.Path(sys.argv[2]).write_text(json.dumps(result,indent=2),encoding='utf8');sys.exit(0 if result.get('ok') else 1)
    else:App().mainloop()
