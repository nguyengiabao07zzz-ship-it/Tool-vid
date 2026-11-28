# Third-party components

The application code was written independently. No application code, prompt collection, browser profile, executable or library from the examined AutoMuse package is included.

| Component | Pinned source | License / notes |
|---|---|---|
| Python 3.12 / Tcl / Tk | Python installation used for the build | Python, Tcl and Tk texts in `licenses/` |
| FFmpeg / FFprobe 9.1 essentials | Gyan Windows build linked from ffmpeg.org | GPLv3; upstream LICENSE and README are packaged in `tools/` |
| Whisper.cpp 1.8.2 Windows x64 | Official ggml-org GitHub release | MIT, `licenses/Whisper.txt` |
| Whisper multilingual base model | ggerganov/whisper.cpp on Hugging Face | See upstream model; downloaded by hash |
| Silero VAD 5.1.2 | ggml-org/whisper-vad on Hugging Face | MIT, `licenses/Silero-VAD.txt` |
| PyInstaller 6.22.3 | PyPI | GPL with bootloader exception; build dependency |

Exact download URLs and SHA-256 checksums are in `dependencies.lock.json`. The downloader verifies archives/models before installation and extracts only the selected members. Large dependencies are not committed to Git.

FFmpeg build/source details are preserved in its upstream README; the currently pinned build identifies FFmpeg source commit `74e4393595`. Dependencies retain their own licenses. Application releases are unsigned; checksums detect missing or changed files relative to a manifest and are not publisher signatures.
