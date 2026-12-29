"""Worker adapter. Keep the model process separate from the translation server."""
from . import semantics
from .rescue import HANGUL, UNCLEAR, MODEL, suspect
import unicodedata
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parent
PY=ROOT.parent/'ensemble-v1/env/bin/python'
MODE='studio_moss'


def source_words(source, pattern):
    """Keep Latin words only from the corresponding Japanese cue."""
    if not source or suspect(source):
        return frozenset()
    text = unicodedata.normalize('NFKC', source)
    return frozenset(w.casefold() for w in pattern.findall(text))


def ready():
    return all((ROOT/x).is_file() for x in ('runner.py','src/asr/worker.py','llama-b12977/libllama.dylib',
        'MOSS-Transcribe-Diarize-JA-NSFW-BF16.gguf','mmproj-MOSS-Transcribe-Diarize-JA-NSFW-BF16.gguf')) and PY.is_file() and MODEL.is_file()

def run(audio, checkpoint, normalize, review, cancel, report):
    if cancel.is_set():
        raise RuntimeError('cancelled')
    with tempfile.TemporaryDirectory(dir=checkpoint or Path(audio).parent,prefix='studio-moss-') as temp:
        root=Path(temp)
        work=root/'job'
        work.mkdir()
        # No checkpoints means all caches live under this temporary job.
        if checkpoint:
            work=root
        env={k:v for k,v in os.environ.items() if k in ('HOME','PATH','LANG','TMPDIR','USER')}
        env.update(PYTHONIOENCODING='utf-8',HF_HUB_OFFLINE='1')
        events=queue.Queue()
        with (work/'runner.log').open('wb') as log:
            proc=subprocess.Popen([PY,'-I','-B',ROOT/'runner.py',Path(audio).resolve(),str(int(normalize)),str(int(review))],
                start_new_session=True,cwd=work,env=env,stdout=subprocess.PIPE,stderr=log)
            def stream():
                for line in proc.stdout:
                    try:
                        label,n=json.loads(line)
                        if isinstance(label,str) and isinstance(n,int) and 3<=n<=49:
                            events.put((label,n))
                    except (ValueError,TypeError):
                        pass
            reader=threading.Thread(target=stream,daemon=True)
            reader.start()
            try:
                deadline=time.monotonic()+1200
                while proc.poll() is None:
                    if cancel.wait(.25):
                        raise RuntimeError('cancelled')
                    if time.monotonic()>deadline:
                        raise RuntimeError('日语 MOSS 单段等待超时，已保留可复用断点。')
                    while not events.empty():
                        label,n=events.get()
                        report(label,n,{})
                        deadline=time.monotonic()+1200
                if cancel.is_set():
                    raise RuntimeError('cancelled')
                if proc.returncode:
                    tail=(work/'runner.log').read_bytes()[-1500:]
                    if b'no speech detected' in tail:
                        raise RuntimeError('日语 MOSS 未识别到有效对白，请检查音轨。')
                    if b'incomplete MOSS chunks' in tail:
                        raise RuntimeError('部分听写分段未完整返回，已停止交付，请重试。')
                    raise RuntimeError('日语 MOSS 听写失败，请检查模型、音轨、磁盘和内存后重试。')
                return json.loads((work/'result.json').read_text(encoding='utf-8'))
            finally:
                if proc.poll() is None or proc.returncode:
                    try:
                        os.killpg(proc.pid,signal.SIGTERM)
                        proc.wait(timeout=4)
                    except (ProcessLookupError,subprocess.TimeoutExpired):
                        pass
                    try:
                        os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                reader.join(timeout=2)
                proc.stdout.close()


def validate_translation(segments):
    for row in segments:
        if row['jp']==UNCLEAR:
            row['zh']='［听不清］'
        if not row.get('zh','').strip() or HANGUL.search(row['jp']+row['zh']):
            raise RuntimeError('日语字幕存在空译或残留韩文，已停止交付。')

def context_sensitive(text):
    import re
    return bool(re.search(r'[?？]|先生|あなた|君|俺|僕|私|ちょっと|いや|いい|そう|やめ|大丈夫|ダメ|だめ|ない|何|待って|ほら|あいつ',text))

def review_translation(rows, translate, cancel, progress, *, retry=None):
    """Use a small adjacent-dialogue retranslation only on strong mismatches."""
    import re
    def invalid(s):
        return not s.strip() or HANGUL.search(s) or re.search('[ぁ-んァ-ヶ]',s) or '\ufffd' in s
    def object_error(j,t):
        return (re.search('(?:俺|私|僕)のこと(?:を)?(?:見|み)',j)
                and re.search('看(?:着)?你',t) and '我' not in t)
    count=0
    deadline = time.monotonic() + 90
    for i,r in enumerate(rows):
        if cancel.is_set():
            raise RuntimeError('cancelled')
        t=r['zh']
        if r['jp']==UNCLEAR or not (invalid(t) or object_error(r['jp'],t)):
            continue
        if count >= 24 or time.monotonic() >= deadline:
            break
        count+=1
        progress('上下文核对 · 第 %d 条'%(i+1))
        a,b=max(0,i-1),min(i+2,len(rows))
        if any(x['jp']==UNCLEAR for x in rows[a:b]):
            a,b=i,i+1
        alt=translate([x['jp'] for x in rows[a:b]],
                      [x['zh'] for x in rows[max(0,a-3):a]],
                      [x['jp'] for x in rows[b:b+3]])[i-a].strip()
        if invalid(alt) or len(alt)>max(24,3*len(r['jp'])):
            continue
        if invalid(t) or ('我' in alt and '你' not in alt and not object_error(r['jp'],alt)):
            r['zh']=alt
    # Review fluent mismatches separately. Never borrow a future line or
    # replace part of a group if the isolated result cannot be verified.
    changed = 0
    for a, b, reason in semantics.issues(rows):
        if cancel.is_set():
            raise RuntimeError("cancelled")
        remaining = deadline - time.monotonic()
        if count >= 24 or remaining < 1:
            break
        group = rows[a:b]
        if any(r["jp"] == UNCLEAR or invalid(r["zh"]) for r in group):
            continue
        count += 1
        progress("语义核对 · 第 %d 条" % (a+1))
        src = [r["jp"] for r in group]
        try:
            alt = retry(src, remaining) if retry else translate(src, [], [])
        except (OSError, ValueError, RuntimeError):
            if cancel.is_set():
                raise RuntimeError("cancelled")
            continue
        if cancel.is_set():
            raise RuntimeError("cancelled")
        if (not isinstance(alt, (list, tuple)) or len(alt) != len(group)
                or any(not isinstance(t, str) or invalid(t) or "听不清" in t or "\n" in t
                       or len(t) > max(24, 3*len(j)) for j,t in zip(src, alt))):
            continue
        alt = [t.strip() for t in alt]
        if semantics.supports(reason, group, alt):
            for r,t in zip(group, alt):
                r["zh"] = t
            changed += len(group)
    for r in rows:
        if invalid(r['zh']):
            r['zh']='［听不清］'
    validate_translation(rows)
    return changed
