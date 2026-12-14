"""Generate the offline listening room for a single verified export."""
import html
from itertools import accumulate
from pathlib import Path
from tempfile import NamedTemporaryFile
from work import ROOT, need, read, sha


def write_page(job, page):
    target=job/'review.html'
    need(not target.is_symlink(),'审片页面不能是链接')
    with NamedTemporaryFile(mode='w',encoding='utf8',dir=job,delete=False) as f:
        f.write(page)
    Path(f.name).replace(target)


def block(job, stage, reason):
    page=job/'review.html'
    if page.is_file() and not page.is_symlink():
        with page.open('rb') as f:
            if '扣哥剪辑 · 审片'.encode() not in f.read(512):
                return
        write_page(job, f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>扣哥剪辑 · 审片暂停</title><main style="font:18px/1.7 system-ui;max-width:680px;margin:10vh auto;color:#143d52">
<h1>本版暂停审片</h1><h2>{html.escape(stage)}未通过</h2><p>{html.escape(reason)}</p>
<p>先解决问题，再运行 export 检查并重新打开本页。请勿使用旧版记录。</p></main></html>""")


def markers(duration, parts, layout, cut, music):
    timeline=[(0,'开口'),(4.8,'第 5 秒')]
    timeline.extend((t-.5,'接缝 '+str(i)) for i,t in enumerate(accumulate(parts[:-1]),1))
    for c in layout.get('cards',[]):
        timeline.extend([(c['start']-.3,'图解进入'),(c['end']-.3,'图解退出')])
    timeline.extend((a-.3,'檀香') for a,b in layout.get('smoke',[]))
    timeline.extend((r['at']-.4,'听辨 '+r['heard']) for r in cut['listen_again'])
    timeline.extend((s-.35,'读速') for s in cut['review_fast_s'])
    timeline.extend((s-.25,'停顿') for s in cut['review_gaps_s'])
    timeline.extend((s-.25,'疑似重复') for s in cut['repeat_s'])
    for entry in cut.get('changed_words',[]):
        label=entry['label']
        if 'asr' in entry and 'caption' in entry:
            label+=f" · {entry['asr']} → {entry['caption']}"
        timeline.append((entry['at']-.4,label))
    joins=music.get('join_times_s') or [music.get('first_join_s')]
    timeline.extend((t-2,'音乐接续 '+str(i)) for i,t in enumerate(joins,1) if t and t<duration)
    timeline.append((duration-2,'结尾'))
    return sorted((max(0,t),label) for t,label in timeline if t<duration)


def create(job, metrics):
    key=metrics['export']['build']
    data=read(job/'checks.json')
    model=read(ROOT/'templates/checks.json')
    if (not isinstance(data,dict) or data.get('build')!=key
        or not isinstance(data.get('items'),dict) or not isinstance(data.get('confirmed'),dict)
        or not isinstance(data.get('open_issues'),list)):
        data=model
    data['build']=key
    prompts=read(ROOT/'templates/questions.json')
    parts=read(job/'edl.json')['kept_seconds']
    timeline=markers(metrics['cut']['duration'],parts,read(job/'layout.json'),
                     metrics['cut'],read(job/'audio.json')['music'])
    draft_id=key+'-'+sha(job/'checks.json')[:16]
    chips=''.join(f'<button type="button" data-time="{max(0,t):.3f}">{html.escape(word)} · {max(0,t):.1f}s</button>'
                  for t,word in timeline)
    esc=lambda s:html.escape(str(s),quote=True)
    rows=''.join(f'<div class="item"><label><span>{i:02d}　{esc(title)}</span><small>{esc(tip)}</small>'
                 f'<textarea required minlength="6" name="{k}" placeholder="写下时间、听到或看到的细节，以及修复结果">{esc(data["items"].get(k,""))}</textarea></label>'
                 f'<label><input type="checkbox" name="pass_{k}" {"checked" if data.get("confirmed",{}).get(k) else ""}> 已实际复核此项</label></div>'
                 for i,(k,(title,tip)) in enumerate(prompts.items(),1))
    frames=''.join(f'<a target="_blank" rel="noopener" href="frames-{i}.jpg">前后对照 {i}</a>　' for i in range(1,2+(len(metrics["export"]["samples"])-1)//5))
    levels=metrics['sound']
    er=metrics['export']
    fields=[('原声 LUFS-I',levels['voice']['lufs']),('配乐 LUFS-I',levels['bed']['lufs']),
            ('终版 LUFS-I',er['final']['lufs']),('真峰值 dBTP',er['final']['dbtp']),
            ('标题中心 Y',er['title_y']),('字幕中心 Y',er['caption_y'])]
    tiles=''.join(f'<div><small>{a}</small><b>{b}</b></div>' for a,b in fields)
    intro=read(job/'audio.json').get('intro',{})
    opening=''
    if 'gap_lu' in intro:
        opening=f"前五秒人声与配乐相差 {esc(intro['gap_lu'])} LU。"
    if 'listen' in intro:
        opening+=f" <strong>{esc(intro['listen'])}</strong>"
    if opening:
        opening=f'<p>{opening} <button type="button" data-time="0">回听开头</button></p>'
    post=esc((job/'export/发布信息.txt').read_text(encoding='utf8'))
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>扣哥剪辑 · 审片</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f5f1;color:#163045;font:16px/1.55 -apple-system,BlinkMacSystemFont,system-ui,sans-serif}}
main{{margin:0 auto;max-width:1240px;padding:30px;display:grid;grid-template-columns:minmax(320px,42fr) 58fr;gap:32px}}
aside{{position:sticky;top:12px;align-self:start;max-height:97vh;overflow:auto}}video{{display:block;width:100%;height:min(59vh,660px);background:#122434;border-radius:14px}}
h1{{margin:.3em 0}}h2{{font-size:21px;margin-top:30px}}a{{color:#036872}}.tag{{font-size:13px;font-weight:bold;color:#076968;letter-spacing:1px}}.metrics{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}}
.metrics div,form>label,.item{{padding:14px;border:1px solid #d9e1df;background:white;border-radius:10px}}
b{{font-size:22px}}small{{display:block;color:#4d6672}}label,.item{{display:block;margin-top:12px}}.item label:first-child{{margin-top:0}}
textarea,input{{width:100%;border:1px solid #b6c9c8;background:#fafcfb;border-radius:6px;font:inherit;padding:9px;margin-top:8px}}
input[type=checkbox]{{width:auto}}textarea{{min-height:78px}}label span{{font-weight:bold}}button{{border:1px solid #c8d7d5;color:#124350;background:#fff;border-radius:6px;padding:8px 10px;margin:4px 3px;cursor:pointer}}
button:hover,.primary{{background:#06685f;color:white}}.primary{{font-size:16px;padding:12px 20px}}.covers{{display:flex;gap:8px;align-items:center}}.covers img{{width:100%}}pre{{white-space:pre-wrap;font:inherit}}audio{{width:100%;height:36px}}
@media(max-width:780px){{main{{grid-template-columns:1fr;padding:16px}}aside{{position:static;max-height:none}}}}
</style>
<main><aside><video controls playsinline preload="metadata" src="export/视频.mp4"></video>
<div><button type="button" data-track="0">同处听终混</button><button type="button" data-track="1">同处听人声</button>
<button type="button" data-track="2">同处听配乐</button></div><small id="player-state" aria-live="polite"></small>
<p class="tag">跳转到重点位置</p><div style="max-height:16vh;overflow:auto">{chips}</div><p>{frames}</p>
<small>只听人声</small><audio controls preload="metadata" src="voice.wav"></audio>
<small>只听配乐 · {esc(read(job/'music.json')['track'])}</small><audio controls preload="metadata" src="bed.wav"></audio>
</aside><section><div class="tag">电气扣哥　/　版本 {key}</div><h1>逐条审片</h1>
<div class="metrics">{tiles}</div>{opening}
<h2>封面与发布信息</h2><div class="covers"><a target="_blank" rel="noopener" style="width:32%" href="export/竖屏封面.jpg"><img alt="竖封" src="export/竖屏封面.jpg"></a><a target="_blank" rel="noopener" style="width:68%" href="export/横屏封面.jpg"><img alt="横封" src="export/横屏封面.jpg"></a></div><pre>{post}</pre>
<h2>听审与画面记录</h2><p>机器已检查格式和抽样画面。请写实际观察，未确认的地方留空。下载记录后将文件交回审片命令。打开对照图不会离开本页。草稿仅缓存在当前浏览器标签页，关闭前请下载。</p>
<form data-build="{key}" data-draft="{draft_id}" autocomplete="off">
<small id="progress" aria-live="polite"></small>
<button type="button" id="restore" hidden>恢复本版草稿</button>
<label>复核人<input name="reviewer" value="{esc(data.get('reviewer',''))}"></label>{rows}
<label>未解决的问题，每行一条<textarea name="issues">{esc(chr(10).join(map(str,data.get('open_issues',[]))))}</textarea></label>
<button type="button" class="primary" id="save">下载本版复核记录</button><span id="state"></span>
</form></section></main>
<script>""" + SCRIPT + """</script></html>"""
    write_page(job,page)


SCRIPT=r"""
const tracks=Array.from(document.querySelectorAll('audio,video'));
const playerState=document.querySelector('#player-state');
let current=tracks[0];
tracks.forEach(x=>x.addEventListener('play',()=>{
  current=x;
  tracks.forEach(y=>{if(y!==x)y.pause()});
}));
async function listen(track,time) {
  tracks.forEach(x=>x.pause());
  playerState.textContent='';
  try {
    track.currentTime=Math.max(0,time);
    await track.play();
  } catch(e) {
    if(e.name!=='AbortError') playerState.textContent='分轨播放失败，请使用本机播放器复听';
  }
}
document.querySelectorAll('[data-time]').forEach(b=>b.onclick=()=>listen(tracks[0],+b.dataset.time));
document.querySelectorAll('[data-track]').forEach(b=>b.onclick=()=>listen(tracks[+b.dataset.track],current.currentTime));
const form=document.querySelector('form'), state=document.querySelector('#state');
const restore=document.querySelector('#restore'), progress=document.querySelector('#progress');
const key='kouge-'+form.dataset.draft;
let changed=false;
function collect(){
  const items=Object.fromEntries(new FormData(form)), reviewer=items.reviewer.trim();
  const open_issues=items.issues.split(/\n/).map(x=>x.trim()).filter(Boolean);
  delete items.issues; delete items.reviewer;
  const confirmed={};
  Object.keys(items).filter(k=>k.startsWith('pass_')).forEach(k=>{confirmed[k.slice(5)]=true;delete items[k]});
  return {confirmed,build:form.dataset.build,reviewer,items,open_issues};
}
function update(cached=''){
  const {items,confirmed,open_issues}=collect(), ids=Object.keys(items);
  const count=ids.filter(k=>confirmed[k] && items[k].trim().length>=6).length;
  progress.textContent='已记录并勾选 '+count+' / '+ids.length+' 项，遗留 '+open_issues.length+' 项。'+cached;
}
try { restore.hidden=!sessionStorage.getItem(key) } catch(e) {}
restore.onclick=()=>{
  try {
    const draft=JSON.parse(sessionStorage.getItem(key));
    if(!draft || draft.build!==form.dataset.build) return;
    form.elements.reviewer.value=draft.reviewer;
    form.elements.issues.value=draft.open_issues.join('\n');
    for(const [k,v] of Object.entries(draft.items)){
      form.elements.namedItem(k).value=v;
      form.elements.namedItem('pass_'+k).checked=!!draft.confirmed[k];
    }
    changed=true; restore.hidden=true; update('已恢复，请下载本版记录。');
  } catch(e) { update('浏览器不支持恢复，请下载后保存。') }
};
form.onsubmit=e=>e.preventDefault();
form.oninput=()=>{
  changed=true; restore.hidden=true; state.textContent='';
  try { sessionStorage.setItem(key,JSON.stringify(collect())); update('本标签页已暂存。') }
  catch(e) { update('浏览器无法暂存，请及时下载。') }
};
window.addEventListener('beforeunload',e=>{if(changed){e.preventDefault();e.returnValue=''}});
document.querySelector('#save').onclick=()=>{
  const content=JSON.stringify(collect(),null,2);
  const link=document.createElement('a');
  link.href=URL.createObjectURL(new Blob([content],{type:'application/json'}));
  link.download='checks-'+form.dataset.build+'.json'; link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),2000);
  state.textContent=' 已请求下载，请确认文件并运行 review 核对';
  changed=false;
};
update();
"""
