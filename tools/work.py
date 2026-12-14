"""Local media, selection, timing and integrity helpers."""
import json, hashlib, math, os, re, subprocess, tempfile
from pathlib import Path
from fractions import Fraction

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local' / 'config.json'
FILES = {'视频.mp4', '横屏封面.jpg', '竖屏封面.jpg', '发布信息.txt'}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=path.parent, delete=False) as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')
    os.replace(f.name, path)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for part in iter(lambda: f.read(2**20), b''):
            h.update(part)
    return h.hexdigest()


def source_sha(path, fresh=False):
    """Cache only long source media. Review/delivery always request a full read."""
    path=Path(path)
    def stamp():
        st=path.stat()
        return [st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns]
    info=stamp()
    if info[2]<32*1024*1024:
        return sha(path)
    key=hashlib.sha256(os.fsencode(path.resolve())).hexdigest()
    dest=LOCAL.parent/'source-index'/(key+'.json')
    # Cheap guard for filesystems with coarse modification times, especially removable disks.
    h=hashlib.sha256()
    with path.open('rb') as f:
        for pos in (0,info[2]//2,info[2]-65536):
            f.seek(pos)
            h.update(f.read(65536))
    sample=h.hexdigest()
    if not fresh and dest.is_file():
        try:
            record=read(dest)
            if (isinstance(record,dict) and record.get('stamp')==info and
                record.get('sample')==sample and re.fullmatch('[0-9a-f]{64}',str(record.get('sha256','')))
                and info==stamp()):
                return record['sha256']
        except (OSError,ValueError):
            pass
    result=sha(path)
    need(info==stamp(),'原片仍在写入或已换盘，请等待录制完成再试')
    try:
        save(dest,dict(stamp=info,sample=sample,sha256=result))
    except OSError:
        pass  # Read-only installation: correctness is independent of this cache.
    return result


def config():
    return read(LOCAL) if LOCAL.exists() else {}


def env():
    settings = config()
    # Discover only known local installs, never copy or download third-party assets.
    home=Path.home()
    w=home/'.cache/hyperframes/whisper'
    defaults={
        'KOUGE_WHISPER':w/'whisper.cpp/build/bin/whisper-cli',
        'KOUGE_MODEL':w/'models/ggml-large-v3.bin',
        'KOUGE_TITLE_FONT':Path('/System/Library/Fonts/Supplemental/Songti.ttc'),
    }
    folder=home/'Movies/JianyingPro/User Data/Cache/effect/7086699209738424840'
    fonts=[p for p in folder.glob('*/FZCuJinLJW.ttf') if p.is_file()]
    if len(fonts)==1:
        defaults['KOUGE_CAPTION_FONT']=fonts[0]
    return {**{k:str(p) for k,p in defaults.items() if p.is_file()}, **settings, **os.environ}


def run(*args, binary=False):
    p = subprocess.run([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    need(p.returncode == 0, str(args[0]) + ' 失败 ' + p.stderr.decode(errors='replace')[-900:])
    return p.stdout if binary else p.stdout.decode()


def ff(*args, binary=False):
    return run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', *args, binary=binary)


def probe(path):
    raw = json.loads(run('ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', path))
    videos = [s for s in raw['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')]
    audios = [s for s in raw['streams'] if s['codec_type']=='audio']
    need(videos and audios, '缺少画面或同期原声音轨，请找回完整录屏')
    v, a = videos[0], audios[0]
    duration = float(v.get('duration',raw['format'].get('duration',0)))
    need(math.isfinite(duration) and duration>0, '片长异常')
    fps = float(Fraction(v['avg_frame_rate']))
    need(fps>0, '帧率异常')
    return dict(width=v['width'],height=v['height'],fps=fps,duration=duration,
        video=v['codec_name'],audio=a['codec_name'],pix_fmt=v['pix_fmt'],tracks=[len(videos),len(audios)],
        audio_duration=float(a.get('duration',duration)),
        offset=float(a.get('start_time',0))-float(v.get('start_time',0)))


def segments(plan, row, duration):
    parts = plan['segments']
    need(isinstance(parts,list) and parts, '在 segments 填入要保留的原片区间')
    start, end = float(row['start_s']), float(row['end_s'])
    need(0<=start<end<=duration+.05, '问答范围超出原片')
    need(row['mode']==('call' if plan['interview'] else plan['mode']) and
         plan['mode'] in ('talk','live') and (not plan['interview'] or plan['mode']=='live'), '选题与口播、直播或连线模式不一致')
    need(plan['first_speaker']=='扣哥' and plan['hook'].strip()==row['first_words'].strip(), '首句必须是选题表记录的扣哥原话')
    times=[]
    for p in parts:
        a,b = float(p['in']),float(p['out'])
        need(start-.001<=a<b<=end+.001 and b-a>=.1, f'保留区间越界或太短 {a}–{b}')
        need(p.get('why','').strip(),'每个保留段都要写明 why')
        times.append((a,b))
    ordered=sorted(times)
    need(all(a>=b-.0001 for (_,b),(a,_) in zip(ordered,ordered[1:])), '区间重叠，核查前置句是否从原位置去重')
    need(abs(times[0][0]-float(row['hook_start_s']))<=.12 and times[0][1]+.04>=float(row['hook_end_s']), '首个切口没有保住原句或起点不对')
    need(plan['mode']=='talk' or sum(b-a for a,b in times)>=40-1e-6, '直播切片需满 40 秒，请回同题的后续回答补全')
    return times


def captions(path, duration, strict=True):
    text=Path(path).read_text(encoding='utf-8-sig').strip()
    need(text, '缺少字幕内容')
    items=[]
    def clock(t):
        h,m,s,ms=map(int,re.split('[:,.]',t))
        need(m<60 and s<60,'SRT 时码错误')
        return h*3600+m*60+s+ms/1000
    for block in re.split(r'\n\s*\n', text):
        lines=block.splitlines()
        need(len(lines)>=3 and lines[0].strip().isdigit(), f'无法读取字幕 {block[:40]}')
        m=re.fullmatch(r'(\d+:\d\d:\d\d[,.]\d{3})\s+-->\s+(\d+:\d\d:\d\d[,.]\d{3})',lines[1].strip())
        need(m,'SRT 时码格式不正确 '+lines[1])
        a,b=map(clock,m.groups())
        content=''.join(lines[2:]).strip()
        need(content and 0<=a<b<=(round(duration,3) if strict else duration+.12), '字幕空白或越界 '+lines[0])
        if strict:
            need(not items or a>=items[-1][1],'字幕重叠 '+lines[0])
            need(len(lines)==3 and len(content)<=16,'字幕请改为短单行 '+content)
            need(b-a<=7, '单条字幕超过 7 秒，核对大段静止或错时 '+content)
            need(b-a>=.32-1e-6,'字幕闪过太快，按语义合并 '+content)
            need(not re.search('[，。？！；：“”【】、…！]',content),'去掉阅读标点，保留数字含义 '+content)
        items.append((a,b,content))
    if strict:
        need(items[0][0]<=.30, '首条字幕晚于 0.30 秒，请核对开口')
        need(duration-items[-1][1]<=1.5,'尾部无字幕超过 1.5 秒，核对收尾')
    return items


def privacy(text):
    # Detect only high-confidence patterns. Names, addresses and images still need a human.
    need(not re.search(r'(?<![0-9])(?:1[3-9](?:[ -]?[0-9]){9}|[1-9][0-9]{16}[0-9Xx])(?![0-9])',text),
         '发现疑似私人号码，回到原话和画面复核并移除')


def post_text(plan):
    p=plan['post']
    need(p['title'].strip() and isinstance(p['tags'],list) and p['tags'], '请补全发布标题和标签')
    privacy(' '.join([p['title'],p.get('description','')]+p['tags']))
    tags=[t.strip().lstrip('#') for t in p['tags']]
    need(all(tags) and len(tags)==len(set(tags)) and all(not re.search(r'[\s#]',t) for t in tags),'标签有空格、重复或空项')
    return '\n\n'.join(t for t in (p['title'].strip(),p.get('description','').strip(),' '.join('#'+t for t in tags)) if t)+'\n'
