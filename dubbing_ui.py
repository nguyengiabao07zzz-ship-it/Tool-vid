"""Desktop workflow for reviewing and rendering Chinese-to-Vietnamese dubbing."""

import os
from pathlib import Path
import queue
from subprocess import TimeoutExpired
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import uuid

from dubbing import (DialogueLine, DubProject, TTS_MODELS, VOICES, export_dubbing,
                     load_dub_project, save_dub_project, source_timing, translated_project)
from dubbing_language import DEFAULT_TRANSLATION_MODEL
from engine import Cancelled
from ui_numbers import parse_decimal
from review_ai import DEFAULT_VOICE
from review_ui import AUDIO, VIDEO


DUB_PROJECT = [('Dự án lồng tiếng', '*.dub.json')]
VOICE_LABELS = {f'{voice} · {tone}': voice for voice, tone in VOICES.items()}
VOICE_KEYS = {voice: label for label, voice in VOICE_LABELS.items()}
DEFAULT_LABEL = 'Dùng giọng mặc định'


class DialogueEditor(simpledialog.Dialog):
    def __init__(self, parent, line, index):
        self.line = line
        super().__init__(parent, f'Sửa câu {index}')

    def body(self, frame):
        self.start = tk.StringVar(value=f'{self.line.start:.3f}')
        self.end = tk.StringVar(value=f'{self.line.end:.3f}')
        self.voice = tk.StringVar(value=VOICE_KEYS.get(self.line.voice_name, DEFAULT_LABEL))
        ttk.Label(frame, text='Bắt đầu / kết thúc (giây)').grid(row=0, column=0, columnspan=2, sticky='w')
        start = ttk.Entry(frame, textvariable=self.start, width=11)
        start.grid(row=1, column=0, sticky='w')
        ttk.Entry(frame, textvariable=self.end, width=11).grid(row=1, column=1, sticky='w')
        ttk.Combobox(frame, textvariable=self.voice, values=(DEFAULT_LABEL, *VOICE_LABELS),
                     state='readonly', width=25).grid(row=1, column=2, sticky='e')
        ttk.Label(frame, text='Thoại gốc').grid(row=2, column=0, columnspan=3, sticky='w', pady=(9, 0))
        original = tk.Text(frame, width=58, height=3, wrap='word', font=('Segoe UI', 11))
        original.grid(row=3, column=0, columnspan=3)
        original.insert('1.0', self.line.chinese)
        original.configure(state='disabled')
        ttk.Label(frame, text='Thoại tiếng Việt').grid(row=4, column=0, columnspan=3, sticky='w', pady=(9, 0))
        self.text = tk.Text(frame, width=58, height=4, wrap='word', font=('Segoe UI', 11))
        self.text.grid(row=5, column=0, columnspan=3)
        self.text.insert('1.0', self.line.text)
        return start

    def validate(self):
        try:
            self.result = DialogueLine(parse_decimal(self.start.get()), parse_decimal(self.end.get()), self.line.chinese,
                                       self.text.get('1.0', 'end-1c').strip(), VOICE_LABELS.get(self.voice.get(), ''))
        except ValueError as exc:
            messagebox.showerror('Câu thoại chưa hợp lệ', str(exc), parent=self)
            return False
        return True


class DubbingWindow(tk.Toplevel):
    def __init__(self, parent, selected_source=''):
        super().__init__(parent)
        self.title('Lồng tiếng Việt • Video Studio Cá Nhân')
        self.geometry('1120x760')
        self.minsize(830, 640)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.actions = []
        self.lines = []
        self.project_file = None
        self.saved_project = None
        self.running = self.closing = False
        self.source = tk.StringVar(value=selected_source)
        self.srt = tk.StringVar()
        self.background = tk.StringVar()
        self.separator = tk.StringVar()
        self.output = tk.StringVar(value=parent.output.get())
        self.voice = tk.StringVar(value=VOICE_KEYS[DEFAULT_VOICE])
        self.model = tk.StringVar(value=TTS_MODELS[0])
        self.translation_model = tk.StringVar(value=DEFAULT_TRANSLATION_MODEL)
        session_key = parent.key.get() if parent.active_provider == 'gemini' else parent.session_keys.get('gemini', '')
        self.key = tk.StringVar(value=session_key or os.getenv('GEMINI_API_KEY', ''))
        self.status = tk.StringVar(value='Chọn phim tiếng Trung, rồi nhận diện và dịch lời thoại.')
        self.progress = tk.DoubleVar()
        self._build()
        self.after(100, self.poll)

    def _build(self):
        panel = ttk.Frame(self, padding=14)
        panel.pack(fill='both', expand=True)
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill='x')
        self.button(toolbar, 'Mở dự án…', self.open_project)
        self.button(toolbar, 'Lưu lời dịch', self.save)
        self.path_row(panel, 'Video nguồn', self.source, lambda: self.choose_source(), readonly=True)

        notebook = ttk.Notebook(panel)
        notebook.pack(fill='x', pady=6)
        dialogue = ttk.Frame(notebook, padding=9)
        mixing = ttk.Frame(notebook, padding=9)
        notebook.add(dialogue, text='Lời thoại và giọng AI')
        notebook.add(mixing, text='Tách nền và đầu ra')
        self.path_row(dialogue, 'SRT tiếng Trung', self.srt, lambda: self.choose_file(self.srt, [('SubRip', '*.srt')]), clear=True)
        ttk.Label(dialogue, text='Để trống SRT để nhận diện bằng Whisper trên máy. Gemini nhận văn bản để dịch và tạo giọng.',
                  wraplength=775).pack(anchor='w')
        first = ttk.Frame(dialogue)
        first.pack(fill='x', pady=(6, 0))
        self.field(first, 'Gemini API key', self.key, 24, show='•')
        self.field(first, 'Model dịch', self.translation_model, 26)
        self.button(first, 'Nhận diện và dịch', self.translate, accent=True)
        second = ttk.Frame(dialogue)
        second.pack(fill='x', pady=(5, 0))
        ttk.Label(second, text='Giọng mặc định').pack(side='left', padx=(0, 4))
        ttk.Combobox(second, textvariable=self.voice, values=tuple(VOICE_LABELS), state='readonly', width=24).pack(side='left')
        ttk.Label(second, text='Model đọc').pack(side='left', padx=(10, 4))
        ttk.Combobox(second, textvariable=self.model, values=TTS_MODELS, state='readonly', width=30).pack(side='left')

        self.path_row(mixing, 'Track nền đã tách', self.background, lambda: self.choose_file(self.background, AUDIO), clear=True)
        ttk.Label(mixing, text='Để trống để tự tách bằng model trên máy. Track nền có sẵn phải bắt đầu ở giây 0 và dài bằng phim.',
                  wraplength=775).pack(anchor='w')
        self.path_row(mixing, 'Python để cài', self.separator,
                      lambda: self.choose_file(self.separator, [('Python', 'python.exe'), ('Tất cả', '*.*')]), clear=True)
        self.path_row(mixing, 'Thư mục xuất', self.output, self.choose_output)
        installation = ttk.Frame(mixing)
        installation.pack(fill='x', pady=(3, 0))
        self.button(installation, 'Cài bộ tách nền…', self.install_separator)
        self.button(installation, 'Hướng dẫn', self.install_help)

        tools = ttk.Frame(panel)
        tools.pack(fill='x')
        self.button(tools, 'Sửa câu / mốc / giọng…', self.edit_line)
        self.summary = ttk.Label(tools)
        self.summary.pack(side='right')
        table = ttk.Frame(panel)
        table.pack(fill='both', expand=True, pady=6)
        self.timeline = ttk.Treeview(table, columns=('range', 'zh', 'vi', 'voice'), show='headings', selectmode='browse', height=8)
        for name, label, width in [('range', 'Mốc thoại (giây)', 145), ('zh', 'Tiếng Trung', 235),
                                   ('vi', 'Tiếng Việt', 340), ('voice', 'Giọng AI', 119)]:
            self.timeline.heading(name, text=label)
            self.timeline.column(name, width=width, minwidth=95, stretch=name in ('zh', 'vi'))
        self.timeline.bind('<Double-1>', lambda _: self.edit_line())
        scroll = ttk.Scrollbar(table, orient='vertical', command=self.timeline.yview)
        self.timeline.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.timeline.pack(side='left', fill='both', expand=True)

        footer = ttk.Frame(panel)
        footer.pack(fill='x')
        self.button(footer, 'Tạo giọng và xuất MP4', self.export, accent=True)
        self.stop_button = ttk.Button(footer, text='Dừng', state='disabled', command=self.stop)
        self.stop_button.pack(side='left')
        ttk.Progressbar(footer, variable=self.progress, maximum=1).pack(side='left', fill='x', expand=True, padx=6)
        ttk.Label(panel, textvariable=self.status, wraplength=780).pack(anchor='w', pady=(7, 0))
        self.refresh()

    def button(self, parent, label, command, *, accent=False):
        button = ttk.Button(parent, text=label, command=command, style='Accent.TButton' if accent else 'TButton')
        button.pack(side='left', padx=(0, 5))
        self.actions.append(button)

    def path_row(self, parent, label, variable, choose, *, readonly=False, clear=False):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text=label, width=17).pack(side='left')
        ttk.Entry(row, textvariable=variable, state='readonly' if readonly else 'normal').pack(side='left', fill='x', expand=True, padx=(0, 5))
        self.button(row, 'Chọn…', choose)
        if clear:
            self.button(row, 'Bỏ', lambda: variable.set(''))

    @staticmethod
    def field(parent, label, variable, width, **options):
        ttk.Label(parent, text=label).pack(side='left', padx=(0, 4))
        ttk.Entry(parent, textvariable=variable, width=width, **options).pack(side='left', padx=(0, 8))

    def choose_file(self, variable, filters):
        name = filedialog.askopenfilename(parent=self, filetypes=filters)
        if name:
            variable.set(name)

    def choose_source(self):
        name = filedialog.askopenfilename(parent=self, filetypes=VIDEO)
        if name and name != self.source.get() and self.confirm_discard():
            self.source.set(name)
            self.background.set('')
            self.srt.set('')
            self.lines = []
            self.project_file = self.saved_project = None
            self.refresh()

    def choose_output(self):
        name = filedialog.askdirectory(parent=self)
        if name:
            self.output.set(name)

    def install_help(self):
        from engine import ROOT

        try:
            os.startfile(str(ROOT / 'docs' / 'LONG-TIENG.txt'))
        except OSError as exc:
            self.error(exc)

    def install_separator(self):
        from dubbing_separation import install_separator

        separator = self.separator.get().strip()
        if not messagebox.askokcancel('Cài bộ tách nền', 'Tải model MRX và thư viện ONNX về máy? '
                                     'Cần kết nối mạng và Python 3.12 x64.', parent=self):
            return
        self.run('Đang cài bộ tách nền trên máy…', 'installed',
                 lambda progress, _status: install_separator(self.cancel, progress, separator=separator))

    def project(self):
        return DubProject(self.source.get(), tuple(self.lines), VOICE_LABELS[self.voice.get()], self.model.get())

    def save(self):
        try:
            project = self.project()
            path = self.project_file
            if path is None:
                name = filedialog.asksaveasfilename(parent=self, filetypes=DUB_PROJECT, defaultextension='.dub.json')
                if not name:
                    return False
                path = Path(name)
            save_dub_project(project, path)
        except (OSError, ValueError) as exc:
            self.error(exc)
            return False
        self.project_file, self.saved_project = path, project
        self.status.set(f'Đã lưu {path.name}.')
        return True

    def confirm_discard(self):
        if not self.lines or self.project() == self.saved_project:
            return True
        choice = messagebox.askyesnocancel('Lồng tiếng Việt', 'Lưu lời dịch và thiết lập giọng trước khi tiếp tục?', parent=self)
        return self.save() if choice else choice is False

    def open_project(self):
        name = filedialog.askopenfilename(parent=self, filetypes=DUB_PROJECT)
        if not name or not self.confirm_discard():
            return
        try:
            project = load_dub_project(name)
        except (OSError, ValueError) as exc:
            self.error(exc)
            return
        self.project_file, self.saved_project = Path(name), project
        self.source.set(project.source)
        self.background.set('')
        self.srt.set('')
        self.voice.set(VOICE_KEYS[project.voice])
        self.model.set(project.model)
        self.lines = list(project.lines)
        self.refresh()
        self.status.set(f'Đã mở {Path(name).name}.')

    def refresh(self, selected=None):
        self.timeline.delete(*self.timeline.get_children())
        for index, line in enumerate(self.lines):
            self.timeline.insert('', 'end', iid=str(index), values=(f'{line.start:.3f} → {line.end:.3f}',
                                 ' '.join(line.chinese.split()), ' '.join(line.text.split()), line.voice_name or 'Mặc định'))
        self.summary.configure(text=f'{len(self.lines)} câu thoại')
        if selected is not None:
            self.timeline.selection_set(str(selected))
            self.timeline.see(str(selected))

    def edit_line(self):
        selection = self.timeline.selection()
        if self.running or not selection:
            return
        index = int(selection[0])
        updated = DialogueEditor(self, self.lines[index], index + 1).result
        if updated:
            before = self.lines[index - 1].end if index else 0
            if updated.start < before - 1e-7 or (index + 1 < len(self.lines) and updated.end > self.lines[index + 1].start + 1e-7):
                self.error('Mốc mới phải nằm giữa hai câu lân cận.')
                return
            if index == len(self.lines) - 1:
                try:
                    seconds = source_timing(self.source.get())
                except (OSError, ValueError, TimeoutExpired) as exc:
                    self.error(exc)
                    return
                if updated.end > seconds + 1e-7:
                    self.error(f'Mốc cuối vượt thời lượng video ({seconds:.3f} giây).')
                    return
            self.lines[index] = updated
            self.refresh(index)

    def output_folder(self):
        value = self.output.get().strip()
        if not value:
            raise ValueError('Chọn thư mục xuất.')
        return Path(value).resolve()

    def translate(self):
        try:
            source, srt = self.source.get(), self.srt.get().strip()
            key, model = self.key.get().strip(), self.translation_model.get().strip()
            cache = self.output_folder() / '.dub-cache'
            if not source or not key or not model:
                raise ValueError('Chọn phim nguồn, nhập Gemini API key và model dịch.')
        except (OSError, ValueError) as exc:
            self.error(exc)
            return
        if not self.confirm_discard():
            return
        self.run('Đang chuẩn bị lời thoại…', 'translated',
                 lambda progress, status: translated_project(source, srt, cache, key, self.cancel, progress, status, model=model))

    def export(self):
        try:
            project = self.project()
            output = self.output_folder()
            key = self.key.get().strip()
            background = self.background.get().strip()
            destination = output / f'{Path(project.source).stem[:60]}-vi-{uuid.uuid4().hex[:8]}.mp4'
        except (OSError, ValueError) as exc:
            self.error(exc)
            return
        self.run('Đang kiểm tra dự án và track nền…', 'exported',
                 lambda progress, status: export_dubbing(project, background, destination, output / '.dub-cache', key,
                                                         self.cancel, progress, status))

    def run(self, label, kind, action):
        if self.running:
            return
        self.cancel.clear()
        self.running = True
        self.status.set(label)
        self.progress.set(0)
        for button in self.actions:
            button.configure(state='disabled')
        self.stop_button.configure(state='normal')

        def work():
            try:
                data = action(lambda value: self.events.put(('progress', value)), lambda text: self.events.put(('status', text)))
                self.events.put((kind, data))
            except Cancelled:
                self.events.put(('status', 'Đã dừng. Bản dịch và giọng đã hoàn tất được giữ để dùng lại.'))
            except Exception as exc:
                self.events.put(('error', str(exc)))
            finally:
                self.events.put(('done', None))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'done':
                    self.running = False
                    if self.closing:
                        self.destroy()
                        return
                    for button in self.actions:
                        button.configure(state='normal')
                    self.stop_button.configure(state='disabled')
                elif not self.closing:
                    self.show_result(kind, value)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def show_result(self, kind, value):
        if kind == 'progress':
            self.progress.set(value)
        elif kind == 'status':
            self.status.set(value)
        elif kind == 'translated':
            self.project_file = self.saved_project = None
            self.lines = list(value.lines)
            self.refresh(0)
            self.status.set(f'Đã dịch {len(self.lines)} câu. Rà lời và mốc thoại trước khi xuất.')
        elif kind == 'exported':
            self.status.set(f'Đã tạo {value.name} và SRT tiếng Việt.')
            if messagebox.askyesno('Đã xuất lồng tiếng', f'{value}\n\nMở video?', parent=self):
                try:
                    os.startfile(str(value))
                except OSError as exc:
                    self.error(exc)
        elif kind == 'installed':
            self.separator.set('')
            self.status.set('Bộ tách nền đã sẵn sàng. Bạn có thể xuất bản lồng tiếng.')
        elif kind == 'error':
            self.error(value)

    def error(self, value):
        self.status.set(str(value))
        messagebox.showerror('Lồng tiếng Việt', str(value), parent=self)

    def stop(self):
        self.cancel.set()
        self.status.set('Đang dừng. Nếu đang gọi Gemini, tool sẽ chờ hết yêu cầu hiện tại.')

    def close(self, *, confirmed=False):
        if self.closing:
            return True
        if not confirmed and not self.confirm_discard():
            return False
        if self.running:
            self.closing = True
            self.stop()
        else:
            self.destroy()
        return True
