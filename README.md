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
- Preset riêng từng video; tối đa hai dòng và cỡ chữ theo khung hình.
- Xem trước bằng cùng bộ dựng ASS với xuất MP4. AI đề xuất preset/cỡ chữ từ ba ảnh thu nhỏ khi bạn chủ động bấm nút.
- API OpenAI, Google Gemini, Meta Muse; key riêng từng dịch vụ chỉ giữ trong phiên.

Chọn **Whisper local — không gọi API** để nhận giọng nói không cần key/credits. Chế độ API gửi âm thanh tới dịch vụ đang chọn và có thể tính phí. **AI đề xuất bố cục** là một yêu cầu API riêng, kể cả khi nhận giọng nói bằng local. Không đưa key vào Git hoặc issue. Tool không dùng đăng nhập web hay gói chat để thay cho API.

Phụ đề có mốc theo cụm tiếng nói; khi chia cụm dài, mốc câu nhỏ được ước lượng theo độ dài chữ. Cần nghe và rà lại. Chưa có AI tạo ảnh/video, ONNX tách vocal, xóa watermark, ghép nhiều clip hoặc tự lưu toàn bộ hàng đợi. API thật chưa được kiểm thử trong CI. EXE chưa có chữ ký số.

## Tạo phụ đề đẹp hơn

1. Thêm video, chọn **Tạo phụ đề SRT**. Chọn Whisper local hoặc dịch vụ API ở tab **Phụ đề & API**.
2. Chọn video trong hàng đợi, chọn preset rồi **Áp dụng mục chọn**. `Tự động` chọn theo tỉ lệ khung hình, không phân tích khuôn mặt.
3. Để rà trước khi gắn chữ, bỏ chọn gắn vào MP4 và tạo SRT trước. Chọn SRT vừa tạo ở tab **Xuất & âm thanh**, chọn video rồi **Xem trước phụ đề**.
4. Muốn AI xem bố cục: chọn dịch vụ/key và model bố cục, bấm **AI đề xuất bố cục…**. Tool gửi ba ảnh JPEG thu nhỏ tại 15%, 50%, 85% đoạn cắt. Chỉ preset và cỡ chữ được áp dụng; hãy xem trước lại.
5. Chọn **Xuất video MP4**, giữ SRT đã chọn, chọn video rồi **Đưa về hàng chờ**, **Chạy hàng đợi**. File nguồn được giữ nguyên; kết quả có tên riêng.

AI tư vấn từ mẫu ảnh, chưa theo dõi mặt/vật thể toàn video, chưa sửa chính tả/dịch nội dung hoặc căn từng từ. Chữ đã có sẵn trong video nguồn vẫn hiện; thêm phụ đề mới không sửa được lớp chữ cũ.

| Dịch vụ | Model nhận giọng nói mặc định | Model bố cục mặc định | Tạo key / tài liệu |
|---|---|---|---|
| OpenAI / ChatGPT | `gpt-transcribe` | `gpt-5-mini` | [OpenAI API](https://platform.openai.com/api-keys) |
| Google Gemini | `gemini-3.8-flash` | `gemini-3.8-flash` | [Google AI Studio](https://aistudio.google.com/) |
| Meta Muse | `muse-voice-transcribe-1.0` | `muse-spark-1.3` | [Meta Model API](https://dev.meta.ai/docs/overview) |

Tên model có thể chỉnh theo quyền tài khoản. Hạn mức, vùng hỗ trợ và giá phụ thuộc nhà cung cấp. Meta nhận WAV mono PCM16; hai dịch vụ còn lại nhận MP3. Key không nằm trong preset, checkpoint hoặc Git. Checkpoint phân biệt dịch vụ để tránh dùng nhầm transcript. Tài liệu: [Meta Speech](https://dev.meta.ai/docs/speech-to-text), [Meta Responses](https://dev.meta.ai/docs/protocols/responses), [Gemini](https://aistudio.google.com/docs/audio).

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
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/build_windows.py
```

Build chạy toàn bộ kiểm thử, đóng gói bằng PyInstaller, tạo manifest/hash, giải nén lại vào đường dẫn có dấu, chạy EXE smoke test và chạy lại kiểm thử từ source đã giao. ZIP và SHA-256 được ghi vào `dist/`. Fixture âm thanh là giọng nói tổng hợp; không chứa media người dùng. Test API dùng phản hồi giả lập, không cần key và không phát sinh phí API.

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Giao diện, hàng đợi, editor SRT |
| `engine.py` | Kiểm tra nguồn, FFmpeg, gọi API, xuất file |
| `captions.py` | VAD, Whisper, khớp văn bản và checkpoint |
| `subtitle_layout.py` | Chia câu, preset, ASS theo kích thước video |
| `ai_providers.py` | Adapter API chính thức và kiểm tra đề xuất bố cục |
| `version.py` | Phiên bản dùng chung cho giao diện và metadata EXE |
| `scripts/` | Tải phụ thuộc và build/phát hành |
| `tests/` | Kiểm thử hồi quy và fixture tổng hợp |
| `dependencies.lock.json` | Nguồn tải và checksum của binary/model |

## Quy trình cải tiến

Làm thay đổi trên branch, chạy kiểm thử, rồi merge về `main`. Push/PR tự chạy Windows CI và lưu artifact. Để phát hành: cập nhật `version.py`, commit, rồi push tag trùng phiên bản, ví dụ `v0.2.0`. Chỉ sau khi build và kiểm tra thành công, workflow mới đăng ZIP lên Releases. Không tạo thêm bản sao source cho mỗi lần sửa.

Không commit API key, `.env`, media cá nhân, checkpoint, output hoặc binary/model lớn. Lưu preset cá nhân trong `presets/`, media ngoài repo. Giấy phép phụ thuộc ở `licenses/` và [THIRD-PARTY.md](THIRD-PARTY.md); repo chưa chọn giấy phép phân phối riêng cho mã ứng dụng.
