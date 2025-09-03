# Q-tee POC - 영어 문제 생성 및 채점 시스템

중학교 영어 문제를 AI로 자동 생성하고 채점하는 FastAPI 기반 시스템입니다.

## 주요 기능

### 📝 문제 생성
- **AI 기반 문제 생성**: Google Gemini API를 사용한 지능형 문제 출제
- **다양한 문제 유형**: 객관식, 주관식, 서술형 지원
- **카테고리별 출제**: 어휘, 문법, 독해, 의사소통기능, 영작
- **난이도 조절**: 상/중/하/분배 난이도 설정
- **2022 개정 교육과정** 기반 출제

### ✅ 자동 채점
- **객관식**: 정확한 문자열 매칭
- **주관식/서술형**: AI 기반 의미적 채점
- **개인 취향 문제**: 주관적 답변 허용 (예: 좋아하는 계절)
- **상세한 채점 결과**: 문항별 정오답 및 해설

### 📄 PDF 생성
- **깔끔한 2열 레이아웃**: 전문적인 시험지 형태
- **답안 작성란**: 문제 유형별 맞춤 답안 공간
  - 객관식: `정답: ____________`
  - 주관식: 1줄 밑줄
  - 서술형: 2줄 밑줄
- **지문 처리**: 독해 지문 별도 박스 표시
- **한글 폰트**: 시스템 폰트 자동 감지

## API 엔드포인트

### 문제 생성
```http
POST /generate-questions
```

**요청 예시:**
```json
{
  "grade": "중학교 1학년",
  "difficulty": "중",
  "categories": ["어휘", "문법", "독해"],
  "num_questions": 10,
  "num_objective": 7,
  "num_subjective": 2,
  "num_descriptive": 1
}
```

### 답안 채점
```http
POST /submit-answers
```

**요청 예시:**
```json
{
  "quiz_id": "quiz-uuid",
  "answers": ["A", "B", "go", "My favorite season is spring."]
}
```

### PDF 생성
```http
POST /generate-pdf
```

**요청 예시:**
```json
{
  "quiz_id": "quiz-uuid"
}
```

### 퀴즈 조회
```http
GET /quiz/{quiz_id}
```

## 설치 및 실행

### 1. 의존성 설치
```bash
pip install -r requirements.txt
```

### 2. 환경 변수 설정
```bash
# .env 파일 생성
GEMINI_API_KEY=your_google_gemini_api_key
GEMINI_MODEL=gemini-2.5-pro
```

### 3. 서버 실행
```bash
# 개발 모드
uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000 --reload

# 프로덕션 모드
uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

### 4. API 문서 확인
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

## 기술 스택

- **Backend**: FastAPI, Python 3.8+
- **AI**: Google Gemini API
- **PDF**: ReportLab
- **Font**: 시스템 한글 폰트 (맑은고딕/굴림)

## 프로젝트 구조

```
backend/
├── app/
│   ├── __init__.py
│   └── main.py              # 메인 FastAPI 애플리케이션
├── basic.txt                # 기초 어휘 목록
├── middle.txt               # 중급 어휘 목록  
├── high.txt                 # 고급 어휘 목록
├── 중1_영어_핵심자료.txt      # 교육과정 데이터
├── requirements.txt         # Python 의존성
├── .env                     # 환경 변수 (생성 필요)
├── .gitignore
└── README.md
```

## 주요 특징

### 🎯 지능형 문제 생성
- 교육과정 기반 체계적 출제
- 어휘 수준별 자동 조절
- 문제 순서 랜덤 배치
- 지문 길이에 따른 문제 수 조절

### 🔍 정교한 채점 시스템
- 철자 오류 허용
- 의미적 동치성 판단
- 개인 취향 문제 유연 처리
- 상세한 오답 분석

### 📋 전문적인 PDF
- 교육 현장 적합한 디자인
- 타입별 맞춤 답안 공간
- 자동 페이지 넘김
- 고해상도 출력 지원

## 라이선스

MIT License

## 기여

이슈 및 풀 리퀘스트 환영합니다!