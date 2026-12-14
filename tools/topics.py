#!/usr/bin/env python3
"""选题初筛和同组复盘。仅用本地 CSV，不访问平台。"""
import argparse
import csv
import math
from pathlib import Path
from statistics import median
import sys

# 编辑初筛权重。各项填写 0 到 4 的整数。
WEIGHTS = {
    "decision": ("决策价值", 25),
    "hook": ("开场信息", 25),
    "proof": ("论据支撑", 20),
    "search": ("搜索意图", 15),
    "save": ("可收藏性", 15),
}
TOPICS = ("id,source,start_s,end_s,mode,audience,question,first_words,speaker,"
          "hook_start_s,hook_end_s,payoff_s,remove_original,scope,answer,"
          "claim,evidence,privacy,title,tags").split(",") + list(WEIGHTS)
REVIEWS = ("id,role,account,platform,window_h,mode,traffic,duration_s,plays,"
           "held5,completed,saves,shares,cover_impressions,cover_clicks").split(",")
MIN_PLAYS, MIN_PEERS = 200, 3


def read_rows(path, fields):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        header = reader.fieldnames or []
        missing = [field for field in fields if field not in header]
        if missing:
            raise ValueError("缺少列 " + ", ".join(missing))
        if len(header) != len(set(header)):
            raise ValueError("存在重名列，请先修复表头")
        seen, rows = set(), []
        for row in reader:
            line = reader.line_num
            if None in row or any(row[k] is None for k in fields):
                raise ValueError(f"第 {line} 行列数不符，内容中的英文逗号请用双引号包住")
            row = {k: v.strip() for k, v in row.items() if v is not None}
            if not row["id"]:
                raise ValueError(f"第 {line} 行缺少 id")
            if row["id"] in seen:
                raise ValueError("重复 id " + row["id"] + "，多平台或多窗口请分别编号")
            seen.add(row["id"])
            rows.append(row)
        if not rows:
            raise ValueError("表格没有数据，请在模板表头下填写记录")
        return rows


def number(row, key, integer=False):
    try:
        value = int(row[key]) if integer else float(row[key])
        if not math.isfinite(value) or value < 0:
            raise ValueError
        return value
    except (ValueError, OverflowError):
        kind = "整数" if integer else "数字"
        raise ValueError(f"{row['id']} 的 {key} 需要填写非负有限{kind}") from None


def assess(row):
    errors, points, reasons = [], 0, []
    for key in ("source", "audience", "question", "first_words", "scope",
                "answer", "evidence", "title"):
        if not row[key]:
            errors.append("缺少 " + key)
    if row["mode"] not in ("live", "call", "talk"):
        errors.append("mode 请选 live、call 或 talk")
    if row["speaker"] != "host":
        errors.append("第一句需出自讲者本人，连线请把有效回答提到前面")
    if row["claim"] not in ("opinion", "verified"):
        errors.append("有待核实的事实，请补查来源或重选原声")
    if row["privacy"] != "clear":
        errors.append("核查来电者信息、画面与声音授权后再标 clear")
    tags = row["tags"].split()
    if not tags or any(not t.startswith("#") or len(t) < 2 for t in tags):
        errors.append("标签带 # 并以空格分开")
    try:
        a, b, h, t, payoff = [number(row, k) for k in
                               ("start_s", "end_s", "hook_start_s", "hook_end_s", "payoff_s")]
        if not a <= h < t <= b:
            errors.append("前置原声的起止点必须落在同一原问答内")
        if row["mode"] in ("live", "call") and b - a < 40:
            errors.append("原问答不足 40 秒，回看同题后续，避免拼入无关内容")
        if payoff > 5 or payoff > t - h + 1e-6:
            errors.append("前 5 秒内需要听到有效信息，请复核第一句和 payoff_s")
        if h > a and row["remove_original"] != "yes":
            errors.append("前置句须从原位去重并记录 yes")
        elif h == a and row["remove_original"] != "na":
            errors.append("原序开头请标 na，保留首句")
    except ValueError as exc:
        errors.append(str(exc))
    for key, (label, weight) in WEIGHTS.items():
        try:
            value = number(row, key, integer=True)
            if value > 4:
                raise ValueError(f"{key} 仅接受 0 到 4 的整数")
            points += value * weight / 4
            reasons.append(f"{label} {value}/4")
        except ValueError as exc:
            errors.append(str(exc))
    return points, errors, reasons


def validate_selection(csv_path, topic_id) -> list[str]:
    """返回指定选题的结构性问题。无异常返回 []，分数仅供排序。"""
    try:
        rows = read_rows(csv_path, TOPICS)
        for row in rows:
            if row["id"] == str(topic_id):
                return assess(row)[1]
        return [f"选题表找不到 id {topic_id}"]
    except (OSError, ValueError, csv.Error) as exc:
        return [str(exc)]


def rank(path):
    items = [(row, *assess(row)) for row in read_rows(path, TOPICS)]
    lines = ["选题优先级 · 分数反映编辑判断，仍需回听原声"]
    for row, points, errors, reasons in sorted(items, key=lambda item: (bool(item[2]), -item[1])):
        status = "待修" if errors else f"{points:g}/100"
        lines.append(f"[{status}] {row['id']}  {row['title']}")
        lines.append("  " + " ｜ ".join(errors or reasons))
        if not errors:
            lines.append(f"  {row['audience']} · {row['question']} → {row['first_words']}")
    return "\n".join(lines)


def review_data(row):
    if row["role"] not in ("base", "new") or row["mode"] not in ("live", "call", "talk"):
        raise ValueError(f"{row['id']} 的 role 或 mode 不符合模板")
    if not all(row[k] for k in ("account", "platform", "traffic")):
        raise ValueError(f"{row['id']} 缺少账号、平台或流量来源")
    hours, duration = number(row, "window_h"), number(row, "duration_s")
    if hours == 0 or duration < 5:
        raise ValueError(f"{row['id']} 观察窗口必须大于 0，片长至少 5 秒")
    bucket = "≤60秒" if duration <= 60 else "(60,90]秒" if duration <= 90 else "(90,180]秒" if duration <= 180 else ">180秒"
    group = (row["platform"], row["account"], f"{hours:g}h", row["mode"], row["traffic"], bucket)
    plays = number(row, "plays", True)
    counts = {k: number(row, k, True) if row[k] else None for k in REVIEWS[9:]}
    held, done = counts["held5"], counts["completed"]
    if ((held is not None and held > plays) or
            (done is not None and done > (held if held is not None else plays))):
        raise ValueError(f"{row['id']} 请核对同口径的播放、留存与完播计数")
    impressions, clicks = counts["cover_impressions"], counts["cover_clicks"]
    if (impressions is None) != (clicks is None) or (clicks is not None and clicks > impressions):
        raise ValueError(f"{row['id']} 封面曝光和点击须成对且点击不超过曝光")

    def per_play(key):
        return None if counts[key] is None or not plays else counts[key] / plays

    metrics = {
        "封面点击率": clicks / impressions if impressions and impressions >= MIN_PLAYS else None,
        "5秒留存": per_play("held5"), "完播率": per_play("completed"),
        "收藏/播放": per_play("saves"), "分享/播放": per_play("shares"),
    }
    return row["id"], row["role"], group, plays, metrics


ACTIONS = {
    "5秒留存": (0.02, "只改首句，前置同一回答中带条件的结论，回听头 5 秒。"),
    "完播率": (0.02, "保留首句，定位掉点附近的重复复述或长停顿，缩短一处后复测。"),
    "封面点击率": (0.02, "保留开头，封面下题只改成观众会搜索的具体问题，缩略图复查。"),
    "收藏/播放": (0.003, "从原话挑出可执行的顺序，增加一张步骤图解，保持配文不变。"),
    "分享/播放": (0.003, "只调整配文首句，写清哪类同学适合看这条。"),
}


def review(path):
    rows = [review_data(row) for row in read_rows(path, REVIEWS)]
    if not any(r[1] == "new" for r in rows):
        raise ValueError("缺少 role=new 的待复盘作品")
    lines = ["同组历史中位数复盘 · 单次变化不能证明因果"]
    for key, role, group, plays, actual in rows:
        if role != "new":
            continue
        peers = [r for r in rows if r[1] == "base" and r[2] == group and r[3] >= MIN_PLAYS]
        lines.append(f"\n{key} · {' / '.join(group)} · 可比基线 {len(peers)} 条")
        if len(peers) < MIN_PEERS or plays < MIN_PLAYS:
            lines.append("  样本不足。补到至少 3 条同组历史片，且每条与新片均至少 200 播放。")
            continue
        base = median(r[3] for r in peers)
        relative = plays / base
        lines.append(f"  播放 {plays}，基线 {base:g}，相对 {relative:.2f} 倍")
        deltas = {}
        for label, value in actual.items():
            known = [r[4][label] for r in peers if r[4][label] is not None]
            if value is None or len(known) < MIN_PEERS:
                lines.append(f"  {label} 缺可比数据，跳过")
                continue
            benchmark = median(known)
            deltas[label] = value - benchmark
            lines.append(f"  {label} {value:.1%}，基线 {benchmark:.1%}，差 {100*deltas[label]:+.2f} 个百分点（n={len(known)}）")
        if relative >= 2 and all(deltas.get(label, -1) >= 0 for label in ("5秒留存", "完播率")):
            lines.append("  值得复用的候选，先查流量异常、热点与发布时间。")
        action = next((action for label, (threshold, action) in ACTIONS.items()
                       if deltas.get(label, 0) <= -threshold + 1e-10), None)
        if action is None:
            action = ("保留开头结构，换一道同类问题复测。" if {"5秒留存", "完播率"} <= deltas.keys()
                      else "先补同口径留存和完播数据，再决定是否改开头。")
        lines.append("  下一条 · " + action)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("rank", "review"))
    parser.add_argument("csv_path", type=Path)
    args = parser.parse_args()
    try:
        print((rank if args.command == "rank" else review)(args.csv_path))
    except (OSError, ValueError, csv.Error) as exc:
        print(f"无法读取数据 · {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
