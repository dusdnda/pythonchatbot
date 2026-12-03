# 묻는힘 연구반 챗봇배포 실습

Python 3.12와 FastAPI로 만든 실습 템플릿 **2.1.0**입니다. 서버는 Python, 화면은 HTML/CSS/JavaScript로 구성했습니다.

**환경변수는 `PRACTICE_TOKEN` 하나만 등록합니다.** 공용 API 주소는 코드에 들어 있습니다. 개인 OpenAI API 키와 사이트 접속 코드는 필요하지 않습니다.

## 1. GitHub에 올리기

1. ZIP 파일의 압축을 풉니다.
2. GitHub에서 빈 저장소를 만듭니다. README 등을 자동 생성하지 않습니다.
3. 압축을 푼 폴더 **안의 파일과 폴더 전체**를 저장소 맨 위에 올립니다.
4. **Commit changes**를 눌러 저장합니다.

`app.py`, `requirements.txt`, `vercel.json`, `prompt.txt`, `rag.txt`, `lib`, `public`이 같은 위치에 있어야 합니다. 숨김 파일인 `.gitignore`, `.env.example`, `.python-version`도 포함합니다.

## 2. Vercel에서 배포하기

1. **Add New → Project**에서 만든 GitHub 저장소를 Import합니다.
2. Root Directory는 저장소 맨 위, Framework Preset은 **FastAPI**로 둡니다. 설치·빌드·출력 경로는 기본 설정을 사용합니다.
3. **Environment Variables**에 아래 한 개만 등록하고 **Production**에 적용합니다.

| 이름 | 값 |
| --- | --- |
| `PRACTICE_TOKEN` | 강사가 전달한 실습 토큰 |

4. **Deploy**를 누릅니다.
5. 배포된 주소를 열고 질문을 전송합니다. 별도의 코드 입력 화면은 없습니다.

환경변수를 수정했다면 **Redeploy**해야 반영됩니다. 토큰을 GitHub 파일에 넣지 마세요. 이 사이트는 주소를 아는 사람이 바로 대화할 수 있습니다.

## 3. 내가 바꿀 파일

- **`prompt.txt`**: 챗봇의 역할, 말투, 답변 방식 등 지침을 적습니다.
- **`rag.txt`**: 챗봇이 참고할 자료를 적습니다.
- **`public/index.html`**: 화면 제목 등을 바꿉니다.

`prompt.txt`와 `rag.txt`는 빈 파일이며, 빈 상태에서도 대화할 수 있습니다. UTF-8로 저장하세요. GitHub에서 수정하고 Commit하면 연결된 Vercel 프로젝트가 다시 배포됩니다. 배포가 끝나면 새로고침하고 **새 대화**로 확인합니다.

`rag.txt`는 관련 부분을 검색하는 방식이 아니라 **파일 전체를 매번 전달하는 방식**입니다. 질문 하나는 최대 8,000자이며, 전송하는 대화·지침·참고자료를 합해 최대 20,000자입니다. 전송 데이터는 64KiB 이내여야 합니다.

## 4. 사용 방법

- **Enter**는 전송, **Shift + Enter**는 줄바꿈입니다.
- 응답을 기다리는 동안 중복 전송을 막습니다. 실패하면 질문이 입력창으로 돌아옵니다.
- 최근 질문·답변 20개를 화면 메모리에 보관합니다. 다음 요청에는 이전 9쌍과 새 질문을 보냅니다.
- **새 대화**를 누르거나 새로고침하면 대화가 지워집니다. 별도 대화 저장 기능은 없습니다.
- 답변은 일반 텍스트로 표시합니다.

공용 서버가 내부에서 A·B 서버에 요청을 나누어 보냅니다. 학생 프로젝트에는 두 서버의 주소나 토큰을 따로 등록하지 않습니다. 일부 서버 오류에서는 공용 서버가 다른 서버로 한 번 재시도합니다. 전체 요청 제한 시간은 55초입니다.

## 5. 로컬 실행 — 선택

Vercel에 바로 배포한다면 이 단계는 필요하지 않습니다. 로컬에서 실행하려면 Python 3.12를 설치하고 프로젝트 폴더에서 터미널을 엽니다.

```sh
python -m venv .venv
```

Windows PowerShell에서는 `.venv\Scripts\Activate.ps1`, macOS/Linux에서는 `source .venv/bin/activate`로 가상환경을 활성화합니다.

`.env.example`을 복사해 `.env.local`을 만들고 `PRACTICE_TOKEN=` 뒤에 전달받은 토큰을 넣습니다.

```sh
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload --env-file .env.local
```

[로컬 화면](http://127.0.0.1:8000)을 열어 사용합니다. 종료는 터미널에서 Ctrl+C입니다. 로컬 실행도 공용 API를 사용합니다.

## 6. 연결이 안 될 때

| 상황 | 확인할 것 |
| --- | --- |
| 응답을 받지 못함 | `PRACTICE_TOKEN`의 이름·값·Production 적용 여부를 확인하고 Redeploy합니다. |
| 내용이 너무 김 | 질문이나 자료를 줄이거나 새 대화를 시작합니다. |
| 이용 한도·서버 오류 | 잠시 후 다시 시도하고, 계속되면 강사에게 문의합니다. |
| 로컬 실행 오류 | Python 3.12, 가상환경, 의존성 설치, `.env.local` 위치를 확인합니다. |

토큰은 서버 환경변수에만 둡니다. `.env.local`은 GitHub나 ZIP에 올리지 마세요. 프롬프트와 참고자료는 서버를 통해 모델에 전달되며 답변에 포함될 수 있습니다.

## 파일 구성

```text
app.py              FastAPI 앱과 화면·대화 경로
lib/proxy.py        입력 확인, 자료 읽기, 공용 API 연결
requirements.txt   Python 의존성
.python-version     Python 3.12 지정
vercel.json         Vercel 배포 설정
prompt.txt          챗봇 지침 (빈 파일)
rag.txt             참고자료 (빈 파일)
public/index.html   화면 구조와 글
public/styles.css   화면 모양
public/app.js       대화 화면 동작
.env.example        환경변수 이름
.gitignore          비밀값·생성 파일 제외 설정
tests/test_proxy.py 서버 동작 검사
```
