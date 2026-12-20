"""Review workspace for inspecting AI suggestions and editing the timeline."""
import os
from pathlib import Path
import queue
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import uuid

from engine import Cancelled
from ui_numbers import parse_decimal
from review_ai import DEFAULT_ANALYSIS_MODEL, DEFAULT_TTS_MODEL, DEFAULT_VOICE, propose_reviews
from review_project import ReviewProject, Scene, export_review, load_project, save_project
from review_render import preview_review


VIDEO = [('Video', '*.mp4 *.mkv *.mov *.webm *.avi'), ('Tất cả', '*.*')]
AUDIO = [('Âm thanh', '*.wav *.mp3 *.m4a *.aac *.flac *.ogg'), ('Tất cả', '*.*')]
PROJECT = [('Dự án review', '*.review.json')]


def select_path(parent, variable, filters):
    path = filedialog.askopenfilename(parent=parent, filetypes=filters)
    if path:
        variable.set(path)


class SceneDialog(simpledialog.Dialog):
    def __init__(self, parent, scene):
        self.scene = scene
        super().__init__(parent, 'Cảnh và lời kể')

    def body(self, frame):
        self.start = tk.StringVar(value=f'{self.scene.start:g}')
        self.end = tk.StringVar(value=f'{self.scene.end:g}')
        self.voice = tk.StringVar(value=self.scene.voice)
        ttk.Label(frame, text='Bắt đầu / kết thúc (giây trong phim)').grid(row=0, column=0, columnspan=2, sticky='w')
        start = ttk.Entry(frame, textvariable=self.start, width=14)
        start.grid(row=1, column=0, sticky='w')
        ttk.Entry(frame, textvariable=self.end, width=14).grid(row=1, column=1, sticky='w')
        ttk.Label(frame, text='Lời kể cho cảnh này').grid(row=2, column=0, columnspan=2, sticky='w', pady=(10, 0))
        self.text = tk.Text(frame, width=66, height=6, wrap='word', font=('Segoe UI', 11))
        self.text.grid(row=3, column=0, columnspan=3, sticky='ew')
        self.text.insert('1.0', self.scene.text)
        ttk.Label(frame, text='Tệp giọng đọc (để trống để dùng Gemini TTS)').grid(row=4, column=0, columnspan=3, sticky='w', pady=(10, 0))
        ttk.Entry(frame, textvariable=self.voice).grid(row=5, column=0, columnspan=2, sticky='ew')
        ttk.Button(frame, text='Chọn…', command=lambda: select_path(self, self.voice, AUDIO)).grid(row=5, column=2)
        return start

    def validate(self):
        try:
            self.result = Scene(parse_decimal(self.start.get()), parse_decimal(self.end.get()), self.text.get('1.0', 'end-1c').strip(), self.voice.get().strip())
        except ValueError as exc:
            messagebox.showerror('Mốc cảnh hoặc lời kể chưa hợp lệ', str(exc), parent=self)
            return False
        return True


class ReviewWindow(tk.Toplevel):
    def __init__(self, parent, selected_source=''):
        super().__init__(parent)
        self.title('Review phim • Video Studio Cá Nhân')
        self.geometry('1050x750')
        self.minsize(850, 680)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.actions = []
        self.scenes = []
        self.candidates = []
        self.project_file = None
        self.saved_project = None
        self.running = self.closing = False
        self.source = tk.StringVar(value=selected_source)
        self.music = tk.StringVar()
        self.output = tk.StringVar(value=parent.output.get())
        self.ratio = tk.StringVar(value='9:16')
        self.source_volume = tk.StringVar(value='0.18')
        self.music_volume = tk.StringVar(value='0.12')
        self.burn = tk.BooleanVar(value=True)
        session_key = parent.key.get() if parent.active_provider == 'gemini' else parent.session_keys.get('gemini', '')
        self.key = tk.StringVar(value=session_key or os.getenv('GEMINI_API_KEY', ''))
        self.analysis_model = tk.StringVar(value=DEFAULT_ANALYSIS_MODEL)
        self.tts_model = tk.StringVar(value=DEFAULT_TTS_MODEL)
        self.voice = tk.StringVar(value=DEFAULT_VOICE)
        self.start = tk.StringVar(value='0')
        self.end = tk.StringVar()
        self.target = tk.StringVar(value='60')
        self.status = tk.StringVar(value='Chọn video nguồn, rồi tìm cảnh bằng AI hoặc thêm cảnh thủ công.')
        self.progress = tk.DoubleVar()

        panel = ttk.Frame(self, padding=14)
        panel.pack(fill='both', expand=True)
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill='x')
        self.button(toolbar, 'Mở dự án…', self.open_project)
        self.button(toolbar, 'Lưu dự án', self.save)
        self.button(toolbar, 'Lưu thành…', lambda: self.save(as_new=True))
        self.path_row(panel, 'Video nguồn', self.source, self.choose_source)

        notebook = ttk.Notebook(panel)
        notebook.pack(fill='x', pady=7)
        analysis = ttk.Frame(notebook, padding=8)
        settings = ttk.Frame(notebook, padding=8)
        notebook.add(analysis, text='Tìm cảnh')
        notebook.add(settings, text='Gemini và đầu ra')
        windows = ttk.Frame(analysis)
        windows.pack(fill='x')
        self.field(windows, 'Bắt đầu (giây)', self.start, 8)
        self.field(windows, 'Đến giây (trống = hết)', self.end, 8)
        self.field(windows, 'Độ dài đích (giây)', self.target, 7)
        self.button(windows, 'AI tìm cảnh', self.analyze, accent=True)
        ttk.Label(analysis, text='Gemini nhận các đoạn video nén và có thể tính phí. Với vùng dài, tool lấy mẫu ở vài vị trí.', wraplength=770).pack(anchor='w', pady=(5, 0))
        proposals = ttk.Frame(analysis)
        proposals.pack(fill='x', pady=(6, 0))
        self.suggestions = ttk.Combobox(proposals, state='readonly')
        self.suggestions.pack(side='left', fill='x', expand=True)
        self.suggestions.bind('<<ComboboxSelected>>', self.describe_candidate)
        self.button(proposals, 'Dùng đề xuất', self.apply_candidate)
        self.reason = tk.StringVar()
        ttk.Label(analysis, textvariable=self.reason, wraplength=780).pack(anchor='w')

        api = ttk.Frame(settings)
        api.pack(fill='x')
        self.field(api, 'Gemini API key', self.key, 23, show='•')
        self.field(api, 'Model phân tích', self.analysis_model, 20)
        self.field(api, 'Model TTS', self.tts_model, 24)
        self.field(api, 'Giọng', self.voice, 10)
        ttk.Label(settings, text='Key chỉ giữ trong phiên. Tool gửi lời kể tới Gemini khi tạo giọng mới.').pack(anchor='w', pady=2)
        self.path_row(settings, 'Nhạc nền', self.music, lambda: select_path(self, self.music, AUDIO))
        self.path_row(settings, 'Thư mục xuất', self.output, self.choose_output)
        audio = ttk.Frame(settings)
        audio.pack(fill='x')
        self.field(audio, 'Tiếng phim (0–1)', self.source_volume, 6)
        self.field(audio, 'Nhạc (0–1)', self.music_volume, 6)
        ttk.Combobox(audio, width=7, textvariable=self.ratio, values=('9:16', '16:9'), state='readonly').pack(side='left', padx=5)
        ttk.Checkbutton(audio, text='Gắn phụ đề', variable=self.burn).pack(side='left', padx=5)

        tools = ttk.Frame(panel)
        tools.pack(fill='x')
        self.button(tools, 'Thêm cảnh', lambda: self.edit_scene(new=True))
        self.button(tools, 'Sửa cảnh', self.edit_scene)
        self.button(tools, 'Xóa cảnh', self.remove_scene)
        self.button(tools, 'Lên', lambda: self.move_scene(-1))
        self.button(tools, 'Xuống', lambda: self.move_scene(1))
        self.button(tools, 'Xem khung hình', self.preview)
        self.summary = ttk.Label(tools)
        self.summary.pack(side='right')
        table = ttk.Frame(panel)
        table.pack(fill='both', expand=True, pady=6)
        self.timeline = ttk.Treeview(table, columns=('range', 'text', 'voice'), show='headings', selectmode='browse', height=6)
        for column, title, width in [('range', 'Cảnh (giây)', 130), ('text', 'Lời kể', 480), ('voice', 'Giọng đọc', 135)]:
            self.timeline.heading(column, text=title)
            self.timeline.column(column, width=width, stretch=column == 'text')
        self.timeline.bind('<Double-1>', lambda _: self.edit_scene() if not self.running else None)
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.timeline.yview)
        self.timeline.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.timeline.pack(side='left', fill='both', expand=True)

        footer = ttk.Frame(panel)
        footer.pack(fill='x')
        self.button(footer, 'Tạo giọng & xuất MP4', self.export, accent=True)
        self.stop_button = ttk.Button(footer, text='Dừng', state='disabled', command=self.stop_work)
        self.stop_button.pack(side='left', padx=5)
        ttk.Progressbar(footer, variable=self.progress, maximum=1).pack(side='left', fill='x', expand=True, padx=5)
        ttk.Label(panel, textvariable=self.status, wraplength=800).pack(anchor='w', pady=(6, 0))
        self.refresh_timeline()
        self.after(100, self.poll)

    def button(self, parent, label, action, *, accent=False):
        button = ttk.Button(parent, text=label, command=action, style='Accent.TButton' if accent else 'TButton')
        button.pack(side='left', padx=(0, 5))
        self.actions.append(button)

    @staticmethod
    def field(parent, label, variable, width, **options):
        ttk.Label(parent, text=label).pack(side='left', padx=(0, 4))
        ttk.Entry(parent, textvariable=variable, width=width, **options).pack(side='left', padx=(0, 8))

    def path_row(self, parent, label, variable, browse):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text=label, width=15).pack(side='left')
        ttk.Entry(row, textvariable=variable).pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.button(row, 'Chọn…', browse)

    def choose_source(self):
        path = filedialog.askopenfilename(parent=self, filetypes=VIDEO)
        if path and path != self.source.get():
            if not self.confirm_discard():
                return
            self.source.set(path)
            self.scenes = []
            self.set_candidates([])
            self.project_file = self.saved_project = None
            self.refresh_timeline()

    def choose_output(self):
        path = filedialog.askdirectory(parent=self)
        if path:
            self.output.set(path)

    def project(self):
        return ReviewProject(self.source.get().strip(), tuple(self.scenes), self.ratio.get(), self.music.get().strip(),
                             parse_decimal(self.source_volume.get()), parse_decimal(self.music_volume.get()), self.burn.get())

    def save(self, as_new=False):
        try:
            project = self.project()
            path = self.project_file if not as_new else None
            if path is None:
                name = filedialog.asksaveasfilename(parent=self, filetypes=PROJECT, defaultextension='.review.json')
                if not name:
                    return False
                path = Path(name)
            save_project(project, path)
            self.project_file, self.saved_project = path, project
            self.status.set(f'Đã lưu {path.name}.')
            return True
        except (OSError, ValueError) as exc:
            self.error(exc)
            return False

    def confirm_discard(self):
        try:
            project = self.project()
        except ValueError:
            project = None
        if not self.scenes or (project is not None and project == self.saved_project):
            return True
        answer = messagebox.askyesnocancel('Lưu dự án review', 'Lưu các thay đổi vào dự án trước khi tiếp tục?', parent=self)
        return self.save() if answer is True else answer is False

    def open_project(self):
        name = filedialog.askopenfilename(parent=self, filetypes=PROJECT)
        if not name or not self.confirm_discard():
            return
        try:
            project = load_project(name)
        except (OSError, ValueError) as exc:
            self.error(exc)
            return
        self.project_file, self.saved_project = Path(name), project
        self.source.set(project.source)
        self.music.set(project.music)
        self.ratio.set(project.ratio)
        self.burn.set(project.burn)
        self.source_volume.set(str(project.source_volume))
        self.music_volume.set(str(project.music_volume))
        self.scenes = list(project.scenes)
        self.set_candidates([])
        self.refresh_timeline()
        self.status.set(f'Đã mở {self.project_file.name}.')

    def selected(self):
        selected = self.timeline.selection()
        return int(selected[0]) if selected else None

    def refresh_timeline(self, index=None):
        self.timeline.delete(*self.timeline.get_children())
        for row, scene in enumerate(self.scenes):
            voice = Path(scene.voice).name if scene.voice else 'Gemini TTS' if scene.text.strip() else ''
            text = ' '.join(scene.text.split())
            self.timeline.insert('', 'end', iid=str(row), values=(f'{scene.start:.2f} → {scene.end:.2f}', text, voice))
        if index is not None and 0 <= index < len(self.scenes):
            self.timeline.selection_set(str(index))
            self.timeline.see(str(index))
        seconds = sum(s.end - s.start for s in self.scenes)
        self.summary.configure(text=f'{len(self.scenes)} cảnh · {seconds:.1f} giây nguồn')

    def edit_scene(self, new=False):
        index = None if new else self.selected()
        if index is None and not new:
            return
        if new and len(self.scenes) >= 30:
            self.error('Một video review hỗ trợ tối đa 30 cảnh.')
            return
        scene = Scene(0, 5) if new else self.scenes[index]
        edited = SceneDialog(self, scene).result
        if edited is None:
            return
        if new:
            index = len(self.scenes)
            self.scenes.append(edited)
        else:
            self.scenes[index] = edited
        self.refresh_timeline(index)

    def remove_scene(self):
        index = self.selected()
        if index is not None:
            del self.scenes[index]
            self.refresh_timeline(min(index, len(self.scenes) - 1))

    def move_scene(self, offset):
        index = self.selected()
        if index is not None and 0 <= index + offset < len(self.scenes):
            other = index + offset
            self.scenes[index], self.scenes[other] = self.scenes[other], self.scenes[index]
            self.refresh_timeline(other)

    def set_candidates(self, candidates):
        self.candidates = candidates
        self.suggestions.configure(values=[candidate['title'] for candidate in candidates])
        if candidates:
            self.suggestions.current(0)
        else:
            self.suggestions.set('')
        self.describe_candidate()

    def describe_candidate(self, _event=None):
        index = self.suggestions.current()
        self.reason.set(self.candidates[index]['reason'] if index >= 0 else '')

    def apply_candidate(self):
        index = self.suggestions.current()
        if index < 0:
            return
        if self.source.get().strip() != self.analyzed_source:
            self.error('Nguồn đã thay đổi. Tìm cảnh lại cho nguồn đang chọn.')
            return
        if self.scenes and not messagebox.askokcancel('Dùng đề xuất', 'Thay danh sách cảnh đang sửa bằng đề xuất này?', parent=self):
            return
        try:
            self.scenes = [Scene(row['start'], row['end'], row['text']) for row in self.candidates[index]['scenes']]
        except ValueError as exc:
            self.error(exc)
            return
        self.refresh_timeline(0)
        self.status.set('Đã nạp đề xuất. Xem lại mốc cảnh và lời kể trước khi xuất.')

    def analyze(self):
        try:
            source = self.source.get().strip()
            if not Path(source).is_file():
                raise ValueError('Chọn tệp video nguồn có trên máy.')
            key, model = self.key.get().strip(), self.analysis_model.get().strip()
            if not key or not model:
                raise ValueError('Nhập key và model phân tích trong tab Gemini và đầu ra.')
            start = parse_decimal(self.start.get() or '0')
            end = parse_decimal(self.end.get()) if self.end.get().strip() else None
            target = int(self.target.get())
        except ValueError as exc:
            self.error(exc)
            return

        def work(progress, _status):
            return (source, propose_reviews(source, start, end, target, key, self.cancel, progress, model=model))

        self.run_async('Đang chuẩn bị các đoạn video nén để phân tích bằng Gemini…', 'suggestions', work)

    def preview(self):
        index = self.selected()
        if index is None:
            return
        source, scene, ratio = self.source.get().strip(), self.scenes[index], self.ratio.get()
        caption = scene.text if self.burn.get() else ''

        def work(progress, _status):
            with tempfile.TemporaryDirectory(prefix='studio-review-preview-') as folder:
                frame = Path(folder) / 'scene.png'
                preview_review(source, scene.start, scene.end, frame, self.cancel, ratio=ratio, text=caption)
                progress(1)
                return frame.read_bytes(), scene

        self.run_async('Đang dựng ảnh xem trước…', 'preview', work)

    def export(self):
        try:
            project = self.project()
            output = self.output.get().strip()
            if not output:
                raise ValueError('Chọn thư mục xuất trong tab Gemini và đầu ra.')
            key, model, voice = self.key.get().strip(), self.tts_model.get().strip(), self.voice.get().strip()
            if any(s.text.strip() and not s.voice for s in project.scenes) and (not model or not voice):
                raise ValueError('Điền model TTS và tên giọng trong tab Gemini và đầu ra.')
        except ValueError as exc:
            self.error(exc)
            return

        def work(progress, status):
            folder = Path(output).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            stem = Path(project.source).stem[:60]
            destination = folder / f'{stem}-review-{uuid.uuid4().hex[:10]}.mp4'
            return export_review(project, destination, key, self.cancel, progress, status, model=model, voice=voice)

        self.run_async('Đang kiểm tra dự án trước khi xuất…', 'exported', work)

    def run_async(self, label, result_type, action):
        if self.running:
            return
        self.running = True
        self.cancel.clear()
        self.status.set(label)
        self.progress.set(0)
        for button in self.actions:
            button.configure(state='disabled')
        self.stop_button.configure(state='normal')

        def work():
            try:
                result = action(lambda n: self.events.put(('progress', n)), lambda s: self.events.put(('status', s)))
                self.events.put((result_type, result))
            except Cancelled:
                self.events.put(('status', 'Đã dừng. Giọng đọc đã hoàn thành được giữ để dùng lại.'))
            except Exception as exc:
                self.events.put(('error', str(exc)))
            finally:
                self.events.put(('finished', None))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'finished':
                    self.running = False
                    if self.closing:
                        self.destroy()
                        return
                    for button in self.actions:
                        button.configure(state='normal')
                    self.stop_button.configure(state='disabled')
                elif self.closing:
                    continue
                elif kind == 'progress':
                    self.progress.set(value)
                elif kind == 'status':
                    self.status.set(value)
                elif kind == 'suggestions':
                    self.analyzed_source, candidates = value
                    self.set_candidates(candidates)
                    self.status.set(f'Có {len(candidates)} đề xuất. Chọn một đề xuất để đưa vào timeline.')
                elif kind == 'exported':
                    self.status.set(f'Đã xuất {value.name} và SRT.')
                    if messagebox.askyesno('Xuất review thành công', f'{value}\n\nMở video vừa xuất?', parent=self):
                        try:
                            os.startfile(str(value))
                        except OSError as exc:
                            self.error(exc)
                elif kind == 'preview':
                    data, scene = value
                    window = tk.Toplevel(self)
                    window.title(f'Xem trước cảnh · {scene.start:g}–{scene.end:g} giây')
                    picture = tk.PhotoImage(data=data)
                    label = ttk.Label(window, image=picture)
                    label.image = picture
                    label.pack(padx=10, pady=10)
                    self.status.set('Đã dựng ảnh xem trước.')
                elif kind == 'error':
                    self.error(value)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def error(self, value):
        self.status.set(str(value))
        messagebox.showerror('Review phim', str(value), parent=self)

    def stop_work(self):
        self.cancel.set()
        self.status.set('Đang dừng. Yêu cầu API đang gửi có thể cần chờ phản hồi.')

    def close(self, *, confirmed=False):
        if self.closing:
            return True
        if not confirmed and not self.confirm_discard():
            return False
        if self.running:
            self.closing = True
            self.stop_work()
        else:
            self.destroy()
        return True
