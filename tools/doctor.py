"""Check local dependencies without installing packages or accessing the network."""
import shutil
import sys
import subprocess
import os
from pathlib import Path
from work import env
from tracks import resolve_music, project_track


def doctor(strict=False):
    hard=[]
    optional=[]
    if sys.version_info<(3,9):
        hard.append('Python 3.9+')
    try:
        import PIL
        from PIL import ImageFont
        if tuple(map(int,PIL.__version__.split('.')[:2]))<(9,2):
            hard.append('Pillow 9.2+')
    except ImportError:
        hard.append('Pillow，运行 python3 -m pip install -r requirements.txt')
        ImageFont=None
    for exe in ['ffmpeg','ffprobe']:
        if not shutil.which(exe):
            hard.append(exe)
    if shutil.which('ffmpeg'):
        for flag,need in [('-encoders',['libx264','aac']),('-filters',['loudnorm','alimiter','aresample','overlay','acrossfade'])]:
            listing=subprocess.check_output(['ffmpeg','-hide_banner',flag],text=True)
            hard.extend('FFmpeg '+item for item in need if item not in listing)
    settings=env()
    try:
        project_track()
        music,digest,origin=resolve_music()
        print('配乐',music.name,origin,digest[:12])
    except (KeyError,ValueError,OSError) as e:
        hard.append(str(e))
    for name in ('CAPTION_FONT','TITLE_FONT','WHISPER','MODEL'):
        k='KOUGE_'+name
        fallback=(shutil.which('whisper-cli') or '') if name=='WHISPER' else ''
        path=Path(settings.get(k,fallback)).expanduser()
        if not path.is_file():
            optional.append(k)
            continue
        if name=='WHISPER' and not os.access(path,os.X_OK):
            optional.append('whisper-cli 不可执行')
        if name.endswith('FONT') and ImageFont:
            try:
                font=ImageFont.truetype(str(path),60).getname()
                print(name,*font)
                if name=='CAPTION_FONT' and font[0] not in ('FZJinLS-B-GB','方正粗金陵简体'):
                    optional.append('字幕字体与金陵体不符')
            except OSError:
                optional.append(k+' 读取失败')
    if optional:
        print('待绑定','、'.join(optional),'。可导入本轮 SRT，正式渲染需要两款字体。')
    if hard:
        print('缺少','、'.join(hard))
    if hard or (strict and optional):
        return 1
    print('基础环境可用。'+('已检测到本机字体、音源和识别工具。' if not optional else '可先运行演示选题与复盘。'))
    return 0


if __name__=='__main__':
    sys.exit(doctor('--strict' in sys.argv))
