"""Isolated Metal MOSS inference. No credentials, network, or reference transcripts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import wave
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
MODEL = 'MOSS-Transcribe-Diarize-JA-NSFW-BF16.gguf'
RT = ROOT / 'llama-b12977'
PAIR = SimpleNamespace(
    model_path=ROOT / MODEL,
    mmproj_path=ROOT / ('mmproj-' + MODEL),
    model_sha256='541d07fd47a3cbeab4ffd6c031d6ac0b09bff8031bd868983b7f4e3bd6378bdc',
    mmproj_sha256='671e91c24e2504016d5261661aa05aab90d2645682e78e3756af134c5affbdfc')
sys.path.insert(0, str(ROOT))
from rescue import HANGUL, UNCLEAR, suspect_lines
from dialogue import compact


def repair(rows, wav, work, verify):
    flagged = [rows[i] for i in suspect_lines(rows)]
    held = 0
    if flagged:
        times = [(r['start'],r['end']) for r in flagged]
        (work/'ranges.json').write_text(json.dumps(times))
        emit('日语 MOSS 已释放 · 加载 Qwen3-ASR 复听',46)
        subprocess.run([sys.executable,'-I','-B',ROOT/'rescue.py',wav,str(int(verify))],
            env=dict(os.environ,HF_HUB_OFFLINE='1',OMP_NUM_THREADS='4',WHISPERJAV_DISABLE_UPDATE_CHECK='1'),
            check=True, cwd=work, timeout=120+60*len(times))
        answers = json.loads((work/'backup.json').read_text(encoding='utf-8'))
        for row, answer in zip(flagged,answers,strict=True):
            if not answer or HANGUL.search(answer):
                raise ValueError('invalid fallback transcript')
            row['text'] = answer
            held += int(answer == UNCLEAR)
    return dict(state='done',checked=len(flagged),changed=len(flagged)-held,held=held)


def emit(label, progress):
    print(json.dumps([label,progress],ensure_ascii=False),flush=True)

def transcribe(audio,work,normalize,auto_review):
    sys.path[:0] = [str(ROOT/'src'),str(ROOT/'deps')]
    from core.settings import DEFAULT_SETTINGS,ConfigSnapshot,evaluate_settings
    from core.paths import WorkspacePaths
    from core.gpu import GpuCoordinator
    from asr import worker
    from asr.chunking import analyze_wav_energy, plan_chunk_cuts_detailed,plan_wav_chunk_specs
    from subtitles.planner import plan_source_cues
    class MetalWorker(worker.AsrWorkerManager):
        def _spawn_worker_command(self):
            # Never add the writable project/cache directory to the child's import path.
            entry = 'import sys,runpy;sys.path[:0]=sys.argv[1:];runpy.run_module("asr.worker",run_name="__main__")'
            return [sys.executable,'-I','-B','-c',entry,str(ROOT/'src'),str(ROOT/'deps')]
    def metal(**kwargs):
        from asr.moss_ggml_engine import _GgmlLlamaLibs
        if not _GgmlLlamaLibs(RT).llama.llama_supports_gpu_offload():
            raise RuntimeError('Metal unavailable')
    worker.require_cuda_gpu = metal
    worker.ensure_llama_runtime = lambda *args,**kwargs: RT
    worker.inspect_local_asr_pair = lambda *args,**kwargs: PAIR
    def config(**kwargs):
        values = dict(DEFAULT_SETTINGS,**kwargs)
        return ConfigSnapshot(values,*evaluate_settings(values))
    emit('日语 MOSS · 分析音轨',4)
    if normalize:
        wav = work/'normalized.wav'
        subprocess.run([ROOT.parent/'ensemble-v1/env/bin/ffmpeg','-nostdin','-v','error','-n','-i',audio,
                        '-vn','-sn','-dn','-af','aresample=async=1:first_pts=0,dynaudnorm=f=150:g=15',
                        '-ar','16000','-ac','1','-c:a','pcm_s16le',wav],check=True,timeout=1800)
    else:
        wav = audio
    with wave.open(str(wav),'rb') as f:
        if (f.getframerate(),f.getnchannels(),f.getsampwidth()) != (16000,1,2):
            raise ValueError('expected mono PCM 16 kHz')
    energy = analyze_wav_energy(wav)
    cuts = plan_chunk_cuts_detailed(energy.pause_runs,energy.duration_s,rms=energy.rms,frame_s=energy.frame_s)
    chunks = plan_wav_chunk_specs(wav,[(c.start_s,c.end_s) for c in cuts],cut_kinds=[c.cut_kind for c in cuts])
    def status(key,n,total):
        if key=='asr_loading':
            emit('日语 MOSS · 加载 Metal 模型',5)
        elif key=='asr_transcribing':
            emit(f'日语 MOSS · 听写 {n}/{total}',6+39*n//max(total,1))
    engine = MetalWorker(WorkspacePaths(work.parent),GpuCoordinator())
    try:
        bad = []
        result = engine.transcribe_chunks(chunks,config(),on_stage=status,out_degraded_ranges=bad)
        if bad:
            raise RuntimeError('incomplete MOSS chunks')
        cues = plan_source_cues(result)
    finally:
        engine.shutdown()
    if not cues:
        raise ValueError('no speech detected')
    stats = repair(cues,wav,work,auto_review)
    cues, removed, merged = compact(cues)
    if auto_review:
        from fragments import check
        import japanese
        cues, stats["joined_fragments"] = check(cues, wav, work, emit, stats)
        convert = japanese.dictionary()
        if convert:
            try:
                cues, stats["name_spellings"] = japanese.spelling(cues, convert)
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                emit("片内姓名核对未完成，已保留原文", 48)
    if not cues:
        raise ValueError("no speech detected")
    stats.update(vocalizations=len(removed), repeats=len(merged))
    rows = [
        dict(start=x["start"], end=x["end"], jp=x["text"].strip(),
             zh="［听不清］" if x["text"] == UNCLEAR else "",
             speaker=x.get("speaker"), dual_speaker=bool(x.get("dual_speaker")))
        for x in cues
    ]
    if any(not x['jp'] or not 0<=x['start']<x['end'] or (i and rows[i-1]['end']>x['start']) for i,x in enumerate(rows)):
        raise ValueError('invalid MOSS timeline')
    (work/'result.json').write_text(json.dumps([rows,stats],ensure_ascii=False),encoding='utf-8')
    emit('日语 MOSS · 听写完成',48)

if __name__=='__main__':
    os.umask(0o077)
    transcribe(Path(sys.argv[1]),Path.cwd(),sys.argv[2]=='1',sys.argv[3]=='1')
