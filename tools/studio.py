#!/usr/bin/env python3
"""新建、转写、剪原话、混音、渲染。每条用独立工作目录。"""
import argparse, csv, json, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from work import ROOT, LOCAL, config, env, ff, probe, need, post_text, read, run, save, sha, captions, source_sha
from tracks import resolve_music

def bind(args):
    cfg=config()
    for key in ('bgm','caption_font','title_font','whisper','model'):
        value=getattr(args,key)
        if value:
            if key=='bgm' and value=='project':
                resolve_music('project')
                cfg.pop('KOUGE_BGM',None)
                cfg.pop('KOUGE_BGM_HASH',None)
                continue
            p=Path(value).expanduser().absolute()
            need(p.is_file(), f'{key} 路径不可读')
            cfg['KOUGE_'+key.upper()]=str(p)
            if key=='bgm':
                cfg['KOUGE_BGM_HASH']=sha(p)
    save(LOCAL,cfg)
    print('本机绑定完成',sorted(cfg))


def init(job,source):
    p=Path(source).expanduser().absolute()
    need(p.is_file(),'原片路径不可读，检查外接盘和链接')
    meta=probe(p)
    need(not job.exists(),'工作目录已存在，换一个名字，避免覆盖')
    digest=source_sha(p,fresh=True)
    job.mkdir(parents=True)
    save(job/'source.json',dict(path=str(p),sha256=digest,**meta))
    print('选题表 source 填原片编号',digest[:12])
    for name in ('topics.csv','plan.json','layout.json','checks.json'):
        shutil.copyfile(ROOT/'templates'/name,job/name)
    print('已建档',job,meta)



def invalidate(job, stage):
    """An old review must never present a mix of two builds."""
    page=job/'review.html'
    if page.is_file() or page.is_symlink():
        history=job/'history'
        history.mkdir(exist_ok=True)
        page.replace(history/f'review-{time.time_ns()}.html')
    save(job/'audit.json',dict(passed={},blocked=stage,reason='工程更新后需重新验收'))


def pick(source_job, topic_id, dest):
    """Create a new independent job from one reviewed topic, without rerunning full ASR."""
    import gate, topics
    need(not dest.exists() and not dest.is_symlink(),'该题目录已存在，请用新目录保留旧版本')
    meta=gate.check_source(source_job)
    rows=topics.read_rows(source_job/'topics.csv',topics.TOPICS)
    row=next((r for r in rows if r['id']==topic_id),None)
    need(row is not None,'找不到指定选题 '+topic_id)
    _,issues,_=topics.assess(row)
    need(not issues,' / '.join(issues))
    need(row['source']==read(source_job/'source.json')['sha256'][:12],'选题与原片编号不符')
    need(float(row['end_s'])<=meta['duration']+.05,'选题超出原片时长')
    plan=read(ROOT/'templates/plan.json')
    plan.update(topic_id=topic_id,mode='talk' if row['mode']=='talk' else 'live',
                interview=row['mode']=='call',hook=row['first_words'],source_context=row['scope'],
                facts=row['evidence'],post=dict(title=row['title'],description='',tags=row['tags'].split()))
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        draft=Path(tmp)/'job'
        draft.mkdir()
        for name in ('source.json','source.srt','source.asr.json'):
            shutil.copyfile(source_job/name,draft/name)
        with (draft/'topics.csv').open('w',encoding='utf8',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=topics.TOPICS,extrasaction='ignore')
            writer.writeheader()
            writer.writerow(row)
        save(draft/'plan.json',plan)
        for name in ('checks.json','layout.json'):
            shutil.copyfile(ROOT/'templates'/name,draft/name)
        draft.rename(dest)
    print('已复制选题与完整原片转写。请回听后填入 plan.json 的 segments，并按本题更新 layout.json。',dest)

def transcribe(job,kind,existing):
    src=Path(read(job/'source.json')['path']) if kind=='source' else job/'cut.mp4'
    dst=job/(kind+'.srt')
    settings=env()
    with tempfile.TemporaryDirectory(dir=job) as d:
        base=Path(d)/'speech'
        if existing:
            temp=Path(existing)
            method='import'
        else:
            tool=settings.get('KOUGE_WHISPER') or shutil.which('whisper-cli')
            model=settings.get('KOUGE_MODEL')
            need(tool and model, '先绑定 whisper-cli 与本地中文模型或用 --srt 导入本次转写')
            ff('-i',src,'-map','0:a:0','-ar',16000,'-ac',1,'-c:a','pcm_s16le',base.with_suffix('.wav'))
            run(tool,'-m',model,'-f',base.with_suffix('.wav'),'-l','zh','-osrt','-of',base)
            temp=base.with_suffix('.srt')
            method='whisper.cpp'
        lines=captions(temp,probe(src)['duration'],strict=False)
        if kind=='cut' and existing:
            raw=job/'source.srt'
            parts=read(job/'edl.json')['segments']
            intact=(len(parts)==1 and parts[0]['in']==0 and parts[0]['out']==read(job/'source.json')['duration'])
            need(not temp.samefile(raw) and (intact or sha(temp)!=sha(raw)),
                 '剪后请用精剪音轨重新识别，不能导入原片字幕副本')
        signature=dict(method=method,media=source_sha(src) if kind=='source' else sha(src),
                       srt=sha(temp),lines=len(lines))
        proof=job/(kind+'.asr.json')
        if kind=='cut' and existing and proof.exists():
            previous=read(proof)
            need(previous['media']==signature['media'] or previous['srt']!=signature['srt'],
                 '精剪已经改变，请重新识别，不能导入上一版剪后字幕')
        need(not dst.is_symlink(), '不能写入链接')
        if not proof.exists() or read(proof)!=signature:
            invalidate(job,kind)
        if kind=='cut':
            draft=job/'captions.srt'
            need(not draft.is_symlink(),'字幕草稿不能是链接')
            if draft.exists() and (not proof.is_file() or read(proof)!=signature):
                archive=job/'history'
                archive.mkdir(exist_ok=True)
                backup=archive/(sha(draft)+'.srt')
                if not backup.exists():
                    shutil.copyfile(draft,backup)
                print('剪后版本变化，旧校订已留在 history，请重新校订')
                shutil.copyfile(temp,draft)
        if temp.absolute()!=dst.absolute():
            temp_copy=Path(d)/'new.srt'
            shutil.copyfile(temp,temp_copy)
            temp_copy.replace(dst)
        save(proof,signature)
        if kind=='cut' and not (job/'captions.srt').exists():
            shutil.copyfile(dst,job/'captions.srt')
    print(kind, len(lines),'段',dst)


def cut(job):
    from gate import check_plan
    intervals=check_plan(job)
    source=read(job/'source.json')
    # Seek separately for each retained segment, so a 4 h show need not be transcoded in full.
    # Split commands avoid simultaneously decoding multiple copies of a long recording.
    with tempfile.TemporaryDirectory(dir=job) as d:
        d=Path(d)
        names=[]
        actual=[]
        for i,(a,b) in enumerate(intervals):
            path=d/f'part{i}.mov'
            ff('-ss',f'{a:.6f}','-i',source['path'],'-t',f'{b-a:.6f}',
               '-map','0:v:0','-map','0:a:0','-map_metadata','-1',
               '-vf','scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p',
               '-c:v','libx264','-preset','veryfast','-crf','15',
               '-ar','48000','-af','aresample=async=1:first_pts=0','-c:a','pcm_s16le',path)
            actual.append(probe(path)['duration'])
            names.append('file '+path.name)
        (d/'list.txt').write_text('\n'.join(names)+'\n')
        out=d/'cut.mp4'
        ff('-f','concat','-safe',1,'-i',d/'list.txt','-map','0:v:0','-map','0:a:0',
           '-c:v','copy','-af','aresample=async=1:first_pts=0:min_hard_comp=0.001','-c:a','aac','-b:a','256k','-movflags','+faststart',out)
        info=probe(out)
        need(abs(info['duration']-info['audio_duration'])<=.08,'剪后音画时长偏差超过 80 毫秒，复核切点')
        need(not (job/'cut.mp4').is_symlink(),'剪后路径为链接')
        invalidate(job,'cut')
        out.replace(job/'cut.mp4')
        save(job/'edl.json',dict(source=source['sha256'],segments=read(job/'plan.json')['segments'],
            kept_seconds=actual,cut=sha(job/'cut.mp4'),**info))
    print('原声精剪',info['duration'],'秒，重新转写后校对 captions.srt')


def mix(job,track,gap):
    from audio import mix as build
    path,digest,origin=resolve_music(track)
    invalidate(job,'sound')
    result=build(job/'cut.mp4',path,job,gap,seamless=origin=='builtin')
    need(result['sha256']['music']==digest,'混音期间音乐发生变化，请核对后重试')
    save(job/'music.json',{'track':path.name,'sha256':digest,'source':origin})
    print(path.name, origin, result['measured'])


def render(job):
    import gate
    gate.check(job,'sound')
    preflight(job)
    invalidate(job,'export')
    subprocess.run([sys.executable,str(ROOT/'tools/render.py'),str(job)],env=env(),check=True)
    dest=job/'export/发布信息.txt'
    need(not dest.is_symlink(),'发布文案目标是链接')
    dest.write_text(post_text(read(job/'plan.json')),encoding='utf8')
    save(job/'build.json',gate.build_inputs(job))
    print('四件套已生成，执行 gate.py 检查成片并查看抽帧')


def preflight(job):
    """Catch common layout and font mistakes before spending time on a mix."""
    import render as viz
    from PIL import ImageFont
    from work import privacy
    layout=read(job/'layout.json')
    need(layout!=read(ROOT/'templates/layout.json'), '请用本题画内标题、封面与人物位置替换布局示例')
    viz.lines(layout['title'],'标题')
    viz.lines(layout['cover'],'封面')
    privacy(json.dumps([layout['title'],layout['cover'],layout.get('cards',[])],ensure_ascii=False))
    viz.geometry(layout,round(probe(job/'cut.mp4')['duration']*1000))
    cfg=env()
    for role in ('TITLE','CAPTION'):
        key='KOUGE_'+role+'_FONT'
        path=Path(cfg.get(key,'')).expanduser()
        need(path.is_file(), '缺少字体，请绑定 '+key)
        font=ImageFont.truetype(str(path),63)
        if role=='CAPTION':
            need(font.getname()[0] in {'FZJinLS-B-GB','方正粗金陵简体'},'字幕字体不是金陵体')


def finish(job, track=None, gap=18):
    """Process a proofread job without signing the manual review."""
    import gate
    gate.check(job,'cut')
    stage='版式与字体'
    try:
        preflight(job)
        stage='曲目和混音'
        mix(job,track,gap)
    except (OSError,ValueError,KeyError,TypeError,IndexError,subprocess.CalledProcessError) as e:
        import preview
        save(job/'audit.json',dict(passed=read(job/'audit.json').get('passed',{}),
                                   blocked=stage,reason=str(e)))
        preview.block(job,stage,str(e))
        raise ValueError(f'{stage}未通过 · {e}') from e
    render(job)
    gate.check(job,'export')
    print('待人工复核', job/'review.html')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_subparsers(dest='cmd',required=True)
    b=actions.add_parser('bind')
    for flag in ['bgm','caption-font','title-font','whisper','model']:
        b.add_argument('--'+flag)
    sub={}
    for cmd in ('init','asr','pick','cut','mix','render','finish'):
        sub[cmd]=actions.add_parser(cmd)
        sub[cmd].add_argument('job',type=Path)
    sub['init'].add_argument('source')
    sub['pick'].add_argument('topic_id')
    sub['pick'].add_argument('dest',type=Path)
    sub['asr'].add_argument('kind',choices=('source','cut'))
    sub['asr'].add_argument('--srt',help='导入本轮识别生成的原始 SRT')
    for cmd in ('mix','finish'):
        sub[cmd].add_argument('--music',help='默认使用项目原曲，支持 project、builtin 或单条文件路径')
        sub[cmd].add_argument('--gap',type=float,default=18)
    a=parser.parse_args()
    if a.cmd=='bind':
        return bind(a)
    j=a.job.absolute()
    if a.cmd=='init':
        return init(j,a.source)
    if a.cmd=='pick':
        return pick(j,a.topic_id,a.dest.absolute())
    if a.cmd=='finish':
        return finish(j,a.music,a.gap)
    if a.cmd=='asr':
        return transcribe(j,a.kind,a.srt)
    if a.cmd=='cut':
        return cut(j)
    if a.cmd=='mix':
        return mix(j,a.music,a.gap)
    render(j)

if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,subprocess.CalledProcessError) as e:
        sys.exit('未完成 · '+str(e))
