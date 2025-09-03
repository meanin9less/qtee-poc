from __future__ import annotations

import json
import os
import re
import uuid
from typing import Dict, List, Literal
from io import BytesIO
from datetime import datetime

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

try:
    import google.generativeai as genai
except Exception:  # pragma: no cover - optional until deps installed
    genai = None  # type: ignore

try:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, Frame
    from reportlab.lib.units import inch
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.lib import colors
    REPORTLAB_AVAILABLE = True
except Exception as e:  # pragma: no cover - optional until deps installed
    print(f"ReportLab import error: {e}")  # 디버깅용
    REPORTLAB_AVAILABLE = False


app = FastAPI(title="Q-tee POC", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRequest(BaseModel):
    grade: str = Field(..., description="학년 (중학교 1학년, 중학교 2학년, 중학교 3학년)")
    difficulty: str = Field("분배", description="난이도 (상/중/하/분배)")
    categories: List[str] = Field(..., description="문제 카테고리 (어휘, 문법, 독해, 의사소통기능, 영작)")
    num_questions: int = Field(5, ge=1, le=20, description="총 문항 수")
    num_objective: int | None = Field(None, ge=0, le=20, description="객관식 문항 수")
    num_subjective: int | None = Field(None, ge=0, le=20, description="주관식 문항 수")
    num_descriptive: int | None = Field(None, ge=0, le=20, description="서술형 문항 수")
    requirements: str | None = Field(None, description="추가 요구사항")


class OptionedQuestion(BaseModel):
    id: int
    question: str
    options: List[str]
    category: str = "기타"
    context: str | None = None
    passage: str | None = None
    passage_ref: int | None = None
    type: Literal["objective"] = "objective"


class SubjectiveQuestion(BaseModel):
    id: int
    question: str
    category: str = "기타"
    context: str | None = None
    passage: str | None = None
    passage_ref: int | None = None
    type: Literal["subjective", "descriptive"] = "subjective"


class CombinedQuestion(BaseModel):
    id: int
    type: Literal["objective", "subjective", "descriptive"]
    category: str
    question: str
    context: str | None = None  # 예문, 상황, 추가 설명
    options: List[str] | None = None
    passage: str | None = None
    passage_ref: int | None = None


class GenerateResponse(BaseModel):
    quiz_id: str
    subject: str
    level: str
    # 객관/주관 혼합 반환
    questions: List[CombinedQuestion]
    unit: str | None = None


class SubmitRequest(BaseModel):
    quiz_id: str
    answers: List[str]


class SubmitResultItem(BaseModel):
    id: int
    correct: bool
    correct_answer: str
    your_answer: str


class SubmitResponse(BaseModel):
    score: int
    total: int
    results: List[SubmitResultItem]


class GeneratePdfRequest(BaseModel):
    quiz_id: str = Field(..., description="PDF로 변환할 퀴즈 ID")
    include_answers: bool = Field(False, description="정답 포함 여부")


# 간단한 인메모리 저장소 (POC)
QUIZ_STORE: Dict[str, Dict[str, object]] = {
    # 테스트용 고정 데이터
    "1b02e55b-2a84-47d2-a7d5-009664cb38eb": {
        "subject": "영어",
        "level": "중학교 1학년",
        "difficulty": "분배",
        "categories": ["어휘", "문법", "독해", "의사소통기능", "영작"],
        "questions": [
            {
                "id": 1,
                "type": "objective",
                "category": "독해",
                "question": "위 글의 주제로 가장 적절한 것은?",
                "options": [
                    "A) Jisu's school life",
                    "B) Jisu's homework", 
                    "C) Jisu's family",
                    "D) Jisu's favorite food"
                ],
                "passage": "My name is Jisu. \\nI live in a white house with my family. \\nMy father is an engineer and my mom is a cook. \\nI have one brother. \\nHis name is Junho. \\nWe have a cute cat, too. \\nAfter school, we do our homework together. \\nOn weekends, we often go to the zoo. \\nI love my family."
            },
            {
                "id": 2,
                "type": "objective",
                "category": "독해",
                "question": "위 글의 내용과 일치하지 않는 것은?",
                "options": [
                    "A) Jisu's father is an engineer.",
                    "B) Jisu has a brother.",
                    "C) Jisu's family has a cat.",
                    "D) Jisu's family goes to the ocean on weekends."
                ],
                "passage_ref": 1
            },
            {
                "id": 3,
                "type": "objective", 
                "category": "독해",
                "question": "Jisu의 어머니의 직업은 무엇인가?",
                "options": [
                    "A) a cook",
                    "B) an engineer",
                    "C) an architect", 
                    "D) an officer"
                ],
                "passage_ref": 1
            },
            {
                "id": 4,
                "type": "objective",
                "category": "독해", 
                "question": "위 글에서 Tom이 겨울에 집에서 하는 활동으로 언급되지 않은 것은?",
                "options": [
                    "A) watching television",
                    "B) drinking warm milk",
                    "C) reading a book",
                    "D) eating a cooky"
                ],
                "passage": "Hello, my name is Tom. \\nI like winter. \\nIn winter, it is cold but I can do many fun things. \\nI like to play outside in the snow. \\nI also like to stay home and watch television with my family. \\nWe drink warm milk and eat a cooky. \\nWinter is a good season for me."
            },
            {
                "id": 5,
                "type": "objective",
                "category": "어휘",
                "question": "다음 영영풀이에 해당하는 단어는?",
                "context": "a large and strong wild cat from Africa and Asia.",
                "options": [
                    "A) cat",
                    "B) lion", 
                    "C) cow",
                    "D) lamb"
                ]
            },
            {
                "id": 6,
                "type": "objective",
                "category": "어휘",
                "question": "다음 빈칸에 들어갈 가장 알맞은 단어는?",
                "context": "My father is an _______. \\nHe builds a good house.",
                "options": [
                    "A) officer",
                    "B) thief",
                    "C) engineer",
                    "D) spy"
                ]
            },
            {
                "id": 7,
                "type": "objective",
                "category": "어휘",
                "question": "다음 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "A: What time is it? \\nB: I don't know. \\nLet's look at the ______.",
                "options": [
                    "A) clock",
                    "B) space",
                    "C) medal",
                    "D) bill"
                ]
            },
            {
                "id": 8,
                "type": "objective",
                "category": "의사소통기능",
                "question": "다음 대화의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "A: Thank you for your help. \\nB: ______",
                "options": [
                    "A) I'm sad.",
                    "B) You're welcome.",
                    "C) Goodbye.",
                    "D) Yes, I will."
                ]
            },
            {
                "id": 9,
                "type": "objective",
                "category": "의사소통기능",
                "question": "다음 대화의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "A: I'm hungry. \\nB: ______ we eat some food?",
                "options": [
                    "A) How about",
                    "B) Let's", 
                    "C) Why don't",
                    "D) Are"
                ]
            },
            {
                "id": 10,
                "type": "objective",
                "category": "의사소통기능",
                "question": "다음 중 어색한 대화는?",
                "options": [
                    "A) A: What is your name? \\nB: My name is Jisu.",
                    "B) A: How old are you? \\nB: I'm fourteen years old.",
                    "C) A: Let's play basketball. \\nB: Sounds good.",
                    "D) A: Where are you from? \\nB: I like soccer."
                ]
            },
            {
                "id": 11,
                "type": "objective",
                "category": "문법",
                "question": "다음 문장의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "He ______ a good soccer player.",
                "options": [
                    "A) is",
                    "B) are",
                    "C) am",
                    "D) be"
                ]
            },
            {
                "id": 12,
                "type": "objective",
                "category": "문법",
                "question": "다음 문장의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "We ______ badminton after school.",
                "options": [
                    "A) play",
                    "B) plays",
                    "C) playing",
                    "D) is play"
                ]
            },
            {
                "id": 13,
                "type": "objective",
                "category": "문법",
                "question": "다음 문장의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "This is my aunt. \\n______ is an architect.",
                "options": [
                    "A) He",
                    "B) She",
                    "C) It",
                    "D) They"
                ]
            },
            {
                "id": 14,
                "type": "objective",
                "category": "문법",
                "question": "다음 문장의 빈칸에 들어갈 말로 가장 적절한 것은?",
                "context": "A bird can fly, but a cow ______.",
                "options": [
                    "A) can",
                    "B) isn't",
                    "C) can't",
                    "D) doesn't"
                ]
            },
            {
                "id": 15,
                "type": "objective",
                "category": "문법",
                "question": "다음 문장의 빈칸에 들어갈 전치사로 가장 적절한 것은?",
                "context": "The cat is sleeping ______ the table.",
                "options": [
                    "A) in",
                    "B) on",
                    "C) at",
                    "D) under"
                ]
            },
            {
                "id": 16,
                "type": "objective",
                "category": "의사소통기능",
                "question": "다음 광고문의 목적으로 가장 적절한 것은?",
                "context": "Special Sale! \\nCome to our store. \\nYou can purchase a new model television. \\nUse this coupon. \\nGet a 20% discount!",
                "options": [
                    "A) 가게 홍보",
                    "B) 길 안내",
                    "C) 약속 정하기",
                    "D) 감사 표현하기"
                ]
            },
            {
                "id": 17,
                "type": "subjective",
                "category": "어휘",
                "question": "다음 철자를 바르게 배열하여 단어를 완성하시오.",
                "context": "(o, w, k, e, h, m, r, o)"
            },
            {
                "id": 18,
                "type": "subjective",
                "category": "영작",
                "question": "다음 문장의 빈칸에 주어진 단어를 알맞은 형태로 쓰시오.",
                "context": "I enjoy ______ (watch) television."
            },
            {
                "id": 19,
                "type": "subjective",
                "category": "영작",
                "question": "주어진 단어들을 바르게 배열하여 문장을 완성하시오.",
                "context": "( my / is / food / favorite / chicken )"
            },
            {
                "id": 20,
                "type": "descriptive",
                "category": "영작",
                "question": "What is your favorite season? 질문에 대한 자신의 답을 완전한 영어 문장으로 쓰시오.",
                "context": "답변 예시: My favorite season is winter."
            }
        ],
        "answers": ["C", "D", "A", "C", "B", "C", "A", "B", "C", "D", "A", "A", "B", "C", "D", "A", "homework", "watching", "My favorite food is chicken.", "My favorite season is spring."]
    }
}

# 2022 개정 교육과정 기반 데이터
def _load_curriculum_data() -> str:
    """중1 영어 핵심자료를 로드합니다."""
    try:
        with open("중1_영어_핵심자료.txt", "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""

def _load_vocabulary_data() -> Dict[str, List[str]]:
    """어휘 수준별 데이터를 로드합니다."""
    vocab_data = {}
    for level in ["basic", "middle", "high"]:
        try:
            with open(f"{level}.txt", "r", encoding="utf-8") as f:
                words = f.read().strip().split(", ")
                vocab_data[level] = words
        except FileNotFoundError:
            vocab_data[level] = []
    return vocab_data

# 교육과정 데이터 로드
CURRICULUM_DATA = _load_curriculum_data()
VOCABULARY_DATA = _load_vocabulary_data()


def _get_vocabulary_by_difficulty(difficulty: str) -> str:
    """난이도에 따른 어휘 목록을 반환합니다."""
    import random
    
    basic_words = VOCABULARY_DATA.get("basic", [])
    middle_words = VOCABULARY_DATA.get("middle", [])
    high_words = VOCABULARY_DATA.get("high", [])
    
    # 각 수준별 랜덤 샘플링
    def safe_sample(word_list: List[str], count: int) -> List[str]:
        if len(word_list) <= count:
            return word_list.copy()
        return random.sample(word_list, count)
    
    if difficulty == "상":
        # 상급: 기초(50) + 중급(80) + 고급(70) = 200개
        selected_basic = safe_sample(basic_words, 50)
        selected_middle = safe_sample(middle_words, 80)  
        selected_high = safe_sample(high_words, 70)
        selected_words = selected_basic + selected_middle + selected_high
        
    elif difficulty == "중":
        # 중급: 기초(80) + 중급(90) + 고급(30) = 200개
        selected_basic = safe_sample(basic_words, 80)
        selected_middle = safe_sample(middle_words, 90)
        selected_high = safe_sample(high_words, 30)
        selected_words = selected_basic + selected_middle + selected_high
        
    elif difficulty == "하":
        # 하급: 기초(120) + 중급(60) + 고급(20) = 200개
        selected_basic = safe_sample(basic_words, 120)
        selected_middle = safe_sample(middle_words, 60)
        selected_high = safe_sample(high_words, 20)
        selected_words = selected_basic + selected_middle + selected_high
        
    else:  # 분배
        # 분배: 기초(100) + 중급(70) + 고급(30) = 200개
        selected_basic = safe_sample(basic_words, 100)
        selected_middle = safe_sample(middle_words, 70)
        selected_high = safe_sample(high_words, 30)
        selected_words = selected_basic + selected_middle + selected_high
    
    # 최종 단어 목록을 랜덤하게 섞어서 반환
    random.shuffle(selected_words)
    return ", ".join(selected_words)


def _ensure_gemini_ready() -> None:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY 환경변수가 설정되어 있지 않습니다.")
    if genai is None:
        raise HTTPException(status_code=500, detail="google-generativeai 패키지가 설치되어 있지 않습니다.")
    genai.configure(api_key=api_key)


def _resolve_counts(body: GenerateRequest) -> tuple[int, int, int, int]:
    total = max(1, min(20, body.num_questions or 5))
    obj = body.num_objective if body.num_objective is not None else None
    sub = body.num_subjective if body.num_subjective is not None else None
    des = getattr(body, "num_descriptive", None)

    if obj is None and sub is None and des is None:
        obj, sub, des = total, 0, 0
    # None은 0으로 보고 일단 합산
    o = obj or 0
    s = sub or 0
    d = des or 0
    sum_now = o + s + d
    if sum_now < total:
        # 부족분은 객관식에 우선 할당
        o += (total - sum_now)
    elif sum_now > total:
        # 초과분은 서술→주관→객관 순서로 감산
        over = sum_now - total
        cut = min(over, d)
        d -= cut
        over -= cut
        if over > 0:
            cut = min(over, s)
            s -= cut
            over -= cut
        if over > 0:
            o = max(0, o - over)

    return int(max(0, o)), int(max(0, s)), int(max(0, d)), total


def _build_generation_prompt(body: GenerateRequest, num_objective: int, num_subjective: int, num_descriptive: int) -> str:
    categories_str = ", ".join(body.categories)
    vocabulary_list = _get_vocabulary_by_difficulty(body.difficulty)
    
    # 난이도별 지문 생성 지침
    passage_guidelines = ""
    if body.difficulty == "상":
        passage_guidelines = "- 지문: 6문장 이상의 장문, 복잡한 문법 구조 포함, 추론이 필요한 내용"
    elif body.difficulty == "중":
        passage_guidelines = "- 지문: 4-5문장의 중문, 적당한 난이도의 어휘와 문법"
    elif body.difficulty == "하":
        passage_guidelines = "- 지문: 2-3문장의 단문, 기초 어휘와 간단한 문법"
    else:  # 분배
        passage_guidelines = "- 지문: 다양한 길이(2-6문장)로 구성하여 쉬운 문제와 어려운 문제를 적절히 분배"
    
    reqs_block = (
        f"추가 요구사항:\n{body.requirements}\n"
        if body.requirements and body.requirements.strip()
        else ""
    )
    
    return f"""# 역할
당신은 대한민국 중학생을 위한 영어 문제 출제 전문가입니다. 2022 개정 영어과 교육과정에 따라 교육 목표에 부합하는 고품질의 지문과 문제를 만드는 것이 당신의 임무입니다.

# 출제 조건
- 학년: {body.grade}
- 난이도: {body.difficulty}
- 카테고리: {categories_str}
- 객관식: {num_objective}문항 (4지선다, A/B/C/D)
- 주관식: {num_subjective}문항 (단답형, 1-3단어)
- 서술형: {num_descriptive}문항 (완전한 영어 문장)

# 교육과정 기준
{CURRICULUM_DATA}

# 사용 어휘 제한
아래 어휘 목록에 있는 단어를 90% 이상 활용하여 지문과 문제를 구성하세요:
{vocabulary_list}

# 지문(passage), 예문(context) 생성 지침
{passage_guidelines}
- **지문**: 독해 카테고리 문제는 반드시 최소 4줄 이상의 지문 필요
  * 4-5줄 지문 → 독해 문제 1-2개
  * 6-7줄 지문 → 독해 문제 2개  
  * 8줄 이상 지문 → 독해 문제 2개, 나머지 카테고리 문제 1~2개
- **예문**: 3줄 이하의 문장은 예문으로 출제
- **지문, 예문 형식**: 모든 문장 끝(. ? !) 뒤에 띄어쓰기
- **줄바꿈**: 인물들의 대사가 있는 
- 주제: 2022 개정 교육과정의 소재 목록 중 선택 (개인생활, 가정생활, 학교생활, 사회생활, 문화, 민주시민 관련)

# 문제 유형별 지침
1. **어휘**: 단어의 의미, 적절한 어휘 선택, 문맥상 의미 파악
2. **문법**: be동사, 일반동사, 시제, 조동사, to부정사, 동명사, 분사, 수동태, 비교급, 접속사, 관계사
3. **독해**: 세부정보 파악, 중심내용 파악, 논리적 관계 파악, 감정/의도 추론
4. **의사소통기능**: 인사, 감사, 사과, 정보 요청/제공, 의견 표현, 제안/권유
5. **영작**: 주어진 단어로 문장 완성, 영어로 답하기

# 문제 순서 및 배치
- **문제 순서는 카테고리별로 골고루 섞어서 배치하세요**
- 독해 문제가 반드시 첫 번째에 올 필요는 없습니다
- 어휘, 문법, 독해, 의사소통기능, 영작 문제를 적절히 섞어 다양한 순서로 배치

# 지문 연결 규칙
- 첫 번째 지문 기반 문항: passage에 지문 전문 포함
- 후속 지문 기반 문항: passage는 비우고 passage_ref에 첫 문항의 id 입력
- 일부 문항은 지문 없이 독립적으로 출제 가능

{reqs_block}

# 출력 형식 (JSON만 출력, 추가 텍스트 금지)
{{
  "questions": [
    {{
      "id": 1,
      "type": "objective|subjective|descriptive",
      "category": "어휘|문법|독해|의사소통기능|영작",
      "question": "질문 내용 (예: Which word best fits in the blank?)",
      "context": "예문/상황/추가설명 (예: A ______ is a big, strong animal.)",  // 필요시만
      "options": ["A) ...", "B) ...", "C) ...", "D) ..."],  // 객관식만
      "answer": "A|B|C|D",  // 객관식은 반드시 A,B,C,D 중 하나
      "passage": "지문 텍스트",  // 첫 지문 문항만
      "passage_ref": 지문 참조 문항 id  // 지문 참조 문항만
    }}
  ]
}}

**중요 작성 규칙**:
1. **question과 context 구분**: 
   - question: 순수한 질문/지시문만 (예: "Which word best fits in the blank?", "다음 빈칸에 들어갈 말은?")
   - context: 예문, 대화문, 상황 설명 등 (예: "A ______ is a big animal.", "Tom: Hello! ______")

2. **정답 형식 (매우 중요)**:
   - 객관식 answer: 반드시 "A", "B", "C", "D" 중 하나만 (따옴표 없이)
   - 주관식/서술형 answer: 정확한 영어 답안 문자열
   - 잘못된 예: "A)", "(A)", "1", "첫번째" → 올바른 예: "A"

3. **문장 부호 및 줄바꿈 규칙**:
   - 모든 문장 끝(마침표, 물음표, 느낌표) 뒤에는 반드시 띄어쓰기 한 칸 + \\n 줄바꿈
   - 예시: "Hello Tom. \\nHow are you? \\nI'm fine! \\nThank you."
   - passage와 context에서 모든 문장이 이 규칙을 따라야 함"""


def _extract_json(text: str) -> dict:
    # 코드펜스 제거
    cleaned = re.sub(r"^```[a-zA-Z]*|```$", "", text.strip())
    # 첫 번째 중괄호 JSON 추출
    match = re.search(r"\{[\s\S]*\}\s*$", cleaned)
    candidate = match.group(0) if match else cleaned
    try:
        return json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail=f"모델 응답 파싱 실패: {exc}")


def _normalize_questions(payload: dict, expected_objective: int, expected_subjective: int) -> Dict[str, object]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="모델 응답 형식이 올바르지 않습니다.")

    # 혼합형 questions 배열에서 type별로 분리
    questions = payload.get("questions", [])
    if not isinstance(questions, list):
        raise HTTPException(status_code=502, detail="questions 배열이 없거나 형식이 올바르지 않습니다.")

    normalized_objectives: List[OptionedQuestion] = []
    objective_answers: List[str] = []
    normalized_subjectives: List[SubjectiveQuestion] = []
    subjective_answers: List[str] = []

    for idx, q in enumerate(questions, start=1):
        try:
            q_id = int(q.get("id", idx))
            question_text = str(q["question"]).strip()
            q_type_raw = str(q.get("type", "")).strip().lower()
            category = str(q.get("category", "")).strip()
            context_text = str(q.get("context", "")).strip() or None
            passage_text = str(q.get("passage", "")).strip() or None
            passage_ref_val = q.get("passage_ref", None)
            passage_ref_int = int(passage_ref_val) if passage_ref_val is not None else None
            
            # type 필드로 문항 유형 구분
            if q_type_raw in {"objective", "객관식"}:
                # 객관식 문항 처리
                options = q.get("options", [])
                if not isinstance(options, list):
                    options = []
                answer = str(q.get("answer", "")).strip().upper()
                
                if len(options) != 4:
                    raise HTTPException(status_code=502, detail=f"문항 {q_id}: 객관식 문항은 보기 4개여야 합니다.")
                if answer not in {"A", "B", "C", "D"}:
                    raise HTTPException(status_code=502, detail=f"문항 {q_id}: 객관식 정답은 A/B/C/D 중 하나여야 합니다. 현재 값: '{answer}'")

                normalized_objectives.append(
                    OptionedQuestion(
                        id=q_id,
                        question=question_text,
                        options=options,
                        category=category,
                        context=context_text,
                        passage=passage_text,
                        passage_ref=passage_ref_int,
                        type="objective",
                    )
                )
                objective_answers.append(answer)

            elif q_type_raw in {"subjective", "descriptive", "주관식", "서술형"}:
                # 주관식/서술형 문항 처리
                answer_text = str(q.get("answer", "")).strip()
                if not answer_text:
                    raise HTTPException(status_code=502, detail=f"문항 {q_id}: 주관식/서술형 정답이 비어 있습니다.")
                
                subj_type: Literal["subjective", "descriptive"] = "descriptive" if q_type_raw in {"descriptive", "서술형"} else "subjective"
                normalized_subjectives.append(
                    SubjectiveQuestion(
                        id=q_id,
                        question=question_text,
                        category=category,
                        context=context_text,
                        passage=passage_text,
                        passage_ref=passage_ref_int,
                        type=subj_type,
                    )
                )
                subjective_answers.append(answer_text)
            else:
                raise HTTPException(status_code=502, detail=f"문항 {q_id}: 알 수 없는 문항 유형 '{q_type_raw}'")
                
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"문항 {idx} 파싱 오류: {exc}")

    # 개수 정합성: 초과분 절단
    if expected_objective >= 0 and len(normalized_objectives) != expected_objective:
        normalized_objectives = normalized_objectives[:expected_objective]
        objective_answers = objective_answers[:expected_objective]
    if expected_subjective >= 0 and len(normalized_subjectives) != expected_subjective:
        normalized_subjectives = normalized_subjectives[:expected_subjective]
        subjective_answers = subjective_answers[:expected_subjective]

    return {
        "objective_questions": normalized_objectives,
        "objective_answers": objective_answers,
        "subjective_questions": normalized_subjectives,
        "subjective_answers": subjective_answers,
    }


def _create_pdf_from_quiz(quiz_data: dict, include_answers: bool = False) -> BytesIO:
    """퀴즈 데이터로부터 PDF를 생성합니다."""
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas
        from reportlab.lib import colors
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        import re
    except ImportError as e:
        raise HTTPException(status_code=500, detail=f"reportlab 라이브러리가 설치되어 있지 않습니다: {e}")
    
    buffer = BytesIO()
    
    # PDF 문서 생성
    c = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    
    # 한글 폰트 등록
    korean_font = "Helvetica"
    try:
        import os
        font_path = "C:/Windows/Fonts/malgun.ttf"
        if os.path.exists(font_path):
            pdfmetrics.registerFont(TTFont('MalgunGothic', font_path))
            korean_font = "MalgunGothic"
        else:
            font_path = "C:/Windows/Fonts/gulim.ttc"
            if os.path.exists(font_path):
                pdfmetrics.registerFont(TTFont('Gulim', font_path))
                korean_font = "Gulim"
    except Exception:
        pass
    
    # 표 형태 2열 레이아웃 설정
    margin = 36  # 좌우 여백
    table_width = width - margin * 2
    column_width = table_width / 2  # 각 열의 너비
    left_x = margin
    right_x = margin + column_width
    
    # 제목 및 헤더
    c.setFont(korean_font, 16)
    title = f"{quiz_data.get('subject', '영어')} 문제지 ({quiz_data.get('level', '중학교 1학년')})"
    c.drawCentredString(width / 2.0, height - 40, title)
    
    # 날짜와 기타 정보
    c.setFont(korean_font, 10)
    today = datetime.now().strftime("%Y년 %m월 %d일")
    c.drawRightString(width - margin, height - 60, f"출제일: {today}")
    
    # 난이도와 카테고리 정보
    difficulty = quiz_data.get('difficulty', '')
    categories = ', '.join(quiz_data.get('categories', []))
    if difficulty:
        c.drawString(margin, height - 60, f"난이도: {difficulty}")
    if categories:
        c.drawString(margin, height - 75, f"영역: {categories}")
    
    # 상단 구분선 제거 (표 테두리로 대체)
    
    questions = quiz_data.get('questions', [])
    answers = quiz_data.get('answers', [])
    
    # 표 형태 2열 배치
    line_height = 14
    cell_padding = 8  # 셀 내부 여백
    
    def draw_text_in_box(text, x, y, box_width, box_height, font_size=9, is_passage=False):
        """표 안에 텍스트를 그리고 사용된 높이를 반환"""
        # 텍스트 정리
        text_clean = text.replace('\\n', '\n')
        text_clean = re.sub(r'<[^>]+>', '', text_clean)
        text_clean = text_clean.replace('...', '')
        text_clean = re.sub(r'\s+', ' ', text_clean)
        text_clean = text_clean.strip()
        
        # 지문일 때만 내부 박스 그리기 (열 너비에 맞게)
        if is_passage:
            box_margin = 8
            c.rect(x + box_margin, y - box_height + box_margin, 
                   box_width - box_margin * 2, box_height - box_margin * 2)
        
        # 텍스트 출력 위치 설정
        if is_passage:
            text_x = x + cell_padding + 5  # 지문은 박스 안쪽 여백
            max_text_width = box_width - cell_padding * 2 - 10  # 지문은 더 넓게 사용
        else:
            text_x = x + cell_padding
            max_text_width = box_width - cell_padding * 2 - 10  # 열 침범 방지
        
        text_y = y - cell_padding - 12  # 상단 여백
        
        c.setFont(korean_font, font_size)
        if is_passage:
            c.setFillColor(colors.black)
        else:
            c.setFillColor(colors.darkgrey)
            
        # 줄바꿈 처리
        lines = text_clean.split('\n')
        current_y = text_y
        
        for line in lines:
            if line.strip():
                # 박스 너비에 정확히 맞게 줄바꿈 (한글/영어 혼용 고려)
                if is_passage:
                    max_chars = int(max_text_width / 6.5)  # 지문은 더 넓게 사용
                else:
                    max_chars = int(max_text_width / 7)  # 일반 텍스트
                while len(line) > max_chars and current_y > y - box_height + cell_padding:
                    # 공백 기준으로 자르기 시도
                    break_point = line.rfind(' ', 0, max_chars)
                    if break_point == -1 or break_point < max_chars * 0.7:  # 너무 앞에서 자르면 강제로
                        break_point = max_chars
                    c.drawString(text_x, current_y, line[:break_point])
                    current_y -= line_height
                    line = line[break_point:].strip()
                
                if line and current_y > y - box_height + cell_padding:
                    c.drawString(text_x, current_y, line)
                    current_y -= line_height
        
        c.setFillColor(colors.black)
        return y - current_y + cell_padding
    
    def draw_question_in_cell(q, answer, x, y, cell_width, cell_height):
        """셀 안에 문제를 그리고 사용된 높이를 반환"""
        current_y = y - cell_padding
        
        # 문제 번호와 질문을 한 줄에 표시
        question_text = q['question'].replace('\\n', '\n')
        question_text = re.sub(r'<[^>]+>', '', question_text)
        question_text = question_text.replace('...', '')
        question_text = re.sub(r'\s+', ' ', question_text)
        question_text = question_text.strip()
        
        # 문제 번호 + 질문 텍스트 결합
        full_question = f"{q['id']}. {question_text}"
        
        c.setFont(korean_font, 9)
        question_lines = full_question.split('\n')
        for line in question_lines:
            if line.strip() and current_y > y - cell_height + cell_padding:
                # 셀 너비에 정확히 맞게 줄바꿈
                max_chars = int((cell_width - cell_padding * 2 - 10) / 7)  # 더 보수적으로
                while len(line) > max_chars and current_y > y - cell_height + cell_padding:
                    break_point = line.rfind(' ', 0, max_chars)
                    if break_point == -1 or break_point < max_chars * 0.7:
                        break_point = max_chars
                    c.drawString(x + cell_padding, current_y, line[:break_point])
                    current_y -= line_height
                    line = line[break_point:].strip()
                
                if line and current_y > y - cell_height + cell_padding:
                    c.drawString(x + cell_padding, current_y, line)
                    current_y -= line_height
        
        # Context (예문/상황) - 표 안에 직접 (비어있지 않을 때만)
        context_value = q.get('context')
        if (context_value and 
            context_value not in [None, 'None', 'null', ''] and 
            str(context_value).strip() and 
            str(context_value).strip().lower() not in ['none', 'null'] and 
            current_y > y - cell_height + 60):
            current_y -= 5
            c.setFont(korean_font, 8)
            c.setFillColor(colors.black)
            
            # Context 텍스트 처리
            context_text = str(context_value).replace('\\n', '\n')
            context_text = re.sub(r'<[^>]+>', '', context_text)
            context_text = context_text.replace('...', '')
            context_text = re.sub(r'\s+', ' ', context_text)
            context_text = context_text.strip()
            
            # Context 내용 출력
            context_lines = context_text.split('\n')
            for line in context_lines:
                if line.strip() and current_y > y - cell_height + cell_padding:
                    max_chars = int((cell_width - cell_padding * 2 - 5) / 6.5)  # Context는 더 넓게
                    while len(line) > max_chars and current_y > y - cell_height + cell_padding:
                        break_point = line.rfind(' ', 0, max_chars)
                        if break_point == -1 or break_point < max_chars * 0.7:
                            break_point = max_chars
                        c.drawString(x + cell_padding + 10, current_y, line[:break_point])
                        current_y -= line_height
                        line = line[break_point:].strip()
                    
                    if line and current_y > y - cell_height + cell_padding:
                        c.drawString(x + cell_padding + 10, current_y, line)
                        current_y -= line_height
            
            c.setFillColor(colors.black)
            current_y -= 10
        
        # 객관식 보기
        if q.get('type') == 'objective' and q.get('options'):
            c.setFont(korean_font, 8)
            for option in q['options']:
                if current_y > y - cell_height + cell_padding:
                    c.drawString(x + cell_padding + 12, current_y, option)
                    current_y -= line_height
        
        # 답안 작성란 (모든 문제 유형에 공통 적용)
        c.setFont(korean_font, 8)
        # 답안란을 위한 최소 공간 확보
        answer_space_y = y - cell_height + 30  # 답안란을 위한 공간 확보
        
        if q.get('type') == 'objective':
            # 객관식: 정답: _________ 형태
            answer_line = "정답: " + "_" * 12
            c.drawString(x + cell_padding + 12, answer_space_y, answer_line)
        elif q.get('type') == 'subjective':
            # 주관식: 1줄 고정
            c.drawString(x + cell_padding + 12, answer_space_y + 10, "답:")
            # 답안 작성 줄 그리기 (1줄)
            c.line(x + cell_padding + 12, answer_space_y, x + cell_width - cell_padding - 10, answer_space_y)
        else:  # descriptive
            # 서술형: 2줄 고정
            c.drawString(x + cell_padding + 12, answer_space_y + 20, "답:")
            # 답안 작성 줄 그리기 (2줄)
            c.line(x + cell_padding + 12, answer_space_y + 10, x + cell_width - cell_padding - 10, answer_space_y + 10)
            c.line(x + cell_padding + 12, answer_space_y, x + cell_width - cell_padding - 10, answer_space_y)
        
        # 정답 표시 (요청된 경우)
        if include_answers and answer:
            c.setFont(korean_font, 7)
            c.setFillColor(colors.red)
            c.drawString(x + cell_width - 80, y - 15, f"정답: {answer}")
            c.setFillColor(colors.black)
        
        return y - current_y
    
    # 2열 표 그리기
    current_y = height - 110
    
    # 전체 표 테두리 그리기
    table_height = height - 150  # 표 전체 높이
    c.rect(margin, 50, table_width, table_height)
    
    # 중앙 세로선 (2열 구분) - 표 높이에 맞게
    center_x = margin + column_width
    c.line(center_x, 50, center_x, 50 + table_height)
    
    # 첫 페이지 번호
    c.setFont(korean_font, 10)
    c.drawCentredString(width / 2.0, 30, "1")
    page_num = 1
    
    # 지문 처리 (왼쪽 열에 포함)
    passages_rendered = set()
    
    # 문제들을 2열로 배치
    left_y = current_y
    right_y = current_y
    
    for i, q in enumerate(questions):
        answer = answers[q['id'] - 1] if q['id'] <= len(answers) else ""
        
        # 지문이 있는 경우 먼저 처리 (공간이 있는 열에)
        if q.get('passage') and q['id'] not in passages_rendered:
            # 지문 높이 계산
            passage_lines = len(q['passage'].split('\n'))
            passage_height = max(100, passage_lines * line_height + 50)
            
            # 지문을 배치할 열 선택 (공간이 더 많은 곳)
            if left_y >= right_y and left_y - passage_height >= 60:
                # 왼쪽 열에 지문 배치
                passage_x = left_x
                passage_y = left_y
                target_column = "left"
            elif right_y - passage_height >= 60:
                # 오른쪽 열에 지문 배치
                passage_x = right_x
                passage_y = right_y
                target_column = "right"
            else:
                # 양쪽 열 모두 공간 부족 → 새 페이지
                c.showPage()
                page_num += 1
                # 새 페이지 (헤더 없음)
                # 새 페이지 표 그리기 (전체 높이 사용)
                table_height = height - 100  # 상하단 여백만 남기고 전체 사용
                c.rect(margin, 50, table_width, table_height)
                c.line(center_x, 50, center_x, 50 + table_height)
                
                # 페이지 번호
                c.setFont(korean_font, 10)
                c.drawCentredString(width / 2.0, 30, f"{page_num}")
                
                left_y = height - 60  # 상단 여백
                right_y = height - 60
                # 새 페이지에서는 왼쪽 열에 배치
                passage_x = left_x
                passage_y = left_y
                target_column = "left"
            
            # 선택된 열에 지문 그리기
            c.setFont(korean_font, 11)
            c.drawString(passage_x + cell_padding, passage_y - 20, "[지문]")
            
            # 지문 내용을 선택된 열에 맞게 그리기
            draw_text_in_box(
                q['passage'], 
                passage_x + cell_padding, 
                passage_y - 30, 
                column_width - cell_padding * 2, 
                passage_height - 40,
                font_size=10,
                is_passage=True
            )
            
            # 해당 열의 y 위치 업데이트
            if target_column == "left":
                left_y -= passage_height + 10
            else:
                right_y -= passage_height + 10
            passages_rendered.add(q['id'])
        
        # 문제 높이 계산 (대략적)
        question_height = 120  # 기본 문제 높이
        context_check = q.get('context')
        if (context_check and 
            context_check not in [None, 'None', 'null', ''] and 
            str(context_check).strip() and 
            str(context_check).strip().lower() not in ['none', 'null']):
            question_height += 60  # 예문이 있으면 추가
        if q.get('type') == 'objective' and q.get('options'):
            question_height += len(q['options']) * 15  # 선택지 높이
        
        # 왼쪽 열에 공간이 있으면 왼쪽에 배치 (세로로 진행)
        if left_y - question_height >= 60:  # 왼쪽 열에 공간이 있으면
            # 왼쪽 열에 문제 그리기
            draw_question_in_cell(q, answer, left_x, left_y, column_width, question_height)
            left_y -= question_height + 10
            
        else:
            # 왼쪽 열에 공간이 없으면 오른쪽 열 체크
            if right_y - question_height >= 60:  # 오른쪽 열에 공간이 있으면
                # 오른쪽 열에 문제 그리기
                draw_question_in_cell(q, answer, right_x, right_y, column_width, question_height)
                right_y -= question_height + 10
            else:
                # 양쪽 열 모두 공간 없음 → 새 페이지
                c.showPage()
                page_num += 1
                # 새 페이지 (헤더 없음)
                # 새 페이지 표 그리기 (전체 높이 사용)
                table_height = height - 100  # 상하단 여백만 남기고 전체 사용
                c.rect(margin, 50, table_width, table_height)
                c.line(center_x, 50, center_x, 50 + table_height)
                
                # 페이지 번호
                c.setFont(korean_font, 10)
                c.drawCentredString(width / 2.0, 30, f"{page_num}")
                
                left_y = height - 60  # 상단 여백
                right_y = height - 60
                
                # 새 페이지의 왼쪽 열에 문제 그리기
                draw_question_in_cell(q, answer, left_x, left_y, column_width, question_height)
                left_y -= question_height + 10
    
    c.save()
    buffer.seek(0)
    return buffer


def _grade_subjectives_with_gemini(model_name: str, level: str, questions: List[SubjectiveQuestion], truths: List[str], user_answers: List[str]) -> List[bool]:
    if not questions:
        return []
    _ensure_gemini_ready()
    items = []
    for q, truth, user in zip(questions, truths, user_answers):
        items.append({
            "id": q.id,
            "question": q.question,
            "expected_answer": truth,
            "user_answer": user,
        })

    prompt = (
        "너는 영어 주관식 채점자이다. 중학교 수준의 단답형 정답 여부만 판단하라.\n"
        f"수준: {level}\n"
        "각 항목에 대해 사용자의 답이 expected_answer와 의미적으로 동치인지 평가하라.\n"
        "형태의 사소한 차이는 허용하되, 철자 혹은 의미가 다르면 오답이다.\n"
        "**중요**: 개인 취향이나 주관적 의견을 묻는 문제(예: favorite season, favorite food 등)는 문법적으로 올바르고 질문에 적절히 답변했다면 정답으로 처리하라.\n"
        "다음 JSON 배열의 각 항목에 대해 동일한 순서의 결과를 반환하라.\n"
        "입력:\n"
        + json.dumps(items, ensure_ascii=False)
        + "\n출력 형식(JSON only): {\n  \"results\": [true, false, ...]\n}"
    )
    try:
        model = genai.GenerativeModel(model_name)
        response = model.generate_content(prompt)
        text = getattr(response, "text", None) or (response.candidates[0].content.parts[0].text if response and response.candidates else "")  # type: ignore
        data = _extract_json(text)
        results = data.get("results")
        if not isinstance(results, list):
            raise ValueError("results 배열이 없습니다.")
        bools = [bool(x) for x in results][: len(questions)]
        # 길이 보정
        while len(bools) < len(questions):
            bools.append(False)
        return bools
    except Exception as exc:
        # 모델 오류 시 보수적으로 모두 오답 처리
        return [False] * len(questions)


@app.get("/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "reportlab_available": REPORTLAB_AVAILABLE
    }


@app.post("/generate-questions", response_model=GenerateResponse, response_model_exclude_none=True)
def generate_questions(body: GenerateRequest) -> GenerateResponse:
    _ensure_gemini_ready()

    # 주의: 계정/API 버전에 따라 지원 모델이 다릅니다.
    # 기본값은 폭넓게 지원되는 모델로 설정합니다.
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-pro")
    obj_count, sub_count, des_count, _ = _resolve_counts(body)
    prompt = _build_generation_prompt(body, obj_count, sub_count, des_count)

    try:
        model = genai.GenerativeModel(model_name)
        response = model.generate_content(prompt)
        text = getattr(response, "text", None) or (response.candidates[0].content.parts[0].text if response and response.candidates else "")  # type: ignore
    except Exception as exc:  # pragma: no cover - 외부 API 예외
        raise HTTPException(status_code=502, detail=f"모델 호출 실패: {exc}")

    data = _extract_json(text)
    normalized = _normalize_questions(data, obj_count, sub_count + des_count)

    quiz_id = str(uuid.uuid4())
    # 응답/스토어: 혼합 questions 배열 구성
    combined_questions: List[CombinedQuestion] = []
    for q in normalized["objective_questions"]:
        combined_questions.append(
            CombinedQuestion(
                id=q.id,
                type="objective",
                category=q.category,
                question=q.question,
                context=q.context,
                options=q.options,
                passage=(None if (q.passage or "").strip().lower() == "none" else q.passage),
                passage_ref=q.passage_ref,
            )
        )
    for q in normalized["subjective_questions"]:
        combined_questions.append(
            CombinedQuestion(
                id=q.id,
                type=q.type,  # "subjective" 또는 "descriptive"
                category=q.category,
                question=q.question,
                context=q.context,
                options=None,
                passage=(None if (q.passage or "").strip().lower() == "none" else q.passage),
                passage_ref=q.passage_ref,
            )
        )

    # ID/순서 재배치: 지문 anchor → 해당 지문 참조 followers(객관/주관) → 독립 문항
    from collections import defaultdict

    used_ids: set[int] = set()
    anchors = sorted([q for q in combined_questions if q.passage], key=lambda x: x.id)
    followers_by_ref: Dict[int, List[CombinedQuestion]] = defaultdict(list)
    for q in combined_questions:
        if (not q.passage) and (q.passage_ref is not None):
            followers_by_ref[q.passage_ref].append(q)
    for ref in list(followers_by_ref.keys()):
        followers_by_ref[ref] = sorted(followers_by_ref[ref], key=lambda x: x.id)
    standalones = sorted([q for q in combined_questions if (not q.passage) and (q.passage_ref is None)], key=lambda x: x.id)

    new_questions: List[CombinedQuestion] = []
    old_to_new: Dict[int, int] = {}
    next_id = 1

    def append_copy(src: CombinedQuestion) -> None:
        nonlocal next_id
        new_questions.append(
            CombinedQuestion(
                id=next_id,
                type=src.type,
                category=src.category,
                question=src.question,
                context=src.context,
                options=src.options,
                passage=src.passage,
                passage_ref=src.passage_ref,
            )
        )
        old_to_new[src.id] = next_id
        used_ids.add(src.id)
        next_id += 1

    # 1) 각 anchor와 그 followers를 연속 배치
    for anchor in anchors:
        append_copy(anchor)
        for follower in followers_by_ref.get(anchor.id, []):
            append_copy(follower)

    # 2) 남은 독립 문항 배치
    for q in standalones:
        if q.id not in used_ids:
            append_copy(q)

    # 3) passage_ref를 신규 id로 재매핑
    for i, q in enumerate(new_questions):
        ref = q.passage_ref
        new_questions[i].passage_ref = old_to_new.get(ref, None) if ref is not None else None

    # 4) 정답 배열을 새로운 문항 순서에 맞게 재배치
    # 원래 문항들의 ID를 키로 하는 정답 딕셔너리 생성
    objective_answer_map = {}
    subjective_answer_map = {}
    
    for q, ans in zip(normalized["objective_questions"], normalized["objective_answers"]):
        objective_answer_map[q.id] = ans
    
    for q, ans in zip(normalized["subjective_questions"], normalized["subjective_answers"]):
        subjective_answer_map[q.id] = ans
    
    # 새로운 순서에 맞게 정답 배열 재구성
    reordered_answers = []
    for new_q in new_questions:
        # 원래 ID를 찾기 위해 old_to_new 역매핑
        original_id = None
        for orig_id, new_id in old_to_new.items():
            if new_id == new_q.id:
                original_id = orig_id
                break
        
        if original_id is None:
            continue
            
        if new_q.type == "objective":
            answer = objective_answer_map.get(original_id, "")
        else:  # subjective or descriptive
            answer = subjective_answer_map.get(original_id, "")
        
        reordered_answers.append(answer)

    QUIZ_STORE[quiz_id] = {
        "answers": reordered_answers,  # 재배치된 정답 배열
        "questions": [q.model_dump() for q in new_questions],
        "subject": "영어",
        "level": body.grade,
        "difficulty": body.difficulty,
        "categories": body.categories,
        "model": model_name,
    }

    # 응답에는 passage(단원 전체 텍스트)는 제외, 문항 단위 passage/passsage_ref만 유지
    return GenerateResponse(
        quiz_id=quiz_id,
        subject="영어",
        level=body.grade,
        questions=[q for q in new_questions],
        unit=None,
    )


@app.post("/submit-answers", response_model=SubmitResponse)
def submit_answers(body: SubmitRequest) -> SubmitResponse:
    record = QUIZ_STORE.get(body.quiz_id)
    if not record:
        raise HTTPException(status_code=404, detail="해당 quiz_id를 찾을 수 없습니다.")

    try:
        answers: List[str] = record.get("answers", [])  # type: ignore - 재배치된 정답 배열
        questions_combined: List[dict] = record["questions"]  # type: ignore
        model_name: str = record.get("model", os.getenv("GEMINI_MODEL", "gemini-2.5-pro"))  # type: ignore
    except Exception:
        raise HTTPException(status_code=500, detail="저장된 퀴즈 데이터가 손상되었습니다.")

    total_required = len(questions_combined)
    if len(body.answers) != total_required:
        raise HTTPException(status_code=400, detail="제출한 답안 수가 생성된 전체 문항 수와 다릅니다.")

    # 정답 개수 확인
    if len(answers) != total_required:
        raise HTTPException(status_code=500, detail="저장된 정답 수가 문항 수와 일치하지 않습니다.")

    # 주관식/서술형 문항들만 별도로 추출해서 모델 채점
    subjective_questions = []
    subjective_truths = []
    subjective_user_answers = []
    subjective_indices = []
    
    for i, (q, user_ans, truth) in enumerate(zip(questions_combined, body.answers, answers)):
        if q.get("type") in ["subjective", "descriptive"]:
            subjective_questions.append(SubjectiveQuestion(**q))
            subjective_truths.append(truth)
            subjective_user_answers.append(str(user_ans or "").strip())
            subjective_indices.append(i)

    # 주관식 채점 (모델 호출)
    subj_bools = _grade_subjectives_with_gemini(
        model_name,
        record.get("level", "중학교 1학년"),  # type: ignore
        subjective_questions,
        subjective_truths,
        subjective_user_answers,
    )

    results: List[SubmitResultItem] = []
    correct_count = 0
    subj_idx = 0

    # 순서대로 채점
    for display_id, (q, user_ans, truth) in enumerate(zip(questions_combined, body.answers, answers), start=1):
        if q.get("type") == "objective":
            # 객관식 채점
            your_u = (user_ans or "").strip().upper()
            is_correct = your_u == truth
            if is_correct:
                correct_count += 1
            results.append(
                SubmitResultItem(
                    id=display_id,
                    correct=is_correct,
                    correct_answer=truth,
                    your_answer=your_u,
                )
            )
        elif q.get("type") in ["subjective", "descriptive"]:
            # 주관식/서술형 채점
            is_correct = bool(subj_bools[subj_idx]) if subj_idx < len(subj_bools) else False
            your = str(user_ans or "").strip()
            subj_idx += 1
            if is_correct:
                correct_count += 1
            results.append(
                SubmitResultItem(
                    id=display_id,
                    correct=is_correct,
                    correct_answer=truth,
                    your_answer=your,
                )
            )

    return SubmitResponse(score=correct_count, total=total_required, results=results)


@app.post("/generate-pdf")
def generate_pdf(body: GeneratePdfRequest) -> StreamingResponse:
    """저장된 퀴즈를 PDF 문제지로 변환합니다."""
    record = QUIZ_STORE.get(body.quiz_id)
    if not record:
        raise HTTPException(status_code=404, detail="해당 quiz_id를 찾을 수 없습니다.")
    
    try:
        # PDF 생성
        pdf_buffer = _create_pdf_from_quiz(record, body.include_answers)
        
        # 파일명 생성
        subject = record.get('subject', '영어')
        level = record.get('level', '중학교 1학년')
        unit = record.get('unit', '')
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        filename = f"{subject}_{level}"
        if unit:
            filename += f"_{unit}"
        if body.include_answers:
            filename += "_정답포함"
        filename += f"_{timestamp}.pdf"
        
        # 한글 파일명을 URL 인코딩
        from urllib.parse import quote
        encoded_filename = quote(filename.encode('utf-8'))
        
        return StreamingResponse(
            BytesIO(pdf_buffer.read()),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"
            }
        )
        
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF 생성 실패: {exc}")


@app.get("/quiz/{quiz_id}")
def get_quiz(quiz_id: str) -> dict:
    """저장된 퀴즈 정보를 조회합니다."""
    record = QUIZ_STORE.get(quiz_id)
    if not record:
        raise HTTPException(status_code=404, detail="해당 quiz_id를 찾을 수 없습니다.")
    
    # 정답 정보는 제외하고 반환
    return {
        "quiz_id": quiz_id,
        "subject": record.get("subject"),
        "level": record.get("level"),
        "difficulty": record.get("difficulty"),
        "categories": record.get("categories"),
        "questions": record.get("questions", [])
    }

