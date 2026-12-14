"""Flag meaning-sensitive changes against the post-cut ASR, without auto-correcting."""
import difflib
import re
from work import captions

SENSITIVE = [
    ('数字或单位', r'\d+(?:[.．]\d+)?|[零〇一二两三四五六七八九十百千万亿]+|[%％]|人次|人数|学年'),
    ('条件或否定', r'不|没|无|非|未|不能|仅限|只限|必须|大约|至少|至多|以上|以下|可能|除非|如果'),
    ('招聘与升学', r'招生|招聘|复试|初试|秋招|春招|录取|录用|硕士|本科'),
]


def tokens(rows, pattern):
    return [(m.group(), start) for start,_,text in rows for m in re.finditer(pattern,text)]


def cautions(path, revised, seconds):
    """Compare word order across subtitle boundaries so pure re-segmentation is harmless."""
    raw = captions(path, seconds, strict=False)
    findings=[]
    for label,pattern in SENSITIVE:
        before=tokens(raw,pattern)
        after=tokens(revised,pattern)
        matcher=difflib.SequenceMatcher(None,[t for t,_ in before],[t for t,_ in after],autojunk=False)
        for action,i,j,k,l in matcher.get_opcodes():
            if action=='equal':
                continue
            old,new=before[i:j],after[k:l]
            def display(seq):
                return '、'.join(t for t,_ in seq[:4]) or '空'
            findings.append({'at':min(t for _,t in old+new),
                             'label':'核对'+label,'asr':display(old),'caption':display(new)})
    return sorted(findings,key=lambda row:row['at'])
