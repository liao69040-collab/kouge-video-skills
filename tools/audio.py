#!/usr/bin/env python3
"""本地原声与背景乐混音。只处理指定素材的第一条音轨。"""

import argparse
import array
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile

RATE = 48000
TARGET = -16.0
GAP = 18.0
LIMIT = "aresample=192000,alimiter=limit=0.75:level=0:latency=1,aresample=48000"
EXPORTS = ("voice.wav", "bed.wav", "mix.m4a", "audio.json")


def _run(*args):
    result = subprocess.run(args, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise ValueError(result.stderr.strip()[-800:] or f"{args[0]} 执行失败")
    return result


def _ff(*args):
    return _run("ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", *args)


def _meta(path):
    data = json.loads(_run(
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=sample_rate,channels,duration:format=duration", "-of", "json", path
    ).stdout)
    if not data.get("streams"):
        raise ValueError(f"{Path(path).name} 缺少音轨")
    info = data["streams"][0]
    duration = float(info.get("duration", data.get("format", {}).get("duration", 0)))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"{Path(path).name} 音轨时长未知")
    return {"seconds": duration, "hz": int(info["sample_rate"]), "channels": info["channels"]}


def measure(path):
    """读取输入的综合响度与真峰值。静音、不完整或无穷结果均不能作为合格证据。"""
    return _read_level(path)


def _read_level(path, intro=False):
    path = Path(path).absolute()
    meta = _meta(path)
    window = "atrim=end=5," if intro else ""
    log = _ff("-i", path, "-map", "0:a:0", "-af", window + "loudnorm=print_format=json",
              "-f", "null", "-").stderr
    match = re.search(r'\{\s*"input_i"[^{}]*\}', log)
    if not match:
        raise ValueError(f"{path.name} 未读取到响度，请检查 FFmpeg loudnorm")
    raw = json.loads(match.group())
    meta.update(lufs=float(raw["input_i"]), dbtp=float(raw["input_tp"]))
    if not all(math.isfinite(meta[k]) for k in ("lufs", "dbtp")):
        raise ValueError(f"{path.name} 静音、过短或音量过低，请核实来源")
    if intro:
        meta["seconds"] = min(5, meta["seconds"])
    return meta


def audit(voice_path, bed_path, mix_path):
    """独立复测实际分轨和编码成品。第三项也接受封装后的 MP4。"""
    stats, issues = {}, []
    labels = {"voice": "人声", "bed": "配乐", "mix": "成片"}
    for name, path in zip(labels, [voice_path, bed_path, mix_path]):
        try:
            stat = stats[name] = measure(path)
        except (ValueError, OSError) as exc:
            issues.append(f"{labels[name]}测量失败，{exc}")
            continue
        if name != "bed" and abs(stat["lufs"] - TARGET) > 2:
            issues.append(f"{labels[name]} {stat['lufs']} LUFS-I 超出 -18 至 -14")
        if stat["dbtp"] > -1:
            issues.append(f"{labels[name]}真峰值 {stat['dbtp']} dBTP 超过 -1")
        if stat["hz"] != RATE or stat["channels"] != 2:
            issues.append(f"{labels[name]}须为 48 kHz 立体声")
        if "voice" in stats and abs(stat["seconds"] - stats["voice"]["seconds"]) > .05:
            issues.append(f"{labels[name]}与原声时长相差超过 50 ms")
    if "voice" in stats and "bed" in stats:
        gap = stats["gap_lu"] = round(stats["voice"]["lufs"] - stats["bed"]["lufs"], 2)
        if not 16 <= gap <= 22:
            issues.append(f"人声与配乐相差 {gap} LU，须在 16 至 22 LU 之间")
    return stats, issues


def _prepare(src, dst, seconds=None):
    # 临时浮点解码以保留超过 0 dBFS 的瞬态。按解码样本数而非 MP3 容器估计值对齐。
    trim = ["-t", str(seconds)] if seconds is not None else []
    _ff("-i", src, "-map", "0:a:0", *trim, "-ar", str(RATE), "-ac", "2",
        "-map_metadata", "-1", "-c:a", "pcm_f32le", dst)
    samples = round(_meta(dst)["seconds"] * RATE)
    if samples < RATE:
        raise ValueError(f"{src.name} 不足 1 秒，无法建立响度基准")
    return samples


def _loop_end(src, length):
    """去掉循环曲末长淡出的低电平尾段。完整播放和整小节循环不裁尾。"""
    if length < RATE * 10:
        return length

    def power(start, seconds):
        pcm = array.array("h", subprocess.check_output([
            "ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-i", str(src),
            "-t", str(seconds), "-ar", "8000", "-ac", "2", "-f", "s16le", "-"]))
        if sys.byteorder != "little":
            pcm.byteswap()
        return [sum(x*x for x in pcm[i:i+1600]) / 1600
                for i in range(0, len(pcm)-1599, 1600)]

    head = sorted(power(0, 3))
    tail = power(length/RATE - 5, 5)
    if not head or not tail:
        return length
    # 连续一秒以上低于开头中位能量 16 dB 才处理。保留正常尾音与整体节奏。
    threshold = head[len(head)//2] * 10**(-16/10)
    quiet = 0
    for level in reversed(tail):
        if level >= threshold:
            break
        quiet += 1
    return length - quiet * (RATE//10) if 10 <= quiet < len(tail) else length


def _music(src, dst, length, total, seamless):
    original = length
    overlap = 0
    chain = "[0:a]"
    if length < total and seamless:
        chain += f"aloop=loop=-1:size={length},"
    elif length < total:
        # aloop 的非零 start 可能在解码帧内错位。先独立播放开头，再从零循环主体和接缝。
        length = _loop_end(src, length)
        overlap = min(round(RATE * .35), length // 4)
        body = length - overlap
        chain += (
            f"asplit=4[a][b][c][d];[a]atrim=end_sample={overlap}[first];"
            f"[b]atrim=start_sample={overlap}:end_sample={body},asetpts=PTS-STARTPTS[mid];"
            f"[c]atrim=start_sample={body}:end_sample={length},asetpts=PTS-STARTPTS[tail];"
            f"[d]atrim=end_sample={overlap}[head];"
            f"[tail][head]acrossfade=ns={overlap}[seam];"
            f"[mid][seam]concat=n=2:v=0:a=1,aloop=loop=-1:size={body}[cycle];"
            f"[first][cycle]concat=n=2:v=0:a=1,"
        )
    fade = min(round(.75 * RATE), total // 3)
    chain += (f"atrim=end_sample={total},asetpts=N/SR/TB,afade=t=in:ns=1440,"
              f"afade=t=out:ss={total-fade}:ns={fade}[out]")
    _ff("-i", src, "-filter_complex", chain, "-map", "[out]", "-c:a", "pcm_f32le", dst)
    period = length - overlap
    joins = [i / RATE for i in range(period, total, period)]
    return {"overlap_s": overlap / RATE, "fade_out_s": fade / RATE,
            "loop_trim_s": (original - length) / RATE, "join_times_s": joins,
            "first_join_s": joins[0] if joins else None}


def _stem(src, dst, target):
    raw = measure(src)
    initial = gain = round(target - raw["lufs"], 2)
    # 限幅会改变实际响度。只对可能触发限幅的分轨回测，每次都从原始浮点源重建。
    for attempt in range(6):
        _ff("-y", "-i", src, "-af", f"volume={gain}dB:precision=double,{LIMIT}",
            "-c:a", "pcm_s24le", dst)
        if raw["dbtp"] + gain < -2.6 or attempt == 5:
            break
        delta = target - measure(dst)["lufs"]
        if abs(delta) <= .2:
            break
        revised = round(min(initial + 18, gain + delta), 2)
        if revised == gain:
            break
        gain = revised
    return {"input": raw, "gain_db": gain, "limiter_retries": attempt}


def _intro_check(voice, bed):
    """只作听审提示，避免用整片平均掩盖前五秒局部抢声。"""
    intro = {}
    for name, path in (("voice", voice), ("bed", bed)):
        try:
            intro[name + "_lufs"] = _read_level(path, intro=True)["lufs"]
        except ValueError:
            intro[name + "_lufs"] = None
    if None in intro.values():
        intro["listen"] = "开场存在不可测轨道，单听前五秒"
    else:
        gap = intro["gap_lu"] = round(intro["voice_lufs"] - intro["bed_lufs"], 2)
        if gap < 16:
            intro["listen"] = "前五秒配乐可能抢字，回听首句或增加响度差"
    return intro


def _master(voice, bed, master):
    _ff("-y", "-i", voice, "-i", bed, "-filter_complex",
            f"[0:a][1:a]amix=inputs=2:duration=first:normalize=0,{LIMIT}[out]",
            "-map", "[out]", "-map_metadata", "-1", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", master)


def _sha(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def mix(cut, music, outdir, gap=GAP, seamless=False):
    """先按相同时长测两条独立轨，再合成并读回 AAC。失败不覆盖旧产物。"""
    cut, music, outdir = (Path(p).resolve() for p in (cut, music, outdir))
    if not 16 <= gap <= 22:
        raise ValueError("配乐差值应为 16 至 22 LU")
    for path in (cut, music):
        if not path.is_file():
            raise ValueError(f"音源不可读，{path.name}")
    if cut.samefile(music):
        raise ValueError("人声与配乐不能使用同一文件")
    outdir.mkdir(parents=True, exist_ok=True)
    for name in EXPORTS:
        dest = outdir / name
        if dest.is_symlink() or (dest.exists() and (not dest.is_file() or
                                                   any(dest.samefile(x) for x in (cut, music)))):
            raise ValueError(f"请更换输出目录，{name} 与输入、链接或目录冲突")
    with tempfile.TemporaryDirectory(dir=outdir) as folder:
        temp = Path(folder)
        voice, bed, master, record = [temp / name for name in EXPORTS]
        original, song, aligned = [temp / name for name in ("dry.wav", "song.wav", "fit.wav")]
        total = _prepare(cut, original)
        length = _prepare(music, song, total / RATE)
        timing = _music(song, aligned, length, total, seamless)
        levels = {"voice": _stem(original, voice, TARGET),
                  "bed": _stem(aligned, bed, TARGET - gap)}
        _master(voice, bed, master)
        stats, issues = audit(voice, bed, master)
        # 指定 16/22 LU 边界时，舍入和限幅可能造成几百分之一 LU 的越界。
        # 仅在实测偏离时微调一次配乐，仍按相同硬阈值核验。
        if "gap_lu" in stats and not 16 <= stats["gap_lu"] <= 22 and abs(stats["gap_lu"] - gap) <= .5:
            goal = max(16.2, min(21.8, gap))
            levels["bed"] = _stem(aligned, bed, stats["voice"]["lufs"] - goal)
            _master(voice, bed, master)
            stats, issues = audit(voice, bed, master)
        if abs(stats.get("voice", {}).get("seconds", 0) - total / RATE) > .001:
            issues.append("人声长度发生变化，请复查声画同步")
        if issues:
            raise ValueError("混音未通过\n" + "\n".join(issues))
        result = {"target_lufs": TARGET, "target_gap_lu": gap, "levels": levels,
                  "music": timing, "measured": stats, "intro": _intro_check(voice, bed), "sha256": {
                      "cut": _sha(cut), "music": _sha(music),
                      **{p.name: _sha(p) for p in (voice, bed, master)}}}
        record.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for name in EXPORTS:
            (temp / name).replace(outdir / name)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    probe = commands.add_parser("probe", help="实测第一条音轨")
    probe.add_argument("file")
    build = commands.add_parser("mix", help="用同期原声与独立音乐制作并校验混音")
    build.add_argument("cut")
    build.add_argument("music")
    build.add_argument("outdir")
    build.add_argument("--gap", type=float, default=GAP, help="人声高出音乐的 LU，默认 18")
    build.add_argument("--seamless", action="store_true", help="仅用于可无缝接续的整小节音乐")
    args = parser.parse_args()
    try:
        result = measure(args.file) if args.action == "probe" else mix(
            args.cut, args.music, args.outdir, args.gap, args.seamless)
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
