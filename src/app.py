# -*- coding: utf-8 -*-
"""통화녹음 요약 프로그램 - 화면"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

FROZEN = getattr(sys, "frozen", False)  # 설치형(exe)으로 실행 중인지
if FROZEN:
    HERE = Path(sys.executable).resolve().parent                     # 설치 폴더 (읽기 전용 취급)
    DATA_HOME = Path(os.environ.get("APPDATA") or Path.home()) / "CallSummary"  # 설정·부품
    USER_HOME = Path.home() / "통화녹음요약"                          # 결과·보관 (눈에 보이는 곳)
else:
    HERE = Path(__file__).resolve().parent
    DATA_HOME = HERE
    USER_HOME = HERE
DATA_HOME.mkdir(parents=True, exist_ok=True)

# 창 없는 exe 에서는 print/진행표시가 갈 곳이 없어 오류가 나므로 로그 파일로 보냄
if sys.stdout is None or sys.stderr is None:
    _logf = open(DATA_HOME / "log.txt", "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _logf
    sys.stderr = sys.stderr or _logf

import core  # noqa: E402

core.EXTRA_DLL_DIRS.append(str(DATA_HOME / "gpu"))
try:
    from version import VERSION
except Exception:
    VERSION = "dev"

try:  # 트레이(시계 옆 아이콘) 기능
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except Exception:
    HAS_TRAY = False


def make_icon(alert=False):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(59, 109, 240))
    d.rounded_rectangle((15, 17, 49, 41), radius=6, fill="white")   # 말풍선
    d.polygon([(22, 40), (22, 50), (32, 40)], fill="white")
    for y in (24, 30, 36):
        d.line((21, y, 43 if y != 36 else 35, y), fill=(59, 109, 240), width=3)
    if alert:
        d.ellipse((42, 0, 64, 22), fill=(240, 90, 40), outline="white", width=3)
    return img

SETTINGS = DATA_HOME / "설정.json"
DEFAULTS = {
    "in_dir": "", "out_dir": str(USER_HOME / "결과"),
    "whisper_model": "medium", "llm_model": "gemma3:4b",
    "hf_token": "", "contacts_file": str(DATA_HOME / "연락처.txt"),
    "watch": True, "interval_min": 1,
    "cleanup": False, "keep_months": 3, "recycle": True, "cpu": "절반", "mobile_dir": "",
    "archive_dir": str(USER_HOME / "중요통화보관"), "auto5": False,
}
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
STARTUP_FILE = STARTUP_DIR / "통화녹음요약_자동실행.vbs"
AUTO = "--auto" in sys.argv


def load_settings():
    s = dict(DEFAULTS)
    if SETTINGS.exists():
        try:
            s.update(json.loads(SETTINGS.read_text(encoding="utf-8")))
        except Exception:
            pass
    return s


def open_path(p):
    if sys.platform.startswith("win"):
        os.startfile(p)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"통화녹음 요약 · 사람별 정리  v{VERSION}")
        self.geometry("780x660")
        self.minsize(640, 480)
        self.s = load_settings()
        self.q = queue.Queue()
        self.worker = None
        self.stop_flag = False
        self.watching = False
        self.tray = None
        self.hidden = False
        self.told_hidden = False

        try:
            self.option_add("*Font", ("Malgun Gothic", 10))
        except Exception:
            pass

        pad = {"padx": 8, "pady": 4}
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        self.v_in = tk.StringVar(value=self.s["in_dir"])
        self.v_out = tk.StringVar(value=self.s["out_dir"])
        self.v_mobile = tk.StringVar(value=self.s.get("mobile_dir", ""))
        self.v_archive = tk.StringVar(value=self.s.get("archive_dir", str(USER_HOME / "중요통화보관")))
        self.v_auto5 = tk.BooleanVar(value=self.s.get("auto5", False))
        self.v_wm = tk.StringVar(value=self.s["whisper_model"])
        self.v_lm = tk.StringVar(value=self.s["llm_model"])
        self.v_hf = tk.StringVar(value=self.s["hf_token"])
        self.v_redo = tk.BooleanVar(value=False)
        self.v_cpu = tk.StringVar(value=self.s.get("cpu", "절반"))
        self.v_interval = tk.StringVar(value=str(self.s.get("interval_min", 1)))
        self.v_interval.trace_add("write", lambda *a: self.change_interval())
        self.v_watch = tk.BooleanVar(value=self.s.get("watch", True))
        self.v_startup = tk.BooleanVar(value=STARTUP_FILE.exists())
        self.v_clean = tk.BooleanVar(value=self.s.get("cleanup", False))
        self.v_months = tk.IntVar(value=self.s.get("keep_months", 3))
        self.v_recycle = tk.BooleanVar(value=self.s.get("recycle", True))

        r = 0
        ttk.Label(frm, text="통화녹음 폴더").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.v_in).grid(row=r, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="찾기", command=lambda: self.pick(self.v_in)).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(frm, text="결과 저장 폴더").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.v_out).grid(row=r, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="찾기", command=lambda: self.pick(self.v_out)).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(frm, text="휴대폰용 폴더(선택)").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.v_mobile).grid(row=r, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="찾기", command=lambda: self.pick(self.v_mobile)).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(frm, text="📌 중요 통화 보관 폴더").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.v_archive).grid(row=r, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="열기", command=self.open_archive).grid(row=r, column=2, **pad)
        r += 1
        ttk.Checkbutton(frm, text="AI 중요도 ★5 통화도 자동으로 보관 (웹앱에서 📌 누른 통화는 항상 보관)",
                        variable=self.v_auto5).grid(row=r, column=1, sticky="w", **pad)
        r += 1
        ttk.Label(frm, text="음성인식 정확도").grid(row=r, column=0, sticky="w", **pad)
        cb = ttk.Combobox(frm, textvariable=self.v_wm, state="readonly",
                          values=["small", "medium", "large-v3-turbo", "large-v3"])
        cb.grid(row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="small 빠름 · medium 권장 · large 정확(느림)", foreground="#777").grid(
            row=r, column=1, sticky="e", **pad)
        r += 1
        ttk.Label(frm, text="요약 AI 모델").grid(row=r, column=0, sticky="w", **pad)
        ttk.Combobox(frm, textvariable=self.v_lm,
                     values=["gemma3:4b", "gemma3:12b", "qwen2.5:7b", "exaone3.5:7.8b"]).grid(
            row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="PC 사양이 좋으면 12b 이상 추천", foreground="#777").grid(
            row=r, column=1, sticky="e", **pad)
        r += 1
        ttk.Label(frm, text="CPU 사용량").grid(row=r, column=0, sticky="w", **pad)
        ttk.Combobox(frm, textvariable=self.v_cpu, state="readonly", width=8,
                     values=["적게", "절반", "많이"]).grid(row=r, column=1, sticky="w", **pad)
        ttk.Label(frm, text="적게 = 업무 중에도 부담 없음 · 많이 = 가장 빠름", foreground="#777").grid(
            row=r, column=1, sticky="e", **pad)
        r += 1
        tools = ttk.Frame(frm)
        tools.grid(row=r, column=0, columnspan=3, sticky="w", padx=8, pady=(6, 2))
        ttk.Button(tools, text="⚙ 요약 AI 준비", command=self.setup_ollama).pack(side="left", padx=(0, 6))
        ttk.Button(tools, text="⚡ 그래픽카드 가속 설치", command=self.setup_gpu).pack(side="left", padx=6)
        ttk.Button(tools, text="📱 휴대폰 앱 설정 방법", command=self.open_mobile_guide).pack(side="left", padx=6)
        ttk.Button(tools, text="연락처 편집", command=self.edit_contacts).pack(side="left", padx=6)
        r += 1
        if not FROZEN:  # 화자구분(pyannote)은 파이썬 버전에서만
            ttk.Label(frm, text="화자구분 토큰(선택)").grid(row=r, column=0, sticky="w", **pad)
            ttk.Entry(frm, textvariable=self.v_hf, show="•").grid(row=r, column=1, sticky="ew", **pad)
            r += 1
        opt = ttk.Frame(frm)
        opt.grid(row=r, column=0, columnspan=3, sticky="w", padx=8)
        wf = ttk.Frame(opt)
        wf.pack(anchor="w")
        ttk.Checkbutton(wf, text="자동 감시 (새 녹음이 생기면 알아서 요약) -", variable=self.v_watch).pack(side="left")
        ttk.Spinbox(wf, from_=1, to=60, width=4, textvariable=self.v_interval,
                    values=(1, 2, 3, 5, 10, 15, 20, 30, 40, 50, 60)).pack(side="left", padx=4)
        ttk.Label(wf, text="분마다 확인 (1~60분, 감시 중에도 바로 바뀜)").pack(side="left")
        ttk.Checkbutton(opt, text="윈도우 켤 때 자동으로 감시 시작", variable=self.v_startup,
                        command=self.toggle_startup).pack(anchor="w")
        ttk.Checkbutton(opt, text="이미 처리한 파일도 다시 처리", variable=self.v_redo).pack(anchor="w")
        cl = ttk.Frame(opt)
        cl.pack(anchor="w")
        ttk.Checkbutton(cl, text="요약이 끝난 녹음파일 중", variable=self.v_clean,
                        command=self.toggle_cleanup).pack(side="left")
        ttk.Spinbox(cl, from_=1, to=36, width=3, textvariable=self.v_months).pack(side="left", padx=2)
        ttk.Label(cl, text="개월 지난 파일 자동 삭제").pack(side="left")
        ttk.Checkbutton(cl, text="휴지통으로 보내기(복구 가능)", variable=self.v_recycle).pack(side="left", padx=12)
        r += 1

        btns = ttk.Frame(frm)
        btns.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(8, 4))
        self.b_run = ttk.Button(btns, text="▶ 시작", command=self.run)
        self.b_run.pack(side="left", padx=4)
        self.b_stop = ttk.Button(btns, text="■ 중지", command=self.stop, state="disabled")
        self.b_stop.pack(side="left", padx=4)
        self.b_hide = ttk.Button(btns, text="⇲ 숨기기", command=self.hide_to_tray)
        self.b_hide.pack(side="right", padx=4)
        ttk.Button(btns, text="사람별 결과 보기", command=self.open_view).pack(side="right", padx=4)
        ttk.Button(btns, text="결과 폴더 열기", command=lambda: self.open_out("")).pack(side="right", padx=4)
        r += 1

        self.pb = ttk.Progressbar(frm, mode="indeterminate")
        self.pb.grid(row=r, column=0, columnspan=3, sticky="ew", **pad)
        r += 1
        self.log_box = tk.Text(frm, height=16, wrap="word", bg="#fafafa", relief="solid", bd=1)
        self.log_box.grid(row=r, column=0, columnspan=3, sticky="nsew", **pad)
        frm.rowconfigure(r, weight=1)

        self.log("1) 통화녹음 폴더를 고르고  2) [시작]을 누르세요.\n"
                 "   자동 감시를 켜두면 창을 내려놔도 새 녹음이 생길 때마다 알아서 요약해요.\n"
                 "   처음 실행할 때는 음성인식 모델을 내려받느라 시간이 좀 걸려요.\n")
        self.after(200, self.poll)
        self.start_tray()
        if AUTO and self.s.get("in_dir"):
            if self.tray:
                self.after(300, self.hide_to_tray)
            else:
                self.iconify()
            self.after(1500, lambda: self.run(silent=True))
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── 도우미 ──
    def pick(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or str(Path.home()))
        if d:
            var.set(d)

    def log(self, msg):
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")

    def save(self):
        self.s.update(in_dir=self.v_in.get(), out_dir=self.v_out.get(), mobile_dir=self.v_mobile.get().strip(),
                      archive_dir=self.v_archive.get().strip(), auto5=self.v_auto5.get(), whisper_model=self.v_wm.get(),
                      llm_model=self.v_lm.get().strip(), hf_token=self.v_hf.get().strip(),
                      watch=self.v_watch.get(), cleanup=self.v_clean.get(), cpu=self.v_cpu.get(),
                      interval_min=self._interval() or self.s.get("interval_min", 1),
                      keep_months=self._months(), recycle=self.v_recycle.get())
        SETTINGS.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8")

    def edit_contacts(self):
        p = Path(self.s["contacts_file"])
        if not p.exists():
            p.write_text("# 파일 이름에 전화번호만 있을 때 이름으로 바꿔줍니다.\n"
                         "# 형식:  전화번호 = 이름\n# 010-1234-5678 = 홍길동\n", encoding="utf-8-sig")
        open_path(str(p))

    def open_out(self, sub):
        p = Path(self.v_out.get()) / sub
        if p.exists():
            open_path(str(p))
        else:
            messagebox.showinfo("안내", "아직 결과가 없어요.")

    def _interval(self):
        try:
            return min(60, max(1, int(self.v_interval.get())))
        except Exception:
            return None

    def change_interval(self):
        n = self._interval()
        if n is None or n == self.s.get("interval_min"):
            return
        self.s["interval_min"] = n
        try:
            SETTINGS.write_text(json.dumps(self.s, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        if self.watching and self.worker and self.worker.is_alive():
            self.log(f"확인 간격을 {n}분으로 바꿨어요.")

    def _months(self):
        try:
            return max(1, int(self.v_months.get()))
        except Exception:
            return 3

    def toggle_cleanup(self):
        if not self.v_clean.get():
            self.save()
            return
        if not self.v_in.get() or not Path(self.v_in.get()).is_dir():
            messagebox.showwarning("확인", "먼저 통화녹음 폴더를 선택해 주세요.")
            self.v_clean.set(False)
            return
        protect = core.protected_ids(self.v_out.get(), self.v_mobile.get().strip(), self.v_auto5.get())
        n = len(core.old_files(self.v_in.get(), self.v_out.get(), self._months(), protect))
        how = "휴지통으로 보내요(복구 가능)" if self.v_recycle.get() else "완전히 지워요(복구 불가)"
        msg = (f"통화녹음 폴더에서 요약이 끝났고 {self._months()}개월이 지난 녹음파일을 자동으로 {how}.\n"
               f"요약 결과와 통화 원문 글은 그대로 남아요.\n\n"
               f"지금 기준으로 {n}개가 해당돼요. 켤까요?\n\n"
               "※ 이 폴더가 휴대폰과 동기화된 폴더라면 휴대폰의 녹음도 함께 지워질 수 있어요.")
        if not messagebox.askyesno("자동 삭제 확인", msg, icon="warning"):
            self.v_clean.set(False)
        self.save()

    def toggle_startup(self):
        try:
            if self.v_startup.get():
                if FROZEN:
                    cmd = '"""{}"" --auto"'.format(sys.executable)
                else:
                    cmd = '"""{}"" ""{}"" --auto"'.format(HERE / ".venv" / "Scripts" / "pythonw.exe", HERE / "app.py")
                STARTUP_FILE.write_text('CreateObject("WScript.Shell").Run {}, 0, False\r\n'.format(cmd),
                                        encoding="utf-16")
                self.v_watch.set(True)
                self.log("윈도우를 켜면 자동으로 감시를 시작하도록 등록했어요.")
            elif STARTUP_FILE.exists():
                STARTUP_FILE.unlink()
                self.log("윈도우 자동 실행을 해제했어요.")
            self.save()
        except Exception as e:
            messagebox.showerror("오류", f"자동 실행 설정 실패: {e}")
            self.v_startup.set(STARTUP_FILE.exists())

    # ── 설치 도우미 ──
    def _bg(self, fn, done_msg=""):
        """오래 걸리는 준비 작업을 뒤에서 실행 (로그 창에 진행 표시)"""
        if getattr(self, "_helper", None) and self._helper.is_alive():
            messagebox.showinfo("안내", "다른 준비 작업이 진행 중이에요. 끝난 뒤에 다시 눌러주세요.")
            return

        def job():
            try:
                fn()
                if done_msg:
                    self.q.put(done_msg)
            except Exception as e:
                self.q.put(f"오류: {e}")
        self._helper = threading.Thread(target=job, daemon=True)
        self._helper.start()

    def setup_ollama(self):
        model = (self.v_lm.get() or "gemma3:4b").strip()
        st = core.ollama_status(model)
        if st == "ok":
            messagebox.showinfo("요약 AI", f"요약 AI가 준비돼 있어요. (모델: {model})")
            return
        if st == "not_installed":
            if not messagebox.askyesno("요약 AI 설치", "요약을 해주는 무료 AI 프로그램(Ollama)이 없어요.\n"
                                       "설치파일(약 1GB)을 내려받아 설치 화면을 열까요?\n\n"
                                       "설치가 끝나면 이 버튼을 한 번 더 눌러 모델을 받아주세요."):
                return

            def job():
                self.q.put("Ollama 설치파일 내려받는 중...")
                f = core.download_ollama_installer(DATA_HOME / "downloads", log=self.q.put)
                self.q.put("설치 화면을 열었어요. [Install]을 눌러 설치를 마친 뒤 [⚙ 요약 AI 준비]를 다시 눌러주세요.")
                os.startfile(str(f))
            self._bg(job)
            return

        def job():
            if st == "not_running":
                self.q.put("Ollama 켜는 중...")
                if not core.start_ollama():
                    self.q.put("Ollama를 켜지 못했어요. 시작 메뉴에서 Ollama를 실행한 뒤 다시 눌러주세요.")
                    return
            if core.ollama_status(model) == "no_model":
                self.q.put(f"요약 모델 '{model}' 내려받는 중... (약 3GB, 몇 분 걸려요)")
                if not core.pull_model(model, log=self.q.put):
                    self.q.put("모델을 받지 못했어요. 인터넷 연결을 확인하고 다시 눌러주세요.")
                    return
            self.q.put("✅ 요약 AI 준비 완료! 이제 [▶ 시작]을 누르세요.")
        self._bg(job)

    def setup_gpu(self):
        if not core.gpu_available():
            messagebox.showinfo("그래픽카드 가속", "NVIDIA 그래픽카드를 찾지 못했어요.\n"
                                "그래픽카드 없이도 CPU로 정상 동작해요.")
            return
        if not messagebox.askyesno("그래픽카드 가속 설치", "NVIDIA 그래픽카드로 음성인식을 몇 배 빠르게 하는 부품을\n"
                                   "내려받아요. (약 1GB, 인터넷 속도에 따라 5~20분)\n\n진행할까요?"):
            return
        self._bg(lambda: core.install_gpu_libs(DATA_HOME / "gpu", log=self.q.put),
                 "✅ 그래픽카드 가속 설치 완료! 프로그램을 종료했다가 다시 켜면 적용돼요.")

    def open_mobile_guide(self):
        for p in (HERE / "휴대폰앱", HERE.parent / "mobile", HERE / "mobile"):
            if p.exists():
                open_path(str(p))
                return
        messagebox.showinfo("안내", "휴대폰앱 폴더를 찾지 못했어요.")

    def open_archive(self):
        p = Path(self.v_archive.get().strip() or USER_HOME / "중요통화보관")
        p.mkdir(parents=True, exist_ok=True)
        open_path(str(p))

    def open_view(self):
        self.title(f"통화녹음 요약 · 사람별 정리  v{VERSION}")
        self.set_alert(False)
        self.open_out("요약보기.html")

    # ── 실행 ──
    def run(self, silent=False):
        if not self.v_in.get() or not Path(self.v_in.get()).is_dir():
            if not silent:
                messagebox.showwarning("확인", "통화녹음 폴더를 선택해 주세요.")
            return
        for var, label, ex in ((self.v_mobile, "휴대폰용 폴더", "G:\\내 드라이브\\통화요약"),
                               (self.v_archive, "중요 통화 보관 폴더", "D:\\통화녹음요약\\중요통화보관")):
            path = var.get().strip()
            if not path:
                continue
            try:
                inside = Path(path).resolve().is_relative_to(Path(self.v_in.get()).resolve())
            except Exception:
                inside = False
            if inside:
                if not silent:
                    messagebox.showwarning("확인", f"{label}는 통화녹음 폴더 밖에 있어야 해요.\n"
                                           "(통화녹음 폴더는 휴대폰과 동기화되기 때문이에요)\n\n"
                                           f"예: {ex}")
                return
        self.save()
        ok, msg = core.check_ollama(self.s["llm_model"])
        if not ok and not silent:
            if messagebox.askyesno("요약 AI 준비 안 됨", msg + "\n\n지금 [요약 AI 준비]를 진행할까요?"):
                self.setup_ollama()
                return
            if not self.v_watch.get():
                return
        self.stop_flag = False
        self.watching = self.v_watch.get()
        self.b_run.config(state="disabled")
        self.b_stop.config(state="normal")
        self.pb.start(12)
        args = dict(in_dir=self.s["in_dir"], out_dir=self.s["out_dir"],
                    whisper_model=self.s["whisper_model"], llm_model=self.s["llm_model"],
                    hf_token=self.s["hf_token"], contacts_file=self.s["contacts_file"],
                    redo=self.v_redo.get(), log=self.q.put, stop=lambda: self.stop_flag,
                    cpu=self.s.get("cpu", "절반"), mobile_dir=self.s.get("mobile_dir", ""))
        self.worker = threading.Thread(target=self._work, args=(args, self.watching), daemon=True)
        self.worker.start()

    def _work(self, args, watch):
        first = True
        warned = False
        if watch:
            self.q.put(f"자동 감시 시작 - {args['in_dir']}  (확인 간격은 화면에서 언제든 바꿀 수 있어요)")
        while not self.stop_flag:
            ok, msg = core.check_ollama(args["llm_model"])
            if not ok:
                if not warned:
                    self.q.put(msg + ("  (준비되면 자동으로 이어서 할게요)" if watch else ""))
                    warned = True
            else:
                warned = False
                try:
                    res = core.process_folder(**args, quiet=watch and not first)
                    if res and watch and (len(res) < 3 or res[2]):
                        self.q.put(f"__NOTIFY__{res[2] if len(res) > 2 else ''}")
                except Exception as e:
                    self.q.put(f"오류: {e}")
                first = False
                args["redo"] = False
                # 📌 중요 통화 원본 보관 (웹앱에서 누른 것 + 설정 시 ★5)
                try:
                    if core.archive_important(args["in_dir"], args["out_dir"], args.get("mobile_dir", ""),
                                              self.s.get("archive_dir", ""), self.s.get("auto5", False),
                                              log=self.q.put):
                        core.build_reports(args["out_dir"], args.get("mobile_dir", ""), log=lambda *a: None)
                except Exception as e:
                    self.q.put(f"보관 오류: {e}")
                if self.s.get("cleanup"):
                    try:
                        protect = core.protected_ids(args["out_dir"], args.get("mobile_dir", ""),
                                                     self.s.get("auto5", False))
                        core.cleanup_old(args["in_dir"], args["out_dir"], self.s.get("keep_months", 3),
                                         self.s.get("recycle", True), log=self.q.put, protect=protect)
                    except Exception as e:
                        self.q.put(f"정리 오류: {e}")
            if not watch:
                break
            waited = 0
            while not self.stop_flag and waited < int(self.s.get("interval_min", 1)) * 60:
                time.sleep(1)  # 간격을 바꾸면 기다리는 중에도 바로 반영
                waited += 1
        self.q.put("__DONE__")

    def stop(self):
        self.stop_flag = True
        self.log("멈추는 중... (처리 중인 파일이 있으면 그것까지 마치고 멈춰요)")

    def poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m == "__DONE__":
                    self.pb.stop()
                    self.b_run.config(state="normal")
                    self.b_stop.config(state="disabled")
                    self.update_tray_title()
                    if self.watching:
                        self.log("자동 감시를 멈췄어요.")
                    elif messagebox.askyesno("완료", "정리가 끝났어요. 사람별 결과를 열어볼까요?"):
                        self.open_view()
                elif m.startswith("__NOTIFY__"):
                    n = m[len("__NOTIFY__"):]
                    self.title("통화녹음 요약 · 새 요약 있음 ●")
                    self.set_alert(True)
                    if self.hidden and self.tray:
                        self.tray_notify(f"새 통화 요약 {n}건이 정리됐어요.", "통화녹음 요약")
                    else:
                        self.bell()
                elif m == "__SHOW__":
                    self.show_window()
                elif m == "__VIEW__":
                    self.open_view()
                elif m == "__QUIT__":
                    self.quit_app()
                else:
                    self.log(m)
        except queue.Empty:
            pass
        self.after(200, self.poll)

    # ── 트레이(시계 옆 아이콘) ──
    def start_tray(self):
        if not HAS_TRAY:
            self.b_hide.config(command=self.iconify)
            self.log("※ 트레이 숨기기 기능을 쓸 수 없어서 최소화만 돼요.")
            return
        menu = pystray.Menu(
            pystray.MenuItem("열기", lambda *a: self.q.put("__SHOW__"), default=True),
            pystray.MenuItem("사람별 결과 보기", lambda *a: self.q.put("__VIEW__")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("종료", lambda *a: self.q.put("__QUIT__")),
        )
        self.tray = pystray.Icon("통화녹음요약", make_icon(), "통화녹음 요약", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def update_tray_title(self):
        if not self.tray:
            return
        busy = self.worker and self.worker.is_alive()
        state = "자동 감시 중" if (busy and self.watching) else ("요약 중" if busy else "대기 중")
        try:
            self.tray.title = f"통화녹음 요약 - {state}"
        except Exception:
            pass

    def set_alert(self, on):
        if self.tray:
            try:
                self.tray.icon = make_icon(on)
            except Exception:
                pass

    def tray_notify(self, msg, title=""):
        try:
            self.tray.notify(msg, title)
        except Exception:
            pass

    def hide_to_tray(self):
        if not self.tray:
            self.iconify()
            return
        self.save()
        self.withdraw()  # 창과 작업표시줄 버튼을 숨김
        self.hidden = True
        self.update_tray_title()
        if not self.told_hidden:
            self.told_hidden = True
            self.tray_notify("시계 옆 아이콘으로 숨겼어요. 아이콘을 더블클릭하면 다시 열려요.", "통화녹음 요약")

    def show_window(self):
        self.deiconify()
        self.hidden = False
        self.lift()
        self.focus_force()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.attributes("-topmost", False))

    def on_close(self):
        # X 버튼: 트레이가 있으면 종료하지 않고 숨기기
        if self.tray:
            self.hide_to_tray()
            return
        self.quit_app()

    def quit_app(self):
        if self.worker and self.worker.is_alive():
            if self.hidden:
                self.show_window()
            if not messagebox.askyesno("종료", "자동 감시·요약 중이에요. 종료하면 멈춰요.\n"
                                       "계속 감시하려면 [아니요]를 누르고 [숨기기]를 쓰세요.\n\n그래도 종료할까요?"):
                return
            self.stop_flag = True
        self.save()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.destroy()


def selftest(out_file):
    """빌드 점검용: 묶인 부품들이 제대로 동작하는지 확인하고 결과를 파일로 남김"""
    import traceback
    res = {"version": VERSION, "frozen": FROZEN, "steps": []}
    code = 0
    try:
        import numpy as np
        import av
        import ctranslate2
        import onnxruntime
        import faster_whisper
        res["steps"].append(f"import ok: faster_whisper {faster_whisper.__version__}, ctranslate2 "
                            f"{ctranslate2.__version__}, av {av.__version__}, onnxruntime {onnxruntime.__version__}")
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        audio = tmp / "test.m4a"
        try:  # 갤럭시 통화녹음과 같은 m4a(AAC) 파일을 만들어 읽기 테스트
            sr = 16000
            t = np.arange(sr * 2) / sr
            wav = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32).reshape(1, -1)
            c = av.open(str(audio), "w")
            st = c.add_stream("aac", rate=sr)
            fr = av.AudioFrame.from_ndarray(wav, format="fltp", layout="mono")
            fr.sample_rate = sr
            for pk in st.encode(fr):
                c.mux(pk)
            for pk in st.encode(None):
                c.mux(pk)
            c.close()
            res["steps"].append("m4a write ok")
        except Exception as e:
            res["steps"].append(f"m4a write skipped: {e}")
            import wave
            audio = tmp / "test.wav"
            with wave.open(str(audio), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"\x00\x00" * 32000)
        segs, dur = core.transcribe(audio, "tiny", log=lambda m: res["steps"].append(m.strip()), cpu="절반")
        res["steps"].append(f"transcribe ok: duration={dur}, segments={len(segs)}")
        if HAS_TRAY:
            make_icon(True)
            res["steps"].append("tray icon ok")
        else:
            res["steps"].append("tray: pystray/PIL missing")
            code = 1
        html = core._html([], set())
        res["steps"].append(f"viewer html ok ({len(html)} bytes)")
        res["ok"] = code == 0
    except Exception:
        res["ok"] = False
        res["error"] = traceback.format_exc()
        code = 1
    Path(out_file).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return code


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        out = sys.argv[i + 1] if len(sys.argv) > i + 1 else str(DATA_HOME / "selftest.json")
        sys.exit(selftest(out))
    core.lower_priority()
    App().mainloop()
