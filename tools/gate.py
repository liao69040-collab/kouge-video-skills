#!/usr/bin/env python3
"""逐阶段从原始材料重算。允许生成内部预览，人工复核通过后才能交付。"""
import array, argparse, hashlib, json, math, re, shutil, sys, tempfile
from difflib import SequenceMatcher
from itertools import accumulate
from pathlib import Path
from PIL import Image, ImageChops, ImageStat
import audio, render, topics
from work import ROOT, FILES, captions, ff, need, post_text, privacy, probe, read, save, segments, sha, source_sha

STEPS = ('source','plan','cut','sound','export','review')
LABELS = ('原片','选题','剪口和字幕','人声与音乐','文件和画面','人工复核')


def asr(job, kind, media_hash):
    rec=read(job/(kind+'.asr.json'))
    text=job/(kind+'.srt')
    need(rec['media']==media_hash and rec['srt']==sha(text), '转写与本轮媒体不符，重跑 asr '+kind+'。校对请改 captions.srt')
    return rec['lines']


def check_source(job, fresh=False):
    src=read(job/'source.json')
    path=Path(src['path'])
    need(source_sha(path, fresh=fresh)==src['sha256'], '原片内容发生变化，另建一条任务')
    meta=probe(path)
    need(meta['tracks']==[1,1], '存在多条音画轨，请先选对同期声，封装独立源文件')
    meta['asr']=asr(job,'source',src['sha256'])
    return meta


def check_plan(job,meta=None):
    if meta is None:
        meta=check_source(job)
    plan=read(job/'plan.json')
    issues=topics.validate_selection(job/'topics.csv',plan['topic_id'])
    need(not issues,' / '.join(issues))
    row=next(r for r in topics.read_rows(job/'topics.csv',topics.TOPICS) if r['id']==plan['topic_id'])
    need(row['source']==read(job/'source.json')['sha256'][:12], '选题表 source 与本条原片编号不符')
    need(plan['source_context'].strip() and plan['facts'].strip(),'补齐回答前提、专名或事实核查依据')
    post_text(plan)
    return segments(plan,row,meta['duration'])


def check_cut(job, intervals):
    source=read(job/'source.json')
    edl=read(job/'edl.json')
    plan=read(job/'plan.json')
    cut=job/'cut.mp4'
    meta=probe(cut)
    need(edl['source']==source['sha256'] and edl['cut']==sha(cut) and edl['segments']==plan['segments'],
         '剪辑数据或媒体已变化，请重新剪辑和转写')
    need(abs(meta['duration']-sum(b-a for a,b in intervals))<=.08+len(intervals)/meta['fps'], '音画总时长与剪辑表不符')
    parts=edl['kept_seconds']
    tolerance=.08+1/meta['fps']
    need(len(parts)==len(intervals) and all(0<t and abs(t-(b-a))<=tolerance
         for t,(a,b) in zip(parts,intervals)) and abs(sum(parts)-meta['duration'])<=tolerance,
         '逐段时长与剪辑表不符，复核切口，重新执行 cut')
    need(abs(meta['duration']-meta['audio_duration'])<=.08 and abs(meta['offset'])<=.05,
         '精剪音画起点或时长不一致，请先修复原声和画面同步')
    need(plan['mode']=='talk' or meta['duration']>=40, '直播成片不足 40 秒')
    meta['asr']=asr(job,'cut',edl['cut'])
    texts=captions(job/'captions.srt', meta['duration'])
    render.srt(job/'captions.srt',round(meta['duration']*1000))
    for _,_,text in texts:
        privacy(text)
    privacy(''.join(t for _,_,t in texts))
    privacy(''.join(t for _,_,t in captions(job/'cut.srt',meta['duration'],strict=False)))
    clean=lambda s:re.sub(r'[^a-zA-Z0-9一-龥]+','',s)
    line=clean(plan['hook'])
    lead=clean(''.join(t for a,b,t in texts if a<5))[:len(line)]
    need(len(line)>0 and SequenceMatcher(None,line,lead).ratio()>=.7, '字幕开头与入选原句差异较大，核对首句及剪点')
    hook=lead[:min(12,len(lead))]
    meta['repeat_s']=[a for i,(a,b,t) in enumerate(texts) if i and len(hook)>=8
                     and hook in clean(''.join(r[2] for r in texts[i:i+3]))
                     and hook[:3] in clean(t)]
    from wordcheck import cautions
    meta['changed_words']=cautions(job/'cut.srt',texts,meta['duration'])
    glossary=read(ROOT/'templates/homophones.json')
    meta['listen_again']=[dict(at=a,heard=w,check=hint) for a,_,t in texts
                          for w,hint in glossary.items() if w in t]
    meta['captions']=len(texts)
    meta['review_gaps_s']=[round(before[1],3) for before,after in zip(texts,texts[1:]) if after[0]-before[1]>.6]
    meta['review_fast_s']=[round(a,3) for a,b,t in texts if len(t)/(b-a)>9]
    return meta


def onset(path):
    data=ff('-t','1','-i',path,'-ac',1,'-ar',16000,'-f','s16le','-',binary=True)
    pcm=array.array('h',data)
    if sys.byteorder!='little':
        pcm.byteswap()
    for i in range(0,len(pcm)-159,160):
        if sum(x*x for x in pcm[i:i+160])/160 >= (32768*10**(-42/20))**2:
            return i/16000
    return 1.0


def check_sound(job):
    proof=read(job/'audio.json')['sha256']
    for f in ('voice.wav','bed.wav','mix.m4a','cut.mp4'):
        need(sha(job/f)==proof['cut' if f=='cut.mp4' else f], '混音与当前版本不符，请重新执行 mix')
    rec=read(job/'music.json')
    need(proof['music']==rec['sha256'],'选曲与混音不符')
    if rec.get('source')=='project':
        from tracks import project_track
        path,digest,_=project_track()
        need(rec['sha256']==digest and rec['track']==path.name,'原曲名称或指纹不符，请核对后重新混音')
    stats,issues=audio.audit(job/'voice.wav',job/'bed.wav',job/'mix.m4a')
    need(not issues,' / '.join(issues))
    need(abs(stats['mix']['seconds']-probe(job/'cut.mp4')['duration'])<=.08,'实际解码长度与画面不一致，复查多段拼接')
    stats['onset_s']=onset(job/'voice.wav')
    need(stats['onset_s']<=.25,'前 250 毫秒未检测到高于 −42 dBFS 的原声，请回听并调整首个剪点')
    return stats


def build_inputs(job):
    names=['source.json','source.asr.json','topics.csv','plan.json','cut.asr.json','edl.json',
           'captions.srt','music.json','audio.json','layout.json','render.json']
    return {n:sha(job/n) for n in names+['export/'+p for p in sorted(FILES)]}


def frame(path, at, vf):
    buf=ff('-ss',f'{at:.5f}','-i',path,'-vf',vf+',scale=270:480:flags=area',
           '-frames:v',1,'-pix_fmt','rgb24','-f','rawvideo','-',binary=True)
    need(len(buf)==270*480*3,'抽帧不完整，复核时间 '+str(at))
    return Image.frombytes('RGB',(270,480),buf)


def edge_mae(ref,actual,fit):
    x,y,w,h=[round(v/4) for v in fit]
    # Side strips across the centre and narrow top/bottom strips exclude normal title/caption zones.
    dx,dy=max(1,w//56),max(1,h//96)
    zones=[(x,y,x+w,y+dy),(x,y+h-dy,x+w,y+h),
           (x,y+h//4,x+dx,y+3*h//4),(x+w-dx,y+h//4,x+w,y+3*h//4)]
    diff=ImageChops.difference(ref.convert('L'),actual.convert('L'))
    return [round(ImageStat.Stat(diff.crop(box)).mean[0],3) for box in zones]


def sample_points(duration, layout, parts):
    points={.12, min(4.85,duration*.3), duration*.51, duration-.18}
    points.update((c['start']+c['end'])/2 for c in layout.get('cards',[]))
    points.update((a+b)/2 for a,b in layout.get('smoke',[]))
    # Check the first, middle and last cuts on long edits. The player links every join.
    seams=list(accumulate(parts[:-1]))
    if len(seams)>3:
        seams=[seams[0],seams[len(seams)//2],seams[-1]]
    points.update(s+d for s in seams for d in (-.08,.08))
    return sorted({round(t,5) for t in points if 0<=t<duration-.06})


def compare(job, meta, fit):
    x,y,w,h=fit
    vf=f'scale={w}:{h}:flags=lanczos,setsar=1,pad=1080:1920:{x}:{y}:color=0x2c3f4c'
    duration=meta['duration']
    layout=read(job/'layout.json')
    points=sample_points(duration,layout,read(job/'edl.json')['kept_seconds'])
    # One pair of previews per sample. Keep long jobs paginated.
    table=[]
    for i,t in enumerate(points):
        if i%5==0:
            sheet=Image.new('RGB',(1080,480*math.ceil(min(5,len(points)-i)/2)), '#121e31')
        before=frame(job/'cut.mp4',t,vf)
        after=frame(job/'export/视频.mp4',t,'setsar=1')
        errors=edge_mae(before,after,fit)
        offset=((i%5)%2*540,(i%5)//2*480)
        sheet.paste(before,offset)
        sheet.paste(after,(offset[0]+270,offset[1]))
        table.append(dict(at=round(t,3),mae=errors))
        if i%5==4 or i==len(points)-1:
            sheet.save(job/f'frames-{i//5+1}.jpg',quality=92)
    need(table and max(max(s['mae']) for s in table)<=8,
         '抽样边缘差大于 8/255，核对同帧、比例、遮挡与裁切 '+str(table))
    return table


def check_package(folder):
    need(not folder.is_symlink() and folder.is_dir(), '导出目录必须是实体目录')
    names={p.name for p in folder.iterdir()}
    need(names==FILES, '请检查发布包缺失或多出的文件 '+str(sorted(names^FILES)))
    for p in folder.iterdir():
        need(not p.is_symlink() and p.is_file() and p.stat().st_size>0, '发布包需要完整实体文件 '+p.name)
    for name,size in (('横屏封面.jpg',(1920,1080)),('竖屏封面.jpg',(1080,1440))):
        with Image.open(folder/name) as f:
            need(f.format=='JPEG' and f.size==size, '封面格式或像素错误 '+name)
            f.load()


def check_export(job):
    folder=job/'export'
    check_package(folder)
    need(read(job/'build.json')==build_inputs(job), '导出后输入或文件有变动，复查后重新渲染')
    need((folder/'发布信息.txt').read_text(encoding='utf8')==post_text(read(job/'plan.json')), '发布信息与选题不符')
    report=read(job/'render.json')
    expected_files={'cut.mp4','mix.m4a','captions.srt','layout.json'} | (FILES-{'发布信息.txt'})
    need(set(report['sha256'])==expected_files, '渲染记录缺少文件或出现额外路径，请重新执行 render')
    for name,expected in report['sha256'].items():
        need(sha((folder if name in FILES else job)/name)==expected,'包装版本过期 '+name)
    cfg=read(job/'layout.json')
    privacy(json.dumps([cfg['title'],cfg['cover'],cfg.get('cards',[])],ensure_ascii=False))
    video=folder/'视频.mp4'
    m=probe(video)
    need((m['width'],m['height'],m['video'],m['audio'],m['pix_fmt'],m['tracks'])==(1080,1920,'h264','aac','yuv420p',[1,1]), '成片画幅或编码不符')
    need(read(job/'plan.json')['mode']=='talk' or m['duration']>=40,'导出时长不足 40 秒')
    need(abs(m['duration']-m['audio_duration'])<=.08 and abs(m['offset'])<=.05 and
         abs(m['duration']-probe(job/'cut.mp4')['duration'])<=.08, '音画偏移或片长发生变化')
    desired=render.fit(render.probe(job/'cut.mp4','v'))
    ty,cy,*_=render.geometry(cfg,round(m['duration']*1000))
    need(report['framing']=='full-frame' and report['fit']==desired and report['title_y']==ty and report['caption_y']==cy,
         '源画幅适配、标题或字幕坐标不一致')
    ff('-i',video,'-map','0:v:0','-map','0:a:0','-f','null','-')
    def packets(p):
        return ff('-i',p,'-map','0:a:0','-c','copy','-f','hash','-hash','sha256','-')
    need(packets(video)==packets(job/'mix.m4a'),'导出音轨与验收终混不同')
    levels=audio.measure(video)
    need(-18<=levels['lufs']<=-14 and levels['dbtp']<=-1,'编码终版响度或真峰值超标')
    key=hashlib.sha256((job/'build.json').read_bytes()).hexdigest()[:16]
    return dict(build=key,final=levels,samples=compare(job,m,desired),title_y=ty,caption_y=cy)


def check_review(job, key, notes=None):
    data=read(notes if notes else job/'checks.json')
    expected=read(ROOT/'templates/checks.json')['items']
    need(isinstance(data,dict), '复核记录需为本版下载的 JSON 对象')
    need(data.get('build')==key,'待复核版本 '+key+'，请查看 review.html，旧版记录不可复用')
    if notes and data.get('open_issues'):
        # Revoke an earlier sign-off even if the new notes have malformed checkboxes.
        pending=read(ROOT/'templates/checks.json')
        pending.update(build=key,open_issues=['收到本版新异议，请重新核实复核表'])
        save(job/'checks.json',pending)
    need(isinstance(data.get('items'),dict) and isinstance(data.get('reviewer'),str)
         and isinstance(data.get('open_issues'),list) and isinstance(data.get('confirmed',{}),dict),
         '复核表格式无效')
    if notes:
        save(job/'checks.json',data)
    missing=[k for k in expected if not isinstance(data['items'].get(k),str)
             or len(data['items'][k].strip())<6 or data['items'][k].strip() in ('待审核','未确认','未检查')]
    confirmed=data.get('confirmed',{})
    missing.extend(k for k in expected if confirmed.get(k) is not True and k not in missing)
    notes_text=[str(data['items'].get(k,'')).strip() for k in expected]
    need(not data.get('open_issues'), '复核仍有未解决事项，请处理后再导入记录')
    need(data['reviewer'].strip() and not re.search('未审核|未复核|待确认|未检查',data['reviewer']),
         '请填写实际复核人')
    need(not missing
         and len(set(notes_text))==len(expected) and not any(re.fullmatch(r'(暂时|暂|还)?(没有|没|未|待)(审核|检查|确认|复核).*',t) for t in notes_text),
         '待人工复核，版本 '+key+'。填写 checks.json 的复核人、观察记录并处理遗留问题 '+', '.join(missing))
    return {'reviewer':data['reviewer'],'build':key}


def check(job, through, notes=None):
    metrics={}
    for i,stage in enumerate(STEPS):
        try:
            if stage=='source':
                out=check_source(job, fresh=through=='review')
            elif stage=='plan':
                out=check_plan(job,metrics['source'])
            elif stage=='cut':
                out=check_cut(job,metrics['plan'])
            elif stage=='sound':
                out=check_sound(job)
            elif stage=='export':
                out=check_export(job)
                import preview
                preview.create(job,dict(metrics,export=out))
            else:
                try:
                    out=check_review(job,metrics['export']['build'],notes)
                finally:
                    if notes:
                        import preview
                        preview.create(job,metrics)
        except (OSError,ValueError,KeyError,TypeError,IndexError,ZeroDivisionError,AttributeError) as e:
            if job.is_dir():
                save(job/'audit.json',dict(passed=metrics,blocked=stage,reason=str(e)))
                if stage!='review':
                    import preview
                    preview.block(job,LABELS[i],str(e))
            raise ValueError(LABELS[i]+'未通过 · '+str(e)) from e
        metrics[stage]=out
        print('✓',LABELS[i],json.dumps(out,ensure_ascii=False) if stage in ('cut','sound','export') else '')
        if stage==through:
            break
    save(job/'audit.json',dict(passed=metrics,blocked=None))
    return metrics


def deliver(job, dest):
    need(not dest.exists() and not dest.is_symlink(),'目的地已存在，请指定新的单条发布目录')
    check(job,'review')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        stage=Path(t)/'package'
        stage.mkdir()
        for f in FILES:
            shutil.copyfile(job/'export'/f,stage/f)
            need(sha(stage/f)==read(job/'build.json')['export/'+f],'复制校验失败 '+f)
        check_package(stage)
        stage.rename(dest)
    print('已逐项核对四个实体文件',dest)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('job',type=Path)
    p.add_argument('stage',choices=STEPS+('deliver',))
    p.add_argument('--to',type=Path)
    p.add_argument('--notes',type=Path,help='review 时读回审片页下载的 JSON')
    a=p.parse_args()
    try:
        need(not a.notes or a.stage=='review','--notes 仅用于 review，先导入复核记录再执行 deliver')
        if a.stage=='deliver':
            need(a.to is not None, '请用 --to 指定新的单条发布目录')
            deliver(a.job,a.to)
        else:
            check(a.job,a.stage,a.notes)
    except (OSError,ValueError) as e:
        sys.exit(str(e))
