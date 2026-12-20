"""Automate review analysis and rendering without opening the desktop app."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import threading

from engine import Cancelled
from review_ai import DEFAULT_ANALYSIS_MODEL, DEFAULT_TTS_MODEL, DEFAULT_VOICE, propose_reviews
from review_project import export_review, load_project


def arguments():
    parser = argparse.ArgumentParser(description='Phân tích cảnh và dựng review phim.')
    commands = parser.add_subparsers(dest='action', required=True)
    analyze = commands.add_parser('analyze', help='In danh sách đề xuất JSON ra stdout.')
    analyze.add_argument('movie', type=Path)
    analyze.add_argument('--start', type=float, default=0)
    analyze.add_argument('--end', type=float)
    analyze.add_argument('--seconds', type=int, default=60)
    analyze.add_argument('--model', default=DEFAULT_ANALYSIS_MODEL)
    analyze.add_argument('--transcript', type=Path, help='Transcript UTF-8 tùy chọn.')
    render = commands.add_parser('render', help='Xuất MP4 và SRT từ dự án đã lưu.')
    render.add_argument('project', type=Path)
    render.add_argument('output', type=Path)
    render.add_argument('--model', default=DEFAULT_TTS_MODEL)
    render.add_argument('--voice', default=DEFAULT_VOICE)
    return parser.parse_args()


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure') and not stream.isatty():
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    args = arguments()
    cancel = threading.Event()
    signal.signal(signal.SIGINT, lambda _signum, _frame: cancel.set())
    key = os.getenv('GEMINI_API_KEY', '')
    try:
        if args.action == 'analyze':
            transcript = args.transcript.read_text(encoding='utf-8-sig') if args.transcript else ''
            proposals = propose_reviews(args.movie, args.start, args.end, args.seconds, key, cancel,
                                        lambda _value: None, model=args.model, transcript=transcript)
            print(json.dumps(proposals, indent=2, ensure_ascii=False))
        else:
            project = load_project(args.project)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            output = export_review(project, args.output, key, cancel, lambda _value: None,
                                   lambda text: print(text, file=sys.stderr), model=args.model, voice=args.voice)
            print(output)
    except Cancelled:
        return 130
    except (OSError, RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
