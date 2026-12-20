"""Persistent Gemini creator jobs. The queue never stores an API key."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
from subprocess import TimeoutExpired
import tempfile
import time
import uuid

import creator_api as api
from engine import Cancelled, check_cancel, probe


MAX_BATCH = 25
MAX_WORKERS = 2
POLL_SECONDS = 5
WAIT_SECONDS = 15 * 60
_POST_REJECTED = {400, 401, 403, 404, 422, 429}
_IN_PROGRESS = {'in_progress', 'queued', 'pending'}


def creator_database():
    folder = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / '.local' / 'share'))
    return folder / 'VideoStudio' / 'creator.sqlite3'


def expand_prompts(prompt, variants=''):
    prompt = prompt.strip()
    if not prompt:
        raise ValueError('Nhập prompt trước khi thêm công việc.')
    lines = [line.strip() for line in variants.splitlines() if line.strip()]
    if len(lines) > MAX_BATCH:
        raise ValueError(f'Mỗi lần thêm tối đa {MAX_BATCH} biến thể.')
    token = '{bien_the}'
    if not lines and token in prompt:
        raise ValueError('Prompt có {bien_the}. Nhập ít nhất một dòng ở ô Biến thể.')
    if not lines:
        return [prompt]
    if token in prompt:
        return [prompt.replace(token, line) for line in lines]
    return [f'{prompt}\n{line}' for line in lines]


def _safe_output(spec, job_id, suffix):
    prompt = spec['prompt'].splitlines()[0]
    slug = re.sub(r'[^\w-]+', '-', prompt, flags=re.UNICODE).strip('-_')[:45]
    return Path(spec['output']) / f"{spec['kind']}-{slug or 'creator'}-{job_id}{suffix}"


def _prepare_output(spec):
    folder = Path(spec['output'])
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=folder):
        pass


def _save_asset(spec, job_id, payload, suffix):
    destination = _safe_output(spec, job_id, suffix)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix='.partial', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        if suffix == '.mp4':
            # An ISO base media file can contain just audio and an album cover.
            streams = probe(temporary)['streams']
            if not any(s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')
                       for s in streams):
                raise RuntimeError('Tệp Gemini trả về không có track video.')
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


class CreatorQueue:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else creator_database()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection, connection:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, spec TEXT NOT NULL, state TEXT NOT NULL,
                    remote_id TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS presets (name TEXT PRIMARY KEY, spec TEXT NOT NULL);
            ''')

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def jobs(self):
        with closing(self.connect()) as connection:
            rows = connection.execute('SELECT * FROM jobs ORDER BY rowid').fetchall()
        jobs = [dict(row) for row in rows]
        for job in jobs:
            job['spec'] = json.loads(job['spec'])
        return jobs

    def _job(self, job_id):
        with closing(self.connect()) as connection:
            row = connection.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            return None
        job = dict(row)
        job['spec'] = json.loads(job['spec'])
        return job

    def add(self, specs):
        items = [(uuid.uuid4().hex, json.dumps(spec, ensure_ascii=False), 'queued') for spec in specs]
        with closing(self.connect()) as connection, connection:
            connection.executemany('INSERT INTO jobs(id, spec, state) VALUES (?, ?, ?)', items)
        return [item[0] for item in items]

    def _update(self, job_id, before, state, detail='', remote_id=None):
        with closing(self.connect()) as connection, connection:
            cursor = connection.execute('''
                UPDATE jobs SET state=?, detail=?, remote_id=COALESCE(?, remote_id)
                WHERE id=? AND state=?
            ''', (state, detail, remote_id, job_id, before))
            return cursor.rowcount == 1

    def remove(self, job_ids):
        with closing(self.connect()) as connection, connection:
            connection.executemany('DELETE FROM jobs WHERE id=?', [(job_id,) for job_id in job_ids])

    def retry(self, job_ids):
        with closing(self.connect()) as connection, connection:
            connection.executemany('''
                UPDATE jobs SET state='queued', detail='', remote_id='' WHERE id=? AND state='failed'
            ''', [(job_id,) for job_id in job_ids])

    def presets(self):
        with closing(self.connect()) as connection:
            rows = connection.execute('SELECT name, spec FROM presets ORDER BY name COLLATE NOCASE').fetchall()
        return {row['name']: json.loads(row['spec']) for row in rows}

    def save_preset(self, name, spec):
        with closing(self.connect()) as connection, connection:
            connection.execute('INSERT OR REPLACE INTO presets VALUES (?, ?)', (name, json.dumps(spec, ensure_ascii=False)))

    def delete_preset(self, name):
        with closing(self.connect()) as connection, connection:
            connection.execute('DELETE FROM presets WHERE name=?', (name,))

    def run(self, key, cancel, parallel=1):
        if parallel not in range(1, MAX_WORKERS + 1):
            raise ValueError(f'Chọn 1 đến {MAX_WORKERS} công việc song song.')
        if not key.strip():
            raise ValueError('Nhập Gemini API key.')
        with closing(self.connect()) as connection:
            rows = connection.execute('''
                SELECT id FROM jobs WHERE state IN ('pending', 'queued')
                ORDER BY state, rowid
            ''').fetchall()
        with ThreadPoolExecutor(max_workers=parallel) as workers:
            list(workers.map(lambda row: self._run_job(row['id'], key, cancel), rows))

    def _run_job(self, job_id, key, cancel):
        if cancel.is_set():
            return
        job = self._job(job_id)
        if job is None:
            return
        if job['state'] == 'queued':
            interaction = self._submit(job, key, cancel)
            if interaction is None:
                return
            job['remote_id'] = interaction.get('id') or ''
        elif job['state'] == 'pending':
            interaction = None
        else:
            return
        try:
            self._wait(job, key, cancel, interaction)
        except Cancelled:
            self._update(job_id, 'pending', 'pending', 'Đã tạm dừng lấy kết quả. Gemini có thể vẫn xử lý.')
        except api.HttpError as exc:
            # Expired or invalid IDs cannot be resumed. Keep the ID for transient
            # errors and credential changes so we never silently resubmit a paid job.
            state = 'failed' if exc.status in (400, 404, 410, 422) else 'pending'
            self._update(job_id, 'pending', state, str(exc))
        except api.UnclearResponse as exc:
            self._update(job_id, 'pending', 'pending', str(exc))
        except TimeoutExpired:
            self._update(job_id, 'pending', 'pending', 'Kiểm tra video quá thời gian. Chạy lại để lấy kết quả.')
        except OSError:
            self._update(job_id, 'pending', 'pending', 'Không ghi được tệp đầu ra. Kiểm tra thư mục và dung lượng.')
        except (RuntimeError, TypeError, ValueError, AttributeError) as exc:
            detail = str(exc) if type(exc) is RuntimeError else 'Gemini trả cấu trúc kết quả không hợp lệ.'
            self._update(job_id, 'pending', 'failed', detail)

    def _submit(self, job, key, cancel):
        job_id, spec = job['id'], job['spec']
        try:
            body = api.generation_body(spec)
            _prepare_output(spec)
            check_cancel(cancel)
        except Cancelled:
            return None
        except (OSError, ValueError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) else 'Không đọc được ảnh tham chiếu hoặc ghi vào thư mục xuất.'
            self._update(job_id, 'queued', 'failed', detail)
            return None
        if not self._update(job_id, 'queued', 'submitting', 'Đang gửi prompt đến Gemini…'):
            return None
        try:
            interaction = api.submit(body, key, cancel)
        except Cancelled:
            self._update(job_id, 'submitting', 'queued')
            return None
        except api.HttpError as exc:
            state = 'failed' if exc.status in _POST_REJECTED else 'unknown'
            self._update(job_id, 'submitting', state, str(exc))
            return None
        except api.UnclearResponse as exc:
            self._update(job_id, 'submitting', 'unknown', str(exc))
            return None
        remote_id = interaction.get('id')
        if not isinstance(remote_id, str) or not api.REMOTE_ID.fullmatch(remote_id):
            self._update(job_id, 'submitting', 'unknown', 'Gemini chưa xác nhận ID. Yêu cầu sẽ không tự gửi lại.')
            return None
        self._update(job_id, 'submitting', 'pending', 'Đã lưu ID Gemini. Đang chờ kết quả.', remote_id)
        return interaction

    def _wait(self, job, key, cancel, interaction):
        job_id, remote_id = job['id'], job['remote_id']
        expires = time.monotonic() + WAIT_SECONDS
        while True:
            if interaction is None:
                check_cancel(cancel)
                interaction = api.fetch(remote_id, key, cancel)
            status = interaction.get('status')
            if status == 'completed':
                data, suffix = api.decode_asset(interaction, job['spec']['kind'])
                output = _save_asset(job['spec'], job_id, data, suffix)
                self._update(job_id, 'pending', 'done', str(output))
                return
            if status in ('failed', 'cancelled', 'requires_action', 'incomplete'):
                self._update(job_id, 'pending', 'failed', api.failure_message(interaction))
                return
            if status not in _IN_PROGRESS:
                raise api.UnclearResponse('Gemini trả trạng thái chưa nhận dạng. ID đã được lưu.')
            if time.monotonic() >= expires:
                self._update(job_id, 'pending', 'pending', 'Gemini vẫn xử lý. Chạy hàng đợi để lấy tiếp kết quả.')
                return
            if cancel.wait(POLL_SECONDS):
                raise Cancelled()
            interaction = None
