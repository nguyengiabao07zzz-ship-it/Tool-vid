"""Gemini Interactions API for generating creator assets."""

import base64
import binascii
import http.client
import json
from pathlib import Path
import re
import urllib.error
import urllib.request

from engine import check_cancel


VIDEO_MODEL = 'gemini-omni-1.2-flash'
IMAGE_MODEL = 'gemini-nano-banana-3'
INTERACTIONS = 'https://generativelanguage.googleapis.com/v1beta/interactions'
MAX_RESPONSE = 128 * 1024 * 1024
MAX_REFERENCE = 8 * 1024 * 1024
REFERENCE_TYPES = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}
REMOTE_ID = re.compile(r'[A-Za-z0-9_-]{1,200}\Z')
MODEL_ID = re.compile(r'[A-Za-z0-9._-]{1,120}\Z')


class HttpError(RuntimeError):
    def __init__(self, status):
        self.status = status
        messages = {
            400: 'Gemini từ chối cấu hình hoặc đầu vào.',
            401: 'API key Gemini không hợp lệ.',
            403: 'API key chưa có quyền dùng tác vụ hoặc model.',
            404: 'Gemini không tìm thấy model hoặc job đã hết hạn.',
            429: 'Gemini đã chạm giới hạn tốc độ hoặc hạn mức.',
        }
        super().__init__(messages.get(status, f'Gemini trả HTTP {status}.'))


class UnclearResponse(RuntimeError):
    """The server may have accepted the request without returning an ID."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(key, cancel, *, body=None, remote_id=None):
    check_cancel(cancel)
    if not key.strip():
        raise ValueError('Nhập Gemini API key.')
    if remote_id is not None and not REMOTE_ID.fullmatch(remote_id):
        raise ValueError('ID công việc Gemini không hợp lệ.')
    endpoint = INTERACTIONS if remote_id is None else f'{INTERACTIONS}/{remote_id}'
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    request = urllib.request.Request(
        endpoint, data=data,
        headers={
            'x-goog-api-key': key.strip(),
            'Api-Revision': '2026-05-20',
            'Content-Type': 'application/json',
        },
    )
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            chunks = bytearray()
            while True:
                # A POST response may contain the only copy of its job ID.
                if body is None:
                    check_cancel(cancel)
                block = response.read(1024 * 1024)
                if not block:
                    break
                chunks.extend(block)
                if len(chunks) > MAX_RESPONSE:
                    raise UnclearResponse('Gemini trả dữ liệu vượt quá giới hạn tải của ứng dụng.')
        result = json.loads(chunks)
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        raise HttpError(status) from None
    except (OSError, ValueError, EOFError, http.client.HTTPException):
        raise UnclearResponse('Không đọc được phản hồi Gemini. Kiểm tra mạng và thử lại khi phù hợp.') from None
    if not isinstance(result, dict):
        raise UnclearResponse('Gemini trả phản hồi không hợp lệ.')
    return result


def _media_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'image/webp'
    if data[4:8] == b'ftyp':
        size = int.from_bytes(data[:4], 'big')
        # QuickTime, M4A and HEIF also have an ftyp box. Only accept MP4 brands.
        if 16 <= size <= len(data) and size % 4 == 0 and data[8:12] in {
            b'isom', b'iso2', b'iso3', b'iso4', b'iso5', b'iso6', b'iso7', b'iso8', b'iso9',
            b'mp41', b'mp42', b'avc1', b'M4V ', b'dash', b'cmfc', b'cmfs',
        }:
            return 'video/mp4'
    return None


def reference_content(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_REFERENCE + 1)
    if len(data) > MAX_REFERENCE:
        raise ValueError('Ảnh tham chiếu vượt 8 MiB.')
    mime_type = _media_type(data)
    if mime_type not in REFERENCE_TYPES:
        raise ValueError('Ảnh tham chiếu cần là PNG, JPEG hoặc WebP.')
    return {'type': 'image', 'mime_type': mime_type, 'data': base64.b64encode(data).decode('ascii')}


def generation_body(spec):
    kind = spec['kind']
    model = spec['model']
    prompt = spec['prompt'].strip()
    ratio = spec['ratio']
    quality = spec['quality']
    if not MODEL_ID.fullmatch(model):
        raise ValueError('Tên model Gemini không hợp lệ.')
    if not 1 <= len(prompt) <= 8000:
        raise ValueError('Prompt cần từ 1 đến 8.000 ký tự.')
    response_format = {'type': kind, 'aspect_ratio': ratio}
    if kind == 'video':
        seconds = spec['seconds']
        if ratio not in ('9:16', '16:9') or quality not in ('720p', '1080p') or not 3 <= seconds <= 15:
            raise ValueError('Video cần tỉ lệ 9:16 hoặc 16:9, dài 3 đến 15 giây và độ phân giải 720p hoặc 1080p.')
        response_format.update(resolution=quality, duration=f'{seconds}s')
    elif kind == 'image':
        if ratio not in ('1:1', '9:16', '16:9') or quality not in ('1K', '2K', '4K'):
            raise ValueError('Ảnh cần tỉ lệ 1:1, 9:16 hoặc 16:9 và kích thước 1K, 2K hoặc 4K.')
        response_format.update(image_size=quality)
    else:
        raise ValueError('Loại nội dung không hợp lệ.')
    content = [{'type': 'text', 'text': prompt}]
    if spec['reference']:
        content.insert(0, reference_content(spec['reference']))
    return {'model': model, 'input': content, 'background': True, 'store': True, 'response_format': response_format}


def submit(body, key, cancel):
    return _request(key, cancel, body=body)


def fetch(remote_id, key, cancel):
    return _request(key, cancel, remote_id=remote_id)


def decode_asset(interaction, kind):
    for step in reversed(interaction.get('steps', [])):
        if step.get('type') != 'model_output':
            continue
        for item in reversed(step.get('content', [])):
            payload = item.get('data')
            if item.get('type') != kind or not isinstance(payload, str):
                continue
            try:
                data = base64.b64decode(payload, validate=True)
            except (ValueError, binascii.Error):
                raise RuntimeError('Gemini trả nội dung mã hóa không hợp lệ.') from None
            actual_type = _media_type(data)
            formats = REFERENCE_TYPES if kind == 'image' else {'video/mp4': '.mp4'}
            if actual_type not in formats:
                raise RuntimeError('Nội dung Gemini trả về không đúng định dạng đã chọn.')
            return data, formats[actual_type]
    raise RuntimeError('Gemini không trả tệp đầu ra. Kiểm tra nội dung prompt và quyền model.')


def failure_message(interaction):
    # Do not expose provider messages: they can contain parts of the request.
    errors = interaction.get('errors') or []
    rate_limits = {'RESOURCE_EXHAUSTED', 'rate_limit_exceeded', 'quota_exceeded', 'too_many_requests'}
    if any(item.get('code') in rate_limits or item.get('status') in rate_limits for item in errors if isinstance(item, dict)):
        return 'Gemini đã chạm giới hạn tốc độ hoặc hạn mức.'
    if interaction.get('status') == 'cancelled':
        return 'Gemini báo tác vụ đã bị hủy.'
    return 'Gemini báo tác vụ thất bại. Kiểm tra quyền model, hạn mức hoặc nội dung prompt.'
