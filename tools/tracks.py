"""Resolve the declared score offline. No name search or implicit substitution."""
import os
from pathlib import Path
from work import ROOT, need, read, sha, config


def project_track():
    pref = read(ROOT/'templates/music.json')['preferred']
    path = ROOT/pref['file']
    need(path.resolve().is_relative_to((ROOT/'assets/bgm').resolve()) and
         path.is_file() and not path.is_symlink(), '缺少随项目提供的原曲，请恢复 assets/bgm 中的实体 MP3')
    need(sha(path) == pref['sha256'], '项目中的原曲摘要不符，停止混音，请核对原始 MP3')
    return path, pref['sha256'], 'project'


def resolve_music(choice=None):
    """Explicit per-job input, explicit environment, machine override, project default."""
    if choice == 'project':
        return project_track()
    if choice == 'builtin':
        from music import write_loop
        import tempfile
        path = ROOT/'.local/晚自习.wav'
        path.parent.mkdir(exist_ok=True)
        need(not path.is_symlink(),'备用曲的位置不能是符号链接')
        if not path.exists():
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                draft = Path(tmp)/path.name
                write_loop(draft)
                draft.replace(path)
        return path, sha(path), 'builtin'
    if choice:
        file, expected, origin = choice, None, 'job'
    elif os.environ.get('KOUGE_BGM'):
        file, expected, origin = os.environ['KOUGE_BGM'], os.environ.get('KOUGE_BGM_HASH'), 'env'
    else:
        cfg = config()
        file, expected, origin = cfg.get('KOUGE_BGM'), cfg.get('KOUGE_BGM_HASH'), 'binding'
        # Version 1 bound the exact same recording outside the project.
        if not file or (expected == read(ROOT/'templates/music.json')['preferred']['sha256']
                        and not Path(file).expanduser().is_file()):
            return project_track()
    path = Path(file).expanduser().absolute()
    need(path.is_file(), '指定的配乐不可读，核对本地路径或用 --music project 指定项目原曲')
    digest = sha(path)
    need(not expected or expected == digest, '绑定的音乐内容已变化，核对新曲后重新绑定')
    return path, digest, origin
