"""Tkinter workspace for AI image and video generation."""

import os
from pathlib import Path
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from creator_api import IMAGE_MODEL, MODEL_ID, VIDEO_MODEL
from creator_queue import CreatorQueue, MAX_WORKERS, expand_prompts
from engine import ROOT


KINDS = {'Video AI': 'video', 'Ảnh AI': 'image'}
DEFAULT_MODELS = {'video': VIDEO_MODEL, 'image': IMAGE_MODEL}
RATIOS = {'video': ('9:16', '16:9'), 'image': ('1:1', '9:16', '16:9')}
QUALITIES = {'video': ('720p', '1080p'), 'image': ('1K', '2K', '4K')}
STATUS = {
    'queued': 'Chờ gửi', 'submitting': 'Đang gửi', 'pending': 'Chờ kết quả',
    'done': 'Hoàn tất', 'failed': 'Lỗi', 'unknown': 'Chưa rõ kết quả',
}


def open_creator(parent):
    existing = getattr(parent, '_creator_window', None)
    if existing is not None and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        return existing
    try:
        database = CreatorQueue()
    except (OSError, sqlite3.Error):
        messagebox.showerror('Tạo nội dung AI', 'Không mở được hàng đợi trong thư mục dữ liệu ứng dụng.', parent=parent)
        return None
    window = CreatorWindow(parent, database)
    parent._creator_window = window
    return window


class CreatorWindow(tk.Toplevel):
    def __init__(self, parent, database):
        super().__init__(parent)
        self.title('Video Studio · Tạo nội dung AI')
        self.geometry('1080x790')
        self.minsize(850, 660)
        self.database = database
        self.cancel = threading.Event()
        self.errors = queue.SimpleQueue()
        self.worker = None
        self.closing = False
        self.snapshot = None
        self.jobs = {}
        self.protocol('WM_DELETE_WINDOW', self.close)

        parent_key = getattr(parent, 'session_keys', {}).get('gemini', '')
        if getattr(parent, 'active_provider', '') == 'gemini':
            parent_key = parent.key.get()
        parent_output = parent.output.get() if hasattr(parent, 'output') else str(ROOT / 'exports')
        self.kind = tk.StringVar(self, 'Video AI')
        self.key = tk.StringVar(self, parent_key or os.environ.get('GEMINI_API_KEY', ''))
        self.model = tk.StringVar(self, VIDEO_MODEL)
        self.ratio = tk.StringVar(self, '9:16')
        self.quality = tk.StringVar(self, '720p')
        self.seconds = tk.StringVar(self, '6')
        self.reference = tk.StringVar(self)
        self.output = tk.StringVar(self, parent_output)
        self.preset_name = tk.StringVar(self)
        self.parallel = tk.StringVar(self, '1')
        self.detail = tk.StringVar(self, 'Các mục đã xuất dùng nút Mở tệp để xem kết quả.')
        self.notice = tk.StringVar(self, 'Prompt và ảnh tham chiếu được gửi tới Gemini khi chạy. API có thể tính phí.')
        self._build()
        self._change_kind()
        self._refresh_presets()
        self._refresh()
        self.after(500, self._poll)

    @property
    def running(self):
        return self.worker is not None and self.worker.is_alive()

    def _build(self):
        shell = ttk.Frame(self, padding=16)
        shell.pack(fill='both', expand=True)
        ttk.Label(shell, text='Tạo nội dung AI', style='Title.TLabel').pack(anchor='w', pady=(0, 8))
        form = ttk.Frame(shell)
        form.pack(fill='x')
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text='Tác vụ').grid(row=0, column=0, sticky='w', padx=(0, 12))
        modes = ttk.Frame(form)
        modes.grid(row=0, column=1, sticky='ew', pady=3)
        selector = ttk.Combobox(modes, textvariable=self.kind, values=list(KINDS), state='readonly', width=11)
        selector.pack(side='left')
        selector.bind('<<ComboboxSelected>>', self._change_kind)
        ttk.Label(modes, text='Model').pack(side='left', padx=(12, 5))
        ttk.Entry(modes, textvariable=self.model, width=26).pack(side='left')
        ttk.Label(modes, text='Tỉ lệ').pack(side='left', padx=(12, 5))
        self.ratio_box = ttk.Combobox(modes, textvariable=self.ratio, state='readonly', width=6)
        self.ratio_box.pack(side='left')
        self.quality_box = ttk.Combobox(modes, textvariable=self.quality, state='readonly', width=7)
        self.quality_box.pack(side='left', padx=5)
        self.duration = ttk.Frame(modes)
        self.duration.pack(side='left', padx=(6, 0))
        ttk.Spinbox(self.duration, from_=3, to=15, textvariable=self.seconds, width=4).pack(side='left')
        ttk.Label(self.duration, text='giây').pack(side='left', padx=3)

        ttk.Label(form, text='Gemini API key').grid(row=1, column=0, sticky='w')
        ttk.Entry(form, textvariable=self.key, show='•').grid(row=1, column=1, sticky='ew', pady=3)
        self._path_row(form, 2, 'Ảnh tham chiếu', self.reference, self._pick_reference, clear=True)
        self._path_row(form, 3, 'Thư mục xuất', self.output, self._pick_output)

        preset_row = ttk.Frame(form)
        preset_row.grid(row=4, column=1, sticky='ew', pady=3)
        ttk.Label(form, text='Preset prompt').grid(row=4, column=0, sticky='w')
        self.preset_box = ttk.Combobox(preset_row, textvariable=self.preset_name, width=23, state='readonly')
        self.preset_box.pack(side='left')
        ttk.Button(preset_row, text='Dùng preset', command=self._load_preset).pack(side='left', padx=4)
        ttk.Button(preset_row, text='Lưu preset…', command=self._save_preset).pack(side='left', padx=4)
        ttk.Button(preset_row, text='Xóa preset', command=self._delete_preset).pack(side='left', padx=4)

        prompts = ttk.Frame(shell)
        prompts.pack(fill='x', pady=(8, 3))
        prompts.columnconfigure(0, weight=3)
        prompts.columnconfigure(1, weight=2)
        ttk.Label(prompts, text='Prompt').grid(row=0, column=0, sticky='w')
        ttk.Label(prompts, text='Biến thể · mỗi dòng một job').grid(row=0, column=1, sticky='w', padx=(8, 0))
        self.prompt = tk.Text(prompts, height=4, width=1, wrap='word', undo=True, font=('Segoe UI', 10))
        self.prompt.grid(row=1, column=0, sticky='ew')
        self.variants = tk.Text(prompts, height=4, width=1, wrap='word', undo=True, font=('Segoe UI', 10))
        self.variants.grid(row=1, column=1, sticky='ew', padx=(8, 0))
        ttk.Label(prompts, text='Dùng {bien_the} trong prompt để thay bằng từng dòng.', style='Hint.TLabel').grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(3, 0),
        )

        actions = ttk.Frame(shell)
        actions.pack(fill='x', pady=(3, 8))
        ttk.Button(actions, text='Thêm vào hàng đợi', command=self._add).pack(side='left')
        self.run_button = ttk.Button(actions, text='Chạy hàng đợi', style='Accent.TButton', command=self._run)
        self.run_button.pack(side='left', padx=6)
        self.pause_button = ttk.Button(actions, text='Tạm dừng', command=self._pause, state='disabled')
        self.pause_button.pack(side='left')
        ttk.Spinbox(actions, from_=1, to=MAX_WORKERS, textvariable=self.parallel, width=4).pack(side='right')
        ttk.Label(actions, text='Job song song  ').pack(side='right')

        listing = ttk.Frame(shell)
        listing.pack(fill='both', expand=True)
        self.table = ttk.Treeview(listing, columns=('kind', 'state', 'prompt'), show='headings', height=6)
        for column, label, width, stretch in (
            ('kind', 'Loại', 75, False), ('state', 'Trạng thái', 145, False), ('prompt', 'Prompt', 630, True),
        ):
            self.table.heading(column, text=label)
            self.table.column(column, width=width, stretch=stretch)
        self.table.pack(side='left', fill='both', expand=True)
        scrollbar = ttk.Scrollbar(listing, orient='vertical', command=self.table.yview)
        scrollbar.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.bind('<<TreeviewSelect>>', self._show_detail)
        self.table.bind('<Double-1>', self._open_result)

        job_actions = ttk.Frame(shell)
        job_actions.pack(fill='x', pady=(6, 0))
        ttk.Button(job_actions, text='Mở tệp', command=self._open_result).pack(side='left')
        self.retry_button = ttk.Button(job_actions, text='Thử lại mục lỗi', command=self._retry)
        self.retry_button.pack(side='left', padx=5)
        self.remove_button = ttk.Button(job_actions, text='Xóa khỏi danh sách', command=self._remove)
        self.remove_button.pack(side='left')
        ttk.Label(shell, textvariable=self.detail, wraplength=810, style='Hint.TLabel').pack(anchor='w', pady=(4, 0))
        ttk.Label(shell, textvariable=self.notice, wraplength=810, style='Hint.TLabel').pack(anchor='w', pady=(4, 0))

    def _path_row(self, parent, index, label, variable, pick, clear=False):
        ttk.Label(parent, text=label).grid(row=index, column=0, sticky='w')
        row = ttk.Frame(parent)
        row.grid(row=index, column=1, sticky='ew', pady=3)
        ttk.Entry(row, textvariable=variable).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='Chọn…', command=pick).pack(side='left', padx=(6, 0))
        if clear:
            ttk.Button(row, text='Bỏ ảnh', command=lambda: variable.set('')).pack(side='left', padx=(6, 0))

    def _change_kind(self, _event=None):
        kind = KINDS[self.kind.get()]
        self.model.set(DEFAULT_MODELS[kind])
        self.ratio_box.configure(values=RATIOS[kind])
        self.ratio.set(RATIOS[kind][0])
        self.quality_box.configure(values=QUALITIES[kind])
        self.quality.set(QUALITIES[kind][0])
        if kind == 'video':
            self.duration.pack(side='left', padx=(6, 0))
        else:
            self.duration.pack_forget()

    def _pick_reference(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[('Ảnh', '*.png *.jpg *.jpeg *.webp')])
        if path:
            self.reference.set(path)

    def _pick_output(self):
        path = filedialog.askdirectory(parent=self, initialdir=self.output.get())
        if path:
            self.output.set(path)

    def _generation_options(self):
        kind = KINDS[self.kind.get()]
        model = self.model.get().strip()
        if not MODEL_ID.fullmatch(model):
            raise ValueError('Tên model Gemini không hợp lệ.')
        seconds = 0
        if kind == 'video':
            try:
                seconds = int(self.seconds.get())
            except ValueError:
                pass
            if not 3 <= seconds <= 15:
                raise ValueError('Video cần thời lượng nguyên từ 3 đến 15 giây.')
        return {
            'kind': kind, 'model': model, 'ratio': self.ratio.get(), 'quality': self.quality.get(),
            'seconds': seconds, 'prompt': self.prompt.get('1.0', 'end-1c').strip(),
        }

    def _add(self):
        try:
            values = self._generation_options()
            prompts = expand_prompts(values['prompt'], self.variants.get('1.0', 'end-1c'))
            if any(len(prompt) > 8000 for prompt in prompts):
                raise ValueError('Mỗi prompt sau khi thêm biến thể cần tối đa 8.000 ký tự.')
            if not self.output.get().strip():
                raise ValueError('Chọn thư mục xuất trước khi thêm job.')
            output = str(Path(self.output.get().strip()).expanduser().resolve())
            reference = self.reference.get().strip()
            if reference:
                source = Path(reference).expanduser().resolve()
                if not source.is_file():
                    raise ValueError('Không tìm thấy ảnh tham chiếu.')
                reference = str(source)
            self.database.add([dict(values, prompt=prompt, reference=reference, output=output) for prompt in prompts])
            self._refresh()
            self.notice.set(f'Đã thêm {len(prompts)} job. Bấm Chạy hàng đợi để gửi tới Gemini.')
        except (sqlite3.Error, OSError, ValueError) as exc:
            self._error(exc)

    def _refresh_presets(self):
        self.presets = self.database.presets()
        self.preset_box.configure(values=list(self.presets))
        if self.preset_name.get() not in self.presets:
            self.preset_name.set('')

    def _save_preset(self):
        try:
            spec = self._generation_options()
            if not spec['prompt'] or len(spec['prompt']) > 8000:
                raise ValueError('Preset cần prompt từ 1 đến 8.000 ký tự.')
            name = simpledialog.askstring('Lưu preset', 'Nhập tên preset', parent=self)
            if not name or not name.strip():
                return
            name = name.strip()
            if len(name) > 100:
                raise ValueError('Tên preset cần tối đa 100 ký tự.')
            if name in self.presets and not messagebox.askyesno('Lưu preset', f'Ghi đè preset “{name}”?', parent=self):
                return
            self.database.save_preset(name, spec)
            self._refresh_presets()
            self.preset_name.set(name)
        except (sqlite3.Error, ValueError) as exc:
            self._error(exc)

    def _load_preset(self):
        spec = self.presets.get(self.preset_name.get())
        if not spec:
            return
        self.kind.set(next(label for label, kind in KINDS.items() if kind == spec['kind']))
        self._change_kind()
        self.model.set(spec['model'])
        self.ratio.set(spec['ratio'])
        self.quality.set(spec['quality'])
        self.seconds.set(str(spec['seconds'] or 6))
        self.prompt.delete('1.0', 'end')
        self.prompt.insert('1.0', spec['prompt'])

    def _delete_preset(self):
        name = self.preset_name.get()
        if not name:
            return
        try:
            self.database.delete_preset(name)
            self._refresh_presets()
        except sqlite3.Error as exc:
            self._error(exc)

    def _refresh(self):
        rows = self.database.jobs()
        if rows == self.snapshot and self.running == getattr(self, 'was_running', None):
            return
        self.snapshot = rows
        self.was_running = self.running
        self.jobs = {row['id']: row for row in rows}
        old = self.table.get_children()
        for item in old:
            if item not in self.jobs:
                self.table.delete(item)
        for row in rows:
            job_id, spec, state = row['id'], row['spec'], row['state']
            if state == 'submitting' and not self.running:
                state = 'unknown'
            values = ('Video' if spec['kind'] == 'video' else 'Ảnh', STATUS[state], ' '.join(spec['prompt'].split())[:180])
            if self.table.exists(job_id):
                self.table.item(job_id, values=values)
            else:
                self.table.insert('', 'end', iid=job_id, values=values)
        self._show_detail()

    def _show_detail(self, _event=None):
        selected = self.table.selection()
        if not selected:
            self.detail.set('Chọn một job để xem trạng thái và tệp đầu ra.')
            return
        job = self.jobs.get(selected[0])
        if job is None:
            return
        state = job['state']
        if state in ('unknown', 'submitting') and not self.running:
            self.detail.set('Chưa xác nhận Gemini đã nhận job. Kiểm tra lịch sử API trước khi tạo lại.')
        else:
            detail = job['detail'] or 'Đang chờ chạy hàng đợi.'
            self.detail.set(detail)

    def _run(self):
        if self.running or self.closing:
            return
        key = self.key.get().strip()
        if not key:
            self._error('Nhập Gemini API key trước khi chạy.')
            return
        if not any(job['state'] in ('queued', 'pending') for job in self.jobs.values()):
            self._error('Hàng đợi chưa có công việc chờ xử lý.')
            return
        try:
            parallel = int(self.parallel.get())
        except ValueError:
            parallel = 0
        if not 1 <= parallel <= MAX_WORKERS:
            self._error(f'Chọn 1 đến {MAX_WORKERS} job song song.')
            return
        self.cancel.clear()
        self.run_button.configure(state='disabled')
        self.pause_button.configure(state='normal')
        self.retry_button.configure(state='disabled')
        self.remove_button.configure(state='disabled')
        self.notice.set('Đang chạy hàng đợi. Chọn một job để xem chi tiết.')

        def work():
            try:
                self.database.run(key, self.cancel, parallel)
            except Exception as exc:
                self.errors.put(str(exc))

        self.worker = threading.Thread(target=work, name='creator-queue', daemon=True)
        self.worker.start()

    def _pause(self):
        self.cancel.set()
        self.pause_button.configure(state='disabled')
        self.notice.set('Đang dừng lấy kết quả. Gemini có thể tiếp tục các job đã gửi.')

    def _poll(self):
        if self.worker is not None and not self.running:
            self.worker = None
            self.run_button.configure(state='normal')
            self.pause_button.configure(state='disabled')
            self.retry_button.configure(state='normal')
            self.remove_button.configure(state='normal')
            self.notice.set('Lượt xử lý đã dừng. Chạy hàng đợi để lấy tiếp kết quả hoặc gửi các job đang chờ.')
        if self.closing and not self.running:
            self.destroy()
            return
        try:
            self.notice.set(self.errors.get_nowait())
        except queue.Empty:
            pass
        try:
            self._refresh()
        except sqlite3.Error:
            self.notice.set('Chưa đọc được hàng đợi. Ứng dụng sẽ thử lại.')
        self.after(500, self._poll)

    def _retry(self):
        try:
            self.database.retry(self.table.selection())
            self._refresh()
        except sqlite3.Error as exc:
            self._error(exc)

    def _remove(self):
        ids = self.table.selection()
        if not ids:
            return
        if not messagebox.askyesno('Xóa khỏi danh sách', 'Xóa các mục đã chọn khỏi lịch sử? Tệp đã xuất và tác vụ trên Gemini vẫn được giữ.', parent=self):
            return
        try:
            self.database.remove(ids)
            self._refresh()
        except sqlite3.Error as exc:
            self._error(exc)

    def _open_result(self, _event=None):
        selected = self.table.selection()
        if not selected:
            return
        job = self.jobs[selected[0]]
        if job['state'] != 'done':
            self.notice.set('Chọn một job đã hoàn tất để mở tệp.')
            return
        try:
            os.startfile(job['detail'])
        except OSError:
            self._error('Không mở được tệp. Kiểm tra thư mục xuất hoặc ứng dụng phát trên Windows.')

    def _error(self, exc):
        messagebox.showerror('Tạo nội dung AI', str(exc), parent=self)

    def close(self):
        if self.running:
            self.closing = True
            self._pause()
        else:
            self.destroy()
