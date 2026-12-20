"""Bounded subtitle layout in the video's own coordinate system."""
import html
import math
import re
import textwrap

PRESETS = {'auto': 'Tự động theo video', 'clean': 'Gọn • viền mảnh',
           'boxed': 'Nền tối dễ đọc', 'shorts': 'Video dọc • gọn', 'top': 'Phía trên'}


def geometry(info):
    stream = next(s for s in info['streams'] if s.get('codec_type') == 'video')
    width, height = int(stream['width']), int(stream['height'])
    rotation = float(stream.get('tags', {}).get('rotate', 0))
    for side in stream.get('side_data_list', []):
        rotation = float(side.get('rotation', rotation))
    if round(rotation / 90) % 2:
        width, height = height, width
    return width + width % 2, height + height % 2


def style(width, height, preset='auto', font_size=22):
    if preset not in PRESETS:
        raise ValueError('Preset phụ đề không hợp lệ.')
    selected = ('shorts' if height > width else 'clean') if preset == 'auto' else preset
    # Old FontSize used the implicit ASS 384x288 canvas. Use actual video pixels.
    size = max(9, round(min(width, height) * min(30, max(14, font_size)) / 540))
    margin = max(8, round(width * .08))
    vertical = max(8, round(height * (.12 if height > width else .07)))
    return {'preset': selected, 'size': size, 'margin': margin, 'vertical': vertical,
            'alignment': 8 if selected == 'top' else 2,
            'border': 3 if selected == 'boxed' else 1,
            'outline': max(1, round(size * (.14 if selected == 'boxed' else .055))),
            'chars': max(12, min(52, int((width - 2 * margin) / (size * .65))))}


def plain(text):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]*>', '', text))).strip()


def reflow(cues, width, height, preset='auto', font_size=22, *, ticks=1000):
    """Preserve words and source cue boundaries; split long cues to two lines.

    Sub-cue timing is proportional to text length, not measured word alignment.
    """
    layout = style(width, height, preset, font_size)
    result = []
    for start, end, text in cues:
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError('Mốc phụ đề không hợp lệ.')
        words = plain(text)
        if not words:
            continue
        # Never force a short sentence into needless one-word lines.
        lines = textwrap.wrap(words, width=layout['chars'], break_long_words=True,
                              break_on_hyphens=False)
        blocks = ['\n'.join(lines[i:i + 2]) for i in range(0, len(lines), 2)]
        # SRT uses milliseconds, ASS centiseconds. Reserve one tick per block.
        # If there are too few ticks, keep all words together instead of losing text.
        first = round(start * ticks)
        last = max(first + 1, round(end * ticks))
        if len(blocks) > last - first:
            blocks = [words]
        total = sum(map(len, blocks))
        consumed = 0
        cursor = first
        for i, block in enumerate(blocks):
            consumed += len(block)
            remaining = len(blocks) - i - 1
            target = first + round((last - first) * consumed / total)
            stop = min(last - remaining, max(cursor + 1, target))
            result.append((cursor / ticks, stop / ticks, block))
            cursor = stop
    return result


def ass_time(seconds):
    value = max(0, round(seconds * 100))
    hours, value = divmod(value, 360000)
    minutes, value = divmod(value, 6000)
    secs, value = divmod(value, 100)
    return f'{hours}:{minutes:02}:{secs:02}.{value:02}'


def ass_text(text):
    # ASS override tags must never be interpreted from transcripts/SRT content.
    return text.replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', r'\N')


def render_ass(cues, width, height, preset='auto', font_size=22):
    s = style(width, height, preset, font_size)
    header = f'''[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{s['size']},&H00FFFFFF,&H00FFFFFF,&H40000000,&H70000000,0,0,0,0,100,100,0,0,{s['border']},{s['outline']},0,{s['alignment']},{s['margin']},{s['margin']},{s['vertical']},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    return header + '\n'.join(f'Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{ass_text(t)}'
                              for a, b, t in reflow(cues, width, height, preset, font_size, ticks=100)) + '\n'
