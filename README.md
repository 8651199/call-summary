# 통화녹음 요약 (CallSummary)

휴대폰 **통화녹음을 자동으로 글로 옮기고, AI가 요약해서 통화 상대별로 정리**해 주는 Windows 프로그램입니다.
모든 처리는 **내 PC 안에서 무료로** 돌아가고, 녹음 내용은 인터넷으로 나가지 않습니다.

## 주요 기능

- 🎙️ 통화녹음 → 글자 변환 (Whisper, 한국어)
- 📝 AI 요약: 한줄요약 · 주요내용 · 내가 한 말 · 상대방이 한 말 · 할 일 · 숫자정보(날짜·금액·치수)
- ⭐ AI 중요도(★1~5) — 계약·견적·일정 약속은 높게, 안부는 낮게
- 👥 사람별 · 날짜별 · 중요도순 보기, 내용 검색, "할 일 있는 통화만" 필터
- 🔁 폴더 자동 감시 — 새 녹음이 들어오면 알아서 요약 (윈도우 시작 시 자동 실행, 시계 옆 아이콘으로 숨기기)
- 📱 휴대폰에서 보기 (Google 드라이브 + Apps Script, PC가 꺼져 있어도 확인)
- 📌 중요 통화 원본 따로 보관, 오래된 녹음 자동 정리
- ⚡ NVIDIA 그래픽카드 가속 (선택)

## 설치 (파이썬 설치 필요 없음)

1. 오른쪽 **[Releases](../../releases/latest)** 에서 `CallSummary-Setup-x.x.x.exe` 를 내려받아 실행
2. "Windows의 PC 보호" 창이 뜨면 **[추가 정보] → [실행]** (서명되지 않은 개인 프로그램이라 나오는 안내)
3. 프로그램에서 **[⚙ 요약 AI 준비]** 를 눌러 무료 AI(Ollama)와 요약 모델을 설치
4. **[통화녹음 폴더]** 지정 → **[▶ 시작]**

자세한 사용법은 설치 후 시작 메뉴의 **"통화녹음 요약 사용설명서"** 또는 [docs/manual.txt](docs/manual.txt) 를 보세요.

## 권장 사양

| 항목 | 최소 | 권장 |
|---|---|---|
| OS | Windows 10/11 64비트 | |
| 메모리 | 8GB | 16GB 이상 |
| 저장공간 | 10GB 여유 | |
| 그래픽카드 | 없어도 동작 (CPU) | NVIDIA 6GB 이상 → 몇 배 빠름 |

## 휴대폰 → PC 자동 연결 (선택)

휴대폰 통화녹음 폴더(`Recordings/Call`)를 **Autosync for Google Drive** 또는 **FolderSync** 앱으로 구글 드라이브에 자동 업로드하고,
PC에는 **데스크톱용 Google Drive**를 설치해 그 폴더를 [통화녹음 폴더]로 지정하면 통화가 끝난 뒤 요약까지 완전히 자동으로 됩니다.
단계별 설정은 [사용설명서](docs/manual.txt)의 "휴대폰 녹음이 PC로 저절로 들어오게 하기"를 보세요.

## 파일 이름 규칙

갤럭시 기본 통화녹음 이름(`통화 녹음 홍길동_241123_095700.m4a`, `통화 홍길동_261123_101132.m4a`)이나
`홍길동.m4a`, `홍길동 (2).m4a` 처럼 **파일 이름에 상대방 이름**이 있으면 사람별로 자동 분류됩니다.

## 개발자용

- 소스: `src/app.py`(화면), `src/core.py`(음성인식·요약·정리)
- 직접 실행: `pip install -r requirements.txt` 후 `python src/app.py`
- 설치파일 만들기: GitHub에서 **Release를 발행**하면 GitHub Actions가 자동으로 `setup.exe` 를 만들어 릴리스에 올립니다.
  (Actions 탭 → "설치파일 만들기" → Run workflow 로 시험 빌드 가능)

## 사용한 오픈소스

[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT) · [CTranslate2](https://github.com/OpenNMT/CTranslate2) (MIT) ·
[PyAV](https://github.com/PyAV-Org/PyAV) (BSD, FFmpeg LGPL 포함) · [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT) ·
[pystray](https://github.com/moses-palmer/pystray) (LGPL) · [Pillow](https://github.com/python-pillow/Pillow) (HPND) ·
[Ollama](https://github.com/ollama/ollama) (MIT, 별도 설치) · Whisper 모델 (MIT) · 요약 모델은 각 모델의 라이선스를 따릅니다.
