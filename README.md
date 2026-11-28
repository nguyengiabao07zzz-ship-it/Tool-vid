# Video Studio Cá Nhân

Ứng dụng Windows để cắt video, xử lý âm thanh và tạo/gắn phụ đề. Source được duy trì trên một nhánh `main`; các bản tải về nằm trong **[Releases](https://github.com/nguyengiabao07zzz-ship-it/Tool-vid/releases)**.

## Dùng ứng dụng

1. Tải ZIP Windows ở Releases, không tải riêng EXE.
2. Giải nén toàn bộ vào thư mục mới, mở `Start.cmd`.
3. Thêm media, chọn tác vụ và thư mục xuất, bấm **Chạy hàng đợi**.

ZIP có sẵn runtime Python, FFmpeg/FFprobe, Whisper và model. Không cần cài Python để dùng EXE. Launcher kiểm tra đủ thành phần; có thể chạy `Validate-Package.ps1 -FullHash` để đối chiếu checksum.

## Chức năng hiện có

- Cắt và xuất MP4 H.264/AAC; đệm kích thước lẻ về số chẵn.
- Tách track âm thanh sang MP3/WAV, bỏ tiếng gốc, trộn hoặc thay nhạc nền; có limiter.
- Gắn SRT vào hình và mở editor sửa SRT.
- Tạo SRT bằng Whisper/Silero local, hoặc dùng văn bản từ API rồi khớp với vùng giọng nói local.
- Hàng đợi tuần tự, hủy, lưu thiết lập và checkpoint nhận giọng nói để tiếp tục sau lỗi.

Chọn **Whisper local — không gọi API** để dùng không cần key/credits. Chế độ API gửi âm thanh tới OpenAI và có thể tính phí; nhập key trực tiếp trong ứng dụng, không đưa vào Git hoặc issue. Key chỉ giữ trong phiên.

Phụ đề có mốc theo cụm tiếng nói, chưa phải căn chỉnh từng từ; cần nghe và rà lại. Chưa có AI tạo ảnh/video, ONNX tách vocal, xóa watermark, ghép nhiều clip hoặc tự lưu toàn bộ hàng đợi. API trả phí thật chưa được kiểm thử trong CI. EXE chưa có chữ ký số.

Xem [hướng dẫn chi tiết](docs/HUONG-DAN.txt) và [kiểm thử](docs/KIEM-THU.txt).

## Chạy source / phát triển

Windows x64, Python **3.12 đầy đủ Tcl/Tk** và Git:

```powershell
git clone https://github.com/nguyengiabao07zzz-ship-it/Tool-vid.git
cd Tool-vid
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe scripts/setup_dependencies.py
.\.venv\Scripts\python.exe app.py
```

Script tải phụ thuộc từ nguồn trong `dependencies.lock.json`, kiểm tra SHA-256 trước khi đặt vào `tools/`. Tệp tải được cache tại `.cache/`; cả hai thư mục đều bị Git bỏ qua. Không dùng binary từ bộ crack. Không tự thay checksum nếu tải về không khớp; cần kiểm tra nguồn khi cập nhật lockfile.

## Kiểm thử và build

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe tests/test_studio.py
.\.venv\Scripts\python.exe scripts/build_windows.py
```

Build chạy 17 kiểm thử, đóng gói bằng PyInstaller, tạo manifest/hash, giải nén lại vào đường dẫn có dấu, chạy EXE smoke test và chạy lại kiểm thử từ source đã giao. ZIP và SHA-256 được ghi vào `dist/`. Fixture âm thanh trong tests là giọng nói tổng hợp cho kiểm thử; không chứa media người dùng. Test API dùng phản hồi giả lập, không cần key và không phát sinh phí API.

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Giao diện, hàng đợi, editor SRT |
| `engine.py` | Kiểm tra nguồn, FFmpeg, gọi API, xuất file |
| `captions.py` | VAD, Whisper, khớp văn bản và checkpoint |
| `version.py` | Phiên bản dùng chung cho giao diện và metadata EXE |
| `scripts/` | Tải phụ thuộc và build/phát hành |
| `tests/` | Kiểm thử hồi quy và fixture tổng hợp |
| `dependencies.lock.json` | Nguồn tải và checksum của binary/model |

## Quy trình cải tiến

Làm thay đổi trên branch, chạy kiểm thử, rồi merge về `main`. Push/PR tự chạy Windows CI và lưu artifact. Để phát hành: cập nhật `version.py`, commit, rồi push tag trùng phiên bản, ví dụ `v0.2.0`. Chỉ sau khi build và kiểm tra thành công, workflow mới đăng ZIP lên Releases. Không tạo thêm bản sao source cho mỗi lần sửa.

Không commit API key, `.env`, media cá nhân, checkpoint, output hoặc binary/model lớn. Lưu preset cá nhân trong `presets/`, media ngoài repo. Giấy phép phụ thuộc ở `licenses/` và [THIRD-PARTY.md](THIRD-PARTY.md); repo chưa chọn giấy phép phân phối riêng cho mã ứng dụng.
