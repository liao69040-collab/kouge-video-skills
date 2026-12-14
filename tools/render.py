#!/usr/bin/env python3
"""Render a full-frame portrait cut and two independently composed covers."""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

W, H = 1080, 1920
IVORY, GOLD, ICE = "#fffdf5", "#fff2a9", "#b8e7ff"
SMOKE = "画面烟雾来自檀香"
VIDEO, PORTRAIT, LANDSCAPE = "视频.mp4", "竖屏封面.jpg", "横屏封面.jpg"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def probe(path, kind):
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", kind + ":0",
        "-show_streams", "-of", "json", str(path)]))
    require(data["streams"], f"{path.name} 缺少 {kind} 轨")
    stream = data["streams"][0]
    require(float(stream.get("duration", 0)) > 0, f"{path.name} 缺少有效轨道时长")
    return stream


def fit(stream):
    """Display aspect, including non-square pixels and display rotation."""
    sar = stream.get("sample_aspect_ratio", "1:1")
    pixel = Fraction(sar.replace(":", "/")) if sar not in ("N/A", "0:1") else 1
    aspect = Fraction(stream["width"], stream["height"]) * pixel
    rotation = next((s["rotation"] for s in stream.get("side_data_list", [])
                     if "rotation" in s), 0)
    require(rotation % 90 == 0 and aspect > 0, "请先校正源片旋转和像素比例")
    if rotation % 180:
        aspect = 1 / aspect
    width = 2 * round(min(W, H * aspect) / 2)
    height = 2 * round(min(H, W / aspect) / 2)
    require(width > 0 and height > 0, "源片比例无效")
    return [(W - width) // 2, (H - height) // 2, width, height]


def srt(path, duration_ms):
    raw = path.read_text(encoding="utf-8-sig").strip()
    cues = []

    def ms(stamp):
        parts = re.fullmatch(r"(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})", stamp)
        require(parts, f"SRT 时间码有误 {stamp}")
        h, m, s, f = map(int, parts.groups())
        return ((h * 60 + m) * 60 + s) * 1000 + f

    for block in re.split(r"\n\s*\n", raw):
        lines = block.splitlines()
        require(len(lines) == 3 and lines[0].isdigit(), f"SRT 需编号和单行正文 {block[:60]}")
        start, end = map(ms, re.split(r"\s*-->\s*", lines[1].strip()))
        require((cues[-1][1] if cues else 0) <= start < end <= duration_ms,
                f"字幕 {lines[0]} 重叠、倒序或超出剪后时长")
        text = lines[2].strip()
        require(text and "<" not in text and "{" not in text, "字幕只接受纯文本")
        cues.append((start, end, text))
    return cues


def lines(value, key):
    require(isinstance(value, list) and 1 <= len(value) <= 2 and all(
        isinstance(t, str) and t.strip() and len(t.splitlines()) == 1 for t in value),
        f"{key} 需要一至两行非空文字")
    return [s.strip() for s in value]


def geometry(cfg, duration_ms):
    hair, chin = cfg["hair_y"], cfg["chin_y"]
    require(0 < hair < chin < H, "请在适配后画布标出发顶与下巴")
    title_y = round(hair / 2)
    caption_y = round(chin + 0.4 * (H - chin))
    require(caption_y <= 1630, "下巴过靠下，需逐镜人工安排字幕，禁止放大裁人")
    require(0 <= cfg["cover_time"] * 1000 < duration_ms, "选帧时间超出剪后片长")
    intervals = []
    for key in ("cards", "smoke"):
        spans = []
        for entry in cfg.get(key, []):
            pair = (entry["start"], entry["end"]) if key == "cards" else entry
            start, end = [round(t * 1000) for t in pair]
            require(0 <= start < end <= duration_ms, f"{key} 时间超出剪后片长")
            require(not spans or spans[-1][1] <= start, f"{key} 时间重叠或倒序")
            if key == "cards":
                require(end - start >= 1500, "图解不足 1.5 秒，留出阅读时间")
                require(not spans or start - spans[-1][1] >= 10000, "两块图解之间至少留 10 秒")
                lines([entry["label"], entry["detail"]], "图解")
            spans.append((start, end, entry))
        intervals.append(spans)
    return title_y, caption_y, *intervals


def font_for(path, texts, width, maximum, minimum):
    for size in range(maximum, minimum - 1, -1):
        font = ImageFont.truetype(str(path), size)
        if max(font.getlength(t) for t in texts) <= width:
            return font
    raise ValueError(f"文字超出安全区，请按意群拆分或精简 {texts}")


def lettering(image, text, font, x, y, color, *, left=False, accent=None, shadow=4):
    """Center by actual ink bounds, keeping the shadow confined to the letters."""
    x0, y0, x1, y1 = font.getbbox(text)
    pad = 3 * shadow + 4
    layer = Image.new("RGBA", (x1 - x0 + pad * 2, y1 - y0 + pad * 2))
    origin = (pad - x0, pad - y0)
    if shadow:
        ImageDraw.Draw(layer).text((origin[0], origin[1] + shadow), text, font=font,
                                   fill=(15, 19, 29, 244), stroke_width=2)
        layer = layer.filter(ImageFilter.GaussianBlur(radius=shadow * 0.75))
    draw = ImageDraw.Draw(layer)
    draw.text(origin, text, font=font, fill=color)
    if accent and accent[0] and accent[0] in text:
        before, word, _ = text.partition(accent[0])
        draw.text((origin[0] + font.getlength(before), origin[1]), word, font=font, fill=accent[1])
    image.alpha_composite(layer, (round(x - (pad if left else layer.width / 2)),
                                  round(y - layer.height / 2)))


def card_layer(entry, font_path):
    layer = Image.new("RGBA", (920, 122))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle((3, 4, 916, 117), 31, fill=(14, 38, 60, 220),
                           outline=(189, 228, 247, 175), width=2)
    draw.line([(425, 61), (495, 61)], fill=IVORY, width=5)
    draw.line([(480, 45), (496, 61), (480, 77)], fill=IVORY, width=5)
    values = [entry["label"], entry["detail"]]
    face = font_for(font_path, values, 366, 52, 38)
    for text, x, color in zip(values, (215, 705), (GOLD, ICE)):
        lettering(layer, text, face, x, 61, color, shadow=0)
    return layer


def overlays(work, cfg, captions, duration_ms, title_path, sub_path):
    title_y, caption_y, cards, smoke = geometry(cfg, duration_ms)
    title = lines(cfg["title"], "标题")
    frame = Image.new("RGBA", (W, H))
    # Leave room for the optional smoke disclosure as well as the platform UI.
    available = title_y - (144 if smoke else 68)
    radius = 1.23 if len(title) == 2 else 0.62
    head = font_for(title_path, title, 924, min(83, int(available / radius)), 58)
    emphasis = cfg.get("highlight", ["", ""])
    require(isinstance(emphasis, list) and len(emphasis) <= 2 and all(
        isinstance(w, str) and i < len(title) and w in title[i]
        for i, w in enumerate(emphasis) if w != ""), "highlight 需逐行对应标题中的原词")
    for i, line in enumerate(title):
        y = title_y + (i - (len(title) - 1) / 2) * head.size * 1.34
        word = emphasis[i] if i < len(emphasis) else ""
        lettering(frame, line, head, W // 2, y, IVORY, accent=(word, (GOLD, ICE)[i]))
    body = font_for(sub_path, [row[2] for row in captions], 924, 63, 55)
    disclosure = ImageFont.truetype(str(sub_path), 39)
    marked = frame.copy()
    lettering(marked, SMOKE, disclosure, 54, 108, (255, 255, 255, 176), left=True, shadow=2)
    changes = {0, duration_ms}
    for start, end, _ in captions + smoke:
        changes.update([start, end])
    graphics = {}
    for start, end, entry in cards:
        graphics[start] = card_layer(entry, sub_path)
        for step in range(0, 201, 40):
            changes.update([start + step, end - step])
    stamps = sorted(changes)
    sequence = ["ffconcat version 1.0"]
    index = 0
    # One transparent layer per change, with millisecond timestamps. FFmpeg
    # uses the cut video as the main frame clock throughout.
    for i, (now, after) in enumerate(zip(stamps, stamps[1:])):
        visible = any(a <= now < b for a, b, _ in smoke)
        layer = (marked if visible else frame).copy()
        while index < len(captions) and captions[index][1] <= now:
            index += 1
        if index < len(captions) and captions[index][0] <= now:
            lettering(layer, captions[index][2], body, 540, caption_y, "#ffffff")
        for start, end, _ in cards:
            if start <= now < end:
                graphic = graphics[start].copy()
                t = min(1, (now - start) / 200, (end - now) / 200)
                alpha = 1 - (1 - t) ** 2
                graphic.putalpha(graphic.getchannel("A").point(lambda n: round(alpha * n)))
                y = round((cfg["chin_y"] + caption_y) / 2 - 61 + 10 * (1 - alpha))
                layer.alpha_composite(graphic, (80, y))
        filename = f"overlay-{i:05d}.png"
        layer.save(work / filename, compress_level=1)
        sequence.extend([f"file {filename}", "option framerate 1000",
                         f"duration {(after - now) / 1000:.3f}"])
    sequence.extend([f"file {filename}", "option framerate 1000"])
    (work / "layers.ffconcat").write_text("\n".join(sequence) + "\n", encoding="ascii")
    return dict(title_y=title_y, caption_y=caption_y, title_px=head.size, caption_px=body.size,
                title_font=head.getname()[0], caption_font=body.getname()[0], cues=len(captions))


def ramp(width, height, fn, vertical=True):
    strip = Image.new("L", (1, height) if vertical else (width, 1))
    strip.putdata([round(255 * max(0, min(1, fn(i)))) for i in range(max(strip.size))])
    return strip.resize((width, height))


def backdrop(frame, size, hair, chin, scale, center):
    canvas = ImageOps.fit(frame, size).filter(ImageFilter.GaussianBlur(40)).convert("RGBA")
    w, h = round(frame.width * scale), round(frame.height * scale)
    subject = frame.resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")
    mask_x = ramp(w, h, lambda x: min(x, w - x) / 80, False)
    mask_y = ramp(w, h, lambda y: min(y, h - y) / 85)
    subject.putalpha(ImageChops.multiply(mask_x, mask_y))
    canvas.alpha_composite(subject, (round(center[0] - w / 2),
                                     round(center[1] - (hair + chin) * scale / 2)))
    return canvas


def covers(frame, cfg, font_path, work):
    hair, chin = cfg["hair_y"], cfg["chin_y"]
    topic = lines(cfg["cover"], "封面")
    sheet = backdrop(frame, (1080, 1440), hair, chin, min(1, 690 / (chin - hair)), (540, 686))
    top = lambda y: 0.62 * max(0, 1 - abs(y - 220) / 132)
    bottom = lambda y: 0.76 * max(0, 1 - max(0, abs(y - 1180) - 74) / 85)
    tint = Image.new("RGBA", sheet.size, "#071e35")
    tint.putalpha(ramp(*sheet.size, lambda y: max(top(y), bottom(y))))
    sheet.alpha_composite(tint)
    lettering(sheet, "国家电网", ImageFont.truetype(str(font_path), 158), 540, 223, IVORY, shadow=7)
    face = font_for(font_path, topic, 942, 84, 60)
    for i, line in enumerate(topic):
        lettering(sheet, line, face, 540, 1180 + (i - (len(topic) - 1) / 2) * 91, (GOLD, ICE)[i])
    sheet.convert("RGB").save(work / PORTRAIT, quality=95, subsampling=0)

    wide = backdrop(frame, (1920, 1080), hair, chin, 0.74, (1514, 503))
    wash = Image.new("RGBA", wide.size, "#081932")
    wash.putalpha(ramp(*wide.size, lambda x: 0.94 * min(1, (1290 - x) / 520), False))
    wide.alpha_composite(wash)
    ImageDraw.Draw(wide).rounded_rectangle((97, 232, 110, 292), radius=6, fill=GOLD)
    lettering(wide, "国家电网", ImageFont.truetype(str(font_path), 65), 145, 262, IVORY, left=True)
    face = font_for(font_path, topic, 1000, 140, 64)
    for i, line in enumerate(topic):
        lettering(wide, line, face, 92, 560 + (i - (len(topic) - 1) / 2) * face.size * 1.38,
                  (GOLD, ICE)[i], left=True)
    wide.convert("RGB").save(work / LANDSCAPE, quality=95, subsampling=0)


def render(job):
    job = Path(job).resolve()
    inputs = [job / name for name in ("cut.mp4", "mix.m4a", "captions.srt", "layout.json")]
    cut, mix, subs, layout = inputs
    cfg = json.loads(layout.read_text(encoding="utf-8-sig"))
    title = Path(os.environ["KOUGE_TITLE_FONT"]).expanduser().resolve(strict=True)
    sub = Path(os.environ["KOUGE_CAPTION_FONT"]).expanduser().resolve(strict=True)
    require(ImageFont.truetype(str(sub), 63).getname()[0] in
            {"FZJinLS-B-GB", "方正粗金陵简体"}, "请绑定正版方正粗金陵简体 FZJinLS-B-GB")
    video, audio = probe(cut, "v"), probe(mix, "a")
    duration = float(video["duration"])
    require(audio["codec_name"] == "aac" and abs(float(audio["duration"]) - duration) <= 0.08,
            "需要与剪后视频同长的 AAC 终混，请重跑混音")
    x, y, w, h = fit(video)
    adapt = f"scale={w}:{h}:flags=lanczos,setsar=1,pad={W}:{H}:{x}:{y}:color=0x2c3f4c"
    duration_ms = round(duration * 1000)
    captions = srt(subs, duration_ms)
    output = job / "export"
    require(not output.is_symlink(), "请使用工程内的实体 export 目录")
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".render-", dir=job) as tmp:
        work = Path(tmp)
        data = overlays(work, cfg, captions, duration_ms, title, sub)
        data.update(hair_y=cfg["hair_y"], chin_y=cfg["chin_y"], cover_time=cfg["cover_time"],
                    cards=cfg.get("cards", []), smoke=cfg.get("smoke", []), duration=duration,
                    framing="full-frame", fit=[x, y, w, h], source=[video["width"], video["height"]])
        ff = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror"]
        still = subprocess.check_output(ff + [
            "-ss", str(cfg["cover_time"]), "-i", str(cut), "-vf", adapt, "-frames:v", "1",
            "-f", "image2pipe", "-c:v", "png", "-"])
        covers(Image.open(io.BytesIO(still)).convert("RGB"), cfg, title, work)
        subprocess.run(ff + [
            "-i", str(cut), "-i", str(mix), "-f", "concat", "-safe", "0", "-i", "layers.ffconcat",
            "-filter_complex", f"[0:v:0]setpts=PTS-STARTPTS,{adapt}[plate];"
                               "[plate][2:v:0]overlay=0:0:eof_action=pass:format=yuv420[v]",
            "-map", "[v]", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-fps_mode", "passthrough", "-t", str(duration), "-c:a", "copy", "-movflags", "+faststart", VIDEO],
            cwd=work, check=True)
        out_stream = probe(work / VIDEO, "v")
        if "nb_frames" in video:
            require(video["nb_frames"] == out_stream.get("nb_frames"), "包装后帧数改变，请复查时基")
        require(abs(float(out_stream["duration"]) - duration) <= 0.08, "包装后视频时长异常")
        files = [work / name for name in (VIDEO, PORTRAIT, LANDSCAPE)]
        data["sha256"] = {p.name: digest(p) for p in inputs + files}
        data["font_sha256"] = {"title": digest(title), "caption": digest(sub)}
        receipt = work / "render.json"
        receipt.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        targets = [(p, output / p.name) for p in files] + [(receipt, job / receipt.name)]
        for _, dest in targets:
            require(not dest.is_symlink() and (not dest.exists() or dest.is_file()),
                    f"不能覆盖链接或目录 {dest}")
        for path, dest in targets:
            path.replace(dest)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path, help="已精剪、校字幕和混音的工程目录")
    try:
        print(json.dumps(render(parser.parse_args().job), ensure_ascii=False, indent=2))
    except (KeyError, OSError, ValueError, TypeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"包装未完成，请检查配置或素材 {exc}\n")
