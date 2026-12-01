# -*- coding: utf-8 -*-
"""
통화녹음 요약 - 핵심 처리 모듈
  1) 음성 → 글자 (faster-whisper, 무료·로컬)
  2) 화자 구분 (pyannote, 선택 사항·무료)
  3) 요약 (Ollama 로컬 AI, 무료)
  4) 사람별 정리 (마크다운 + HTML 보기 + CSV 목록)
"""
import csv
import html
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path

AUDIO_EXT = {".m4a", ".mp3", ".wav", ".amr", ".3gp", ".aac", ".ogg", ".flac", ".mp4"}

# ──────────────────────────────────────────────
# 1. 파일 이름에서 상대방·날짜 읽기 (갤럭시 통화녹음 형식)
#    예) 통화 녹음 홍길동_241123_095700.m4a
#        Call recording 010-1234-5678_20241123_095700.m4a
# ──────────────────────────────────────────────
_PREFIXES = ["통화 녹음", "통화녹음", "통화 ", "통화_", "Call recording", "Call_recording", "Call ", "Recording"]


def parse_filename(path, mtime=None):
    stem = Path(path).stem.strip()
    for p in _PREFIXES:
        if stem.lower().startswith(p.lower()):
            stem = stem[len(p):].strip(" _-")
            break

    dt = None
    name = stem
    # 끝부분의 날짜/시간 숫자 묶음 찾기
    m = re.search(r"[_\s-]((?:\d{6}|\d{8}))[_\s-]?(\d{4,6})?(?:[_\s-]\d+)?$", stem)
    if m:
        d, t = m.group(1), (m.group(2) or "")
        t = (t + "000000")[:6]
        fmt = "%y%m%d%H%M%S" if len(d) == 6 else "%Y%m%d%H%M%S"
        try:
            dt = datetime.strptime(d + t, fmt)
            name = stem[: m.start()].strip(" _-")
        except ValueError:
            dt = None
    else:
        m2 = re.search(r"[_\s-](\d{12,14})$", stem)  # 20241123095700
        if m2:
            s = m2.group(1)
            try:
                dt = datetime.strptime(s[:14] if len(s) == 14 else s, "%Y%m%d%H%M%S" if len(s) == 14 else "%y%m%d%H%M%S")
                name = stem[: m2.start()].strip(" _-")
            except ValueError:
                pass

    # 같은 사람 파일이 여러 개일 때 붙는 번호 떼기: 홍길동 (2), 홍길동(1), 홍길동_3, 홍길동-2
    prev = None
    while prev != name:
        prev = name
        name = re.sub(r"\s*[\(\[]\s*\d{1,3}\s*[\)\]]\s*$", "", name)
        name = re.sub(r"(?<=\D)[_\-\s]+\d{1,3}$", "", name).strip(" _-")

    if dt is None and mtime:
        dt = datetime.fromtimestamp(mtime)  # 파일 이름에 날짜가 없으면 파일 수정 시각 사용
    if not name:
        name = "알 수 없음"
    return name, dt


def load_contacts_map(path):
    """연락처.txt : '01012345678 = 홍길동' 형식으로 번호를 이름으로 바꿔줌"""
    mapping = {}
    if path and Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            mapping[re.sub(r"\D", "", k) or k.strip()] = v.strip()
    return mapping


def resolve_name(name, contacts):
    digits = re.sub(r"\D", "", name)
    if digits and digits in contacts:
        return contacts[digits]
    return contacts.get(name, name)


# ──────────────────────────────────────────────
# 2. 음성 인식 + 화자 구분
# ──────────────────────────────────────────────
_whisper_cache = {}

CPU_LEVELS = {"적게": 0.25, "절반": 0.5, "많이": 1.0}


def cpu_threads(level="절반"):
    n = os.cpu_count() or 4
    return max(1, int(round(n * CPU_LEVELS.get(level, 0.5))) - (1 if level == "많이" else 0))


def lower_priority():
    """이 프로그램의 우선순위를 '낮음'으로 → 다른 작업을 할 땐 그쪽에 CPU를 양보"""
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
        else:
            os.nice(5)
    except Exception:
        pass


def _patch_av():
    """새 버전 PyAV(15 이상)에서 사라진 metadata_errors 옵션을 빼고 열도록 보정"""
    try:
        import av
    except ImportError:
        return
    orig = av.open
    if getattr(orig, "_patched", False):
        return

    def _open(*a, **k):
        try:
            return orig(*a, **k)
        except TypeError as e:
            if "metadata_errors" in k and "metadata_errors" in str(e):
                k.pop("metadata_errors")
                return orig(*a, **k)
            raise

    _open._patched = True
    av.open = _open


_gpu = {"failed": False}


_dll_added = {"done": False}
EXTRA_DLL_DIRS = []  # 설치형: 앱이 내려받은 그래픽카드 부품 폴더 (app.py 에서 지정)


def _add_nvidia_dll_paths():
    """pip로 설치한 그래픽카드 부품(nvidia-cublas, cudnn) 위치를 윈도우에 알려줌 (프로그램 실행 중 한 번만)"""
    if os.name != "nt" or _dll_added["done"]:
        return
    _dll_added["done"] = True
    import site
    roots = []
    try:
        roots += site.getsitepackages()
    except Exception:
        pass
    bins = []
    for r in roots:
        nv = Path(r) / "nvidia"
        if nv.is_dir():
            bins += list(nv.glob("*/bin"))
    bins += [Path(d) for d in EXTRA_DLL_DIRS if Path(d).is_dir()]
    for bin_dir in bins:
        try:
            os.add_dll_directory(str(bin_dir))
        except Exception:
            pass
        cur = os.environ.get("PATH", "")
        if str(bin_dir) not in cur.split(os.pathsep):
            os.environ["PATH"] = str(bin_dir) + os.pathsep + cur


def _load_whisper(model_size, cpu, use_gpu, log):
    from faster_whisper import WhisperModel
    threads = cpu_threads(cpu)
    if use_gpu:
        log(f"  음성인식 모델 불러오는 중 ({model_size}, 그래픽카드) - 처음엔 다운로드로 몇 분 걸려요")
        return WhisperModel(model_size, device="cuda", compute_type="float16")
    log(f"  음성인식 모델 불러오는 중 ({model_size}, CPU {threads}코어) - 처음엔 다운로드로 몇 분 걸려요")
    return WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=threads)


def _gpu_available():
    if _gpu["failed"]:
        return False
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _run_whisper(model, path):
    segments, info = model.transcribe(
        str(path), language="ko", vad_filter=True, beam_size=1,
        initial_prompt="다음은 한국어 전화 통화 녹음입니다.",
    )
    out = []
    for s in segments:  # 실제 계산은 여기서 일어남
        text = s.text.strip()
        if text:
            out.append({"start": round(s.start, 1), "end": round(s.end, 1), "text": text})
    return out, info.duration


def transcribe(path, model_size="medium", log=print, cpu="절반"):
    _patch_av()
    _add_nvidia_dll_paths()
    use_gpu = _gpu_available()
    key = (model_size, cpu, use_gpu)
    if key not in _whisper_cache:
        _whisper_cache.clear()
        _whisper_cache[key] = _load_whisper(model_size, cpu, use_gpu, log)
    try:
        return _run_whisper(_whisper_cache[key], path)
    except Exception as e:
        msg = str(e).lower()
        if use_gpu and any(w in msg for w in ("cublas", "cudnn", "cuda", ".dll", "gpu")):
            _gpu["failed"] = True
            _whisper_cache.clear()
            log("  그래픽카드 부품이 없어서 CPU로 바꿔 진행해요 ([그래픽카드 가속 설치] 버튼으로 설치하면 더 빨라져요)")
            key = (model_size, cpu, False)
            _whisper_cache[key] = _load_whisper(model_size, cpu, False, log)
            return _run_whisper(_whisper_cache[key], path)
        raise


_diar_pipeline = {}


def diarize(path, hf_token, log=print):
    """pyannote 로 화자 구간 [(start, end, 'SPEAKER_00'), ...] 반환. 실패하면 None."""
    if not hf_token:
        return None
    try:
        import torch
        from faster_whisper import decode_audio
        from pyannote.audio import Pipeline
    except ImportError:
        log("  (화자구분 모듈이 설치되지 않아 AI 추정 방식으로 진행)")
        return None
    try:
        if "p" not in _diar_pipeline:
            log("  화자구분 모델 불러오는 중...")
            try:
                pipe = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", use_auth_token=hf_token)
            except TypeError:
                pipe = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", token=hf_token)
            if pipe is None:
                raise RuntimeError("모델 사용 동의가 필요해요(사용설명서 참고)")
            _diar_pipeline["p"] = pipe
        _patch_av()
        audio = decode_audio(str(path), sampling_rate=16000)
        wav = torch.from_numpy(audio).unsqueeze(0)
        result = _diar_pipeline["p"]({"waveform": wav, "sample_rate": 16000}, min_speakers=2, max_speakers=2)
        return [(t.start, t.end, spk) for t, _, spk in result.itertracks(yield_label=True)]
    except Exception as e:
        log(f"  (화자구분 실패: {e} → AI 추정 방식으로 진행)")
        return None


def assign_speakers(segments, turns):
    """각 문장에 가장 많이 겹치는 화자를 붙임 → '화자1', '화자2'"""
    if not turns:
        return segments
    labels = {}
    for seg in segments:
        best, best_ov = None, 0.0
        for st, en, spk in turns:
            ov = min(seg["end"], en) - max(seg["start"], st)
            if ov > best_ov:
                best, best_ov = spk, ov
        if best is not None:
            if best not in labels:
                labels[best] = f"화자{len(labels) + 1}"
            seg["speaker"] = labels[best]
    return segments


def format_transcript(segments):
    lines = []
    for s in segments:
        t = f"{int(s['start'] // 60):02d}:{int(s['start'] % 60):02d}"
        who = f"{s['speaker']}: " if s.get("speaker") else ""
        lines.append(f"[{t}] {who}{s['text']}")
    return "\n".join(lines)


# ──────────────────────────────────────────────
# 3. 요약 (Ollama)
# ──────────────────────────────────────────────
SUMMARY_PROMPT = """당신은 전화 통화 내용을 정리하는 비서입니다.
아래는 휴대폰 주인('나')이 '{contact}'와(과) 통화한 녹음을 글로 옮긴 것입니다.
{speaker_note}
음성인식 결과라 틀린 글자가 있을 수 있으니 문맥에 맞게 이해하세요.
들은 내용에 없는 것은 지어내지 마세요.

다음 JSON 형식으로만 답하세요(한국어):
{{
  "한줄요약": "통화 전체를 한 문장으로",
  "주요내용": ["핵심 내용 3~7개"],
  "나": ["내(휴대폰 주인)가 한 말·요청·약속 요점"],
  "상대방": ["{contact}이(가) 한 말·요청·약속 요점"],
  "할일": ["통화 후 해야 할 일 (누가 할지 포함). 없으면 빈 목록"],
  "숫자정보": ["날짜·시간·금액·치수·수량 등 숫자로 된 정보. 없으면 빈 목록"],
  "중요도": 1~5 사이 숫자 (5: 계약·견적·금액·납기·시공 일정 약속·클레임처럼 꼭 챙겨야 하는 통화, 3: 일반 업무 협의, 1: 안부·짧은 확인·내용 거의 없음),
  "중요도이유": "중요도를 그렇게 정한 이유 한 줄"
}}

[통화 내용]
{transcript}
"""

MERGE_PROMPT = """아래는 하나의 긴 통화를 여러 부분으로 나눠 각각 정리한 JSON 목록입니다.
같은 형식의 JSON 하나로 합쳐 주세요. 중복은 합치고, 내용에 없는 것은 지어내지 마세요.
형식: {{"한줄요약": "", "주요내용": [], "나": [], "상대방": [], "할일": [], "숫자정보": [], "중요도": 1~5, "중요도이유": ""}}
중요도는 부분들 중 가장 높은 값을 쓰세요.

{parts}
"""

KEYS = ["한줄요약", "주요내용", "나", "상대방", "할일", "숫자정보"]


def ollama_chat(prompt, model, host="http://localhost:11434", timeout=900, threads=None):
    opts = {"temperature": 0.2, "num_ctx": 16384}
    if threads:
        opts["num_thread"] = threads
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "format": "json",
        "stream": False,
        "options": opts,
    }).encode("utf-8")
    req = urllib.request.Request(f"{host}/api/chat", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data["message"]["content"]


def _parse_summary(text):
    try:
        d = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        d = json.loads(m.group(0)) if m else {"한줄요약": text.strip()[:200]}
    out = {}
    for k in KEYS:
        v = d.get(k, "" if k == "한줄요약" else [])
        if k != "한줄요약":
            if isinstance(v, str):
                v = [v] if v.strip() else []
            v = [str(x).strip() for x in v if str(x).strip()]
        out[k] = v if k != "한줄요약" else str(v).strip()
    imp = d.get("중요도")
    try:
        imp = int(re.search(r"\d", str(imp)).group(0))
        out["중요도"] = min(5, max(1, imp))
    except Exception:
        pass
    if d.get("중요도이유"):
        out["중요도이유"] = str(d["중요도이유"]).strip()
    return out


def importance(call):
    """AI가 매긴 중요도(1~5). 예전에 요약한 통화처럼 값이 없으면 내용으로 추정"""
    s = call.get("summary", {})
    v = s.get("중요도")
    if isinstance(v, int) and 1 <= v <= 5:
        return v, s.get("중요도이유", "")
    d = call.get("duration") or 0
    if d < 30:
        return 1, "짧은 통화 (자동 추정)"
    score = 2 + (1 if s.get("할일") else 0) + (1 if len(s.get("숫자정보", [])) >= 2 or d > 300 else 0)
    return min(5, score), "할 일·숫자정보·통화 길이로 자동 추정"


def summarize(transcript, contact, model, has_speakers, host="http://localhost:11434", log=print, chunk_chars=9000,
              threads=None):
    if has_speakers:
        note = "'화자1', '화자2'는 자동으로 구분한 것으로 누가 '나'인지는 표시되지 않았으니 대화 맥락으로 판단하세요."
    else:
        note = "말한 사람이 표시되지 않았으니 대화 맥락으로 누가 한 말인지 판단하세요."

    lines = transcript.splitlines()
    chunks, cur = [], []
    for ln in lines:
        if sum(len(x) for x in cur) + len(ln) > chunk_chars and cur:
            chunks.append("\n".join(cur))
            cur = []
        cur.append(ln)
    if cur:
        chunks.append("\n".join(cur))
    if not chunks:
        return {k: ("" if k == "한줄요약" else []) for k in KEYS}

    parts = []
    for i, ch in enumerate(chunks, 1):
        if len(chunks) > 1:
            log(f"  긴 통화라 나눠서 요약 중 ({i}/{len(chunks)})")
        parts.append(_parse_summary(ollama_chat(
            SUMMARY_PROMPT.format(contact=contact, speaker_note=note, transcript=ch), model, host, threads=threads)))
    if len(parts) == 1:
        return parts[0]
    merged = ollama_chat(MERGE_PROMPT.format(parts=json.dumps(parts, ensure_ascii=False, indent=1)), model, host,
                         threads=threads)
    return _parse_summary(merged)


def check_ollama(model, host="http://localhost:11434"):
    """(정상여부, 메시지)"""
    try:
        with urllib.request.urlopen(f"{host}/api/tags", timeout=5) as r:
            tags = json.loads(r.read().decode("utf-8"))
    except Exception:
        return False, "Ollama가 실행되어 있지 않아요. Ollama를 설치·실행한 뒤 다시 시도하세요."
    names = [m.get("name", "") for m in tags.get("models", [])]
    if not any(n == model or n.split(":")[0] == model or n == model + ":latest" for n in names):
        return False, f"요약 모델 '{model}'이 없어요. 명령 프롬프트에서  ollama pull {model}  을 실행하세요."
    return True, "OK"


# ──────────────────────────────────────────────
# 4. 결과 저장 · 사람별 정리
# ──────────────────────────────────────────────
def _safe(name):
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "알 수 없음"


def save_call(out_dir, record):
    d = Path(out_dir) / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / (_safe(record["file_id"]) + ".json")).write_text(
        json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    t = Path(out_dir) / "통화원문"
    t.mkdir(parents=True, exist_ok=True)
    (t / (_safe(record["file_id"]) + ".txt")).write_text(
        f"상대방: {record['contact']}\n일시: {record['datetime']}\n파일: {record['file']}\n\n{record['transcript']}",
        encoding="utf-8-sig")


def load_calls(out_dir):
    d = Path(out_dir) / "data"
    calls = []
    if d.exists():
        for f in d.glob("*.json"):
            try:
                calls.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                pass
    return calls


def processed_ids(out_dir):
    return {c["file_id"] for c in load_calls(out_dir)}


def _dur(sec):
    sec = int(sec or 0)
    return f"{sec // 60}분 {sec % 60}초" if sec >= 60 else f"{sec}초"


def build_reports(out_dir, mobile_dir="", log=print):
    out_dir = Path(out_dir)
    calls = load_calls(out_dir)
    calls.sort(key=lambda c: c.get("datetime") or "", reverse=True)
    people = {}
    for c in calls:
        people.setdefault(c["contact"], []).append(c)

    # 사람별 마크다운
    pdir = out_dir / "사람별"
    pdir.mkdir(parents=True, exist_ok=True)
    for old in pdir.glob("*.md"):
        old.unlink()
    for person, cs in people.items():
        L = [f"# {person}", "", f"통화 {len(cs)}건", ""]
        todos = [(c["datetime"][:10], t) for c in cs for t in c["summary"].get("할일", [])]
        if todos:
            L += ["## 모아 본 할 일", ""] + [f"- [ ] ({d}) {t}" for d, t in todos] + [""]
        for c in cs:
            s = c["summary"]
            L += [f"## {c['datetime'][:16].replace('T', ' ')}  ({_dur(c.get('duration'))})", "",
                  f"**{s.get('한줄요약', '')}**", ""]
            for k in ["주요내용", "나", "상대방", "할일", "숫자정보"]:
                if s.get(k):
                    title = {"나": "내가 한 말", "상대방": f"{person}이(가) 한 말"}.get(k, k)
                    L += [f"### {title}"] + [f"- {x}" for x in s[k]] + [""]
            L += [f"원문: 통화원문/{_safe(c['file_id'])}.txt", "", "---", ""]
        (pdir / f"{_safe(person)}.md").write_text("\n".join(L), encoding="utf-8-sig")

    # 전체 목록 CSV (엑셀에서 열림)
    with open(out_dir / "전체목록.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["일시", "상대방", "통화시간", "중요도", "한줄요약", "할일", "숫자정보", "파일"])
        for c in calls:
            s = c["summary"]
            w.writerow([c["datetime"][:16].replace("T", " "), c["contact"], _dur(c.get("duration")),
                        importance(c)[0],
                        s.get("한줄요약", ""), " / ".join(s.get("할일", [])),
                        " / ".join(s.get("숫자정보", [])), c["file"]])

    # HTML 보기
    (out_dir / "요약보기.html").write_text(_html(calls, load_keep_ids(mobile_dir)), encoding="utf-8")
    if mobile_dir:
        try:
            save_mobile_data(calls, mobile_dir)
            log(f"휴대폰용 데이터 저장 → {mobile_dir}")
        except Exception as e:
            log(f"휴대폰용 데이터 저장 실패: {e}")
    return len(calls), len(people)


MOBILE_FILE = "통화요약_data.json"


def save_mobile_data(calls, mobile_dir):
    """구글 드라이브 폴더에 요약 데이터를 저장 → 휴대폰 앱(Apps Script)이 읽어감"""
    d = Path(mobile_dir)
    d.mkdir(parents=True, exist_ok=True)
    data = _viewer_data(sorted(calls, key=lambda c: c.get("datetime") or "", reverse=True))
    tmp = d / (MOBILE_FILE + ".tmp")
    tmp.write_text(json.dumps({"updated": f"{datetime.now():%Y-%m-%d %H:%M}", "calls": data},
                              ensure_ascii=False).replace("</", "<\\/"), encoding="utf-8")
    os.replace(tmp, d / MOBILE_FILE)


def _viewer_data(calls):
    data = []
    for c in calls:
        imp, why = importance(c)
        s = c.get("summary", {})
        data.append({
            "id": c.get("file_id", ""), "p": c.get("contact", ""), "dt": (c.get("datetime") or "")[:16],
            "dur": int(c.get("duration") or 0), "imp": imp, "why": why,
            "one": s.get("한줄요약", ""), "main": s.get("주요내용", []), "me": s.get("나", []),
            "you": s.get("상대방", []), "todo": s.get("할일", []), "num": s.get("숫자정보", []),
            "tr": c.get("transcript", ""), "ar": bool(c.get("archived_path")),
        })
    return data


def _html(calls, keep_ids=()):
    js = json.dumps(_viewer_data(calls), ensure_ascii=False).replace("</", "<\\/")
    kj = json.dumps(sorted(keep_ids), ensure_ascii=False).replace("</", "<\\/")
    return VIEWER_HTML.replace("/*KEEP*/[]", kj).replace("/*DATA*/[]", js).replace("{UPDATED}", f"{datetime.now():%Y-%m-%d %H:%M}")


VIEWER_HTML = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>통화 요약</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;background:#f4f5f7;color:#222;display:flex;height:100vh;font-size:14px}
nav{width:270px;background:#fff;border-right:1px solid #e3e5e8;display:flex;flex-direction:column}
nav h1{font-size:16px;padding:16px 16px 4px;margin:0}
nav .upd{font-size:11px;color:#999;padding:0 16px 10px}
.tabs{display:flex;margin:0 12px;background:#f0f1f3;border-radius:8px;padding:3px}
.tabs button{flex:1;border:0;background:none;padding:7px 0;border-radius:6px;cursor:pointer;font:inherit;color:#555}
.tabs button.on{background:#fff;color:#111;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}
nav input{margin:10px 12px;padding:8px;border:1px solid #ddd;border-radius:6px;font:inherit}
#list{overflow:auto;flex:1}
#list a{display:flex;justify-content:space-between;align-items:center;padding:9px 16px;text-decoration:none;color:#222;border-left:3px solid transparent;cursor:pointer}
#list a small{display:block;font-size:12px;color:#888;margin-top:2px}
#list a.on{background:#eef3ff;border-left-color:#3b6df0}
#list .dot{font-size:11px;padding:2px 6px;border-radius:10px;background:#fde8e8;color:#c0392b;white-space:nowrap}
main{flex:1;overflow:auto;padding:20px 28px}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:#fff;border:1px solid #e3e5e8;border-radius:10px;padding:10px 12px;margin-bottom:14px;position:sticky;top:0;z-index:2}
.bar select,.bar input[type=search]{padding:6px 8px;border:1px solid #ddd;border-radius:6px;font:inherit;background:#fff}
.bar input[type=search]{flex:1;min-width:160px}
.bar label{display:flex;align-items:center;gap:4px;color:#444;white-space:nowrap}
.bar .reset{border:0;background:none;color:#3b6df0;cursor:pointer;font:inherit}
h2{margin:6px 0 12px;font-size:20px}
.cnt{color:#888;font-size:13px;font-weight:normal;margin-left:6px}
.grp{font-size:13px;color:#666;font-weight:600;margin:18px 0 8px}
article{background:#fff;border:1px solid #e3e5e8;border-radius:10px;padding:16px 18px;margin-bottom:12px;max-width:980px}
article.i5{border-left:4px solid #e74c3c}article.i4{border-left:4px solid #f39c12}
article header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;font-size:13px;color:#666}
article header .who{font-weight:600;color:#3b6df0;cursor:pointer}
.stars{color:#f5a623;letter-spacing:1px;cursor:help}.stars i{color:#ddd;font-style:normal}
.pin{margin-left:auto;border:1px solid #ddd;background:#fff;border-radius:14px;padding:3px 10px;font:inherit;font-size:12px;color:#555;cursor:pointer;white-space:nowrap}
.pin.on{background:#fff4c2;border-color:#f0c419;color:#7a5b00;font-weight:600}
.pin[disabled]{cursor:default}
.pin small{font-weight:normal;color:#8a7a3a}
article.kept{box-shadow:0 0 0 2px #f0c419 inset}
.one{font-size:15px;font-weight:600;margin:8px 0 10px;line-height:1.5}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.blk{background:#fafbfc;border-radius:8px;padding:6px 12px}.blk.todo{background:#fff7e6}
.blk h4{margin:4px 0;font-size:12px;color:#666}
.blk ul{margin:4px 0;padding-left:18px;line-height:1.55}
details{margin-top:8px;font-size:13px}
pre{white-space:pre-wrap;background:#f7f7f7;padding:10px;border-radius:6px;max-height:400px;overflow:auto;font-family:inherit}
mark{background:#fff3a0;padding:0}
.empty{color:#888;padding:40px 0;text-align:center}
@media(max-width:760px){body{flex-direction:column;height:auto}nav{width:100%;max-height:45vh}main{padding:12px}.grid{grid-template-columns:1fr}}
</style></head><body>
<nav>
  <h1>통화 요약</h1><div class="upd">마지막 정리 {UPDATED}</div>
  <div class="tabs"><button data-m="person">사람별</button><button data-m="date">날짜별</button><button data-m="all">전체</button></div>
  <input id="lq" type="search" placeholder="목록에서 찾기">
  <div id="list"></div>
</nav>
<main>
  <div class="bar">
    <input id="q" type="search" placeholder="내용 검색 (예: 견적, 시공, 금액)">
    <select id="period"><option value="0">전체 기간</option><option value="1">오늘</option><option value="7">최근 7일</option><option value="30">최근 30일</option><option value="90">최근 3개월</option></select>
    <select id="imp"><option value="1">중요도 전체</option><option value="3">★3 이상</option><option value="4">★4 이상</option><option value="5">★5만</option></select>
    <label><input type="checkbox" id="todo"> 할 일 있는 통화만</label>
    <label><input type="checkbox" id="kept"> 📌 보관한 통화만</label>
    <select id="sort"><option value="new">최신순</option><option value="old">오래된순</option><option value="imp">중요도순</option><option value="len">통화 길이순</option></select>
    <button class="reset" id="reset">초기화</button>
  </div>
  <div id="out"></div>
</main>
<script>
const D=/*DATA*/[];
let K=new Set(/*KEEP*/[]);
const CAN_PIN=typeof google!=='undefined'&&google.script&&google.script.run;
const $=id=>document.getElementById(id);
const st={mode:'person',sel:'',q:'',period:'0',imp:'1',todo:false,kept:false,sort:'new'};
try{Object.assign(st,JSON.parse(localStorage.getItem('callview')||'{}'))}catch(e){}
const save=()=>{try{localStorage.setItem('callview',JSON.stringify(st))}catch(e){}};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const hl=s=>{s=esc(s);if(!st.q)return s;const k=esc(st.q).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');return s.replace(new RegExp(k,'gi'),m=>'<mark>'+m+'</mark>')};
const dur=n=>n>=60?Math.floor(n/60)+'분 '+(n%60)+'초':n+'초';
const day=dt=>dt.slice(0,10);
const WD='일월화수목금토';
const dayLabel=d=>{if(!d)return '날짜 없음';const t=new Date(d+'T00:00');const today=new Date();today.setHours(0,0,0,0);
  const diff=Math.round((today-t)/864e5);const base=d.slice(5).replace('-','월 ')+'일 ('+WD[t.getDay()]+')';
  return diff===0?'오늘 · '+base:diff===1?'어제 · '+base:d.slice(0,4)+'년 '+base};
const stars=(n,why)=>'<span class="stars" title="'+esc(why||'')+'">'+'★'.repeat(n)+'<i>'+'★'.repeat(5-n)+'</i></span>';

function filtered(){
  const q=st.q.trim().toLowerCase(),now=new Date();now.setHours(0,0,0,0);
  return D.filter(c=>{
    if(c.imp<+st.imp)return false;
    if(st.todo&&!c.todo.length)return false;
    if(st.kept&&!K.has(c.id))return false;
    if(+st.period){const t=new Date(day(c.dt)+'T00:00');if(isNaN(t)||(now-t)/864e5>=+st.period)return false}
    if(q){const hay=[c.p,c.one,...c.main,...c.me,...c.you,...c.todo,...c.num,c.tr].join(' ').toLowerCase();if(!hay.includes(q))return false}
    return true});
}
function sorted(a){
  const f={new:(x,y)=>y.dt.localeCompare(x.dt),old:(x,y)=>x.dt.localeCompare(y.dt),
    imp:(x,y)=>y.imp-x.imp||y.dt.localeCompare(x.dt),len:(x,y)=>y.dur-x.dur};
  return a.slice().sort(f[st.sort]);
}
function card(c){
  const blk=(t,arr,cls)=>arr.length?'<div class="blk'+(cls||'')+'"><h4>'+t+'</h4><ul>'+arr.map(x=>'<li>'+hl(x)+'</li>').join('')+'</ul></div>':'';
  const on=K.has(c.id);
  const pin=(CAN_PIN||on)?'<button class="pin'+(on?' on':'')+'" data-id="'+esc(c.id)+'"'+(CAN_PIN?'':' disabled')+'>📌 '+(on?'보관됨'+(c.ar?' <small>· PC 저장</small>':''):'중요 보관')+'</button>':'';
  return '<article class="i'+c.imp+(on?' kept':'')+'"><header><span class="who" data-p="'+esc(c.p)+'">'+esc(c.p)+'</span><span>'+esc(c.dt.replace('T',' '))+'</span><span>'+dur(c.dur)+'</span>'+stars(c.imp,c.why)+pin+'</header>'
   +'<p class="one">'+hl(c.one)+'</p><div class="grid">'+blk('주요내용',c.main)+blk('내가 한 말',c.me)+blk(esc(c.p),c.you)+blk('할 일',c.todo,' todo')+blk('숫자정보',c.num)+'</div>'
   +'<details><summary>통화 원문 보기</summary><pre>'+hl(c.tr)+'</pre></details></article>';
}
function render(){
  document.querySelectorAll('.tabs button').forEach(b=>b.classList.toggle('on',b.dataset.m===st.mode));
  ['q','period','imp','sort'].forEach(k=>$(k).value=st[k]);$('todo').checked=st.todo;$('kept').checked=st.kept;
  const F=filtered();
  // 왼쪽 목록
  const lq=$('lq').value.trim();let items=[];
  if(st.mode==='person'){const m={};F.forEach(c=>{(m[c.p]=m[c.p]||[]).push(c)});
    items=Object.entries(m).map(([k,v])=>({k,label:k,last:v.reduce((a,b)=>a.dt>b.dt?a:b).dt,hi:v.filter(x=>x.imp>=4).length})).map(i=>Object.assign(i,{sub:m[i.k].length+'건 · 최근 '+day(i.last)}))
      .sort((a,b)=>b.last.localeCompare(a.last));}
  else if(st.mode==='date'){const m={};F.forEach(c=>{(m[day(c.dt)]=m[day(c.dt)]||[]).push(c)});
    items=Object.entries(m).map(([k,v])=>({k,label:dayLabel(k),sub:v.length+'건 · '+[...new Set(v.map(x=>x.p))].slice(0,3).join(', '),hi:v.filter(x=>x.imp>=4).length})).sort((a,b)=>b.k.localeCompare(a.k));}
  if(st.mode!=='all'&&st.sel&&!items.some(i=>i.k===st.sel))st.sel='';
  $('lq').style.display=st.mode==='all'?'none':'';
  $('list').innerHTML=st.mode==='all'?'':('<a data-k="" class="'+(st.sel?'':'on')+'"><span><b>전체</b><small>'+F.length+'건</small></span></a>'
    +items.filter(i=>!lq||i.label.includes(lq)).map(i=>'<a data-k="'+esc(i.k)+'" class="'+(i.k===st.sel?'on':'')+'"><span><b>'+esc(i.label)+'</b><small>'+esc(i.sub)+'</small></span>'+(i.hi?'<span class="dot">중요 '+i.hi+'</span>':'')+'</a>').join(''));
  // 오른쪽 카드
  let show=F,title='전체 통화';
  if(st.mode==='person'&&st.sel){show=F.filter(c=>c.p===st.sel);title=st.sel}
  if(st.mode==='date'&&st.sel){show=F.filter(c=>day(c.dt)===st.sel);title=dayLabel(st.sel)}
  show=sorted(show);
  let html='<h2>'+esc(title)+'<span class="cnt">'+show.length+'건</span></h2>';
  if(!show.length)html+='<div class="empty">조건에 맞는 통화가 없어요</div>';
  else if(st.mode==='date'&&!st.sel&&(st.sort==='new'||st.sort==='old')){let g='';show.forEach(c=>{if(day(c.dt)!==g){g=day(c.dt);html+='<div class="grp">'+dayLabel(g)+'</div>'}html+=card(c)})}
  else if(st.mode==='person'&&!st.sel&&(st.sort==='new'||st.sort==='old')){const order=[...new Set(show.map(c=>c.p))];order.forEach(p=>{html+='<div class="grp">'+esc(p)+'</div>';show.filter(c=>c.p===p).forEach(c=>html+=card(c))})}
  else html+=show.map(card).join('');
  $('out').innerHTML=html;save();
}
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{st.mode=b.dataset.m;st.sel='';render()});
$('list').onclick=e=>{const a=e.target.closest('a');if(a){st.sel=a.dataset.k;render();$('out').scrollIntoView()}};
$('out').onclick=e=>{
  const pb=e.target.closest('.pin');
  if(pb){if(!CAN_PIN||pb.dataset.busy)return;const id=pb.dataset.id,on=!K.has(id);
    if(!on&&!confirm('중요 보관을 해제할까요?\n(이미 PC 보관 폴더에 복사된 파일은 지워지지 않아요)'))return;
    pb.dataset.busy=1;pb.textContent='저장 중...';
    google.script.run.withSuccessHandler(list=>{K=new Set(list);render()})
      .withFailureHandler(err=>{alert('저장하지 못했어요: '+(err&&err.message||err));render()}).toggleKeep(id,on);
    return}
  const w=e.target.closest('.who');if(w){st.mode='person';st.sel=w.dataset.p;render()}};
$('lq').oninput=render;
let tm;$('q').oninput=e=>{clearTimeout(tm);tm=setTimeout(()=>{st.q=e.target.value;render()},200)};
['period','imp','sort'].forEach(k=>$(k).onchange=e=>{st[k]=e.target.value;render()});
$('todo').onchange=e=>{st.todo=e.target.checked;render()};
$('kept').onchange=e=>{st.kept=e.target.checked;render()};
$('reset').onclick=()=>{Object.assign(st,{sel:'',q:'',period:'0',imp:'1',todo:false,kept:false,sort:'new'});$('lq').value='';render()};
render();
</script></body></html>"""


# ──────────────────────────────────────────────
# 5. 전체 실행
# ──────────────────────────────────────────────
def find_audio(folder):
    return sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in AUDIO_EXT and p.is_file())


def process_folder(in_dir, out_dir, whisper_model="medium", llm_model="gemma3:4b",
                   hf_token="", contacts_file="", redo=False, log=print, stop=lambda: False,
                   quiet=False, cpu="절반", mobile_dir=""):
    """quiet=True(자동 감시 모드): 새 파일이 없으면 아무 말 없이 끝냄"""
    import time
    files = find_audio(in_dir)
    done = set() if redo else processed_ids(out_dir)
    contacts = load_contacts_map(contacts_file)
    todo = []
    for f in files:
        st = f.stat()
        if time.time() - st.st_mtime < 30:  # 아직 복사·동기화 중인 파일은 다음 차례에
            continue
        fid = f.stem + "_" + str(int(st.st_size))
        if fid not in done:
            todo.append((f, fid))
    if quiet and not todo:
        return None
    if quiet:
        log(f"\n[{datetime.now():%m-%d %H:%M}] 새 녹음 {len(todo)}개 발견")
    else:
        log(f"음성파일 {len(files)}개 중 새로 처리할 파일 {len(todo)}개")

    new_n = 0
    for i, (f, fid) in enumerate(todo, 1):
        if stop():
            log("중지했어요.")
            break
        raw_name, dt = parse_filename(f, f.stat().st_mtime)
        contact = resolve_name(raw_name, contacts)
        log(f"\n[{i}/{len(todo)}] {f.name}  →  {contact}")
        try:
            import time as _t
            t0 = _t.time()
            log("  글자로 옮기는 중...")
            segs, duration = transcribe(f, whisper_model, log, cpu=cpu)
            log(f"  → 통화 {_dur(duration)}를 {_dur(_t.time() - t0)}만에 글로 옮김")
            turns = diarize(f, hf_token, log)
            segs = assign_speakers(segs, turns)
            transcript = format_transcript(segs)
            if not transcript.strip():
                log("  말소리가 없어서 건너뜀")
                continue
            log("  요약하는 중...")
            t1 = _t.time()
            summary = summarize(transcript, contact, llm_model, bool(turns), log=log, threads=cpu_threads(cpu))
            log(f"  → 요약 {_dur(_t.time() - t1)} 걸림")
            save_call(out_dir, {
                "file_id": fid, "file": f.name, "contact": contact,
                "datetime": dt.isoformat() if dt else "", "duration": duration,
                "transcript": transcript, "summary": summary,
            })
            new_n += 1
            log(f"  완료: {summary.get('한줄요약', '')}")
        except Exception as e:
            log(f"  오류: {e}")

    n_calls, n_people = build_reports(out_dir, mobile_dir, log)
    log(f"\n정리 완료 - 통화 {n_calls}건, {n_people}명")
    return n_calls, n_people, new_n


# ──────────────────────────────────────────────
# 6. 오래된 녹음파일 정리 (요약이 끝난 파일만)
# ──────────────────────────────────────────────
def months_ago(n, now=None):
    now = now or datetime.now()
    y, m = now.year, now.month - n
    while m <= 0:
        m += 12
        y -= 1
    import calendar
    d = min(now.day, calendar.monthrange(y, m)[1])
    return now.replace(year=y, month=m, day=d)


def _to_recycle_bin(path):
    """윈도우 휴지통으로 보내기 (복구 가능)"""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    op = SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = str(Path(path).resolve()) + "\0\0"
    op.fFlags = 0x40 | 0x10 | 0x04 | 0x400  # 휴지통 허용 | 확인창 없음 | 조용히 | 오류창 없음
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or Path(path).exists():
        raise OSError(f"휴지통으로 보내기 실패 (코드 {rc})")


KEEP_FILE = "보관목록.json"


def load_keep_ids(mobile_dir):
    """웹앱에서 📌 누른 통화 목록 (구글 드라이브의 보관목록.json)"""
    if not mobile_dir:
        return set()
    f = Path(mobile_dir) / KEEP_FILE
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        return {str(x) for x in (d.get("ids", []) if isinstance(d, dict) else d)}
    except Exception:
        return set()


def keep_ids(out_dir, mobile_dir="", auto5=False):
    """보관 대상: 웹앱에서 📌 누른 통화 (+ 설정 시 AI 중요도 ★5)"""
    ids = load_keep_ids(mobile_dir)
    if auto5:
        ids |= {c["file_id"] for c in load_calls(out_dir) if importance(c)[0] >= 5}
    return ids


def protected_ids(out_dir, mobile_dir="", auto5=False):
    """자동 삭제에서 잠시 빼둘 통화: 보관 대상인데 아직 보관 폴더에 복사가 안 된 것만.
    복사가 끝나면 원본(통화녹음 폴더·드라이브·휴대폰)은 다른 통화처럼 기간이 지나면 지워짐"""
    ids = keep_ids(out_dir, mobile_dir, auto5)
    if not ids:
        return set()
    done = {c["file_id"] for c in load_calls(out_dir)
            if c.get("archived_path") and Path(c["archived_path"]).exists()}
    return ids - done


def archive_important(in_dir, out_dir, mobile_dir="", archive_dir="", auto5=False, log=print):
    """중요 통화의 원본 음성파일을 보관 폴더에 복사 (사람별 하위 폴더). 새로 복사한 개수 반환"""
    import shutil
    if not archive_dir:
        return 0
    ids = keep_ids(out_dir, mobile_dir, auto5)
    if not ids:
        return 0
    data_dir = Path(out_dir) / "data"
    todo = []
    for c in load_calls(out_dir):
        if c["file_id"] not in ids:
            continue
        ap = c.get("archived_path")
        if ap and Path(ap).exists():
            continue
        todo.append(c)
    if not todo:
        return 0
    audio = {}
    for f in find_audio(in_dir):
        try:
            audio[f.stem + "_" + str(int(f.stat().st_size))] = f
        except OSError:
            pass
    n = 0
    for c in todo:
        src = audio.get(c["file_id"])
        rec_file = data_dir / (_safe(c["file_id"]) + ".json")
        if not src:
            if not c.get("archive_missing"):
                log(f"  📌 보관 실패: {c['contact']} {c.get('datetime', '')[:10]} 원본 파일이 이미 없어요")
                c["archive_missing"] = True
                rec_file.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
            continue
        dest_dir = Path(archive_dir) / _safe(c["contact"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists() and dest.stat().st_size != src.stat().st_size:
            dest = dest_dir / f"{src.stem}_{c['file_id'][-6:]}{src.suffix}"
        try:
            if not dest.exists():
                shutil.copy2(src, dest)
            c["archived_path"] = str(dest)
            c.pop("archive_missing", None)
            rec_file.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
            n += 1
            log(f"  📌 중요 통화 보관: {c['contact']} {c.get('datetime', '')[:10]} → {dest}")
        except Exception as e:
            log(f"  📌 보관 실패: {src.name} ({e})")
    return n


def old_files(in_dir, out_dir, months=3, protect=()):
    """보관기간이 지났고 요약까지 끝난 녹음파일 목록 [(경로, 통화일시)] - 중요 보관 통화는 제외"""
    cutoff = months_ago(months)
    done = processed_ids(out_dir)
    result = []
    for f in find_audio(in_dir):
        st = f.stat()
        fid = f.stem + "_" + str(int(st.st_size))
        if fid not in done:
            continue  # 요약 안 된 파일은 절대 지우지 않음
        if fid in protect:
            continue  # 📌 보관 대상인데 아직 보관 폴더에 복사 전 → 복사 후에 지움
        _, dt = parse_filename(f, st.st_mtime)
        if dt and dt < cutoff:
            result.append((f, dt))
    return result


def cleanup_old(in_dir, out_dir, months=3, recycle=True, log=print, protect=()):
    targets = old_files(in_dir, out_dir, months, protect)
    if not targets:
        return 0
    log(f"\n{months}개월 지난 녹음 {len(targets)}개 정리 ({'휴지통으로' if recycle else '완전 삭제'})")
    rec = Path(out_dir) / "삭제기록.csv"
    new = not rec.exists()
    n = 0
    with open(rec, "a", newline="", encoding="utf-8-sig") as fp:
        w = csv.writer(fp)
        if new:
            w.writerow(["삭제일시", "통화일시", "파일", "방식"])
        for f, dt in targets:
            try:
                if recycle:
                    _to_recycle_bin(f)
                else:
                    f.unlink()
                w.writerow([f"{datetime.now():%Y-%m-%d %H:%M}", f"{dt:%Y-%m-%d %H:%M}", str(f),
                            "휴지통" if recycle else "완전삭제"])
                n += 1
                log(f"  삭제: {f.name}")
            except Exception as e:
                log(f"  삭제 실패: {f.name} ({e})")
    return n


# ──────────────────────────────────────────────
# 7. 설치 도우미 (Ollama · 그래픽카드 가속)
# ──────────────────────────────────────────────
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def find_ollama_exe():
    import shutil
    p = shutil.which("ollama")
    if p:
        return p
    cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(cand) if cand.exists() else None


def ollama_status(model, host="http://localhost:11434"):
    """'ok' | 'not_installed' | 'not_running' | 'no_model'"""
    ok, msg = check_ollama(model, host)
    if ok:
        return "ok"
    if "모델" in msg:
        return "no_model"
    return "not_running" if find_ollama_exe() else "not_installed"


def start_ollama(wait=20):
    """설치돼 있지만 꺼져 있는 Ollama 켜기"""
    import subprocess
    import time
    exe = find_ollama_exe()
    if not exe:
        return False
    tray_app = Path(exe).parent / "ollama app.exe"
    try:
        if tray_app.exists():
            subprocess.Popen([str(tray_app)], creationflags=NO_WINDOW)
        else:
            subprocess.Popen([exe, "serve"], creationflags=NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    for _ in range(wait):
        time.sleep(1)
        try:
            with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2):
                return True
        except Exception:
            pass
    return False


def pull_model(model, log=print):
    """ollama pull <model> - 진행률을 로그로"""
    import subprocess
    exe = find_ollama_exe()
    if not exe:
        raise RuntimeError("Ollama가 설치돼 있지 않아요")
    p = subprocess.Popen([exe, "pull", model], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         creationflags=NO_WINDOW)
    buf, last = b"", ""
    while True:
        ch = p.stdout.read(1)
        if not ch:
            break
        if ch in (b"\r", b"\n"):
            line = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", buf.decode("utf-8", "ignore")).strip()
            buf = b""
            m = re.search(r"(\d+)%", line)
            key = (m.group(1) if m else line)[:3]
            if line and (not m or int(m.group(1)) % 10 == 0) and key != last:
                last = key
                log(f"  {line[:90]}")
        else:
            buf += ch
    return p.wait() == 0


def download(url, dest, log=print, label="", stop=lambda: False):
    """큰 파일 내려받기 (진행률 10%마다 로그)"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "CallSummary"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, step = 0, -1
        while True:
            if stop():
                raise RuntimeError("중지했어요")
            chunk = r.read(1024 * 512)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total:
                pct = got * 100 // total
                if pct // 10 != step:
                    step = pct // 10
                    log(f"  {label} {pct}% ({got // 1048576}/{total // 1048576}MB)")
    os.replace(tmp, dest)
    return dest


def download_ollama_installer(folder, log=print):
    return download("https://ollama.com/download/OllamaSetup.exe", Path(folder) / "OllamaSetup.exe",
                    log, "Ollama 설치파일")


def gpu_available():
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


GPU_PACKAGES = [("nvidia-cublas-cu12", "12."), ("nvidia-cudnn-cu12", "9.")]


def _pypi_wheel_url(pkg, major):
    with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=30) as r:
        info = json.loads(r.read().decode("utf-8"))

    def vkey(v):
        return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v)]

    for ver in sorted(info.get("releases", {}), key=vkey, reverse=True):
        if not ver.startswith(major) or re.search(r"[a-z]", ver.split(".")[-1]):
            continue
        for f in info["releases"][ver]:
            if f["filename"].endswith(".whl") and "win_amd64" in f["filename"]:
                return f["url"], f["filename"], ver
    raise RuntimeError(f"{pkg} 윈도우용 파일을 찾지 못했어요")


def install_gpu_libs(target_dir, log=print, stop=lambda: False):
    """NVIDIA 그래픽카드용 부품(cuBLAS·cuDNN)의 DLL만 내려받아 target_dir 에 풀기 (약 1GB)"""
    import zipfile
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    tmpdir = target / "_download"
    for pkg, major in GPU_PACKAGES:
        url, fname, ver = _pypi_wheel_url(pkg, major)
        log(f"{pkg} {ver} 내려받는 중...")
        whl = download(url, tmpdir / fname, log, pkg, stop)
        n = 0
        with zipfile.ZipFile(whl) as z:
            for name in z.namelist():
                if name.lower().endswith(".dll") and "/bin/" in name:
                    (target / Path(name).name).write_bytes(z.read(name))
                    n += 1
        whl.unlink()
        log(f"  {pkg}: DLL {n}개 설치")
    try:
        tmpdir.rmdir()
    except OSError:
        pass
    _dll_added["done"] = False
    _gpu["failed"] = False
    return True
