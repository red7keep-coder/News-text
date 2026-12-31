"""2단계 글쓰기 (기획안 4절 5 ~ 8번). 가장 최근 사건 목록(eventsets)에서 사건을 골라 글 초안을 쓴다.

  ⑤ 고르기  독립 출처 두 곳 이상인 사건, 그다음 1급 한 곳 사건(eligible 사실이 있는 것, 70절 R99) — 출처가 많은 순.
            글 재료는 eligible 사실 줄만, 사건의 주된 주체와 다른 일인 줄은 뺀다(71절 Q58). 1급 한 곳 줄의 숫자는 쓸 수 있다.
            지난 7일 글과 thread 가 같으면 새 사실이 있을 때만 같은 thread 로 쓴다(71절 R100 ②, 블로그가 앞 글 주소에 고쳐 씀).
            thread 가 없는 지난 48시간 글과는 지금처럼 참고 기사가 절반 넘게 겹치면 건너뛴다
  ⑥ 쓰기    사건의 사실 목록과 '독립 출처 두 곳 이상이 맞춘 숫자'만 재료로 준다. 기사 본문은 주지 않는다
  ⑦ 검사    재료에 없는 숫자 · 한 곳만 쓴 숫자 · 매수 · 매도 권유 · 기사 제목과 겹침 · 문체 · 분량을 코드로 보고,
            걸리면 이유를 붙여 고쳐 쓰게 한다 (쓰기 포함 최대 WRITE_TRIES번)
  ⑦-2 사실 확인  검사를 통과한 글을 Flash Lite가 문장마다 재료와 견준다. 근거 없는 문장은 코드가 지우고(다시 쓰지 않음),
            지운 뒤 다시 검사해 분량 등이 모자라면 '검사 실패'. 제목에 근거 없는 내용이 있으면 '검사 실패'
  ⑧ 저장    posts/{id}: 통과하면 status '초안', 끝내 못 넘으면 '검사 실패'와 이유. 참고 기사 링크는 sources로 따로 둔다
            '초안'은 블로그 저장소(BLOG_PROJECT)의 posts/{id}에도 글 칸만 쓴다 — 참고 기사 · 언론사 · 재료는 넘기지 않는다 (11-22 사용자)

글 칸 (블로그 12절, version 2): title · summary(맨 앞 요약) · banner{titles, keys}(그림 위 제목 후보 · 아래 요약 낱말) · body · slug.
  본문 강조는 **결과** 문단마다 1곳 · ==재료에 있는 이유== 0 ~ 2곳. 새 칸이 규칙을 어겨도 다시 쓰지 않는다(글쓰기 모델 하루 20회):
  강조는 표시만 떼고, 배너는 숫자 든 후보를 빼고, 요약은 숫자 검사 · 사실 확인에 걸리면 비운다.

공개 로그에는 건수 · 상태만 찍는다. 재료 · 글 · 제목 · 주소는 찍지 않는다 (기획안 3절).
모델: GEMINI_WRITE_MODELS (기본 gemini-3.5-flash-lite → gemini-3.1-flash-lite, 하루 500회). 12-19 사용자: 글이 질문에 답하는 짧은
요약이 되어 라이트로 — 나간 글 15편 시험에서 11 ~ 12편 통과. 예전 기본 = gemini-4-hydrogen → gemini-3.6-flash(하루 20회 · 분당 5회).
사실 확인: GEMINI_CHECK_MODELS (기본 gemini-3.5-flash-lite → gemini-3.1-flash-lite). 하루 500회.
"""
import hashlib
import math
import os
from collections import Counter
import re
import time
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

import requests

import links
import llm
import names
import number_style
import questions
import threads
from common import clean_title, event_key, log, num_key

KST = timezone(timedelta(hours=9))
# 미국 글쓰기 (12-19): MARKET=us 면 미국 사건 목록(eventsets_us)으로 쓰고 수집기 글은 posts_us 에 둔다.
# 블로그 저장소 posts 에는 BLOG_US_POSTS=1 일 때만 market "us" 를 붙여 쓴다(블로그가 미국 글을 나눠 받을 준비가 된 뒤).
MARKET = (os.environ.get("MARKET") or "kr").strip().lower()
US = MARKET == "us"
BLOG_US_POSTS = os.environ.get("BLOG_US_POSTS") == "1"
NY = ZoneInfo("America/New_York")   # 미국 글의 기준일 = 뉴욕 날짜 (06:00 KST 회차는 미국 전날 장 마감 뒤 — 한국 날짜면 재료에 없는 '19일'을 씀)
WRITE_MODELS = [m.strip() for m in (os.environ.get("GEMINI_WRITE_MODELS") or "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")
                if m.strip()]
CHECK_MODELS = [m.strip() for m in (os.environ.get("GEMINI_CHECK_MODELS") or "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")
                if m.strip()]
WRITE_MINUTES = int(os.environ.get("WRITE_MINUTES") or 40)   # 편수 상한 대신 시간으로만 멈춘다 (12-19). write.yml 은 95분(12-20, 남은 글은 다음 회차가 씀)
WRITE_GAP = 5              # 라이트 분당 15회 한도 (12-19: 고급 모델 분당 5회 때의 13초에서 줄임)
WRITE_TRIES = 3            # 쓰기 + 고쳐 쓰기 2번
DEDUP_HOURS = 48
BUSY_WAIT = 300            # Gemini 혼잡(503)이면 5분 쉬고
BUSY_ROUNDS = 2            # 두 번까지 다시
MAX_CHARS = 1500                  # 12-23: 900 → 1500 (긴 글을 기사로 — 재료 17줄짜리 미국 법안 글이 947자).
                                  # 하한은 없앰(사용자 12-19: 질문에 답하는 글은 짧으면 짧은 대로). 작은 제목 줄은 세지 않는다
HEAD_MAX = 16                     # 작은 제목 길이 (띄어쓰기 포함)
ASK_FORM = re.compile(r"무엇|누구|언제|어디|얼마|어떻게|어떤|어느|왜|몇\s"                       # 12-23 사용자: 작은 제목은 물음꼴이 아니라 주제 명사형
                      r"|(는가|인가|은가|을까|일까|할까|는지|인지|[했됐였았었렸겼]나|하나|되나|있나|없나|[짓사팔쓰받내]나|다)$")
# 강조 (블로그 12절 R16, 11-22): **결과** 문단마다 1곳 · ==재료에 있는 이유== 문단마다 0 ~ 2곳. 어기면 고쳐 쓰지 않고 표시만 뗀다
BOLD_PARA, HL_PARA, MARK_LEN = 1, 2, (2, 25)
BANNER_TITLES, BANNER_KEYS = 3, 3      # 배너 제목 후보 · 아래 요약 낱말 수 (R13 · R14)
DAY_MAX = 2                                                # 같은 날짜는 본문에 두 번까지 (11-20)
HEADS_MAX = 3                     # 작은 제목 수 (12-30 사용자: 작은 제목이 너무 많다 — 187자마다 하나꼴이던 것)
HEADS_LONG = 1200                 # 본문이 이보다 길 때만 작은 제목 셋까지, 그 아래는 둘까지
LEAD_SAME = 0.55                  # 12-30 사용자: 요약과 첫 문단이 비슷해 두 번 읽는 느낌 — 첫 문단 문장이 요약과 이만큼 겹치면 하나만 남긴다
SUMMARY_SAME = 0.8               # 86절 R129: 요약 문장이 첫 문단 문장과 이만큼 겹치면 같은 문장 (요약 · 첫 문단은 본래 같은 일을 말하므로 되풀이보다 높게)
REPEAT_SCORE = 0.6               # 두 문장의 낱말이 이만큼 겹치면 되풀이로 본다 (11-20 초안 두 편으로 맞춤)
TITLE_MAX = 48
SLUG_WORDS = (3, 6)
STOCKS_MAX = 3            # 블로그 비교 칸에 넘길 종목 수 (11-22 블로그 Q1)
# 60절 R82: stocks 이름은 블로그가 공개하는 종목 목록(rows[].t 코드 · n 이름)의 이름으로 맞춘다. 목록에 없는 코드는 기사 표기 그대로.
# 예비 주소가 있으면 STOCK_LIST_URLS(쉼표로)로 넘긴다. 공개 로그에는 주소를 찍지 않는다.
STOCK_LIST_URLS = [u.strip() for u in (os.environ.get("STOCK_LIST_URLS")
                                       or f"https://alpha-scope.pages.dev/{'us' if US else 'kr'}/_lists.json").split(",") if u.strip()]
STOCK_CODE = re.compile(r"[A-Z]{1,5}(?:\.[A-Z])?" if US else r"\d{6}")    # 미국 목록은 티커 · 한글 이름 (블로그 us/_lists.json)
_stock_names = None
BLOG_VERSION = 2          # 2: summary · banner · ==이유== 강조 (블로그 12절 Q18)

CAT_KO = {
    "RATES_FED": "금리 · 중앙은행", "INFLATION": "물가", "GROWTH_JOBS": "경기 · 고용", "TARIFF_TRADE": "관세 · 무역",
    "GEOPOLITICS": "지정학", "OIL_ENERGY": "유가 · 에너지", "AI_CAPEX": "AI · 반도체", "EARNINGS": "실적",
    "CORP_EVENT": "기업 사건", "REGULATION": "규제", "FISCAL_POLITICS": "재정 · 정치", "CREDIT_BANKS": "금융 · 신용",
    "MARKET_STRUCTURE": "수급 · 시장", "FX_GLOBAL": "환율 · 해외", "CRYPTO": "암호화폐", "REAL_ESTATE": "부동산", "OTHER": "그 밖",
}

WRITE_PROMPT = """당신은 AlphaScope 블로그의 경제 뉴스 글을 씁니다. 아래 '재료'만 보고, 이 소식을 본 독자가 묻는 질문에 답하는 글을 쓰세요.
기사를 다시 쓰는 것이 아니라, 아래 '독자의 질문'에 순서대로 답하는 글입니다. 재료의 사실 줄은 빠짐없이 글에 담습니다.
재료는 여러 언론사 기사에서 뽑은 사실입니다. 기사 원문은 없으며, 재료에 없는 내용을 더하면 안 됩니다.

사건: {title}
분류: {cat}
{company_line}기준일: {date} (글에서는 '{day}일'로 씁니다)

핵심 사실 (제목과 요약이 이 일을 말합니다. 본문은 이 일을 다시 알리지 않습니다): {key}

재료 (사실, 괄호는 그 사실을 쓴 독립 출처 수):
{facts}
{steps}
독자의 질문 (이 순서로 답합니다. 재료에 답이 없는 질문은 건너뛰고, '알려지지 않았다'처럼 빈 답을 쓰지 않습니다):
{questions}

재료에 나오는 사람 (어떻게 쓸지, 아래 '사람' 규칙에 따라 정해 둠):
{people}

글에 쓸 수 있는 숫자 (독립 출처 두 곳 이상이 같은 값을 썼거나, 1급 언론사 한 곳이 쓴 값):
{agreed}

글에 쓰면 안 되는 숫자 (1급이 아닌 한 곳만 씀):
{single}

규칙:
- 짜임: 독자는 요약을 읽고 바로 아래 본문을 읽습니다. 1번 질문(무슨 일인가)은 요약이 답하고, 본문은 요약에 없는 것부터 이어 씁니다.
  첫 문단은 작은 제목 없이, 요약에 없는 가장 중요한 세부(얼마 · 누구와 · 언제 · 왜)로 시작합니다. 요약에 쓴 일 · 숫자 · 날짜를 본문에서 다시 쓰지 않습니다.
    예: 요약 '삼성물산이 19일 세노코에너지와 발전소 공사 계약을 맺었습니다.' → 본문 첫 문장 '삼성물산이 받는 공사비는 1조 원이고 공사 기간은 5년입니다.'
    첫 문단은 요약을 읽고 바로 떠오르는 물음(왜 · 얼마 · 어떻게)에 답합니다. 요약과 반대로 읽히는 사실이나 예외 · 유예 · 단서로 시작하지 않습니다.
    말한 사람이 달라도 뜻이 같은 말(반대한다 · 대응하겠다 · 늘리겠다)이면 되풀이입니다. 요약에 그 말을 썼으면 첫 문단은 다른 내용(이유 · 조건 · 방법 · 숫자)으로 시작하고,
    다른 사람이 한 같은 말은 뒤 문단에서 'A와 B도 같은 뜻을 밝혔습니다'처럼 한 문장으로 묶습니다.
    첫 문장도 무엇에 대한 말인지 드러나게(회사 · 제품 · 숫자의 이름을 넣어) 홀로 읽히게 씁니다. '이로써' · '이날' · '이 회사는' · '반면'으로 시작하지 않습니다.
  본문은 작은 제목 없이 문단과 문단이 이어지는 글로 씁니다. 재료가 15줄 안쪽이면 작은 제목을 달지 않습니다.
  그보다 길 때만, 다루는 일이 아주 달라지는 곳에 1 ~ 2개(재료가 25줄을 넘으면 3개까지) 답니다. 그때는 문단 맨 앞 줄에 '## 작은 제목'을 두고 줄을 바꿔 쓰며, 한 제목 아래에 문단이 둘 이상 이어집니다.
  제목을 뺐다고 내용을 줄이지 않습니다. 제목이 있었다면 나눠 썼을 내용을 모두 그대로 쓰고, 가까운 내용끼리 한 문단에 모읍니다.
  문단 나누기: 말한 사람이나 재료 순서가 아니라 다루는 내용으로 나눕니다. 같은 내용(같은 품목 · 같은 이유 · 같은 일정)은 누가 말했든 한 문단에 모으고, 두 문단에 갈라 쓰지 않습니다.
    같은 사람의 말은 한 곳에 모아 이름을 한 번만 밝히고, 이어지는 문장은 '이어 …고 말했습니다'처럼 이름 없이 씁니다. 같은 사람에게 '…도'를 붙여 다른 사람처럼 쓰지 않습니다.
    날짜만 다른 같은 뜻의 말은 한 문장에 묶습니다.
    서로 엇갈려 보이는 사실(늘린다 ↔ 줄인다 · 막는다 ↔ 미룬다)은 떨어뜨리지 않고 바로 이어 '다만'으로 함께 씁니다. 글 끝에 따로 남기지 않습니다.
    쓰기 전에 문단마다 무엇을 다룰지 먼저 정하고, 앞 문단을 읽은 독자가 다음에 궁금해할 순서로 놓습니다. 지나온 일은 먼저 일어난 것부터 씁니다.
  문단 잇기: 새 문단의 첫 문장은 앞 문단에서 말한 일 · 물건 · 때를 다시 잡아 무엇에 대한 말인지 드러냅니다. 문단마다 회사 이름으로 시작하지 않습니다. 제목이 없어도 첫 문장만 읽으면 그 문단의 이야기를 알 수 있어야 합니다.
    예: 앞 문단이 공사비 이야기면 → '공사는 2027년 3월에 시작합니다.' / 앞 문단이 법안 내용이면 → '법안에 대해 중국 상무부는 …고 밝혔습니다.'
    재료에 없는 원인 · 결과를 '그래서' · '이 때문에' · '이에 따라'로 만들어 잇지 않습니다.
  문단마다 2 ~ 5문장이고, 한 문장짜리 문단은 가까운 문단에 붙입니다.
    예: '총보수' · '종목 교체 주기' · '환헤지' · '투자 대상 국가'를 따로 세우지 않고 '## 상품 구조와 비용' 하나로.
  작은 제목 = 그 아래 문단들이 다루는 내용을 이 소식의 말로 쓴 짧은 명사형 제목. 물음꼴로 쓰지 않고 명사로 끝냅니다.
    예: '계약 기간은 언제까지인가' → '## 계약 기간' · '배당은 어떻게 바뀌나' → '## 배당 기준 변경' · '남은 절차와 날짜는' → '## 합병 · 상장 일정'.
    '주요 내용' · '기타' · '관련 사항'처럼 어느 글에나 붙는 말은 쓰지 않습니다. 그 문단에 없는 내용을 제목에 넣지 않습니다.
  작은 제목은 {head_max}자 이내, 물음표 · 숫자 · 강조 표시 없이. 같은 작은 제목을 두 번 쓰지 않습니다.
  '확정인가 추진인가' · '누가 밝혔나'는 작은 제목을 달지 않습니다. 따로 문장도 두지 않고, 다른 문장의 동사(체결했습니다 · 추진합니다)와 주어(○○는 공시했습니다)로 드러냅니다.
  '이미 완료된 일입니다' · '확정된 사안입니다' 같은 선언 문장을 쓰지 않습니다.
  관계자의 다짐 · 포부 · 각오('성공적으로 완수하겠다' · '최선을 다하겠다' · '경험을 바탕으로')는 질문의 답이 아니므로 쓰지 않습니다.
  재료의 사실 줄은 하나도 빠뜨리지 않습니다(다짐 · 포부만 뺍니다). 어느 질문의 답도 아닌 사실은 내용이 가장 가까운 문단에 넣고,
  작은 제목을 새로 만들지 않습니다. 재료의 '□'는 확인이 덜 된 숫자 자리입니다. □가 걸린 말마디는 통째로 빼고 나머지로
  온전한 문장을 씁니다('연간 □개를 공급할 수 있으며 100만개 생산이 목표' → '연간 100만개 생산이 목표'). 남는 말이 없으면 그 줄은 쓰지 않습니다.
  '확정 전'이 붙은 일은 끝난 일처럼 쓰지 않습니다. 계획이면 '할 계획입니다', 전망이면 '전망했습니다', 의혹이면 '의혹이 나왔습니다'처럼 그 일에 맞는 동사 하나로 쓰고,
  '아직 정해지지 않았습니다'를 덧붙이지 않습니다.
  요약 · 첫 문단에 이미 쓴 사실(상대 · 금액 · 날짜 · 대상)은 뒤 문단에서 다시 쓰지 않습니다. 그 질문은 이미 답했으므로 작은 제목도 달지 않고 건너뜁니다.
    예: 요약 '삼성물산은 세노코에너지와 1조 원 규모 계약을 체결했습니다' 뒤에 '## 누구와 계약했나 / 계약 상대방은 세노코에너지입니다'를 쓰지 않습니다.
- 분량: 본문(작은 제목 빼고) {max_chars}자 이내. 문단 사이는 빈 줄. 줄이는 것보다 재료를 다 쓰는 것이 먼저입니다. 사실 줄 하나에 문장 하나쯤으로,
  그 줄의 숫자 · 상대 · 날짜 · 조건을 빼지 않고 씁니다. 다만 분량을 채우려고 같은 사실을 다른 말로 되풀이하지 않습니다. 한 사실은 글 전체에서 한 번만 씁니다.
  재료에 뜻이 거의 같은 줄이 둘 이상이면 더 자세한 줄을 바탕으로 한 문장에 합칩니다. '처음으로 …했습니다. …한 것도 처음입니다'처럼 나눠 쓰지 않습니다.
- 문체: 본문은 합니다체(-했습니다 · -입니다)로 끝냅니다. 모든 문장이 '니다.'로 끝나야 합니다.
- 제목: 헤드라인체. 명사형으로 끝내고 마침표 없이 {title_max}자 이내.
- 숫자: '쓸 수 있는 숫자'만 값 그대로 씁니다. 계산 · 반올림 · 환산을 하지 않습니다. 숫자가 없으면 숫자 없이 씁니다.
  1,000 이상은 세 자리마다 쉼표를 넣습니다. 예: 30,063원 · 5,137.89포인트 (연도 · 소수점 뒤는 그대로).
  {count_rule}
- 날짜: 재료의 '때'에 적힌 꼴 그대로 씁니다. 이번 달은 '19일'처럼 일만, 올해 다른 달은 '10월 31일', 다른 해만 '2027년 6월 30일'.
  올해 연도와 이번 달은 쓰지 않습니다. 날짜는 처음 한 번, 그리고 날짜가 바뀔 때만 씁니다(19일 … 18일 뉴욕증시는 …).
  같은 날짜를 문장마다 다시 쓰지 않습니다. 같은 날짜는 본문에 두 번까지만 씁니다.
  '~ 기준으로 ~했습니다'는 '19일 기준 ~였습니다'처럼 줄여 씁니다.
- 사람: 한국 사람은 아래 세 부류만 이름을 씁니다. 이름을 쓸 때는 '기관 이름 직함' 순서입니다. 예: '산업통상부 강감찬 장관은'.
    국가 요직: 대통령 · 국무총리 · 장관 · 국회의장 · 여야 당대표
    경제 · 금융 수장: 한국은행 총재 · 금융위원장 · 금융감독원장 · 공정거래위원장 · 국세청장
    대기업 총수: 그룹 회장
  그 밖의 한국 사람(대표이사 · 임원 · 부장 · 국회의원 · 차관 · 연구원 등)은 이름을 쓰지 않고 '회사 · 기관 부서 직함'으로만 씁니다.
    예: '현대모비스 기획팀 부장은' (O) / '현대모비스 이규석은' (X). 재료에 직함이 없으면 '현대모비스 측은'처럼 씁니다.
  회사 · 기관은 언제나 이름을 씁니다. '회사 측은' · '회사는' · '당사는' · '해당 회사는'처럼 어느 회사인지 없이 쓰지 않습니다.
    이름 되풀이: 회사가 하나뿐인 소식은 요약에서 이름을 밝혔으므로 본문에서 그 이름을 두 번까지만 씁니다. 이름으로 시작하는 문장을 잇달아 쓰지 않습니다.
      나머지 문장은 물건 · 장소 · 때 · 숫자를 앞세우거나 주어를 뺍니다. 제품 이름도 문장마다 되풀이하지 않습니다.
      제품 · 사업 이름도 마찬가지입니다. 같은 이름으로 시작하는 문단은 글 전체에서 하나뿐이고, 나머지 문단은 부품 · 기술 · 장소 · 때 · 수치로 시작합니다.
      예: '현대모비스는 5월 공장을 지었습니다. 현대모비스는 직원 300명을 뽑습니다.' (X) → '공장은 5월에 지었습니다. 새로 뽑는 직원은 300명입니다.' (O)
      주어는 바로 앞 문장과 주체가 같을 때만 뺍니다. 실적 · 금액 · 계획이 누구의 것인지 문장만 읽고 알 수 없으면 이름을 씁니다.
      회사 · 기관이 둘 이상 나와 누가 한 일인지 헷갈릴 때는 주체가 바뀌는 문장마다 이름을 씁니다.
    재료가 '회사는'이라고만 적었으면 위 '사건의 회사'나 재료의 다른 줄에서 그 회사 이름을 찾아 씁니다.
  외국 사람은 '회사 · 기관 + 이름 + 직함'을 함께 씁니다. 예: 'ASML 크리스토프 푸케 CEO는'. 이름만 쓰지 않습니다.
  단, 누구나 아는 인물(국가 정상 · 세계적 기업 창업자 · CEO: 트럼프 · 이재명 · 시진핑 · 푸틴 · 김정은 · 젠슨 황 · 일론 머스크 · 베센트 등)은
  제목 · 요약 · 본문 어디서나 '이름 + 직함'으로 쓰고, 직함 앞의 나라 · 회사 이름은 붙이지 않습니다. 처음엔 '도널드 트럼프', 그다음엔 '트럼프'도 됩니다.
    예: '트럼프 대통령이' · '이재명 대통령은' · '젠슨 황 CEO가' · '시진핑 주석과 푸틴 대통령은' (O) / '도널드 트럼프 미국 대통령이' · '젠슨 황 엔비디아 CEO가' (X).
    자리 자체가 소식이면(취임 · 사임 · 복귀) 직함을 그대로 두고, 지금 자리가 아니면 '트럼프 전 대통령'처럼 씁니다.
  사람 이름은 굵게 하지 않습니다.
- 재료에 없는 배경 지식(지난 연도 · 날짜 · 역사 · 다른 사건)을 덧붙이지 않습니다. 알고 있는 사실이라도 재료에 없으면 쓰지 않습니다.
- 사실만 씁니다. 전망 · 평가 · 비유 · 기자 해석을 더하지 않습니다(좋다 · 우려 · 기대감 · 호재 · 악재 같은 말 금지).
- 매수 · 매도 · 추천 같은 투자 권유를 쓰지 않습니다.
- 재료의 문장을 그대로 옮기지 말고 새 문장으로 씁니다. 언론사 이름을 쓰지 않습니다.
- 줄표(—)를 쓰지 않습니다. ':' 와 '·' 는 앞뒤를 띄웁니다.
- 약어는 한글로 풀고 괄호에 둡니다(주당순이익(EPS)). AI · ETF · CPI 같은 널리 쓰는 이름은 그대로.
- '섹터' · '닿다'라는 말, '이 사건' 같은 지시어를 쓰지 않습니다. 이름을 그대로 씁니다.
- 출처 · 면책 · AI 고지 꼬리말을 붙이지 않습니다.
- 강조 (본문에만 씁니다. 제목 · 요약 · 배너에는 쓰지 않습니다):
  **결과**: 일어난 일 자체(결정 · 발표 · 핵심 숫자)를 나타내는 짧은 말을 문단마다 1곳 감쌉니다.
  ==이유==: 재료에 있는 이유 · 배경(누가 밝힌 이유, 결정의 근거, 사건의 조건)을 나타내는 짧은 말을 문단마다 0 ~ 2곳 감쌉니다.
  재료에 이유가 없으면 ==…==는 쓰지 않습니다. 당신의 해석 · 전망에는 쓰지 않습니다.
  감싸는 말은 5 ~ 25자의 짧은 덩어리입니다. 문장 전체 · 사람 이름만 · 숫자 하나만은 감싸지 않고, 표시 안에 다른 표시를 넣지 않습니다.
  예: 올해 누적 수출액이 **1조 달러를 돌파**했습니다. 산업통상부는 ==반도체 수출 증가==가 바탕이 됐다고 밝혔습니다.
- summary: 글 맨 앞에 놓을 요약. 한 문장(합니다체, 80자 안팎)으로 위 '핵심 사실'(누가 언제 무엇을 했나)을 씁니다. 꼭 필요한 조건이 있을 때만 한 문장을 더합니다. 곁가지 · 배경만으로 쓰지 않습니다. 재료에 있는 것만 씁니다.
  재료에 없는 목적 · 효과 · 해석('…하기 위한' · '…가 가능해졌습니다' · '꾸준한' · '지배구조 개편')을 덧붙이지 않습니다.
  요약에 쓴 내용은 본문에 다시 나오지 않습니다. 본문에서 쓸 세부를 요약에 미리 쓰지 않습니다.
- banner.titles: 그림 위 큰 제목 후보 2 ~ 3개, 좋은 것부터. 후보마다 ["첫 줄", "둘째 줄"] (첫 줄 = 무슨 일, 둘째 줄 = 결과).
  줄마다 띄어쓰기 빼고 한글 10자 이내. 글 제목을 짧게 줄인 말이고 새 주장을 넣지 않습니다. 숫자 · % · 금액 · 줄표를 쓰지 않습니다.
- banner.keys: 그림 아래 한 줄 요약 낱말 2 ~ 3개. 띄어쓰기 빼고 합쳐 20자 이내, 숫자 없음.
- slug: 블로그 글 주소로 쓸 영문 이름. 영문 소문자 · 숫자 · 하이픈만, 3 ~ 6낱말. 회사 · 기관은 널리 쓰는 영문 이름으로.
  예: sk-hynix-kioxia-stake / korea-exports-top-1-trillion
{fix}
JSON만 답하세요: {{"title":"제목","summary":"요약","banner":{{"titles":[["첫 줄","둘째 줄"]],"keys":["낱말","낱말"]}},"body":"본문","slug":"영문-주소"}}
"""

FIX_BLOCK = """
지난번 글이 검사에 걸렸습니다. 아래를 고쳐서 다시 쓰세요 (걸린 것만 고치고 나머지 규칙도 지키세요):
{issues}
지난번 글:
제목: {title}
본문: {body}
"""

FACT_PROMPT = """당신은 사실 확인 담당입니다. 아래 '글'의 제목과 문장마다, 그 내용이 '재료'에 근거가 있는지 판단하세요.
당신이 알고 있는 지식은 쓰지 마세요. 사실이라도 재료에 없으면 근거 없음입니다.

재료 (번호가 붙은 사실):
{facts}

재료 (쓸 수 있는 숫자):
{agreed}

글 (0번은 제목, 1번부터 본문 문장, '(요약)'이 붙은 줄은 글 맨 앞 요약):
{sents}

작은 제목 (그 아래 문단이 다루는 내용의 이름, 괄호는 그 아래 문단의 문장 번호):
{heads}

판단 기준:
- 근거 있음: 문장의 모든 내용(누가 · 무엇을 · 언제 · 숫자 · 방향 · 이유)이 재료의 사실 하나 이상에 들어 있다. 말을 바꿔 쓴 것은 괜찮다.
- 근거 없음: 재료에 없는 내용(배경 설명 · 이유 · 해석 · 앞으로의 계획 · 다른 사람이나 기관 이름)이 하나라도 들어 있거나, 재료와 어긋난다(사람 · 기관 · 방향 · 숫자가 다름).
- 재료보다 덜 쓴 것은 문제가 아니다. 재료의 세부 내용(숫자 · 이름의 일부)을 빼고 쓴 문장은 근거 있음이다. 제목은 짧게 줄인 말이다.
- 재료에 있는 내용을 일반적인 말로 묶은 것은 괜찮다. 예: 코스피 · 코스닥 → '국내 증시', 나스닥 · 다우 → '미국 증시', 'HLRE-5' → 'HLRE'.
- 날짜 표기만 다른 것(19일 · 11월 19일 · 2026.11.19)은 같은 날짜로 본다.
- 재료에 '확정 전'인 일을 이미 끝난 일 · 확정된 일처럼 쓰면 근거 없음이다. '할 계획입니다 · 추진합니다 · 할 예정입니다'는 괜찮다.
- facts 에는 그 문장이 쓴 내용의 근거 사실 번호를 모두 적는다. 근거 없음이어도 근거가 있는 부분의 번호는 적는다.

작은 제목 판단 (작은 제목이 없으면 heads 는 빈 목록):
- ok: 그 아래 문장이 작은 제목이 말한 내용을 실제로 담고 있다. '규모 · 금액'이면 숫자가 있고, '결과'면 일어난 결과가 있고, '일정'이면 때가 있다.
- false: 제목과 다른 말만 있거나, 이미 앞 문단에서 한 말을 되풀이하기만 하거나, 내용이 '알려지지 않았다'뿐이다.

JSON만 답하세요: {{"items":[{{"n":번호,"ok":true 또는 false,"facts":[근거 사실 번호],"why":"근거 없음이면 재료에 없는 부분을 짧게"}}],"heads":[{{"h":"가","ok":true 또는 false,"why":"false 면 짧게"}}]}}
"""

# 투자 권유 · 평가어 (사실 보도에 쓰이는 '순매수 · 순매도 · 매수세 · 매도세 · 매수 의견'은 뺀다)
ADVICE = re.compile(r"(?<!순)(?<!\d)(매수|매도)(?!세|우위|의견|\s?의견|액|량|대금|잔고|\s?청구|인|자|측)|추천|사세요|파세요|담아|저가 매수|비중 (확대|축소)|투자 기회")
OPINION = re.compile(r"호재|악재|기대감|우려(?!\s?(?:국가|대상국))|전망된다|전망입니다|(?<!선)보입니다|것으로 보|좋은|나쁜|"
                     r"(?<!전망 )(?<!전망[을도은] )(?<!전망을 ')(?<!중립에서 )(?<!중립에서 다소 )(?:긍정적|부정적)")   # 12-30: '신용등급 전망을 부정적으로'는 평가사의 용어
BANNED = [(re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}"), "날짜를 '2026.11.19'처럼 썼습니다. '19일' · '11월 19일'처럼 쓰세요"),
          (re.compile(r"—"), "줄표(—)를 썼습니다"), (re.compile(r"섹터"), "'섹터'라는 말을 썼습니다"),
          (re.compile(r"닿"), "'닿다'를 썼습니다"),
          (re.compile(r"니다고"), "'모았습니다고 밝혔습니다'처럼 썼습니다. 인용 안은 '모았다고 밝혔습니다'처럼 쓰세요"),   # 12-19 미국 시험
          (re.compile(r"(?<![가-힣])이 (사건|소식|발표|기업)"), "'이 사건' 같은 지시어를 썼습니다")]
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
DATE = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}")
# 이름 속 숫자는 수치가 아니다 (11-22: '다우존스30산업평균지수' · 'S&P 500지수'의 30 · 500을 재료에 없는 숫자로 걸어 시황 글이 늘 실패)
NAME_NUM = re.compile(
    r"다우(?:존스)?\s?30|(?:S&P|스탠더드앤드푸어스|에스앤피)\s?500|나스닥\s?100|코스피\s?200|코스닥\s?150|KRX\s?300"
    r"|러셀\s?2000|닛케이\s?225|니케이\s?225|유로스톡스\s?50|CSI\s?300|FTSE\s?100|DAX\s?40|CAC\s?40"
    r"|임상\s?\d(?:\s?[/·]\s?\d)?[abAB]?상"      # 12-29: '임상 1상'은 단계 이름 (한 곳 숫자 1 로 걸려 요약이 비었다)
    r"|[A-Za-z][A-Za-z&]*-?\d+[A-Za-z]*")     # G20 · H200 · GPT-5 · S25: 로마자에 붙은 모델 · 제품 이름
AMOUNT_AFTER = re.compile(r"^\s*(원|억|조|만|천|배|달러|엔|위안|유로|%|퍼센트|포인트|bp|명|건|개)")   # 값 · 수를 세는 말 (이건 한 곳 숫자 판정 그대로)
RANGE_TIME = re.compile(r"^\s*[~∼-]\s*\d+\s*(년|월|일|분기)")   # '1~10월'의 앞 숫자
TIME_UNIT = re.compile(r"^\s*(년|월|일|분기|시|분|차|번째|개월|주|회|호)")
# 수를 세는 말 (2026-12-05 숫자 표기: '세 번' → '3번'). 재료에 같은 숫자가 있으면 재료에 있는 횟수 · 개수로 본다
COUNT_UNIT = re.compile(r"^\s*(인(?!당)|번|곳|개|가지|명|건|차례|배|종목|편|단계|거래일|위)")   # 위: 순위 (12-19 미국 '세계 3위 부자')
SHELL = re.compile(r"(공개|발표|공시|집계|제시|보고|소개)\s*(되었|됐|된다|되어)")
DATE_WORD = re.compile(r"\d+\s*(년|월|일|분기)")
JOSA = re.compile(r"(으로|에서|까지|부터|보다|이라고|라고|에게|하며|하고|했습니다|됐습니다|입니다|습니다|은|는|이|가|을|를|의|에|로|와|과|도|만)$")
# 지수 마감 · 시황 기사: 사건을 한 줄 언급만 해도 사실이 뽑혀 출처로 붙는다 (11-20: 수출 1조 달러 글에 '코스닥 마감')
WRAP = re.compile(r"마감|시황|증시|특징주|코스피|코스닥|지수|혼조|\d+(?:\.\d+)?p\b")
# 시세가 곧 사건인 분류는 시황 기사가 제 출처다 (유가 사건의 '[뉴욕유가] … 혼조'를 빼지 않도록)
PRICE_CATS = {"MARKET_STRUCTURE", "OIL_ENERGY", "RATES_FED", "FX_GLOBAL", "CRYPTO", "INFLATION", "GROWTH_JOBS"}


def coll(name):
    return f"{name}_us" if US else name


# ---------- 미국 글 (12-19) ----------
SCALE = [("trillion", 10 ** 12), ("billion", 10 ** 9), ("million", 10 ** 6), ("thousand", 10 ** 3)]
CURRENCY = [(re.compile(r"\b(usd|us\$|dollars?)\b|\$|달러", re.I), "달러"), (re.compile(r"\bcents?\b|센트", re.I), "센트"),
            (re.compile(r"\b(eur|euros?)\b|유로", re.I), "유로"), (re.compile(r"\b(jpy|yen)\b|엔", re.I), "엔"),
            (re.compile(r"\b(krw|won)\b", re.I), "원")]


def ko_amount(value, unit):
    """미국 기사 숫자 (값, 단위) → 한국어 글 꼴 (값, 단위). '63.6', 'billion USD' → '636억', ' 달러'.
    사실 뽑기는 기사 글자 그대로(59절)라 billion · million 이 남는다. 글 · 사실 문장은 억 · 만으로 쓰므로 견줄 값도 같은 꼴로 바꾼다.
    바꿀 수 없으면(만 단위 아래 자투리 · 모르는 꼴) 그대로 둔다."""
    from decimal import Decimal, InvalidOperation
    u = (unit or "").strip()
    scale = next((m for w, m in SCALE if re.search(rf"\b{w}s?\b", u, re.I)), None)
    cur = next((ko for rx, ko in CURRENCY if rx.search(u)), "")
    if scale is None and not cur:
        return value, unit
    rest = u
    for w, _ in SCALE:
        rest = re.sub(rf"\b{w}s?\b", "", rest, flags=re.I)
    for rx, _ in CURRENCY:
        rest = rx.sub("", rest)
    rest = rest.strip(" ()")
    tail = " ".join(x for x in (cur, rest) if x)
    try:
        v = Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        return value, unit
    if scale is None:                                   # $1.23 · 25센트
        return (f"{v:,}" if v == v.to_integral_value() and abs(v) >= 1000 else str(value)), tail
    amt = v * scale
    if amt != amt.to_integral_value() or amt % 10 ** 4:
        return value, unit
    amt = int(amt)
    parts = []
    for name, m in (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4)):
        q, amt = divmod(amt, m)
        if q:
            parts.append(f"{q:,}{name}")
    return " ".join(parts) or "0", (" " + tail if tail else "")


def us_names(ev):
    """사건 사실에 나온 미국 종목 [(기사 표기, 티커, 블로그 목록 한글 이름 또는 '')], 많이 나온 순."""
    listed = stock_names()
    cnt, info = Counter(), {}
    for f in ev.get("facts", []):
        for st in f.get("stocks") or []:
            code = str(st.get("code") or "").strip().upper()
            if STOCK_CODE.fullmatch(code):
                cnt[code] += 1
                info.setdefault(code, ((st.get("name") or "").strip(), code, listed.get(code, "")))
    return [info[c] for c, _ in cnt.most_common()]


def us_company(ev):
    """미국 사건의 대표 회사 한글 이름: 사실 절반 넘게에 든 티커(목록 이름이 있는 것)."""
    facts = ev.get("facts", [])
    cnt = Counter(c for f in facts for c in {str(st.get("code") or "").upper() for st in f.get("stocks") or []} if c)
    for raw, code, ko in us_names(ev):
        if ko and cnt[code] * 2 > len(facts):
            return ko
    return ""


def us_block(ev):
    rows = []
    for raw, code, ko in us_names(ev)[:6]:
        rows.append(f"  - {raw or code} → 글에는 '{ko or '재료의 한글 이름'}', 처음 한 번만 '{ko or '한글 이름'}({code})'")
    return ("[미국 소식] 재료는 미국 언론 기사에서 뽑은 사실입니다.\n"
            "- 회사: 한글 이름을 쓰고, 글에서 처음 나올 때만 괄호에 티커를 붙입니다. 제목 · 요약에는 티커를 붙이지 않습니다.\n"
            + ("\n".join(rows) + "\n" if rows else "")
            + "- 돈: 달러 금액은 '636억 달러' · '1조 2,000억 달러'처럼 조 · 억 · 만으로 씁니다. 원화로 바꾸지 않습니다.\n"
            "- 날짜: 재료의 때는 미국 현지 날짜입니다. 본문에서 처음 쓰는 날짜 뒤에만 '(현지 시간)'을 붙입니다.\n"
            "- 미국 증시는 '뉴욕증시', 지수는 'S&P 500지수' · '나스닥종합지수' · '다우지수'로 씁니다.\n")


CORP_TAIL = re.compile(r"(?:\s?(?:테크놀로지스?|테크놀러지|코퍼레이션|코프|홀딩스|그룹|인터내셔널|컴퍼니|커뮤니케이션즈|파마슈티컬스?|"
                       r"시스템즈|인더스트리즈|에너지|헬스케어|바이오사이언스|플랫폼스|랩스|인크))+")


def add_tickers(text, ev):
    """본문에 목록 한글 이름이 나오는데 티커가 한 번도 없으면 처음 나온 곳 뒤에 '(MU)'를 붙인다(고쳐 쓰지 않음). [붙인 것]."""
    done = []
    for raw, code, ko in us_names(ev):
        moved = re.sub(rf"\({re.escape(code)}\)({CORP_TAIL.pattern})", rf"\1({code})", text, count=1)   # 모델이 쓴 '마이크론(MU) 테크놀로지'
        if moved != text:
            text = moved
            done.append(f"티커 자리 {code}")
        if not ko or f"({code})" in text:
            continue
        i = text.find(ko)
        if i < 0:
            continue
        j = i + len(ko)
        m = CORP_TAIL.match(text, j)                      # 12-20: '마이크론(MU) 테크놀로지는' → '마이크론 테크놀로지(MU)는'
        if m:
            j = m.end()
        text = text[:j] + f"({code})" + text[j:]
        done.append(f"{ko}({code})")
    return text, done


def _words(s):
    """낱말 앞 세 글자 집합 (조사 · 어미는 떼고, 두 글자 이상만). 되풀이 · 제목 겹침을 대강 보는 데 쓴다."""
    out = set()
    for w in re.findall(r"[가-힣A-Za-z0-9.]+", s or ""):
        w = JOSA.sub("", w)
        if len(w) >= 2:
            out.add(w[:3])
    return out


BOLD = re.compile(r"\*\*(.+?)\*\*")
HL = re.compile(r"==(.+?)==")


HEAD = re.compile(r"^[ \t]*#{1,6}[ \t]*(.*)$", re.M)    # 작은 제목 줄 (12-19 사용자: 본문 문단마다 독자 질문 꼴 작은 제목)


def plain(body):
    """강조 표시(** · ==)를 뗀 글."""
    return HL.sub(r"\1", BOLD.sub(r"\1", body or "")).replace("**", "").replace("==", "")


def body_len(body):
    """본문 글자 수 — 작은 제목 줄 · 굵게 표시 · 줄바꿈 빼고 (기사로 낼 만큼 긴가, MIN_BODY)."""
    return len(re.sub(r"(?m)^#+ .*$|[*=]|\n", "", body or ""))


def split_head(para):
    """문단 → (작은 제목 또는 '', 글). 작은 제목은 문단 첫 줄의 '## …'."""
    first, _, rest = (para or "").strip().partition("\n")
    m = HEAD.fullmatch(first)
    return (m.group(1).strip(), rest.strip()) if m else ("", (para or "").strip())


def heads(body):
    """본문의 작은 제목 목록."""
    return [h for h in (split_head(p)[0] for p in re.split(r"\n\s*\n", body or "")) if h]


def no_heads(body):
    """작은 제목 줄을 뗀 본문 (검사 · 글자 세기용)."""
    return HEAD.sub("", body or "").strip()


def tidy_head(h):
    """작은 제목 다듬기: 강조 표시 · 물음표 · 마침표를 뗀다."""
    return re.sub(r"\s+", " ", plain(h)).strip().rstrip("?.!？ ").strip()


def merge_single(body):
    """한 문장뿐인 문단(첫 문단 · 제목 단 문단 빼고)을 말이 더 많이 겹치는 이웃 문단에 붙인다 (12-30: 지시해도 가끔 남는다).
    앞 = 맨 뒤에, 뒤(제목 없는 문단일 때만) = 맨 앞에. 겹침이 같으면 뒤."""
    ps = [p.strip() for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    i = 1
    while i < len(ps):
        if split_head(ps[i])[0] or len(sent_split(ps[i])) != 1:
            i += 1
            continue
        me = _bi(ps[i])
        nxt = len(me & _bi(ps[i + 1])) if i + 1 < len(ps) and not split_head(ps[i + 1])[0] else -1
        if nxt >= len(me & _bi(ps[i - 1])):
            ps[i:i + 2] = [ps[i] + " " + ps[i + 1]]
        else:
            ps[i - 1:i + 1] = [ps[i - 1] + " " + ps[i]]
    return "\n\n".join(ps)


def tidy_marks(body):
    """강조 표시를 규칙에 맞게 다듬는다 — 고쳐 쓰기 호출 없이 코드로 (블로그 12절 R16).
    **결과** 문단마다 BOLD_PARA곳 · ==이유== HL_PARA곳까지. 짝 없음 · 겹침 · 너무 짧거나 긺 · 문장 전체 · 숫자 하나는
    표시만 떼고 글자는 남긴다."""
    out, carry = [], ""
    for para in re.split(r"\n\s*\n", body or ""):
        head, para = split_head(para)
        if head and not para:                                 # 작은 제목만 한 문단으로 떨어져 온 것은 다음 문단에 붙인다
            carry = head
            continue
        head, carry = head or carry, ""
        head = tidy_head(head) if out else ""                 # 첫 문단(무슨 일인가)에는 작은 제목을 달지 않는다
        for mark in ("**", "=="):
            if para.count(mark) % 2:
                para = para.replace(mark, "")
        cnt = {"**": 0, "==": 0}

        def keep(m, mark, cap):
            inner = m.group(1)
            ok = (MARK_LEN[0] <= len(inner.strip()) <= MARK_LEN[1] and "**" not in inner and "==" not in inner
                  and not inner.rstrip().endswith(("니다", ".")) and not re.search(r"[.?!]\s", inner)
                  and not re.fullmatch(r"[\d,.%]+", inner.strip()))
            if ok and cnt[mark] < cap:
                cnt[mark] += 1
                return f"{mark}{inner}{mark}"
            return inner

        para = BOLD.sub(lambda m: keep(m, "**", BOLD_PARA), para)
        para = HL.sub(lambda m: keep(m, "==", HL_PARA), para)
        para = re.sub(r"[ \t]{2,}", " ", para).strip()
        if para:
            out.append(f"## {head}\n{para}" if head else para)
    return "\n\n".join(out)


def tidy_banner(raw):
    """배너 칸 (R13 · R14). 숫자 · % · 줄표 · 금지 말이 든 후보는 뺀다. 길이는 그대로 둔다(블로그가 맞는 후보를 고름)."""
    b = raw if isinstance(raw, dict) else {}
    titles = []
    for cand in b.get("titles") if isinstance(b.get("titles"), list) else []:
        lines = [cand] if isinstance(cand, str) else cand if isinstance(cand, list) else []
        lines = [names.famous_plain(plain(str(x))).strip() for x in lines if str(x).strip()][:2]   # 36절 R53
        if lines and not any(re.search(r"[\d%—–]", x) or ADVICE.search(x) or OPINION.search(x) for x in lines):
            titles.append([number_style.fix(x)[0] for x in lines])   # 숫자 표기: 모델이 쓴 숫자 후보를 뺀 뒤에 바꾼다
    keys = [number_style.fix(plain(str(k)).strip())[0] for k in (b.get("keys") if isinstance(b.get("keys"), list) else [])
            if str(k).strip() and not re.search(r"\d", str(k))]
    return {"titles": titles[:BANNER_TITLES], "keys": keys[:BANNER_KEYS]}


def _common(sents):
    """글 곳곳(문장 셋 이상)에 나오는 낱말 — 회사 · 행사 이름. 되풀이를 견줄 때 뺀다."""
    c = Counter(w for s in sents for w in _words(plain(s)))
    return {w for w, n in c.items() if n >= 3}


def _same_sent(a, b, common=frozenset()):
    """두 문장이 같은 사실인가. 12-29: '영업이익 목표 5,400억원' · '매출은 19.7% 많음'처럼 서로 다른 숫자가 있으면 다른 사실이고,
    '기아 · CES · PBV'처럼 글 전체에 나오는 이름만 겹친 것은 되풀이가 아니다."""
    a, b = plain(a), plain(b)
    wa, wb = _words(a), _words(b)
    if min(len(wa), len(wb)) < 3 or len(wa & wb) / min(len(wa), len(wb)) < REPEAT_SCORE:
        return False
    na, nb = _num_tokens(a), _num_tokens(b)
    if na - nb and nb - na:
        return False
    ca, cb = wa - common, wb - common
    if min(len(ca), len(cb)) < 2:
        return SequenceMatcher(None, a, b).ratio() >= 0.7
    return len(ca & cb) / min(len(ca), len(cb)) >= REPEAT_SCORE


def repeats(body):
    """같은 사실을 되풀이한 문장 쌍 [(앞 문장, 뒤 문장)]."""
    sents = [x.strip() for x in re.split(r"(?<=[.?!])\s+", body) if x.strip()]
    common, out = _common(sents), []
    for i in range(len(sents)):
        for j in range(i + 1, len(sents)):
            if _same_sent(sents[i], sents[j], common):
                out.append((sents[i], sents[j]))
    return out


CLAUSE = re.compile(r"(?<=[가-힣]{2}[고며])\s+|,\s+")


def clause_repeats(body):
    """문장은 다르지만 그 안의 한 구절이 다른 문장의 구절과 같은 사실인 쌍 (12-30 Gemini: '비밀 유지계약을 체결하지 않았고' 두 번 ·
    '광주사업장에 국내 생산라인을 구축' 두 번). 문장째 같은 것은 repeats 가 잡는다. 지우지 않고 다시 쓸 때만 알려 준다."""
    sents = [x.strip() for x in re.split(r"(?<=[.?!])\s+", body) if x.strip()]
    common, out = _common(sents), []
    cl = [(i, c.strip()) for i, s in enumerate(sents) for c in CLAUSE.split(s) if c and c.strip()]
    for a in range(len(cl)):
        for b in range(a + 1, len(cl)):
            if cl[a][0] != cl[b][0] and not _same_sent(sents[cl[a][0]], sents[cl[b][0]], common) and _same_sent(cl[a][1], cl[b][1], common):
                out.append((cl[a][1], cl[b][1]))
    return out


PLAIN_END = re.compile(r"([가-힣])다\.?$")


def polite_end(sent):
    """'출시한다' · '고발했다'로 끝난 요약 문장을 합니다체로 (12-30 Gemini 요약). 바꿀 수 없는 꼴은 그대로."""
    s = (sent or "").strip()
    m = PLAIN_END.search(s)
    if not m or s.endswith(("니다.", "니다")):
        return sent
    c, head = m.group(1), s[:m.start()]
    if c == "는" and head:                                    # 받는다 → 받습니다
        return head + "습니다."
    code = ord(c) - 0xAC00
    jong = code % 28
    if jong == 20:                                           # ㅆ: 했다 · 됐다 · 있다 → 했습니다
        return head + c + "습니다."
    if jong == 4:                                            # ㄴ: 한다 · 된다 · 선보인다 → 합니다
        return head + chr(0xAC00 + code - 4 + 17) + "니다."
    if c == "이":                                            # 이다 → 입니다
        return head + "입니다."
    if c in "없같많높낮작좋":                                # 없다 · 같다 → 없습니다
        return head + c + "습니다."
    return sent


def shown_sources(ev):
    """글에 붙일 참고 기사. 시황 기사인데 제목이 사건과 낱말 하나 겹치지 않으면 뺀다 (사실 · 출처 수 세기에는 그대로 남는다)."""
    key = _words(ev.get("title"))
    out = []
    for s in ev.get("sources", []):
        t = clean_title(s.get("title"))
        if ev.get("cat") not in PRICE_CATS and WRAP.search(t) and not (_words(t) & key):
            continue
        out.append({"no": s.get("no"), "title": t, "url": s.get("url"), "publishedAt": s.get("publishedAt")})
    return out


def _num(n):
    """숫자 조각을 비교용으로: 쉼표를 떼고, 정수의 앞자리 0을 뗀다 (재료 '2000-01-01'의 01 = 본문 '1월'의 1, 11-22)."""
    n = n.replace(",", "")
    return n if "." in n else (n.lstrip("0") or "0")


def _digits(text):
    return {_num(n) for n in NUM.findall(text or "")}


KO_AMT, KO_BIG, ko_value = number_style.KO_AMT, number_style.KO_BIG, number_style.ko_value   # 12-20: 값으로 견주기 (collect 와 같이 씀)


def _amt_key(v):
    """값 → 집합에 넣을 열쇠 '=1877000000000'."""
    return "=" + (str(int(v)) if v == v.to_integral_value() else format(v.normalize(), "f"))


def num_amounts(value, unit):
    """숫자 칸(값, 단위) → 값 열쇠 집합. 단위 앞의 조 · 억 · 만(예: '억원')도 값에 넣는다."""
    lead = re.match(r"\s*([조억만천백]+)", unit or "")
    out = set()
    for raw in {value or "", (value or "") + (lead.group(1) if lead else "")}:
        v = ko_value(raw)
        if v is not None:
            out.add(_amt_key(v))
    a = number_style.amount({"value": value, "unit": unit})   # 12-30: '약 58억원' · '3억3천300만원'처럼 값 칸에 단위까지 든 것
    if a:
        out.add(_amt_key(a[0]))
    return out


def ko_display(value, unit):
    """한국 숫자 칸을 글 꼴로: ('1877000000000', '원') → ('1조 8,770억', '원'), ('10660', '억원') → ('1조 660억', '원').
    1억 이상 정수만 바꾼다 (그 아래 · 소수 · 이미 '억'이 든 값은 그대로)."""
    lead = re.match(r"\s*([조억만]+)", unit or "")
    if not re.fullmatch(r"\d[\d,]*", (value or "").strip()):
        return value, unit
    v = ko_value(value + (lead.group(1) if lead else ""))
    if v is None or v < 10 ** 8 or v != v.to_integral_value():
        return value, unit
    amt, parts = int(v), []
    for name, m in KO_BIG:
        q, amt = divmod(amt, m)
        if q:
            parts.append(f"{q:,}{name}")
    if amt:
        parts.append(f"{amt:,}")
    return " ".join(parts), unit[lead.end():].strip() if lead else unit


def shell_fact(f, ok_values):
    """'KT HCN의 자산총계 · 실적이 공개되었다'처럼 무엇이 나왔다는 말뿐이고, 알맹이인 숫자는 한 곳만 써서 글에 못 쓰는 사실.
    재료로 주면 숫자 없는 빈 문장이 된다 (11-20)."""
    w = f.get("what") or ""
    if not SHELL.search(w):
        return False
    if any(n.get("value") in ok_values for n in f.get("numbers") or []):
        return False
    return not re.search(r"\d", DATE_WORD.sub("", w))


HOLLOW_WORD = re.compile(r"(매출|영업이익|순이익|수주|잔고|수주잔고|신규|규모|금액|비율|비중|수준|지수|주가|가격|수치|실적|집계|결과|기록|달하|이르|증가|감소|상승|하락|오르|올랐|내렸|늘|줄|"
                         r"밝혔|발표|공시|공개|나타났|추산|전망|예상|전년|전장|전일|전분기|대비|동기|같은|기간|기준|올해|지난해|작년|내년|분기|상반기|하반기|누적|약|총|각각|이상|이하|가량|정도|"
                         r"였다|했다|됐다|된다|한다|이다|있다)")


MAT_MAX = int(os.environ.get("MAT_MAX", "45"))      # 글 한 편에 주는 사실 줄 (본문 1,500자에 담기는 만큼)


def hollow_fact(f, bad_set, ok_set):
    """한 곳만 쓴 숫자를 빼면 알맹이가 없는 사실 (12-29: '수주액 집계 결과를 밝혔습니다' 같은 빈말이 됐다).
    문장의 값이 모두 못 쓰는 숫자이고, 숫자 · 주체 · 대상 · 숫자 이름 · 수치 말을 뗀 나머지에 낱말이 하나 이하."""
    w = f.get("what") or ""
    vals = [m.group() for m in KO_AMT.finditer(DATE_WORD.sub(" ", w))]
    keys = [(_digits(x) | ({_amt_key(ko_value(x))} if ko_value(x) is not None else set())) for x in vals]
    if not keys or any(k & ok_set for k in keys) or not all(k & bad_set for k in keys):
        return False
    rest = KO_AMT.sub(" ", DATE_WORD.sub(" ", w))
    names = " ".join(str(x or "") for x in [f.get("subject"), f.get("object"), f.get("who")] + [n.get("name") for n in f.get("numbers") or []])
    left = [t for t in re.findall(r"[가-힣A-Za-z]{2,}", rest)
            if t[:2] not in names and not HOLLOW_WORD.search(t) and not AMOUNT_AFTER.match(t)]
    return len(set(left)) <= 1


def day_word(when, today):
    """'2026-11-19' → 이번 달 '19일' · 올해 '10월 31일' · 다른 해 '2027년 6월 30일'. 모르는 꼴은 그대로.
    연월만('2000-05') · 연도만('2000') 있는 때는 있는 만큼만 쓴다 (11-22: 연도만 있던 때가 '1월 1일'로 채워졌다)."""
    m = re.fullmatch(r"(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", (when or "").strip())
    if not m or not today:
        return when
    y = int(m.group(1))
    if not m.group(2):
        return f"{y}년"
    mo = int(m.group(2))
    if not m.group(3):
        return f"{y}년 {mo}월" if y != today.year else "이번 달" if mo == today.month else f"{mo}월"   # 12-30: 12월 글의 '12월에는'
    d = int(m.group(3))
    if y != today.year:
        return f"{y}년 {mo}월 {d}일"
    return f"{d}일" if mo == today.month else f"{mo}월 {d}일"


def check_dates(text, today):
    """올해 연도 · 이번 달을 붙인 날짜 (11-20 사용자: '2026년 11월 20일' 말고 '20일')."""
    issues = []
    iso = re.search(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", text)   # 12-19 라이트 시험: '2027-01-13일'
    if iso:
        issues.append(f"날짜 '{iso.group()}'는 '2027년 1월 13일' · '10월 31일' · '19일'처럼 글로 쓰세요")
    for m in re.finditer(r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일", text):
        y, mo = int(m.group(1) or today.year), int(m.group(2))
        if y == today.year and (m.group(1) or mo == today.month):
            short = f"{m.group(3)}일" if mo == today.month else f"{mo}월 {m.group(3)}일"
            issues.append(f"날짜 '{m.group()}'는 '{short}'처럼 쓰세요 (올해 연도 · 이번 달은 쓰지 않습니다)")
            break
        if m.group(1) and y == today.year - 1:                # 12-07: 재료 '때'가 2025-12-03으로 잘못 뽑혀 '2025년 12월 3일'이 나감
            try:
                gap = (today.date() - date(today.year, mo, int(m.group(3)))).days
            except ValueError:
                gap = -1
            if 0 <= gap <= 45:
                issues.append(f"날짜 '{m.group()}'는 연도가 틀렸을 수 있습니다(지난해 같은 무렵). 올해 일이면 '{m.group(3)}일'처럼, "
                              "확실하지 않으면 날짜를 빼세요")
                break
    return issues


DAY = re.compile(r"(?<!\d)(?:\d{4}년\s*)?(?:\d{1,2}월\s*)?\d{1,2}일(?!\s*(간|동안|째|이동))")
BARE = re.compile(r"(?<![\d,.A-Za-z\-])\d{5,}(?![\d,]|\s*년)")
_UNIT4 = r"(?:조|억|만|원|달러|엔|유로|건|명|대|개|주|톤|채|세대)"
# 12-29: 'CES 2027 엔비디아'의 '엔'을 돈 단위로 봐 '2,027 엔비디아'가 됐다 — 연도 꼴 + 띄어쓰기면 단위 뒤에 조사 · 끝이 올 때만 숫자로 본다
BARE4 = re.compile(r"(?<![\d,.])(?!(?:19|20)\d\d\s+" + _UNIT4 + r"(?!" + _UNIT4 + r"|\s|[^가-힣]|$|(?:은|는|이|가|을|를|의|에|로|으로|과|와|도|까지|부터|보다)(?![가-힣])))"
                   r"\d{4}(?=\s*" + _UNIT4 + r"|\s?[~∼]\s?\d[\d,]*\s*" + _UNIT4 + r")")


# 12-29: 작은 제목에 써도 되는 이름 속 숫자 (1인당 GDP · 4세대 양극재 · 임상 3상 · 2번째 가입). 3분기 · 2027년 · 금액은 그대로 막는다
HEAD_DIGIT = re.compile(r"(?<!\d)\d{1,2}(?!\d|\s?(?:인당|세대|상(?![가-힣])|번째))|\d{3,}")


def check_repeat_dates(body):
    """같은 날짜를 문장마다 다시 쓴 글 (11-20 사용자: '19일 코스피 … 19일 코스피 시장에서 … 19일 유가증권시장에서')."""
    count = {}
    for m in DAY.finditer(body):
        k = re.sub(r"\s+", "", m.group())
        count[k] = count.get(k, 0) + 1
    many = [k for k, c in count.items() if c > DAY_MAX]
    if many:
        return [f"같은 날짜 '{many[0]}'를 {count[many[0]]}번 썼습니다. 처음 한 번과 날짜가 바뀔 때만 쓰고, {DAY_MAX}번까지로 줄이세요"]
    return []


MAN_MIX = re.compile(r"(?<![\d,.])(\d{1,4})만\s?(\d{1,3},\d{3}|\d{1,4})(?![\d,]|\s*(천|백|십|만|억|조))")


def digit_style(text):
    """모델에게 고쳐 쓰라 하지 않고 코드로 (12-19 라이트 시험: 두 번 시켜도 '14175' 그대로).
    '1만4,175건' → '14,175건' · 쉼표 없는 큰 숫자 → 쉼표. 0으로 시작하는 숫자(종목 코드)는 그대로."""
    def man(m):
        rest = int(m.group(2).replace(",", ""))
        return f"{int(m.group(1)) * 10000 + rest:,}" if rest < 10000 else m.group(0)

    def comma(m):
        return m.group(0) if m.group(0).startswith("0") else f"{int(m.group(0)):,}"
    t = MAN_MIX.sub(man, text or "")
    return BARE4.sub(comma, BARE.sub(comma, t))


def check_commas(text):
    """쉼표 없는 큰 숫자 (11-20: '30063원' → '30,063원')."""
    m = BARE.search(text) or BARE4.search(text)        # 12-19: '1330억 달러' (네 자리 + 단위) — 사실 확인이 '1,330억'과 다르다고 봄
    if m:
        return [f"숫자 '{m.group()}'에 쉼표를 넣으세요 (예: '{int(m.group()):,}')"]
    return []


PRIVATE_LIFE = re.compile(r"불륜|내연|외도|혼외|사생활|성추문|염문")   # 12-29: 사람의 사생활 의혹은 재료로 주지 않는다


def materials(ev, today=None):
    """(사실 줄, 쓸 숫자 줄, 쓰면 안 되는 숫자 줄, 쓸 숫자 집합, 한 곳 숫자 집합, 사실 글 전체).
    today를 주면 사실의 때를 '19일'처럼 바꿔 넣는다 (글에도 그 꼴로 쓰게)."""
    seen, facts = [], []
    ok_values = {n["value"] for n in ev.get("numbers", []) if n.get("agreed")}
    for f in ev.get("facts", []):
        w = number_style.fix((f.get("what") or "").strip())[0]   # 숫자 표기 (2026-12-05): 재료도 '3곳' 꼴로
        if not w or PRIVATE_LIFE.search(w) or shell_fact(f, ok_values) or any(SequenceMatcher(None, w, x).ratio() > 0.8 for x in seen):
            continue
        seen.append(w)
        extra = []
        if f.get("when"):
            extra.append(f"때 : {day_word(f['when'], today)}")
        if f.get("stage") == "discussing":
            extra.append("확정 전")
        q = f.get("quote") or {}
        if q.get("text"):                                    # 직함 · 자리도 넘긴다: 이름을 빼고 직함으로 쓰게 (11-25)
            who = " · ".join(f"{k} {(q.get(f) or '').strip()}" for k, f in (("말한 사람", "speaker"), ("직함", "title"),
                                                                              ("자리", "venue")) if (q.get(f) or "").strip())
            extra.append(f"발언 : {who} \"{q['text']}\"")
        facts.append(f"- {w}" + (f" ({' · '.join(extra)})" if extra else ""))
    nums = [dict(n, value=str(n.get("value") or "")[:-len(n["unit"].strip())].strip())     # 12-20: 값 칸에 단위까지 든 것('1508건' + '건' → '1508건건')
            if (n.get("unit") or "").strip() and str(n.get("value") or "").endswith(n["unit"].strip())
            and str(n.get("value") or "")[:-len(n["unit"].strip())].strip() else n for n in ev.get("numbers", [])]
    if US:                                               # 63.6 billion USD → 636억 달러 (글 · 사실 문장과 같은 꼴로)
        nums = [dict(n, **dict(zip(("value", "unit"), ko_amount(n.get("value", ""), n.get("unit", ""))))) for n in nums]
    else:                                                # 12-20: '1877000000000원' → '1조 8,770억원' (글에 그대로 실리지 않게)
        nums = [dict(n, _raw=n.get("value", ""), _unit=n.get("unit", ""),
                     **dict(zip(("value", "unit"), ko_display(n.get("value", ""), n.get("unit", ""))))) for n in nums]
    agreed = [n for n in nums if n.get("agreed")]
    shown = {(n["value"], n.get("unit")) for n in agreed}    # 12-23: 값으로 견줌 — 이름만 다른 같은 값('수신자금 목표' · '내년 발행어음 수신자금 목표' 2조원)이
    single = [n for n in nums if not n.get("agreed") and (n["value"], n.get("unit")) not in shown]   # 두 목록에 실리면 모델이 그 숫자를 뺀다
    line = lambda n: f"- {n['name']} : {n['value']}{'' if (n['unit'] or '').strip() and n['unit'].strip() in str(n['value']) else n['unit']}" + (" (1급 한 곳)" if n.get("oneGrade") else
                                                                     f" ({n.get('sources', len(n.get('outlets', [])))}곳)" if n.get("agreed") else "")
    keys = lambda n: (_digits(n["value"]) | _digits(n.get("_raw")) | num_amounts(n["value"], n["unit"])
                      | num_amounts(n.get("_raw", ""), n.get("_unit", "")))
    ok_set = set().union(*map(keys, agreed)) if agreed else set()
    amounts = lambda n: num_amounts(n["value"], n["unit"]) | num_amounts(n.get("_raw", ""), n.get("_unit", ""))
    ok_amounts = set().union(*map(amounts, agreed)) if agreed else set()
    single = [n for n in single if not (amounts(n) and amounts(n) <= ok_amounts)]   # 12-29: 표기만 다른 같은 값('1000억원' · '1,000억원')이 두 목록에 실리던 것
    # 12-30 제논: 한 곳만 쓴 '1만6250원'이 '1' · '6250'으로 쪼개져 '123.88대 1'의 1 까지 막고 요약을 비웠다 — 큰 단위로 적은 값은 값으로만 막는다
    bad_keys = lambda n: amounts(n) if amounts(n) and re.search(r"\d\s?[조억만천]", f"{n['value']} {n.get('_raw', '')}") else keys(n)
    bad_set = (set().union(*map(bad_keys, single)) if single else set()) - ok_set
    if bad_set:                                          # 12-29: 못 쓰는 숫자를 빼면 빈말이 되는 줄은 모델에게 주지 않는다
        hollow = {number_style.fix((f.get("what") or "").strip())[0] for f in ev.get("facts", []) if hollow_fact(f, bad_set, ok_set)}
        if hollow and len(hollow) < len(seen):
            keep = [i for i, w in enumerate(seen) if w not in hollow]
            if keep:
                facts, seen = [facts[i] for i in keep], [seen[i] for i in keep]
    def blank(line):                                     # 12-29: 못 쓰는 숫자는 '□'로 가려 준다 (모델이 자꾸 옮겨 적고, 빼면 '연간 공급할 수 있으며'가 됐다)
        def one(m):
            v, after = ko_value(m.group()), line[m.end():m.end() + 4]
            ks = _digits(m.group()) | ({_amt_key(v)} if v is not None else set())
            return "□" if ks & bad_set and not ks & ok_set and not TIME_UNIT.match(after) else m.group()
        return re.sub(r"□(?:\s?[~∼]\s?□)?", "□", KO_AMT.sub(one, line))
    if bad_set:
        facts = [blank(x) for x in facts]
    if len(seen) > MAT_MAX:                              # 12-29: 80줄을 다 쓰라 하면 1,500자를 넘겨 떨어진다 — 여러 곳이 전한 줄 · 핵심에 가까운 줄부터, 순서는 그대로
        info, kb = {}, _bi(key_fact(ev))
        for f in ev.get("facts", []):
            w = number_style.fix((f.get("what") or "").strip())[0]
            info[w] = max(info.get(w, (0, 0)), (f.get("sources") or 1, len(_bi(w) & kb) / max(1, len(_bi(w)))))
        keep = sorted(sorted(range(len(seen)), key=lambda i: info.get(seen[i], (0, 0)), reverse=True)[:MAT_MAX])
        facts, seen = [facts[i] for i in keep], [seen[i] for i in keep]
    fact_text = " ".join(seen) + " " + " ".join(f.get("when") or "" for f in ev.get("facts", []))
    if today:                                            # 12-30: 재료의 '내년 11월'을 '2027년 11월'로 옳게 바꿔 쓴 것을 '재료에 없는 때'로 잡던 것
        for word, d in ((r"내년", 1), (r"지난해|작년", -1), (r"올해|이달|이번 달", 0)):
            if re.search(word, fact_text):
                fact_text += f" {today.year + d}년"
    steps = step_lines(ev, today) + history_lines(ev, today)
    fact_text += " " + " ".join(x["date"] for x in prev_steps(ev))
    for h in ev.get("history") or []:                    # 지난 흐름: 문장 · 날짜는 재료, 그 회차에 맞춘 숫자는 쓸 수 있는 숫자
        fact_text += f" {h['what']} {h['date']}"
        for n in h["numbers"]:
            k = _digits(str(n.get("value") or "")) | num_amounts(str(n.get("value") or ""), n.get("unit") or "")
            ok_set |= k
            bad_set -= k
    return ("\n".join(facts + steps), "\n".join(map(line, agreed)) or "- 없음", "\n".join(map(line, single)) or "- 없음",
            ok_set, bad_set, fact_text)


def prev_steps(ev):
    """74절 사슬의 앞선 단계(이번 일보다 앞 날짜 · 오래된 것부터). 사슬이 없거나 처음 단계면 []."""
    ch = ev.get("chain") or {}
    return [x for x in ch.get("prev") or [] if x.get("date") and x.get("event")]


def step_lines(ev, today=None):
    """재료 끝에 붙는 앞선 단계 줄 — 사실 확인(⑦-2)도 이 줄을 재료로 본다. 숫자는 '쓸 수 있는 숫자'에 없으므로 검사가 막는다."""
    return [f"- (앞선 단계 · 지난 보도) {day_word(x['date'], today)} {x['event']}" for x in prev_steps(ev)]


def history_lines(ev, today=None):
    """'지난 흐름' 줄 — 앞 글에 이미 쓴 사실은 (앞 글에 씀)을 단다."""
    return [f"- (지난 흐름 · {day_word(h['date'], today)}) {number_style.fix(h['what'])[0]}" + (" (앞 글에 씀)" if h.get("post") else "")
            for h in ev.get("history") or []]


def is_hold(ev):
    """73절 방향 유보 = 부인 · 미확정 해명. (유보인가, 다시 알릴 날)"""
    hs = [d for d in ev.get("map_dirs") or [] if d.get("dir") == "유보"]
    return bool(hs), next((d.get("hold_until") for d in hs if d.get("hold_until")), "")


# 사람 이름 규칙은 names.py (사실 줄과 함께 씀, 사용자 11-25)


def people(ev):
    ps = names.people(ev.get("facts", []))
    return [dict(p, foreign=True) for p in ps] if US else ps   # 58절 R80: 미국 글은 한국인 숨김 규칙을 쓰지 않는다


def hidden_names(ev):
    return {} if US else names.hidden_names(ev.get("facts", []))


def name_issues(text, where, hidden):
    """이름을 쓰면 안 되는 사람의 이름이 든 글 (11-25: '현대모비스 이규석이 …')."""
    for name, role in hidden.items():
        if name in text:
            if role:
                return [f"{where}에 '{name}'의 이름을 썼습니다. 이 사람은 이름을 쓰지 않습니다. 이름을 빼고 직함('{role}')으로 쓰세요"]
            return [f"{where}에 '{name}'의 이름을 썼습니다. 이 사람은 이름을 쓰지 않습니다. 이름을 빼고 재료에서 이 사람이 속한 "
                    "회사 · 기관 이름을 찾아 '○○ 측은'처럼 쓰세요('회사 측'처럼 이름 없이 쓰지 않음)"]
    return []


# 12-07 사용자: 어느 회사인지 없이 '회사 측은' · '회사는'만 쓴 글이 나갔다. 회사 · 당사가 홀로 쓰이면 고쳐 쓰기.
# '자회사' · '투자회사'처럼 붙은 말과 '두 회사' · '각 회사'처럼 수 · 범위를 가리키는 말은 뺀다.
BARE_COMPANY = re.compile(r"(?<![가-힣A-Za-z0-9&])((?:해당|동)\s?)?(회사|당사)(?=\s*(?:측|들|는|은|가|이|의|도|에|와|과|로|를|만)|[\s.,]|$)")
COMPANY_COUNT = re.compile(r"(?:^|(?<=[\s'\"(*=]))(?:두|세|네|다섯|양|각|여러|모든|다른|같은|한|몇|\d+[개곳]|이|그)\s*$")


def company_issues(text, where):
    """어느 회사인지 이름 없이 '회사 측은' · '회사는'만 쓴 글."""
    for m in BARE_COMPANY.finditer(text):
        if not m.group(1) and COMPANY_COUNT.search(text[:m.start()]):
            continue
        ctx = text[max(0, m.start() - 10):m.end() + 6].replace("\n", " ")
        return [f"{where}에 '{m.group().strip()}'처럼 어느 회사인지 이름 없이 쓴 곳이 있습니다('…{ctx}…'). "
                "재료에 있는 회사 · 기관 이름으로 바꾸고, 이름을 모르면 그 말을 빼세요"]
    return []


def main_company(ev):
    """사건의 대표 회사 이름 (12-07 사용자: '회사 측'만 쓰지 말고 회사 이름을 찾아 쓴다). 확실하지 않으면 ''.
    후보(종목 · who · 사람 소속) 중 사건 이름에 나오는 것, 아니면 사실 절반 넘게의 종목 칸에 든 것만 —
    비트코인 사건처럼 종목이 없고 소속만 여럿이면 엉뚱한 회사(기자 소속 · 다른 은행)로 바꾸지 않게 고르지 않는다."""
    facts = ev.get("facts", [])
    text = " ".join(f"{f.get('what') or ''} {f.get('who') or ''}" for f in facts)
    title = ev.get("title") or ""
    stock_n = Counter(n for f in facts for n in {(st.get("name") or "").strip() for st in f.get("stocks") or []} if n)
    cands = sorted(names.org_names(facts), key=lambda c: (-(c in title), -stock_n[c], -text.count(c),
                                                         title.find(c) if c in title else 999, c))   # 12-20: 같은 점수면 이름 앞쪽 (집합 순서로 흔들림)
    for c in cands:
        if len(c) >= 2 and (c in title or stock_n[c] * 2 > len(facts)):
            return c
    return title_company(ev)


NOT_COMPANY = re.compile(r"(?:정부|[가-힣]부|청|처|위원회|당|의회|법원|대통령|장관|총재|실장|의장|위원장|CEO|회장|대표|총리)$")


def title_company(ev):
    """12-20: 종목 · 소속 칸이 비어 회사를 못 고른 사건(매일유업 · G마켓 · 볼보 …). 사건 이름 쉼표 앞이
    사실 절반 넘게의 주체(subject · who)와 같고, 사람 · 정부 기관이 아니면 그 이름. 확실하지 않으면 ''."""
    title = ev.get("title") or ""
    head = title.split(",")[0].strip() if "," in title else ""
    facts = ev.get("facts", [])
    if len(head) < 2 or not facts or NOT_COMPANY.search(head) or re.search(names.FAMOUS_NAME, head):
        return ""
    if head in {p["name"] for p in names.people(facts)}:
        return ""
    key = threads.norm(head)
    same = sum(1 for f in facts if key in {threads.norm(f.get("subject")), threads.norm(f.get("who"))})
    return head if same * 2 > len(facts) else ""


def name_company(text, company):
    """이름 없이 쓴 '회사 측은' · '회사는' · '당사는'을 사건의 회사 이름으로 바꾼다. [(바꾸기 전, 뒤)]도 함께."""
    if not company or not text:
        return text, []
    out, done, last = [], [], 0
    for m in BARE_COMPANY.finditer(text):
        if not m.group(1) and COMPANY_COUNT.search(text[:m.start()]):
            continue
        end = m.end()
        side = re.match(r"\s*측", text[end:])                 # '회사 측은' → '엔비디아는'
        if side:
            end += side.end()
        right = names._fix_josa(company[-1], text[end:end + 3])
        out.append(text[last:m.start()] + company + right)
        done.append(f"{text[m.start():end + 3].strip()} → {company}{right}")
        last = end + 3
    out.append(text[last:])
    return "".join(out), done


def foreign_name(p):
    """외국 사람을 글에 쓸 꼴 '기관 이름 직함'. 12-30: 말한 사람 칸에 기관이나 직함이 든 줄('중국 상무부 대변인' + '대변인')은
    겹치는 말을 한 번만, 기관 이름뿐이면('중국 상무부') 사람이 아니므로 ''."""
    out = []
    for x in " ".join(str(p.get(k) or "") for k in ("org", "name", "title")).split():
        if x not in out:
            out.append(x)
    org = str(p.get("org") or p.get("name") or "").split()
    return " ".join(out) if [x for x in out if x not in org] else ""


def people_lines(ev, company=""):
    """글쓰기에 넘길 사람 줄: 사람마다 글에 쓸 꼴."""
    rows = []
    if US:                                                  # 미국 글: 사람 칸이 영어(이름 · 소속 · 직함)라 한글로 옮겨 쓰게 한다
        for p in people(ev):
            if names.is_famous(p["name"]):
                rows.append(f"- {p['name']} (누구나 아는 인물) → 한글 이름 + 직함, 나라 · 회사 이름은 붙이지 않음")
            else:
                info = " · ".join(x for x in (p["org"], p["title"]) if x)
                rows.append(f"- {p['name']}" + (f" ({info})" if info else "")
                            + " → 이름은 한글로 옮겨 '회사 한글 이름 + 한글 이름 + 한국어 직함'으로 (예: '엔비디아 콜레트 크레스 최고재무책임자는'), 영어로 쓰지 않음")
        return "\n".join(rows) or "- 없음"
    for p in people(ev):
        role = names.role(p)
        if names.is_famous(p["name"]):                      # 36절 R53
            how = " ".join(x for x in (p["name"], names.short_title(p["title"])) if x)
            rows.append(f"- {p['name']} (누구나 아는 인물) → '{how}'처럼 이름 + 직함, 나라 · 회사 이름은 붙이지 않음")
        elif p["foreign"]:
            how = foreign_name(p)
            if not how:
                continue
            rows.append(f"- {p['name']} (외국) → '{how}'처럼 회사 · 이름 · 직함을 함께")
        elif not names.is_hidden(p):
            rows.append(f"- {p['name']} ({role}) → 이름을 써도 됨")
        else:
            if role:
                rows.append(f"- {p['name']} ({role}) → 이름을 쓰지 않음, 직함으로만: {role}")
            else:                                            # 12-07: '회사 측'만 넘겨 회사 이름 없는 글이 나갔다
                where = f"'{company} 측'처럼 (소속이 다르면 재료에서 찾은 회사 · 기관 이름으로)" if company else \
                    "재료에서 속한 회사 · 기관 이름을 찾아 '○○ 측'처럼"
                rows.append(f"- {p['name']} (소속 · 직함 모름) → 이름을 쓰지 않음. {where} 씀('회사 측'처럼 이름 없이 쓰지 않음)")
    return "\n".join(rows) or "- 없음"


US_OK_EN = re.compile(r"^(S&P|AI|CEO|CFO|COO|CTO|ETF|EPS|GDP|CPI|PPI|PCE|FOMC|IPO|M&A|EU|US|UK|OpenAI|ChatGPT|iPhone|GPU|CPU|HBM)$")
EN_RUN = re.compile(r"[A-Za-z][A-Za-z.&'-]+(?:\s+[A-Za-z][A-Za-z.&'-]+)+")


def us_en_issues(text, where, ev):
    """미국 글: 영어 이름 · 직함을 옮기지 않고 그대로 쓴 것 (12-19 시험: 'Colette Kress Interim Chief Executive Officer')."""
    for p in people(ev):
        n = p["name"].strip()
        if re.search(r"[A-Za-z]{2,}", n) and n in text:
            return [f"{where}에 사람 이름 '{n}'을 영어로 썼습니다. 한글로 옮겨 쓰세요"]
    for m in EN_RUN.finditer(text):
        words = m.group().split()
        if not all(US_OK_EN.match(w) or STOCK_CODE.fullmatch(w) for w in words):
            return [f"{where}에 영어 낱말 '{m.group()[:40]}'을 그대로 썼습니다. 한국어로 옮기거나 빼세요"]
    return []


def foreign_issues(text, where, ev):
    """외국 사람을 처음 쓴 문장에 소속 · 직함이 없는 글 (11-25: '회사 + 이름 + 직함'). 소속 · 직함을 모르면 보지 않는다.
    미국 글은 사람 칸이 영어라 한글로 옮긴 글과 맞대지 못한다 — 대신 영어를 그대로 쓴 것을 본다(us_en_issues)."""
    if US:
        return us_en_issues(text, where, ev)
    sents = re.split(r"(?<=[.?!])\s+", text)
    for p in people(ev):
        if not p["foreign"] or names.is_famous(p["name"]):   # 누구나 아는 인물은 소속을 붙이지 않음 (36절 R53, 12-06 이름 + 직함)
            continue
        first = next((s for s in sents if p["name"] in s), None)
        if first is None:
            continue
        miss = [x for x, ok in (("소속", not p["org"] or p["org"] in first), ("직함", not p["title"] or names.has_title(first, p["title"])))
                if not ok]
        if miss:
            want = " ".join(x for x in (p["org"], p["name"], p["title"]) if x)
            return [f"{where}에서 '{p['name']}'을 처음 쓴 문장에 {' · '.join(miss)}이 없습니다. '{want}'처럼 회사 · 이름 · 직함을 함께 쓰세요"]
    return []


def _in_fact(num, after, fact_text):
    """숫자가 사실 문장에 붙은 꼴 그대로 있나('2공장' · '3G 특허' · '100% 자회사'). 값 · 수를 세는 말이 붙은 것은 KO_AMT 쪽에서 아님."""
    tok = num + re.match(r"[^\s.,]{0,2}", after).group()
    return len(tok) > len(num) and tok in fact_text and not (AMOUNT_AFTER.match(after) and not after.startswith("%"))


FACT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9\-]*\d[A-Za-z0-9\-]*"      # 이름 속 숫자: 'SKL35501' · 'M4CXR'
                       r"|[A-Za-z]{2,}\s\d{4}(?!\d|년)"                  # 'CES 2027'
                       r"|\d+(?:\.\d+)?\s?대\s?\d+(?:\.\d+)?")         # 비율 · 경쟁률 '1.6대 1'


# 12-29: 한글 이름에 붙은 숫자('갤럭시 워치8' · '버즈3')와 이름 앞 연도('2027 삼성전자 세일 페스타'). 뒤에 값 단위가 오면 이름이 아니다.
KO_NAME = re.compile(r"[가-힣]{2,}\d{1,3}(?![\d,.]|\s*(?:원|억|조|만|천|배|달러|엔|위안|유로|%|퍼센트|포인트|bp|명|건|개|년|월|일|분기|주))"
                     r"|(?<![\d,.])(?:19|20)\d\d\s[가-힣A-Za-z]{2,}")


def num_issues(text, where, ok_set, bad_set, fact_text):
    """재료에 없는 숫자 · 한 곳만 쓴 숫자."""
    issues = []
    fact_vals = {_amt_key(v) for v in map(ko_value, KO_AMT.findall(fact_text)) if v is not None and v >= 1000}
    text = DATE.sub(" ", text)                         # 2026.11.19 같은 날짜 표기는 숫자 검사에서 뺀다
    text = NAME_NUM.sub(" ", text)                     # 지수 · 제품 이름 속 숫자도 뺀다
    flat = re.sub(r"\s", "", fact_text)                # 12-23: 재료에 글자 그대로 있는 이름 · 비율 속 숫자('CES 2027' · 'SKL35501' · '1.6대 1')는
    text = FACT_NAME.sub(lambda m: " " if re.sub(r"\s", "", m.group()) in flat    # 값이 아니다 — 한 곳 숫자가 든 것만 그대로 검사
                         and not (_digits(m.group()) & bad_set) else m.group(), text)
    text = KO_NAME.sub(lambda m: " " if re.sub(r"\s", "", m.group()) in flat else m.group(), text)
    for m in KO_AMT.finditer(text):                    # 12-20: '1조 8,770억' · '126,200'처럼 값이 재료 숫자와 같으면 통과
        v = ko_value(m.group())
        shares = v is not None and v >= 1000 and re.match(r"\s*주(?!년|간|차|째)", text[m.end():m.end() + 4])   # 12-29: '47,848,112주'는 때(몇 주)가 아니라 주식 수
        if (v is None or (TIME_UNIT.match(text[m.end():m.end() + 4]) and not shares) or RANGE_TIME.match(text[m.end():m.end() + 8])
                or _in_fact(m.group().strip(), text[m.end():m.end() + 4], fact_text)):
            continue                                   # 12-20: '2분기' · '16일' · '1~10월'은 값이 아니라 때 — 아래 때 검사로
        key = _amt_key(v)
        if key in bad_set and key not in ok_set:
            ctx = text[max(0, m.start() - 8):m.end() + 8].strip()
            issues.append(f"{where}의 숫자 '{m.group().strip()}'('…{ctx}…')는 한 곳만 쓴 숫자입니다. 빼세요")
        elif key not in ok_set and key not in fact_vals:      # 12-29: 사실 문장에 다른 꼴로 적힌 같은 값('4784만8112' = 47,848,112 · '1만1000' = 11,000)
            continue
        text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
    for m in NUM.finditer(text):
        v = _num(m.group())
        if v in ok_set:
            continue
        after = text[m.end():m.end() + 4]
        if (TIME_UNIT.match(after) or COUNT_UNIT.match(after) or RANGE_TIME.match(text[m.end():m.end() + 8])) and v in _digits(fact_text):
            continue                                   # 재료에 있는 날짜 · 분기 · 횟수 · 개수 · 기간('1~10월')
        if _in_fact(m.group(), after, fact_text) and (v not in bad_set or not AMOUNT_AFTER.match(after)):
            continue                                   # 12-20: 사실 문장에 붙은 꼴 그대로('100% 자회사' · '3G 특허') — 한 곳 숫자는 아님
        if v not in bad_set and re.match(r"\s*%", after) and v in {_num(x) for x in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*%", fact_text)}:
            continue                                   # 12-29: 사실 문장에 있는 비율('발행주식 5%')인데 숫자 칸에만 빠진 것
        ctx = text[max(0, m.start() - 8):m.end() + 8].strip()   # 고쳐 쓸 때 어느 자리인지 알게 (11-22)
        if v in bad_set:
            issues.append(f"{where}의 숫자 '{m.group()}'('…{ctx}…')는 한 곳만 쓴 숫자입니다. 빼세요")
        elif TIME_UNIT.match(after):
            issues.append(f"{where}의 '{m.group()}{TIME_UNIT.match(after).group().strip()}'('…{ctx}…')는 재료에 없는 때입니다. "
                          "재료에 없는 배경 설명이면 그 문장을 통째로 빼세요")
        else:
            issues.append(f"{where}의 숫자 '{m.group()}'('…{ctx}…')는 재료에 없습니다. 그 숫자가 든 말을 빼세요")
    return issues


def summary_issue(summary, ok_set, bad_set, fact_text, today, names=None):
    """맨 앞 요약이 쓸 수 없는 이유 (있으면 요약만 비운다 — 고쳐 쓰지 않음)."""
    if not summary:
        return ""
    bad = (num_issues(summary, "요약", ok_set, bad_set, fact_text) + (check_dates(summary, today) if today else [])
           + name_issues(summary, "요약", names or {}) + company_issues(summary, "요약"))
    for rx, msg in BANNED:
        if rx.search(summary):
            bad.append(msg)
    if ADVICE.search(summary) or OPINION.search(summary):
        bad.append("투자 권유 · 평가 말")
    return bad[0] if bad else ""


def summary_repeat(summary, body, same=None):
    """86절 R129: 본문 첫 문단의 한 문장과 같은 말인 요약 문장을 뗀 요약 (다 같으면 '' — 블로그가 첫 문장을 올린다)."""
    paras = [x for x in re.split(r"\n\s*\n", body or "") if x.strip()]
    first = [_words(plain(x)) for x in sent_split(split_head(paras[0])[1])] if paras else []
    keep = []
    for x in sent_split(summary):
        w = _words(plain(x))
        if not (len(w) >= 3 and any(len(k) >= 3 and len(w & k) / min(len(w), len(k)) >= (same or SUMMARY_SAME) for k in first)):
            keep.append(x)
    return " ".join(keep)


KEY_ALIAS = (("한국은행", "한은"), ("공정거래위원회", "공정위"), ("금융위원회", "금융위"), ("금융감독원", "금감원"), ("론칭", "출시"))
KEY_NOT = re.compile(r"하지 않(?=겠|기로|을)")                # '서명하지 않겠다' = 서명 거부
KEY_ACT = re.compile(r"기각|확정|승소|패소|선고|판결|허가|승인|체결|가결|부결|통과|취하|인수|매각|합병|상장|출하|출시|공개|착공|준공|상향|하향|거부|발효"
                     r"|달성|등록|제출|양산|수주|철회|발표|압수수색")
KEY_IF = re.compile(r"(?:수|가능성이|가능성도) 있다|(?:나오|되|하|이)면\s|경고했|우려|전망(?:했|이다|된다)|예상(?:했|된다)|요구했|주장했|기대했")   # 아직 안 일어난 일 · 의견
KEY_SAY = re.compile(r"(?:말했다|말함|말했|설명했다|평가했다|지적했다|강조했다|꼽았다|짚었다|주목했다)\.?$")
KEY_PAST = re.compile(r"바 있|앞서 |에 이어 ")
FULL_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def key_fact(ev):
    """이 사건의 핵심 사실 한 줄 (12-29): 사건 이름과 가장 많이 겹치는 줄. 요약 · 제목은 이것을 담는다.
    12-30: 발언이 붙은 줄을 모두 빼던 것을 '말했다'로 끝나는 줄만 내리게 — '서명하지 않겠다고 밝힘' · 'AA-로 낮췄다'가 후보에서 빠져 있었다.
    사건 이름의 결정 말(확정 · 하향 · 거부)이 든 줄, 가장 새 소식의 날 줄, 사건 이름에 먼저 나온 주체의 줄을 올리고
    더 앞선 날 · 아직 안 일어난 일 · 의견 줄은 내린다. 무게는 사건 43개에 맞는 줄을 적어 놓고 골랐다."""
    def al(s):
        for a, b in KEY_ALIAS:
            s = (s or "").replace(a, b)
        return KEY_NOT.sub("거부", s or "")
    title = al(ev.get("title"))
    flat = re.sub(r"\s", "", title)
    bare = re.sub(r"[^0-9A-Za-z가-힣]", "", title)
    rows = [f for f in ev.get("facts", []) if (f.get("what") or "").strip()]
    if not rows:
        return ""
    bis = [_bi(al(f["what"])) for f in rows]
    seen = set().union(*bis)
    tb = {b: 1 - 0.3 * max(0, bare.find(b)) / len(bare) for b in _bi(title) if b in seen}   # 앞쪽 말이 조금 무겁다
    total, acts = sum(tb.values()) or 1, set(KEY_ACT.findall(title))
    who = {n for n in (re.sub(r"\s", "", al(str(f.get("subject") or ""))) for f in rows) if len(n) >= 2 and n in flat}
    days = [f["when"] for f in rows if FULL_DAY.fullmatch(f.get("when") or "") and not f.get("ahead")]
    last = max(days) if days else ""
    future = re.search(r"전망|예상|가능성|우려|경고", title)
    ys = lambda s: [int(y) for y in re.findall(r"(?<!\d)20\d\d(?!\d)", s or "")]
    ty, best = ys(title), None
    for f, x in zip(rows, bis):
        w = f["what"].strip()
        score = sum(v for b, v in tb.items() if b in x) / total + 0.03 * min(4, f.get("sources") or 1) + 0.05 * (f.get("stage") != "discussing")
        if acts:
            score += 0.3 * len(acts & set(KEY_ACT.findall(al(w)))) / len(acts)
        at = [flat.index(n) for n in who if n in re.sub(r"\s", "", al(w))]
        if at:                                                # 사건 이름 속 주체가 드러난 줄, 먼저 나온 주체일수록
            score += 0.15 + 0.2 * (1 - min(at) / len(flat))
        day, fy = f.get("when") or "", ys(w)
        if FULL_DAY.fullmatch(day) and last:
            score += 0.1 if day == last else -0.2 if day < last else 0
        if ty and fy and max(fy) < max(ty) or KEY_PAST.search(w):   # 12-29 기아: '2024년 CES 에서 …한 바 있다'가 핵심으로 뽑혔다
            score -= 0.4
        if not future and KEY_IF.search(w) or KEY_SAY.search(w):
            score -= 0.25
        if best is None or score > best[0]:
            best = (score, w)
    return number_style.fix(best[1])[0]


KEY_COVER = 0.3


def covers(text, key):
    """글(요약)이 핵심 사실을 담았나 — 핵심 사실의 두 글자 조각 가운데 이만큼이 들어 있다."""
    k = _bi(key)
    return not k or len(k & _bi(text)) / len(k) >= KEY_COVER


def lead_summary(post, key):
    """요약이 본문 첫 문단과 겹치거나 핵심 사실을 놓치면, 본문 첫 문단의 그 문장을 요약으로 옮긴다 → (post, 한 일).
    12-29: 앞서는 겹친 문장을 요약에서 뗐는데, 겹치는 문장이 곧 핵심이라 곁가지만 남았다('휴전 연장 여부도 아직 …')."""
    s, body = post["summary"], post["body"]
    kept = summary_repeat(s, body, LEAD_SAME)
    if kept == s and covers(s, key):
        return post, ""
    paras = [x for x in re.split(r"\n\s*\n", body or "") if x.strip()]
    h, text = split_head(paras[0]) if paras else ("", "")
    first = sent_split(text)
    if not first or (len(first) == 1 and len(paras) == 1):   # 옮기면 본문이 빈다
        return post, ""
    rest_s = sent_split(kept)
    if kept == s:
        if not covers(first[0], key):
            return post, ""
        j = 0
    else:                                                    # 요약과 겹친 본문 문장
        gone = [_words(plain(x)) for x in sent_split(s) if x not in rest_s]
        j = max(range(len(first)), key=lambda i: max(len(_words(plain(first[i])) & g) / max(1, len(g)) for g in gone))
    left = first[:j] + first[j + 1:]
    head = f"## {h}\n" if h else ""
    new = "\n\n".join(([head + " ".join(left)] if left else []) + paras[1:])
    return dict(post, summary=" ".join([plain(first[j])] + rest_s[:1]), body=new), "요약 = 본문 첫 문단의 핵심 문장"


# 앞말이 있어야 알아듣는 첫머리 (12-30 지아이이노베이션: '2개 회사가 2020년 …'으로 시작한 요약)
LINK_WORD = re.compile(r"^(?:반면|한편|또한?|다만|이어|이에 따라|이에|이로써|그러나|하지만)(?:,\s*|\s+)")
NO_ANTE = re.compile(r"^(?:이|그|해당|같은|양|두|[2-9]개|[2-9])\s?(?:회사|사(?=[는가의은도])|기업|기관|곳|제품|물질|후보물질|법안|계약|거래|결정|조치|사업|대책|기간)"
                     r"|^(?:이날|당시|이후|이는|이를|이들|그는|여기)(?![가-힣])|^(?:이번|이|해당) [가-힣]+[은는이가]\s")


def no_ante(s):
    return bool(LINK_WORD.search(s) or NO_ANTE.search(s))


def fix_lead(post, key):
    """앞말 없이 시작하는 요약을 바로잡는다 → (post, 한 일). 홀로 설 수 있는 문장을 앞에 두고, 없으면 이음말만 떼고, 그래도 안 되면 비운다."""
    s = sent_split(post.get("summary"))
    if not s or not no_ante(s[0]):
        return post, ""
    ok = [i for i, x in enumerate(s) if not no_ante(x)]
    if ok:
        i = max(ok, key=lambda i: covers(s[i], key))
        s = [s[i]] + s[:i] + s[i + 1:]
    else:
        s[0] = LINK_WORD.sub("", s[0])
        s = [] if no_ante(s[0]) else s
    return dict(post, summary=" ".join(s)), "요약 첫머리 고침" if s else "앞말 없는 요약 비움"


def fill_summary(post):
    """빈 요약은 본문 첫 문장을 올린다 (12-30 제논). 옮기고도 본문이 기사 길이일 때만 — 짧은 글은 요약 상자가 없다."""
    got = lift_first(post["body"]) if not post.get("summary") else None
    if not got or no_ante(got[0]) or body_len(got[1]) < MIN_BODY:
        return post, ""
    return dict(post, summary=got[0], body=got[1]), "빈 요약 = 본문 첫 문장"


def give_back(post):
    """짧은 글은 요약 상자가 없다 — 무슨 일인지는 요약에만 있으므로 요약을 본문 맨 앞에 붙인다 (12-30: 환율 팝업이 '이 값이 주간 마감 환율입니다'로
    시작했다). 본문에 이미 있는 문장은 빼고."""
    kept = summary_repeat(post.get("summary") or "", post["body"])
    return dict(post, body=kept + " " + post["body"].lstrip()) if kept else post


def lift_first(body):
    """본문 첫 문장을 떼어 (요약으로 쓸 문장, 남은 본문). 떼면 본문이 비는 글은 None."""
    paras = [x for x in re.split(r"\n\s*\n", body or "") if x.strip()]
    if not paras:
        return None
    h, text = split_head(paras[0])
    first = sent_split(text)
    rest = [(f"## {h}\n" if h else "") + " ".join(first[1:])] if len(first) > 1 else []
    rest += paras[1:]
    return (plain(first[0]), "\n\n".join(rest)) if first and rest else None


def check(post, ev, ok_set, bad_set, fact_text, today=None, soft=False):
    """검사에 걸린 것 [문장]. 빈 목록이면 통과. soft 면 구절 되풀이처럼 '다시 쓸 때만 알려 주고 글을 버리지는 않는' 것도 넣는다."""
    issues = []
    title, raw = (post.get("title") or "").strip(), (post.get("body") or "").strip()
    if not title or not raw:
        return ["제목이나 본문이 비었습니다"]
    body = plain(no_heads(raw))                              # 검사는 강조 표시 · 작은 제목을 뗀 글로 (표시는 tidy_marks가 코드로 다듬음)
    hs = heads(raw)
    if today:
        issues += check_dates(title + " " + body, today)
    issues += check_repeat_dates(body) + check_commas(title + " " + body)
    n = len(body.replace("\n", ""))
    if not body:
        issues.append("본문이 비었습니다")
    if n > MAX_CHARS:
        issues.append(f"본문이 {n}자입니다. {MAX_CHARS}자 이내로 줄이세요")
    paras = [p for p in re.split(r"\n\s*\n", raw) if p.strip()]
    most = HEADS_MAX if n > HEADS_LONG else HEADS_MAX - 1      # 12-30 사용자: 제목 없이 이어지는 글이 기본 (제목이 없다고 걸지 않는다)
    if len(hs) > most:
        issues.append(f"작은 제목이 {len(hs)}개입니다. 문장은 하나도 빼지 말고 제목 줄만 지워 {most}개까지로 줄이고, 문단 첫 문장이 앞 문단을 이어받게 하세요")
    for h in hs:
        if len(h) > HEAD_MAX:
            issues.append(f"작은 제목 '{h}'가 {len(h)}자입니다. {HEAD_MAX}자 이내로 줄이세요")
        if HEAD_DIGIT.search(h):
            issues.append(f"작은 제목 '{h}'에 숫자를 쓰지 마세요")
        elif ASK_FORM.search(h):
            issues.append(f"작은 제목 '{h}'를 물음꼴이 아닌 명사형 제목으로 바꾸세요 (예: '계약 기간' · '배당 기준 변경' · '합병 일정')")
        if company_issues(h, ""):                             # 86절 R134 (12-20): 작은 제목의 '어떤 회사가'도 이름 없는 회사
            issues.append(f"작은 제목 '{h}'에 어느 회사인지 이름 없이 '회사'를 썼습니다. 회사 이름을 쓰거나 그 말을 빼세요")
    if len(set(hs)) < len(hs):
        issues.append("같은 작은 제목을 두 번 썼습니다")
    hs = " ".join(hs)
    if len(title) > TITLE_MAX:
        issues.append(f"제목이 {len(title)}자입니다. {TITLE_MAX}자 이내로 줄이세요")
    if title.endswith("."):
        issues.append("제목 끝 마침표를 빼세요")
    names = hidden_names(ev)
    for text, where in ((title, "제목"), (body, "본문")):
        issues += (num_issues(text, where, ok_set, bad_set, fact_text) + name_issues(text, where, names)
                   + company_issues(text, where))
    issues += foreign_issues(body, "본문", ev) + (us_en_issues(title, "제목", ev) if US else [])
    sentences = [x.strip() for x in re.split(r"(?<=[.?!])\s+", body) if x.strip()]
    bad_end = [x for x in sentences if not x.endswith("니다.")]
    if bad_end:
        issues.append(f"합니다체로 끝나지 않은 문장이 {len(bad_end)}개 있습니다 (예: '{bad_end[0][-20:]}')")
    rep = repeats(body)
    if rep:
        a, b = rep[0]
        issues.append(f"같은 사실을 되풀이한 문장이 {len(rep)}쌍 있습니다 (예: '{a[:30]}' / '{b[:30]}'). "
                      "하나만 남기고, 분량이 줄어도 괜찮습니다")
    if soft and not rep:
        crep = clause_repeats(body)
        if crep:
            issues.append(f"{SOFT}{len(crep)}곳 있습니다 (예: '{crep[0][0][:30]}' / '{crep[0][1][:30]}'). 한 번만 말하고 다른 내용은 그대로 두세요")
    for rx, msg in BANNED:
        if rx.search(title + body + hs):
            issues.append(msg)
    if ADVICE.search(title + body + hs):
        issues.append(f"투자 권유로 읽히는 말('{ADVICE.search(title + body + hs).group()}')을 썼습니다. 빼세요")
    if OPINION.search(body + " " + hs):
        issues.append(f"평가 · 전망 말('{OPINION.search(body + ' ' + hs).group()}')을 썼습니다. 사실만 쓰세요")
    for s in ev.get("sources", []):                         # 기사 제목과 겹치는 표현 (본문은 없으므로 제목과 비교)
        st = re.sub(r"\s+", " ", clean_title(s.get("title")))
        m = SequenceMatcher(None, st, title + " " + body).find_longest_match(0, len(st), 0, len(title) + 1 + len(body))
        if m.size >= 15 and st[m.a:m.a + m.size].strip() not in fact_text:   # 재료 사실 줄에도 있는 말(고유 이름)은 베낀 것이 아님 (12-19)
            issues.append(f"기사 제목과 {m.size}자가 겹칩니다('{st[m.a:m.a + m.size]}'). 새 말로 쓰세요")
            break
    return list(dict.fromkeys(issues))


def _generate(prompt):
    """혼잡(503 · 시간 초과)이면 BUSY_WAIT초 쉬고 BUSY_ROUNDS번까지 다시. 한도(429)는 기다리지 않고 올려 보낸다.
    max_out은 넉넉히: 생각하는 모델(Hydrogen · 3.6 Flash)은 생각 토큰도 출력 한도에 들어가 4096에서 답이 잘렸다(11-19)."""
    for round_ in range(BUSY_ROUNDS + 1):
        try:
            return llm.generate_json(prompt, max_out=16384, models=WRITE_MODELS, gap=WRITE_GAP, temperature=0.4, attempts=3)
        except llm.LLMError as e:
            # 429도 기다린다: Hydrogen이 503이면 3.6 Flash로 넘어가는데, 그쪽 한도(429)에 걸리면 쉬었다가 Hydrogen부터 다시 (11-19)
            busy = "503" in str(e) or "접속 실패" in str(e) or "429" in str(e)
            if not busy or round_ == BUSY_ROUNDS:
                raise
            log(f"   Gemini 혼잡, {BUSY_WAIT // 60}분 쉬고 다시 ({round_ + 1}/{BUSY_ROUNDS})")
            time.sleep(BUSY_WAIT)


def split_body(raw):
    """본문을 [(문단 번호, 문장)]으로. 강조 표시는 그대로 둔다 (표시는 문장을 넘지 않는다 · tidy_marks)."""
    out = []
    paras = [split_head(x)[1] for x in re.split(r"\n\s*\n", raw or "") if x.strip()]
    for pi, para in enumerate(paras):
        out += [(pi, x.strip()) for x in re.split(r"(?<=[.?!])\s+", para.strip()) if x.strip()]
    return out


SOFT = "같은 내용을 서로 다른 문장에서 두 번 말한 곳이 "


def _head_issue(x):
    return x.startswith(("둘째 문단부터", "작은 제목", "같은 작은 제목"))


def _repeat_issue(x):
    return x.startswith("같은 사실을 되풀이한")


def drop_repeats(raw):
    """앞 문장과 같은 사실을 되풀이한 뒤 문장을 뗀다 (12-20: 라이트가 세 번 고쳐 써도 못 고친 글 23편).
    고쳐 쓰지 않고 지우기만 한다. 문장이 다 빠진 문단은 작은 제목째 뺀다. → (본문, 뗀 문장 수)."""
    paras = [x for x in re.split(r"\n\s*\n", raw or "") if x.strip()]
    kept_words, out, n = [], [], 0
    common = _common([s for p in paras for s in sent_split(split_head(p)[1])])
    for p in paras:
        h, text = split_head(p)
        keep = []
        for s in [x.strip() for x in re.split(r"(?<=[.?!])\s+", text) if x.strip()]:
            if any(_same_sent(k, s, common) for k in kept_words):
                n += 1
                continue
            kept_words.append(s)
            keep.append(s)
        if keep:
            out.append((f"## {h}\n" if h else "") + " ".join(keep))
    return "\n\n".join(out), n


MARK_JOSA = re.compile(r"([가-힣])(\*\*|==)(을|를|은|는|과|와)(?=\s)")


def mark_josa(body):
    """12-30: 강조 표시 바로 뒤의 조사를 받침에 맞춘다 ('==경쟁력 강화==을' → '==경쟁력 강화==를')."""
    pair = {"을": "을를", "를": "을를", "은": "은는", "는": "은는", "과": "과와", "와": "과와"}
    return MARK_JOSA.sub(lambda m: m.group(1) + m.group(2) + pair[m.group(3)][0 if (ord(m.group(1)) - 0xAC00) % 28 else 1], body or "")


EMPTY_SAY = re.compile(r"(?:대변인|장관|대표|관계자|위원장|의원|정부)[은는이가] (?:[가-힣]+에서 )?입장을 밝혔습니다\.$")   # 12-30: 무슨 입장인지 없는 문장
UNDECIDED = re.compile(r"아직 (?:정해지지|확정되지|결정되지) 않았습니다\.$")


def drop_filler(raw, fact_text):
    """'이 생산 계획은 아직 정해지지 않았습니다' — 재료에 없는 군더더기 문장을 뗀다 ('연장 여부는 …'처럼 그것이 소식이면 남긴다)."""
    undecided = not re.search(r"정해지지 않|확정되지 않|결정되지 않|미정", fact_text)
    raw = re.sub(r"(?<!\S)([가-힣]{2,}) (\*\*|==)\1 ", r"\2\1 ", raw or "")   # 12-30: '쿠폰을 **쿠폰을 지급'
    out, n = [], 0
    for p in [x for x in re.split(r"\n\s*\n", raw or "") if x.strip()]:
        h, text = split_head(p)
        ss = sent_split(text)
        keep = [s for s in ss if not (len(plain(s)) <= 45 and (EMPTY_SAY.search(plain(s)) or
                                                               undecided and UNDECIDED.search(plain(s)) and "여부" not in s))]
        n += len(ss) - len(keep)
        if keep:
            out.append((f"## {h}\n" if h else "") + " ".join(keep))
    return "\n\n".join(out), n


def drop_flagged(raw, ok_set, bad_set, fact_text, hidden):
    """검사에 걸리는 문장(못 쓰는 숫자 · 평가 말 · 투자 권유 · 금지 말 · 이름)만 뗀다. 문장이 다 빠진 문단은 작은 제목째 → (본문, 뗀 문장들).
    12-29: 천 자 넘는 글이 문장 하나로 통째 떨어졌다."""
    out, gone = [], []
    for p in [x for x in re.split(r"\n\s*\n", raw or "") if x.strip()]:
        h, text = split_head(p)
        keep = []
        for s in sent_split(text):
            w = plain(s)
            bad = (num_issues(w, "", ok_set, bad_set, fact_text) or OPINION.search(w) or ADVICE.search(w)
                   or any(rx.search(w) for rx, _ in BANNED) or name_issues(w, "", hidden) or company_issues(w, ""))
            (gone if bad else keep).append(s)
        if keep:
            out.append((f"## {h}\n" if h else "") + " ".join(keep))
    return "\n\n".join(out), gone


FLAG_MAX = 4              # 이보다 많이 걸리면 글 자체가 잘못된 것 — 떼지 않고 떨어뜨린다


def drop_bad_heads(raw):
    """물음꼴 · 길이 · 숫자 규칙에 맞지 않거나 겹치는 작은 제목을 떼고, 하나라도 빠졌으면 모두 뗀다(제목 있는 문단 · 없는 문단이 섞이지 않게)."""
    paras = [x for x in re.split(r"\n\s*\n", raw or "") if x.strip()]
    hs = [split_head(p)[0] for p in paras]
    ok = [not h or len(h) <= HEAD_MAX and not HEAD_DIGIT.search(h) and not ASK_FORM.search(h) and hs.count(h) == 1
          and not company_issues(h, "") for h in hs[1:]]
    keep = bool(ok) and all(ok)
    return "\n\n".join((f"## {hs[i]}\n" if keep and i and hs[i] else "") + split_head(p)[1] for i, p in enumerate(paras))


def para_heads(raw):
    """{문단 번호: 작은 제목} — split_body 와 같은 번호."""
    paras = [x for x in re.split(r"\n\s*\n", raw or "") if x.strip()]
    return {pi: h for pi, (h, _) in enumerate(map(split_head, paras)) if h}


def head_span(pi, hd, last):
    """작은 제목 하나가 다루는 문단 번호들 — 다음 제목 앞까지 (12-30: 제목 하나 아래 문단이 여럿)."""
    return range(pi, min([x for x in hd if x > pi], default=last + 1))


def drop_sentences(sents, drop, hd=None):
    """drop(문장 번호 집합)을 뺀 본문. 비는 문단은 작은 제목과 함께 없앤다. hd = para_heads."""
    paras, hd = {}, dict(hd or {})
    for i, (pi, x) in enumerate(sents):
        if i not in drop:
            paras.setdefault(pi, []).append(x)
    for pi in sorted(hd):                                 # 12-30: 제목 하나 아래 문단이 여럿 — 첫 문단이 빠지면 제목은 남은 다음 문단으로
        if pi not in paras and pi + 1 in paras and pi + 1 not in hd:
            hd[pi + 1] = hd[pi]
    return "\n\n".join((f"## {hd[pi]}\n" if pi in hd else "") + " ".join(v) for pi, v in sorted(paras.items()))


def sent_split(text):
    return [x.strip() for x in re.split(r"(?<=[.?!])\s+", text or "") if x.strip()]


HEAD_MARKS = "가나다라마바사아자차카타파하"


def fact_check(post, facts, agreed):
    """⑦-2 사실 확인 (Flash Lite) — 한 번 불러 문장 · 요약 문장 · 작은 제목을 함께 본다.
    → dict(sents=[(문단, 문장)], title_bad='', bad=[(문장 번호, 이유)], sent_facts={문장 번호: {사실 번호}},
           summary=[(요약 문장, ok, 이유, {사실 번호})], heads={문단 번호: (ok, 이유)})"""
    sents = split_body(post["body"])
    hd = para_heads(post["body"])
    fact_lines = "\n".join(f"{i + 1}. {line[2:]}" for i, line in enumerate(facts.splitlines()))
    rows = [f"0. {post['title']}"] + [f"{i + 1}. {plain(x)}" for i, (_, x) in enumerate(sents)]
    s_sents = sent_split(post.get("summary"))             # 86절 R132: 요약도 문장마다 (해석 든 문장만 떼고 나머지는 살린다)
    s_no = {len(sents) + 1 + k: k for k in range(len(s_sents))}
    rows += [f"{n}. (요약) {s_sents[k]}" for n, k in s_no.items()]
    mark = {}                                             # 작은 제목 → '가' · '나' … (86절 R130)
    head_rows = []
    for pi, h in sorted(hd.items()):
        nos = [i + 1 for i, (p, _) in enumerate(sents) if p in head_span(pi, hd, sents[-1][0])]
        if nos and len(mark) < len(HEAD_MARKS):
            mark[HEAD_MARKS[len(mark)]] = pi
            head_rows.append(f"{HEAD_MARKS[len(mark) - 1]}. {h} ({nos[0]}" + (f" ~ {nos[-1]})" if len(nos) > 1 else ")"))
    out = llm.generate_json(FACT_PROMPT.format(facts=fact_lines, agreed=agreed, sents="\n".join(rows),
                                               heads="\n".join(head_rows) or "(없음)"),
                            max_out=8192, models=CHECK_MODELS)
    items = out if isinstance(out, list) else out.get("items") if isinstance(out, dict) else None
    if not isinstance(items, list):
        raise llm.LLMError("사실 확인 답이 형식에 맞지 않음")
    res = {"sents": sents, "hd": hd, "title_bad": "", "bad": [], "sent_facts": {}, "summary": [], "heads": {},
           "fact_lines": [line[2:] for line in facts.splitlines()]}
    s_got = {}
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("n"), int):
            continue
        n, bad = it["n"], it.get("ok") is False
        why = str(it.get("why") or "재료에 없음")[:120]
        nums = {x for x in it.get("facts") or [] if isinstance(x, int)}
        if n == 0:
            res["title_bad"] = why if bad else res["title_bad"]
        elif n in s_no:
            s_got[s_no[n]] = (not bad, why if bad else "", nums)
        elif 1 <= n <= len(sents):
            res["sent_facts"][n - 1] = nums
            if bad:
                res["bad"].append((n - 1, why))
    res["summary"] = [(x, *s_got.get(k, (True, "", set()))) for k, x in enumerate(s_sents)]
    for h in (out.get("heads") if isinstance(out, dict) else None) or []:
        if isinstance(h, dict) and str(h.get("h") or "").strip() in mark:
            res["heads"][mark[str(h["h"]).strip()]] = (h.get("ok") is not False, str(h.get("why") or "")[:120])
    return res


NUM_ASK = re.compile(r"얼마|규모|금액|몇|숫자")                 # 86절 R130: 숫자를 묻는 작은 제목


def _num_tokens(text):
    """날짜 · 때가 아닌 숫자 (콤마 뺀 꼴)."""
    out, text = set(), plain(text)
    for m in NUM.finditer(text):
        if not TIME_UNIT.match(text[m.end():]) and not RANGE_TIME.match(text[m.end():]):
            out.add(m.group().replace(",", ""))
    return out


NEW_COVER = 10                   # 86절 R129 (12-22): 문단이 재료에서 새로 옮긴 두 글자 조각이 이만큼이고
NEW_COVER_RATE = 0.4             # 문단이 재료에서 옮긴 조각의 이 비율을 넘으면 새 내용 (같은 사실 줄의 발언 · 뒷부분을 쓴 문단)


def _bi(text):
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", plain(text or ""))
    return {t[i:i + 2] for i in range(len(t) - 1)}


def stale_paras(fc, drop):
    """86절 R129 · R130: 빼야 할 문단 {문단 번호: 이유} (첫 문단은 빼지 않는다).
    R129 = 문단의 근거 사실 번호가 앞 문단에서 이미 다 쓰였고 새 숫자(날짜 빼고)도 없고, 그 사실 줄에서 앞 문단이 안 쓴
    부분(발언 · 다른 절)을 새로 옮기지도 않음 (12-22 라이트 시험: 사실 번호만 보면 한 줄에 든 발언을 쓴 문단이 빠졌다).
    요약은 '앞'으로 세지 않는다 — 요약은 한 줄 요지라 본문이 그 사실을 자세히 쓰는 것은 되풀이가 아니다(12-23: 19사건에서
    그렇게 뺀 4문단이 다 새 내용).
    R130 = 작은 제목이 숫자를 묻는데 숫자가 없음, 또는 사실 확인이 '물음에 답하지 않음'으로 판정 — 다만 앞 문단에 없는
    사실 · 숫자가 든 문단은 남긴다(판정 까닭이 대부분 '요약 되풀이'였고, 합병 비율 · 약정 상대 같은 새 내용이 빠졌다)."""
    paras = {}
    for i, (pi, x) in enumerate(fc["sents"]):
        if i not in drop:
            paras.setdefault(pi, []).append(i)
    hd = fc["hd"]
    used, seen_nums, out = set(), set(), {}
    lines, seen_bi = fc.get("fact_lines") or [], set()
    for pi in sorted(paras):
        idx = paras[pi]
        text = " ".join(fc["sents"][i][1] for i in idx)
        facts = [fc["sent_facts"].get(i) for i in idx]
        nums = _num_tokens(text)
        if pi != min(paras):                               # 맨 앞 문단은 '무슨 일인가' 자리라 남긴다 (첫 문단이 지워졌으면 그다음 문단)
            h = hd.get(pi, "")
            ok, why = fc["heads"].get(pi, (True, ""))
            cited = set().union(*[f or set() for f in facts])
            fresh = bool(cited - used or nums - seen_nums)   # 앞 문단에 없는 사실 · 숫자
            mat = set().union(*[_bi(lines[n - 1]) for n in cited if 1 <= n <= len(lines)]) if lines else set()
            cover = _bi(text) & mat
            new_bi = cover - seen_bi                         # 재료에서 옮긴 조각 가운데 앞 문단에 없던 것
            new_part = len(new_bi) >= NEW_COVER and len(new_bi) / len(cover) >= NEW_COVER_RATE
            if all(facts) and not fresh and not new_part:
                out[pi] = "앞에서 쓴 사실뿐"
            elif h and NUM_ASK.search(h) and not _num_tokens(" ".join(fc["sents"][i][1] for p in head_span(pi, hd, max(paras)) for i in paras.get(p, []))):
                out[pi] = f"'{h}'에 숫자가 없음"
            elif h and not ok and not fresh:
                out[pi] = f"'{h}'에 답하지 않음" + (f" ({why})" if why else "")
            if pi in out:
                continue
        for f in facts:
            used |= f or set()
        seen_nums |= nums
        seen_bi |= _bi(text)
    return out


def slugify(raw):
    """모델이 준 slug를 꼴에 맞춘다: 영문 소문자 · 숫자 · 하이픈, 6낱말까지. 3낱말이 안 되면 ''."""
    words = re.findall(r"[a-z0-9]+", (raw or "").lower())[:SLUG_WORDS[1]]
    return "-".join(words) if len(words) >= SLUG_WORDS[0] else ""


def stock_names():
    """{6자리 코드(미국은 티커): 상장 이름}. 회차에 한 번만 받는다. 모두 못 받으면 {} (그러면 기사 표기를 그대로 쓴다)."""
    global _stock_names
    if _stock_names is not None:
        return _stock_names
    _stock_names = {}
    for i, url in enumerate(STOCK_LIST_URLS, 1):
        try:
            r = requests.get(url, timeout=20, headers={"User-Agent": "NewsTextCollector/0.1"})
            r.raise_for_status()
            got = {str(x.get("t") or "").strip(): str(x.get("n") or "").strip() for x in r.json().get("rows") or []}
            got = {t: n for t, n in got.items() if STOCK_CODE.fullmatch(t) and n}
        except (requests.RequestException, ValueError, AttributeError) as e:
            print(f"종목 목록 {i}번 주소 실패({type(e).__name__})")
            continue
        if got:
            _stock_names = got
            print(f"종목 목록 {len(got)}종목 ({i}번 주소)")
            break
    else:
        print("종목 목록 못 받음: stocks 이름은 기사 표기 그대로")
    return _stock_names


def top_stocks(ev):
    """사실들의 종목을 많이 나온 순으로 STOCKS_MAX개 [{name, code}]. 코드는 AI가 뽑은 값이라 블로그가 자기 목록과 맞춰 본다.
    코드가 종목 목록에 있으면 이름은 목록 이름(60절 R82) — 기사마다 표기가 달라도 한 종목으로 센다."""
    listed = stock_names()
    cnt, info = Counter(), {}
    for f in ev.get("facts", []):
        for st in f.get("stocks") or []:
            name = (st.get("name") or "").strip()
            if not name:
                continue
            code = str(st.get("code") or "").strip()
            if code in listed:
                name = listed[code]
            cnt[name] += 1
            d = info.setdefault(name, {"name": name, "code": ""})
            d["code"] = d["code"] or code
    return [info[n] for n, _ in cnt.most_common(STOCKS_MAX)]


def top_sector(ev):
    cnt = Counter((f.get("sector") or "").strip() for f in ev.get("facts", []) if (f.get("sector") or "").strip())
    return cnt.most_common(1)[0][0] if cnt else ""


def write_one(ev, today):
    if ev.get("write_title"):                                 # 프롬프트 '사건:' 줄 · 대표 회사 고르기만 (사건 이름 자체는 열쇠라 그대로)
        ev = dict(ev, title=ev["write_title"])
    facts, agreed, single, ok_set, bad_set, fact_text = materials(ev, today)
    key = key_fact(ev)
    date = f"{today.year}년 {today.month}월 {today.day}일"
    company = us_company(ev) if US else main_company(ev)
    company_line = (f"사건의 회사: {company} (재료에 '회사는'이라고만 적힌 곳도 이 회사입니다. 글에는 이 이름을 씁니다)\n"
                    if company else "") + (us_block(ev) if US else "")
    hold, hold_day = is_hold(ev)
    steps = ("위 재료에서 '(앞선 단계 · 지난 보도)' 줄은 이 일의 지난 단계입니다. 날짜 순서로 한두 문장에 묶어 쓰고, 그 줄의 숫자는 쓰지 않습니다.\n"
             if prev_steps(ev) else "")
    if ev.get("history"):                                     # 86절 덧붙임 (12-20): 지난 흐름 문단
        steps += ("위 재료에서 '(지난 흐름 · 날짜)' 줄은 이 일의 지난 사실입니다. 오늘 소식에 답한 뒤 마지막 문단 '## 그동안 어떻게 됐나'에서"
                  " 날짜 순서로 날짜를 붙여 씁니다('지난 15일 …했습니다'). 첫 문단 · 요약 · 제목에는 쓰지 않습니다."
                  " '(앞 글에 씀)'이 붙은 줄은 숫자 없이 한 문장으로만 짧게 씁니다.\n")
    if hold:
        steps += ("이 소식은 회사가 보도 · 풍문을 부인했거나 아직 정하지 않았다고 밝힌 일입니다. 확정된 일처럼 쓰지 않습니다."
                  + (f" 재료에 다시 알릴 날({day_word(hold_day, today)})이 있으면 씁니다." if hold_day else "") + "\n")
    base = dict(title=ev["title"], cat=CAT_KO.get(ev.get("cat"), "그 밖"), date=date, day=today.day, company_line=company_line,
                facts=facts, agreed=agreed, single=single, key=key, people=people_lines(ev, company),
                steps=steps, questions=questions.block(ev.get("map_line"), bool(prev_steps(ev) or ev.get("history")), hold, (ev.get("chain") or {}).get("stage", ""),
                                      (ev.get("chain") or {}).get("chain", ""), (ev.get("chain") or {}).get("phase", "")),
                head_max=HEAD_MAX, max_chars=MAX_CHARS, title_max=TITLE_MAX, count_rule=number_style.RULE_KO[2:])
    post, issues, tries, used, named = None, [], 0, [], []
    for tries in range(1, WRITE_TRIES + 1):
        fix = FIX_BLOCK.format(issues="\n".join(f"- {i}" for i in issues), title=post["title"], body=post["body"]) if post else ""
        out = _generate(WRITE_PROMPT.format(fix=fix, **base))
        if llm.stats.get("lastModel") and llm.stats["lastModel"] not in used:
            used.append(llm.stats["lastModel"])
        if not isinstance(out, dict):
            issues = ["JSON 형식이 아닙니다"]
            continue
        fp = names.famous_plain                               # 36절 R53 (12-06): 누구나 아는 인물 직함 앞 나라 · 회사 이름은 코드로도 뺀다
        post = {"title": fp(plain(str(out.get("title") or ""))).strip(), "body": tidy_marks(merge_single(fp(str(out.get("body") or "").strip()))),
                "slug": slugify(str(out.get("slug") or "")), "summary": " ".join(polite_end(x) for x in sent_split(fp(plain(str(out.get("summary") or ""))).strip())),
                "banner": tidy_banner(out.get("banner"))}
        for k in ("title", "summary", "body"):                # 12-07: 남은 '회사 측'은 코드로 회사 이름으로
            post[k], done = name_company(digit_style(post[k]), company)
            named += [d for d in done if d not in named]
        post["body"], n_fill = drop_filler(post["body"], fact_text)
        if n_fill:
            named.append(f"군더더기 문장 {n_fill}개 뗌")
        issues = check(post, ev, ok_set, bad_set, fact_text, today, soft=tries == 1)   # 구절 되풀이는 첫 글에서만 알려 주고 한 번 다시 쓰게 한다 (글을 버리지 않음)
        if issues:                                            # 12-29: 걸린 문장이 한둘이고 빼도 기사 길이면 다시 쓰지 않고 그 문장만 뗀다 (AI 물음도 준다)
            body, gone = drop_flagged(post["body"], ok_set, bad_set, fact_text, hidden_names(ev))
            if gone and len(gone) <= 2 and body_len(body) >= MIN_BODY:
                left = [x for x in check(dict(post, body=body), ev, ok_set, bad_set, fact_text, today) if not x.startswith("둘째 문단부터")]
                if not left:
                    post, issues = dict(post, body=body), []
                    named.append(f"걸린 문장 {len(gone)}개 뗌")
        if not issues:
            break
    if post and issues:                                       # 12-29: 고쳐 쓰기를 다 하고도 남은 문장은 그 문장만 뗀다 (고쳐 쓰지 않음)
        body, gone = drop_flagged(post["body"], ok_set, bad_set, fact_text, hidden_names(ev))
        if body and gone and len(gone) <= FLAG_MAX:
            post = dict(post, body=body)
            issues = [x for x in check(post, ev, ok_set, bad_set, fact_text, today) if not x.startswith("둘째 문단부터")]
            named.append(f"걸린 문장 {len(gone)}개 뗌")
    if post and issues and all(_repeat_issue(x) or _head_issue(x) for x in issues) and any(map(_repeat_issue, issues)):
        body, n_drop = drop_repeats(post["body"])            # 12-20: 되풀이만 남으면 뒤 문장을 뗀다 (고쳐 쓰지 않음)
        post = dict(post, body=body)
        issues = check(post, ev, ok_set, bad_set, fact_text, today)
        named.append(f"되풀이 문장 {n_drop}개 뗌")
    if post and issues and all(_head_issue(x) for x in issues):   # 작은 제목만 걸리면 글을 버리지 않고 맞지 않는 제목만 뗀다 (12-19 라이트)
        post = dict(post, body=drop_bad_heads(post["body"]))
        issues = [x for x in check(post, ev, ok_set, bad_set, fact_text, today) if not _head_issue(x)]
        named.append("작은 제목 뗌")
    fact = {"removed": [], "model": "", "summaryDropped": "", "numberStyle": [], "company": company, "named": named,
            "paraDropped": []}
    if post and not issues and post.get("summary"):           # 요약은 고쳐 쓰지 않는다: 걸리면 비우고 블로그가 대체한다 (12절)
        rows = [(x, summary_issue(x, ok_set, bad_set, fact_text, today, hidden_names(ev))) for x in sent_split(post["summary"])]
        whys = [why for _, why in rows if why]
        if whys:                                              # 12-30: 걸린 문장만 뗀다 (한 문장 때문에 요약이 통째로 비었다)
            left = " ".join(x for x, why in rows if not why)
            fact["summaryDropped"], post = whys[0] + (" (그 문장만 뗌)" if left else ""), dict(post, summary=left)
    if post and not issues and post.get("summary"):           # 86절 R129: 본문 첫 문단과 같은 말인 요약 문장은 뗀다
        post, did = lead_summary(post, key)                   # 12-29: 떼지 않고 핵심 문장을 요약 자리로 옮긴다
        if did:
            fact["named"].append(did)
    if post and not issues:                                   # ⑦-2 사실 확인: 다시 쓰지 않고 근거 없는 문장 · 문단만 지운다
        try:
            fc = fact_check(post, facts, agreed)
            fact["model"] = llm.stats.get("lastModel") or ""
            s_keep = [x for x, ok, _, _ in fc["summary"] if ok]   # 86절 R132: 근거 없는 요약 문장만 뗀다
            s_bad = [why for _, ok, why, _ in fc["summary"] if not ok]
            if s_bad and not fc["title_bad"]:
                fact["summaryDropped"] = f"사실 확인: {s_bad[0]}" + ("" if not s_keep else " (그 문장만 뗌)")
                post = dict(post, summary=" ".join(s_keep))
            drop = {i for i, _ in fc["bad"]}
            stale = stale_paras(fc, drop)
            if fc["title_bad"]:
                issues = [f"사실 확인: 제목에 재료에 없는 내용이 있습니다 ({fc['title_bad']})"]
            elif drop or stale:
                sents = fc["sents"]
                fact["removed"] = [{"sentence": plain(sents[i][1]), "why": why} for i, why in fc["bad"]]
                fact["paraDropped"] = [{"head": fc["hd"].get(pi, ""), "why": why,
                                        "text": plain(" ".join(x for k, (p, x) in enumerate(sents) if p == pi and k not in drop))}
                                       for pi, why in sorted(stale.items())]
                drop |= {i for i, (pi, _) in enumerate(sents) if pi in stale}
                post = dict(post, body=drop_sentences(sents, drop, fc["hd"]))
                after = check(post, ev, ok_set, bad_set, fact_text, today)
                if after and all(_head_issue(x) for x in after):   # 86절 R134: 지우고 나서 맨 앞에 남은 작은 제목('어떤 회사가 …')은 뗀다
                    post = dict(post, body=drop_bad_heads(post["body"]))
                    after = [x for x in check(post, ev, ok_set, bad_set, fact_text, today) if not _head_issue(x)]
                issues = [f"사실 확인 뒤: {x}" for x in after
                          if not x.startswith("둘째 문단부터")]  # 첫 문단이 지워져 제목 단 문단이 맨 앞이 된 것은 괜찮다
        except llm.LLMError as e:
            issues = [f"사실 확인을 못 했습니다 ({e})"]       # 확인 못 한 글은 블로그에 넘기지 않는다
    if post and not issues:                                   # 12-30: 사실 확인까지 끝난 요약의 첫머리 · 빈 요약
        for fix_s in (lambda p: fix_lead(p, key), fill_summary):
            post, did = fix_s(post)
            if did:
                fact["named"].append(did)
    if post and not issues:                                   # 숫자 표기 (2026-12-05): 모든 검사가 끝난 뒤에 한글 수사를 바로잡는다
        for k in ("title", "summary", "body"):
            post[k], done = number_style.fix(post.get(k) or "")
            fact["numberStyle"] += done
        post["body"] = mark_josa(post["body"])
        if US:                                                # 미국 글: 본문에 티커가 없으면 처음 나온 회사 이름 뒤에 붙인다
            post["body"], done = add_tickers(post["body"], ev)
            fact["named"] += [f"티커 {d}" for d in done]
    return post, issues, tries, used, fact


def _same_subj(a, b):
    return a == b or (len(a) >= 2 and len(b) >= 2 and (a in b or b in a))


STOCK_LINE = re.compile(r"(주가|종가|지수|유가|원유|선물).{0,40}(올랐|내렸|오른|내린|하락|상승|밀렸|떨어|급등|급락|마감|강세|약세|거래)")


def _title_cover(ev, f):
    t = _bi(ev.get("title"))
    return len(t & _bi(f"{f.get('what') or ''} {f.get('object') or ''}")) / len(t) if t else 1.0


def on_topic(ev, rows):
    """12-29: 사건 이름과 맞는 줄만. 미 의회 법안 사건에서 '인텔' 줄이 가장 많아 인텔이 주된 주체가 되고 주가 · 유가 줄까지 실렸다.
    중심 주체 = 사건 이름에 든 주체 + 사건 이름과 많이 겹치는 줄의 주체. 그 밖의 줄은 ① 문장에 중심 주체가 나오거나
    ② 사건 이름과 꽤 겹치거나 ③ 대상이 조금이라도 겹치면 남긴다('셀트리온의 램시마는 …'). 남의 주가 · 유가 줄은 시황 글에서만.
    중심 주체를 못 찾으면 그대로 둔다 → (남긴 줄, 뺀 줄 수, 중심 주체를 찾았나)."""
    tn, nm = threads.norm(ev.get("title")), threads.norm
    core = {nm(f.get("subject")) for f in rows if len(nm(f.get("subject"))) >= 2
            and (nm(f.get("subject")) in tn or _title_cover(ev, f) >= 0.35)}
    if not core:
        return rows, 0, False
    is_core = lambda s: any(_same_subj(s, c) for c in core)
    objs = {nm(f.get("object")) for f in rows if is_core(nm(f.get("subject"))) and len(nm(f.get("object"))) >= 2}
    keep = []
    for f in rows:
        sj, ob, cov = nm(f.get("subject")), nm(f.get("object")), _title_cover(ev, f)
        names_core = any(len(c) >= 2 and c in nm(f.get("what")) for c in core)
        market = ev.get("cat") not in PRICE_CATS and not WRAP.search(ev.get("title") or "") and not names_core and STOCK_LINE.search(f.get("what") or "") and cov < 0.35
        if len(sj) >= 2 and is_core(sj):
            ok = True
        elif market:
            ok = False
        else:
            ok = len(sj) < 2 or names_core or cov >= 0.2 or (len(ob) >= 2 and bool(objs) and threads._obj_rel({ob}, objs) != "none")
        if ok:
            keep.append(f)
    return (keep, len(rows) - len(keep), True) if keep else (rows, 0, False)


ACT = re.compile(r"기각|확정|선고|판결|허가|승인|체결|가결|부결|통과|취하|인수|매각|합병|상장|출하|착공|준공|해임|선임|사임|제재|고발|구속|기소")
SIDE = re.compile(r"상원|하원|[1-3]심|개인|외국인|기관")


def settle_days(ev, rows):
    """12-30 래몽래인: 같은 일(대법원 상고 기각)의 때가 줄마다 24일 · 28일로 달랐다 — 28일은 회사가 밝힌 날(기사 게시일)이다.
    때가 제 기사 게시일인 줄이, 더 앞선 날의 줄과 결정 말을 둘 이상 같이 쓰고 낱말도 셋 이상 같으면 그 줄의 때를 비운다
    (고쳐 채우지 않음). 문장에 그날이 적혀 있거나 상원 · 하원처럼 다른 쪽 일이면 그대로 → (줄, 비운 수)."""
    pub = {hashlib.sha1(s["url"].encode("utf-8")).hexdigest()[:16]:          # 기사 id = collect.aid
           s["publishedAt"].astimezone(KST).strftime("%Y-%m-%d") for s in ev.get("sources", [])
           if s.get("url") and hasattr(s.get("publishedAt"), "astimezone")}
    out, n = [], 0
    for f in rows:
        day, w = f.get("when") or "", f.get("what") or ""
        if FULL_DAY.fullmatch(day) and pub.get(f.get("article")) == day and not re.search(rf"(?<!\d){int(day[8:])}일", w):
            acts, ws, side = set(ACT.findall(w)), _words(w), set(SIDE.findall(w))
            for g in rows:
                gd, gw = g.get("when") or "", g.get("what") or ""
                if (FULL_DAY.fullmatch(gd) and gd < day and len(acts & set(ACT.findall(gw))) >= 2
                        and len(ws & _words(gw)) >= 3 and set(SIDE.findall(gw)) == side):
                    f, n = dict(f, when=""), n + 1
                    break
        out.append(f)
    return out, n


def prep(ev):
    """70절 R99 · 71절 Q58: 글 재료로 넘길 사건. (사건 | None, 뺀 줄 수)
    ① 사실 줄 = eligible 줄만(칸이 없는 옛 사건 목록은 그대로) ② 사건의 주된 주체(가장 많은 줄의 subject)와 주체가 다르고
    대상도 겹치지 않는 줄은 뺀다(묶기 잘못으로 다른 일이 섞인 것) ③ 1급 한 곳 줄의 숫자는 쓸 수 있는 숫자로 옮긴다."""
    rows = ev.get("facts", [])
    if any("eligible" in f for f in rows):
        rows = [f for f in rows if f.get("eligible") or (EVENT_DETAIL and f.get("detail"))]
    rows, dropped, cored = on_topic(ev, rows)
    rows, n_day = settle_days(ev, rows)
    if n_day:
        log(f"   때가 어긋난 줄 {n_day}개의 날짜를 비움: '{(ev.get('title') or '')[:30]}'")
    subj = Counter(threads.norm(f.get("subject")) for f in rows if len(threads.norm(f.get("subject"))) >= 2)
    if subj and not cored:
        tn0 = threads.norm(ev.get("title"))
        main = max(subj, key=lambda k: (subj[k], k in tn0))   # 12-20: 줄 수가 같으면 사건 이름에 든 주체 ('정상회담' 말고 삼성전자)
        objs = {threads.norm(f.get("object")) for f in rows
                if _same_subj(threads.norm(f.get("subject")), main) and len(threads.norm(f.get("object"))) >= 2}
        keep = []
        for f in rows:
            sj, ob = threads.norm(f.get("subject")), threads.norm(f.get("object"))
            if len(sj) >= 2 and not _same_subj(sj, main) and not (len(ob) >= 2 and objs and threads._obj_rel({ob}, objs) != "none"):
                dropped += 1
                continue
            keep.append(f)
        gone = {threads.norm(f.get("subject")) for f in ev.get("facts", []) if f not in keep}
        rows = keep
    if not rows:
        return None, dropped
    wt, tn = "", threads.norm(ev.get("title"))
    if subj and not cored and dropped and main not in tn and (any(len(g) >= 2 and g in tn for g in gone) or "기타" in tn):
        # 12-19: 대우건설 줄만 남았는데 사건 이름은 '마이크론 실적' — 떼어 낸 주체가 이름에 든 때만 (뉴욕증시 ↔ 다우지수는 그대로)
        f0 = next(f for f in rows if _same_subj(threads.norm(f.get("subject")), main))
        stock = {threads.norm(st.get("name")) for f in rows for st in f.get("stocks") or [] if st.get("code")}
        if stock and not any(len(x) >= 2 and x in tn for x in stock):   # 종목 있는 일만 (미 상원 · 고용동향 · 금감원은 이름 그대로)
            sj, ob = str(f0.get("subject") or "").strip(), str(f0.get("object") or "").strip()
            wt = sj if not ob or threads.norm(ob) == threads.norm(sj) else f"{sj}, {ob}"
    one = {num_key(n) for f in rows if f.get("oneGrade") or (EVENT_DETAIL and f.get("detail")) for n in f.get("numbers") or []}
    numbers = [dict(n, agreed=True, oneGrade=True) if not n.get("agreed") and num_key(n) in one else n
               for n in ev.get("numbers", [])]
    return dict(ev, facts=rows, numbers=numbers, **({"write_title": wt} if wt else {})), dropped


def material(ev):
    """글 재료 사실 줄의 꼴(주체 · 대상 · 숫자 · 문장) — 지난 글과 새 사실이 있는지 견줄 때 쓴다 (71절 R100 ②). posts 에만 둔다."""
    seen, out = set(), []
    for f in ev.get("facts", []):
        sig = (threads.norm(f.get("subject")), threads.norm(f.get("object")),
               tuple(sorted({num_key(n) for n in f.get("numbers") or []})), threads.norm(f.get("what"))[:80])
        if sig not in seen:
            seen.add(sig)
            out.append({"s": sig[0], "o": sig[1], "n": list(sig[2]), "w": sig[3]})
    return out


def _covered(m, past):
    """사실 줄 m 이 지난 글 재료에 이미 있나: 주체 · 대상이 같고, 숫자가 모두 지난 재료에 있거나(숫자가 있을 때) 문장이 많이 닮음.
    주체 · 대상 · 숫자가 같아도 숫자 없는 다음 단계(공개 → 양산)는 문장이 달라 새 사실로 본다 — 다음 소식이 사라지지 않게."""
    for p in past:
        if m["s"] and p["s"] and not _same_subj(m["s"], p["s"]):
            continue
        if m["o"] and p["o"] and threads._obj_rel({m["o"]}, {p["o"]}) != "same":
            continue
        if (m["n"] and set(m["n"]) <= set(p["n"])) or SequenceMatcher(None, m["w"], p["w"]).ratio() >= 0.6:
            return True
    return False


def new_facts(ev, past):
    return [m for m in material(ev) if not _covered(m, past)]


def thread_fits(th, ev):
    """thread(처음 날-종목 코드-해시)의 종목 코드가 글 재료 사실 줄의 종목에 있나. 코드가 없는 thread 는 그대로 둔다.
    12-19: 마이크론 사건에 대우건설 사실이 섞여, 주체 거르기 뒤 대우건설 글이 삼성전자 · 마이크론 thread 로 나가 앞 글 주소를 덮었다."""
    parts = (th or "").split("-")
    code = parts[3] if len(parts) >= 5 else ""
    if not STOCK_CODE.fullmatch(code):
        return True
    return code in {s.get("code") for f in ev.get("facts", []) for s in f.get("stocks") or []}


def _near_now(f, now_rows):
    """지난 회차 사실 줄 f 가 이번 회차 사실 줄과 같은 일인가: 주체가 같고, 대상이 겹치거나 숫자가 같다.
    thread 는 회차마다 이어 붙어 7일이면 다른 일까지 번진다 — 이번 사건에서 멀어진 줄은 글 재료로 안 쓴다."""
    sj, ob = threads.norm(f.get("subject")), threads.norm(f.get("object"))
    nk = {num_key(n) for n in f.get("numbers") or []}
    for g in now_rows:
        gs, go = threads.norm(g.get("subject")), threads.norm(g.get("object"))
        if len(sj) < 2 or len(gs) < 2 or not _same_subj(sj, gs):
            continue
        if (len(ob) >= 2 and len(go) >= 2 and threads._obj_rel({ob}, {go}) != "none") or (nk & {num_key(n) for n in g.get("numbers") or []}):
            return True
    return False


def _same_fact(a, b):
    """같은 사실을 다른 기사 · 회차가 다르게 쓴 두 줄인가: 주체 · 대상이 같고, 숫자가 같거나(숫자 있을 때) 문장이 많이 닮음."""
    sa, sb = threads.norm(a.get("subject")), threads.norm(b.get("subject"))
    if not ((sa and sa == sb) or (len(sa) >= 2 and len(sb) >= 2 and (sa.startswith(sb) or sb.startswith(sa)))):   # 마이크론 = 마이크론테크놀러지, 대동 ≠ 제주대동, 한 글자 '원'은 같을 때만
        return False
    oa, ob = threads.norm(a.get("object")), threads.norm(b.get("object"))
    if len(oa) >= 2 and len(ob) >= 2 and threads._obj_rel({oa}, {ob}) != "same":
        return False
    na, nb = _fact_vals(a), _fact_vals(b)
    if na and nb:
        return na <= nb or nb <= na
    ratio = SequenceMatcher(None, threads.norm(a.get("what")), threads.norm(b.get("what"))).ratio()
    if bool(na) != bool(nb) and ratio < ONE_NUM_RATIO and _last_act(a) != _last_act(b):   # 12-31 테슬라: '공학 분석 단계로 격상'이 '370만 대로 확대' · '34건 접수'에 먹혀 재료에서 사라졌다
        return False
    return ratio >= SAME_FACT_RATIO


SAME_FACT_RATIO = 0.5
ONE_NUM_RATIO = 0.65      # 한쪽 줄에만 숫자가 있으면 이만큼 닮거나 마지막 동작이 같아야 같은 사실
SAID_TAIL = re.compile(r"다고\s*(?:밝혔|발표했|말했|전했|설명했)다$")


def _last_act(f):
    """문장 끝 동작의 앞 두 글자 ('… 단계로 격상했다' → 격상). '접수했다고 밝혔다'는 접수."""
    w = SAID_TAIL.sub("다", (f.get("what") or "").strip().rstrip(".").strip()).split()
    return w[-1][:2] if w else ""


def _fact_vals(f):
    """사실 줄 숫자 → 값 열쇠 집합 ('19조9210억원' = '199210억원'). 읽지 못하는 꼴은 글자 그대로."""
    out = set()
    for n in f.get("numbers") or []:
        v, u = str(n.get("value") or ""), (n.get("unit") or "").strip()
        if u and v.endswith(u) and v[:-len(u)].strip():      # 12-22: 값 칸에 단위까지 든 것 ('3조2169억원' + '원') — 같은 값인데 다른 열쇠가 됐다
            n = dict(n, value=v[:-len(u)].strip())
        a = number_style.amount(n)
        out.add((str(a[0].normalize()), a[1]) if a else num_key(n))
    return out


def _dedup_rows(rows):
    """같은 사실 줄은 하나만 (eligible · 확인된 발언 · 숫자 많은 줄을 남긴다). 순서는 처음 나온 자리."""
    out = []
    for f in rows:
        j = next((i for i, g in enumerate(out) if _same_fact(f, g)), None)
        if j is None:
            out.append(f)
            continue
        rank = lambda x: (bool(x.get("eligible")), bool((x.get("quote") or {}).get("verified")), len(x.get("numbers") or []),
                          x.get("sources", 0))
        if rank(f) > rank(out[j]):
            out[j] = f
    return out


HIST_MAX = 3              # '지난 흐름' 줄은 가장 최근 것부터 이만큼


def _codes(rows):
    return {st.get("code") for f in rows for st in f.get("stocks") or [] if st.get("code")}


def past_history(far, now_rows, olds):
    """86절 덧붙임 (12-20 사용자: 하나의 사실을 연결된 과거 내용까지 같이): 이번 일에서 멀어 재료에서 뺀 지난 회차 줄 가운데
    ① eligible ② 같은 회사(이번 사건 주된 주체와 주체가 같고, 둘 다 종목이 있으면 코드도 겹침) · 증권사 의견 아님 ③ 이번 사실과 같은 사실이 아님
    인 줄을 날짜를 붙여 '지난 흐름'으로. 숫자는 그 회차에 두 곳 이상이 맞춘(agreed) 것만 쓸 수 있다. 오래된 것부터, 최근 HIST_MAX 줄."""
    codes = _codes(now_rows)
    subj = Counter(threads.norm(f.get("subject")) for f in now_rows if len(threads.norm(f.get("subject"))) >= 2)
    main = subj.most_common(1)[0][0] if subj else ""
    day_of = {}
    agreed = set()
    for e in olds:
        for f in e.get("facts") or []:
            day_of[id(f)] = f.get("when") or e.get("firstSeen") or ""
        agreed |= {num_key(n) for n in e.get("numbers") or [] if n.get("agreed")}
    now_days = [f.get("when") for f in now_rows if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.get("when") or "")]
    start = min(now_days) if now_days else "9999"
    rows = []
    for f in far:
        if not f.get("eligible") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day_of.get(id(f), "")):
            continue
        if day_of[id(f)] >= start:                        # 이번 일보다 앞 날짜만 (같은 날 같은 계약을 달리 쓴 줄은 지난 흐름이 아니다)
            continue
        fc = _codes([f])
        sj = threads.norm(f.get("subject"))
        if not (len(sj) >= 2 and main and (sj.startswith(main) or main.startswith(sj))):   # 주체가 이번 일의 회사 (마이크론 줄기에 붙은 삼성 텍사스 줄은 뺀다)
            continue
        if fc and codes and not fc & codes:
            continue
        if ADVICE.search(f.get("what") or "") or re.search(r"목표주가|투자의견", f.get("what") or ""):   # 증권사 의견은 지난 흐름이 아니다
            continue
        if any(_same_fact(f, g) for g in now_rows) or any(_same_fact(f, g["_f"]) for g in rows):
            continue
        rows.append({"date": day_of[id(f)], "what": (f.get("what") or "").strip(), "subject": f.get("subject") or "",
                     "numbers": [n for n in f.get("numbers") or [] if num_key(n) in agreed], "_f": f})
    rows = sorted(rows, key=lambda r: r["date"])[-HIST_MAX:]
    return [{k: v for k, v in r.items() if k != "_f"} for r in rows]


def mark_posted(ev, thread_mats):
    """지난 흐름 줄이 앞 글 재료에 이미 있으면 그 글 slug 를 단다 — 글에서는 풀어 쓰지 않고 블로그가 앞 글로 잇는다.
    thread_mats: [(material 꼴 목록, slug)] 같은 thread 의 지난 글."""
    if not ev.get("history"):
        return ev
    hist = []
    for h in ev["history"]:
        m = {"s": threads.norm(h["subject"]), "o": "", "n": sorted({num_key(n) for n in h["numbers"]}),
             "w": threads.norm(h["what"])[:80]}
        slug = next((sl for mats, sl in thread_mats if sl and _covered(m, mats)), "")
        hist.append(dict(h, post=slug))
    return dict(ev, history=hist)


def gather_threads(events, past_events, tally=None):
    """86절 R127 · R128 (12-20): 글 재료를 회차가 아니라 줄기(thread)로 모은다.
    - 이번 회차에서 같은 thread 로 갈린 사건(대동 회생 신청 · 차입금)은 한 사건으로 (R128).
    - 지난 회차(past_events, 오래된 것부터) 같은 thread 사건의 사실 줄도 합친다 (R127) — 최근 회차에만 남은 얇은 사건으로 쓰지 않게.
    사실 줄은 (기사, 문장)마다 하나만 두고 가장 최근 회차 것을 쓴다(뒤 회차일수록 실은 곳 · eligible 판정이 새롭다).
    이름 · 분류 · 재료 줄 · 사슬은 이번 회차의 가장 큰 사건 것. 숫자는 값마다 합치고 곳 수는 가장 큰 값, 확인됨은 한 번이라도 확인된 것."""
    tally = tally if tally is not None else Counter()
    pool = {}
    for e in past_events:
        if e.get("thread") and e.get("facts"):
            pool.setdefault(e["thread"], []).append(e)
    cur = {}
    for e in events:
        if e.get("thread"):
            cur.setdefault(e["thread"], []).append(e)
    out, done = [], set()
    for e in events:
        th = e.get("thread")
        if th and th in done:
            continue
        if th:
            done.add(th)
        mates, olds = cur.get(th, [e]) if th else [e], pool.get(th, []) if th else []
        if len(mates) == 1 and not olds:
            rows = _dedup_rows(e.get("facts") or [])
            tally["sameFactRows"] += len(e.get("facts") or []) - len(rows)
            out.append(dict(e, facts=rows))
            continue
        base = max(mates, key=lambda x: (x.get("sourceCount", 0), len(x.get("facts") or [])))
        now_rows = [f for m in mates for f in m.get("facts") or []]
        facts = {}
        for x in olds + [m for m in mates if m is not base] + [base]:     # 뒤가 앞을 덮는다 (가장 최근 · 가장 큰 사건이 마지막)
            for f in x.get("facts") or []:
                facts[(f.get("article"), threads.norm(f.get("what")))] = f
        now_keys = {(f.get("article"), threads.norm(f.get("what"))) for f in now_rows}
        far = [k for k, f in facts.items() if k not in now_keys and not _near_now(f, now_rows)]
        hist = past_history([facts[k] for k in far], now_rows, olds)   # 86절 덧붙임 (12-20 사용자): 멀어진 줄 중 같은 회사 일은 '지난 흐름'으로
        for k in far:                                      # 마이크론 실적 thread 에 7일 동안 붙은 삼성 D램 점유율 · 테일러 공장 줄
            del facts[k]
        tally["gatheredFar"] += len(far)
        rows = list(facts.values())
        facts = _dedup_rows(rows)
        tally["sameFactRows"] += len(rows) - len(facts)
        nums = {}
        kept = {num_key(n) for f in facts for n in f.get("numbers") or []}
        for x in olds + mates:
            for n in x.get("numbers") or []:
                if x in olds and num_key(n) not in kept:   # 12-20: 지난 회차 숫자는 남긴 사실 줄에 든 것만 (마이크론 글 숫자 목록에 남의 4분기 예상치 100줄)
                    continue
                d = nums.get(num_key(n))
                if d is None:
                    nums[num_key(n)] = dict(n, outlets=sorted(set(n.get("outlets") or [])))
                    continue
                d["outlets"] = sorted(set(d["outlets"]) | set(n.get("outlets") or []))
                d["sources"] = max(d.get("sources", 0), n.get("sources", 0))
                d["agreed"] = bool(d.get("agreed") or n.get("agreed"))
        srcs = list({s.get("url") or id(s): s for x in olds + mates for s in x.get("sources") or []}.values())
        outlets = sorted({o for x in olds + mates for o in x.get("outlets") or []})
        n_src = max(x.get("sourceCount", 0) for x in olds + mates)
        numbers = list(nums.values())
        merged = dict(base, facts=facts, numbers=numbers, sources=srcs, outlets=outlets, outletCount=len(outlets),
                      sourceCount=n_src, single=n_src < 2, agreedNumbers=sum(1 for n in numbers if n.get("agreed")),
                      **({"history": hist} if hist else {}),
                      gathered={"events": len(mates), "past": len(olds), "facts": len(facts),
                                "before": len(base.get("facts") or [])})
        tally["gathered"] += 1
        tally["gatheredSplit"] += len(mates) > 1
        tally["gatheredPast"] += bool(olds)
        tally["history"] += bool(hist)
        tally["historyRows"] += len(hist)
        out.append(merged)
    return out


MIN_BODY = int(os.environ.get("MIN_BODY", "400"))   # 12-23 사용자: 긴 글만 기사(요약 상자 · 작은 제목), 짧은 글은 홈 한 줄 팝업 — 다 쓴 본문(작은 제목 빼고)이
                                                    # 이보다 짧으면 블로그 `posts` 에 넘기지 않는다(status '짧음'). 사실 줄은 그대로 `facts` 에 있다. 12-30 사용자: 300 → 400 (블로그 THIN_CHARS 400 과 맞춤)
EVENT_DETAIL = os.environ.get("EVENT_DETAIL", "1") == "1"   # 12-23: 확인 기준을 사실마다 → 사건마다. 두 곳 이상이 다룬 사건이면 한 곳만 전한
                                                             # 세부 사실 · 숫자(collect `detail`)도 글 재료로 쓴다. 0 이면 앞 기준(eligible 줄만)
MIN_FACTS = 3             # 86절 R131 (12-20 사용자: 사실 하나로 쓴 글은 읽기 피곤하다 · 오후: 한두 개면 홈 한 줄로, 3개부터 기사) — 서로 다른 사실 줄이 이만큼 있어야 글을 쓴다


COUNT_SAME_RATIO = 0.6


def _same_count(a, b):
    """R131 세기에서만 쓰는 느슨한 '같은 사실': 재료에서는 두 곳이 맞춘 줄로 따로 남지만(숫자 확인), 글에 쓸 말은 하나다.
    _same_fact 이거나, 같은 숫자 값을 함께 갖고 주체나 대상이 같거나, 문장이 많이 닮음. (12-22 라이트 시험: 줄 수로 세니
    '금감원 연체율 0.65%' 두 줄 · '원스토어 지분 100%' 세 줄이 사실 3개로 잡혀 한 문단짜리 글이 나왔다)"""
    if _same_fact(a, b):
        return True
    sa, sb = threads.norm(a.get("subject")), threads.norm(b.get("subject"))
    oa, ob = threads.norm(a.get("object")), threads.norm(b.get("object"))
    subj_diff = len(sa) >= 2 and len(sb) >= 2 and not (sa.startswith(sb) or sb.startswith(sa))
    wa, wb = threads.norm(a.get("what")), threads.norm(b.get("what"))
    if not subj_diff and SequenceMatcher(None, wa, wb).ratio() >= COUNT_SAME_RATIO:   # 대동 ≠ 제주대동 (같은 신청을 따로 한 두 회사)
        return True
    if not (_fact_vals(a) & _fact_vals(b)):
        return False
    return bool((len(sa) >= 2 and len(sb) >= 2 and (sa.startswith(sb) or sb.startswith(sa)))
                or (len(oa) >= 2 and len(ob) >= 2 and threads._obj_rel({oa}, {ob}) == "same"))


def fact_count(ev):
    """글에 쓸 서로 다른 사실 수 (materials 와 같은 거르기 뒤, 같은 사실을 달리 쓴 줄은 하나로 — _same_count)."""
    ok_values = {n["value"] for n in ev.get("numbers", []) if n.get("agreed")}
    seen, rows = [], []
    for f in ev.get("facts", []):
        w = number_style.fix((f.get("what") or "").strip())[0]
        if not w or PRIVATE_LIFE.search(w) or shell_fact(f, ok_values) or any(SequenceMatcher(None, w, x).ratio() > 0.8 for x in seen):
            continue
        seen.append(w)
        if not any(_same_count(f, g) for g in rows):
            rows.append(f)
    return len(rows)


def pick(events, recent, n, thread_posts=None, failed=False, tally=None, failed_posts=None):
    """⑤ 고르기 (70절 R99 · R100): 2곳 이상 사건 먼저, 그다음 1급 한 곳 사건(eligible 사실이 있는 것). 곳 수 많은 순.
    recent: [(참고 기사 주소 집합, thread)] 지난 DEDUP_HOURS 글 — 주소 절반 겹침 거르기는 thread 없는 글(첫 적용 전)과만,
    이번 사건에 thread 가 없으면 모든 글과. thread_posts: {thread: 지난 7일 글 재료} — 같은 thread 면 새 사실이 있을 때만 쓴다.
    failed: 이번 회차 thread 고르기 호출이 실패 → 1급 한 곳 사건은 쓰지 않는다(71절)."""
    thread_posts = thread_posts or {}
    tally = tally if tally is not None else Counter()
    out = []
    cands = (e for e in events if not e.get("single") or any(f.get("eligible") for f in e.get("facts", [])))
    for ev in sorted(cands, key=lambda e: (bool(e.get("single")), -e.get("sourceCount", 0), -e.get("agreedNumbers", 0),
                                           -len(e.get("facts", [])))):
        one = bool(ev.get("single"))
        if one and failed:
            tally["failedSkip"] += 1
            continue
        th = ev.get("thread")
        k = set(event_key(ev))
        if any(k and len(k & r) * 2 > len(k) for r, rth in recent if not (th and rth)):
            continue
        p, dropped = prep(ev)
        tally["subjectDropped"] += dropped
        if p is None:
            tally["noRows"] += 1
            continue
        if th and not thread_fits(th, p):              # 12-19: 묶기가 다른 회사 사실을 섞어 글 주체와 thread 종목이 다름 → 앞 글을 덮지 않게 새 글로
            p = dict(p, thread="", firstSeen="")
            th = ""
            tally["threadDropped"] += 1
        if th and th not in thread_posts and th in (failed_posts or {}) and not new_facts(p, failed_posts[th]):
            tally["failedBefore"] += 1                  # 12-20: 지난 회차에 검사 실패한 같은 재료 — 남은 글 회차가 되풀이하지 않게
            continue
        if fact_count(p) < MIN_FACTS:
            tally["oneFact"] += 1                       # 86절 R131: 모아도 사실 하나뿐 = 글 말고 블로그 '오늘의 Newfact' 한 줄 (facts 에는 그대로 있음)
            continue
        if th and th in thread_posts:
            if not new_facts(p, thread_posts[th]):
                tally["noNew"] += 1                     # 71절 R100 ② (나): 새 사실 없음 = 겹치는 글
                continue
            tally["continued"] += 1                     # (가): 새 글을 쓰고 같은 thread → 블로그가 앞 글 주소에 고쳐 씀
        tally["one"] += one
        out.append(p)
        if len(out) >= n:
            break
    return out


def to_blog(blog_db, doc_id, post, ev, today, now):
    """블로그가 읽는 저장소에 글 칸만 쓴다 (요청-알파스코프-뉴스-글-발행 7절 Q6). 참고 기사 · 언론사 · 재료 · eventKey는 넣지 않는다."""
    from google.cloud.firestore_v1.base_query import FieldFilter
    col = blog_db.collection("posts")
    base = post.get("slug") or f"news-{today:%Y%m%d}-{doc_id}"
    slug, k = base, 2
    while list(col.where(filter=FieldFilter("slug", "==", slug)).limit(1).stream()):
        slug, k = f"{base}-{k}", k + 1
    col.document(doc_id).set({
        "title": post["title"], "summary": post.get("summary", ""), "banner": post.get("banner") or {"titles": [], "keys": []},
        "body": post["body"], "date": today.strftime("%Y-%m-%d"), "createdAt": now,
        "cat": ev.get("cat"), "direction": ev.get("direction"), "stage": ev.get("stage"),
        "stocks": top_stocks(ev), "sector": top_sector(ev), "slug": slug, "version": BLOG_VERSION,
        "event": links.event_name(ev),                  # 28절 R36: facts · headlines의 event와 같은 이름
        **({"thread": ev["thread"]} if ev.get("thread") else {}),   # 69절 R97 · 71절: 같은 thread 면 블로그가 앞 글 주소에 고쳐 씀
        **({"market": "us"} if US else {}),             # 미국 글 (12-19): 한국 글에는 칸을 안 붙인다 — 없으면 kr
    })
    return slug


def link_facts(db, blog_db, facts_run, events, now):
    """28절 R37: 이번 실행 facts 문서의 사건마다 post(글 slug)를 다시 붙인다 — 방금 쓴 글까지. 붙인 사건 수."""
    from google.cloud.firestore_v1.base_query import FieldFilter
    got = links.assign(events, links.recent_posts(db, blog_db, now, coll=coll("posts")))
    n = 0
    for d in blog_db.collection("facts").where(filter=FieldFilter("run", "==", str(facts_run))).stream():
        evs = d.to_dict().get("events", [])
        new = [dict(e, post=got.get(e.get("event", ""), "")) for e in evs]
        n += sum(1 for e in new if e["post"])
        if new != evs:
            d.reference.update({"events": new})
    return n


def main():
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter

    db = firestore.Client(project=os.environ["GCP_PROJECT"])
    blog_db = (firestore.Client(project=os.environ["BLOG_PROJECT"], database=os.environ.get("BLOG_DATABASE") or "(default)")
               if os.environ.get("BLOG_PROJECT") else None)
    now = datetime.now(timezone.utc)
    run_id = os.environ.get("GITHUB_RUN_ID") or now.strftime("local-%Y%m%d%H%M%S")
    n = int(os.environ.get("WRITE_MAX") or 0) or 10 ** 6   # 12-19 사용자: 편수 상한 없음 — 고르기 기준을 넘는 새 사건은 다 쓴다 (손으로 돌릴 때만 WRITE_MAX)
    n_try = n
    t_write = time.monotonic()
    if not llm.key():
        log("GEMINI_API_KEY가 없어 글을 쓰지 않습니다")
        return
    if US:
        names.HIDE = False
        if not BLOG_US_POSTS:
            blog_db = None                                 # 블로그가 미국 글을 받을 준비 전: 수집기 posts_us 에만
    sets = list(db.collection(coll("eventsets")).order_by("createdAt", direction=firestore.Query.DESCENDING).limit(1).stream())
    if not sets:
        log("사건 목록이 없어 글을 쓰지 않습니다")
        return
    es = sets[0].to_dict()
    since = now - timedelta(hours=DEDUP_HOURS)
    recent, thread_posts, failed_posts, thread_mats = [], {}, {}, {}
    for d in db.collection(coll("posts")).where(filter=FieldFilter("createdAt", ">=", now - timedelta(days=threads.DAYS))).stream():
        p = d.to_dict()
        if p.get("createdAt") and p["createdAt"] >= since:
            recent.append((set(p.get("eventKey", [])), p.get("thread") or ""))
        if p.get("thread") and p.get("status") == "초안":
            thread_posts.setdefault(p["thread"], []).extend(p.get("material") or [])
            thread_mats.setdefault(p["thread"], []).append((p.get("material") or [], p.get("slug") or ""))
        elif p.get("thread") and p.get("createdAt") and p["createdAt"] >= since:    # 12-20: 검사 실패한 thread 도 새 사실이 없으면
            failed_posts.setdefault(p["thread"], []).extend(p.get("material") or [])   # 남은 글 회차가 다시 쓰지 않는다
    tally = Counter()
    events = es.get("events", [])
    past_events = []                                       # 86절 R127: 지난 7일 사건 목록의 같은 thread 사실도 글 재료로
    for d in (db.collection(coll("eventsets")).where(filter=FieldFilter("createdAt", ">=", now - timedelta(days=threads.DAYS)))
              .order_by("createdAt").select(["events"]).stream()):
        if d.id != sets[0].id:
            past_events += [e for e in d.to_dict().get("events") or [] if e.get("thread")]
    events = [mark_posted(e, thread_mats.get(e.get("thread"), [])) for e in gather_threads(events, past_events, tally)]
    chosen = pick(events, recent, n_try, thread_posts, bool(es.get("threadFailed")), tally, failed_posts)
    log(f"⑤ 고르기: 사건 {len(events)}개 중 독립 출처 두 곳 이상 {sum(1 for e in events if not e.get('single'))}개 · "
        f"1급 한 곳 {sum(1 for e in events if e.get('single') and any(f.get('eligible') for f in e.get('facts', [])))}개, "
        f"이미 쓴 사건 빼고 {len(chosen)}편 쓰기 (편수 상한 없음, 글쓰기 {WRITE_MINUTES}분이 지나면 새 글은 시작하지 않음)")
    ts = es.get("threadStats") or {}
    log(f"   70절 R101: 1급 한 곳 사건 글 {tally['one']}편 · 같은 회차 합친 사건 {ts.get('merged', 0)}개 · "
        f"지난 글과 같은 thread 로 쓰는 글 {tally['continued']}편 · 새 사실 없어 안 쓴 사건 {tally['noNew']}개 · "
        f"주체가 달라 뺀 사실 줄 {tally['subjectDropped']}개(줄이 안 남은 사건 {tally['noRows']}개)"
        + (f" · thread 호출 실패로 건너뛴 1급 한 곳 사건 {tally['failedSkip']}개" if tally["failedSkip"] else ""))
    log(f"   86절 R127 · R128: 줄기로 모은 사건 {tally['gathered']}개(이번 회차에서 갈린 것 {tally['gatheredSplit']} · "
        f"지난 회차 사실을 더한 것 {tally['gatheredPast']}, 이번 일에서 멀어 뺀 지난 줄 {tally['gatheredFar']}), "
        f"같은 사실이라 합친 줄 {tally['sameFactRows']}, 사건 {len(es.get('events', []))}개 → {len(events)}개 · "
        f"지난 흐름을 붙인 사건 {tally['history']}개({tally['historyRows']}줄) · R131 사실이 {MIN_FACTS}개 미만이라 안 쓴 사건 {tally['oneFact']}개")
    today = now.astimezone(KST)
    day = now.astimezone(NY) if US else today             # 글 속 날짜의 기준 (블로그 date 칸은 한국 날짜 그대로)
    stats = {"ok": 0, "short": 0, "failed": 0, "skipped": 0, "blog": 0}
    for i, ev in enumerate(chosen):
        if time.monotonic() - t_write > WRITE_MINUTES * 60:   # 작업 시간 제한(90분)에 끊기면 뒤 단계(블로그 사실 줄에 글 이어 붙이기)가 빠진다
            stats["late"] = len(chosen) - i
            log(f"⑥ 글쓰기 {WRITE_MINUTES}분이 지나 남은 {stats['late']}편은 쓰지 않음")
            break
        try:
            post, issues, tries, used, fact = write_one(ev, day)
        except llm.LLMError as e:
            stats["skipped"] += 1
            log(f"⑥ {i + 1}편: Gemini 실패로 건너뜀 ({e})")
            if "모든 모델 실패" in str(e) or "429" in str(e) or "503" in str(e) or "접속 실패" in str(e):
                break                                         # 두 모델 모두 한도면 남은 글은 그날 건너뛴다 (기획안 6절)
            continue
        short = not issues and body_len(post["body"]) < MIN_BODY   # 긴 글만 기사로 (사용자 12-20 · 12-23)
        if short:                                             # 사용자 12-23: 팝업으로 갈 짧은 글은 질문 작은 제목 · 요약 상자 없이 글만
            post = give_back(dict(post, body=re.sub(r"\n{3,}", "\n\n", no_heads(post["body"])).strip()))
            post = dict(post, summary="")
        status = "검사 실패" if issues else "짧음" if short else "초안"
        stats["failed" if issues else "short" if short else "ok"] += 1
        doc_id = f"{run_id}-{i + 1}"
        db.collection(coll("posts")).document(doc_id).set({
            "status": status, "title": post["title"] if post else "", "body": post["body"] if post else "",
            "slug": post.get("slug", "") if post else "", "factRemoved": fact["removed"], "factModel": fact["model"],
            "summary": post.get("summary", "") if post else "", "banner": post.get("banner", {}) if post else {},
            "summaryDropped": fact["summaryDropped"], "paraDropped": fact["paraDropped"], "version": BLOG_VERSION,
            "company": fact["company"], "companyNamed": fact["named"],
            "issues": issues, "tries": tries, "models": used,
            "eventTitle": ev["title"], "event": links.event_name(ev), "cat": ev.get("cat"), "direction": ev.get("direction"), "stage": ev.get("stage"),
            "sourceCount": ev.get("sourceCount"), "outlets": ev.get("outlets", []),
            "agreedNumbers": [n for n in ev.get("numbers", []) if n.get("agreed")],
            "sources": shown_sources(ev),
            "eventKey": event_key(ev), "edition": es.get("edition"), "run": str(run_id), "createdAt": now,
            "thread": ev.get("thread", ""), "firstSeen": ev.get("firstSeen", ""), "oneGrade": bool(ev.get("single")),
            "history": ev.get("history") or [],         # 86절 덧붙임: 지난 흐름 줄 (date · what · numbers · post=앞 글 slug)
            "material": material(ev),                   # 71절 R100 ②: 다음 글이 새 사실이 있는지 견줄 재료 꼴 (비공개)
            **({"market": "us"} if US else {}),
        })
        if not issues and not short and blog_db is not None:
            try:
                to_blog(blog_db, doc_id, post, ev, today, now)
                stats["blog"] += 1
            except Exception as e:                          # 블로그 저장소가 안 돼도 수집기 글은 남는다
                log(f"   블로그 저장소에 못 씀 ({type(e).__name__})")
        n_para = len(fact["paraDropped"])
        log(f"⑥ ⑦ {i + 1}편: {status}" + (f"(본문 {body_len(post['body'])}자 — 홈 한 줄로)" if short else "") + f" (시도 {tries}번, 걸린 것 {len(issues)}개, 사실 확인으로 지운 문장 {len(fact['removed'])}개"
            + (f" · 뺀 문단 {n_para}개" if n_para else "") + ")"
            + (f", 숫자 표기 {' · '.join(fact['numberStyle'])}" if fact["numberStyle"] else "")
            + (f", 회사 이름 넣음 {' · '.join(fact['named'])}" if fact["named"] else "")
            + ("" if fact["company"] else ", 사건의 회사 못 찾음"))
    if blog_db is not None:
        try:
            log(f"   블로그 사건별 사실에 글 이어 붙임: 사건 {link_facts(db, blog_db, sets[0].id, es.get('events', []), now)}개")
        except Exception as e:                              # 못 붙여도 글은 그대로 (블로그는 둘 다 싣는다)
            log(f"   블로그 사건별 사실에 글을 못 이어 붙임 ({type(e).__name__})")
    log(f"⑧ 저장: 초안 {stats['ok']}편, 짧아서 기사로 안 냄 {stats['short']}편, 검사 실패 {stats['failed']}편, 건너뜀 {stats['skipped']}편, "
        f"블로그 저장소 {stats['blog']}편" + ("" if blog_db is not None else "(BLOG_PROJECT 없음)") + " · "
        f"Gemini 호출 {llm.stats['calls']}번 {llm.stats['byModel']}" + (f", 오류 {llm.stats['errors']}" if llm.stats["errors"] else ""))
    try:                                                    # 12-20: 글쓰기 회차 기록 (하루 Gemini 한도 나눔을 실측으로 보려고)
        db.collection("write_runs").document(str(run_id)).set({
            "market": MARKET, "startedAt": now, "finishedAt": datetime.now(timezone.utc), "eventset": sets[0].id,
            "chosen": len(chosen), **stats, "tally": dict(tally), "minutes": round((time.monotonic() - t_write) / 60, 1),
            "llm": {k: llm.stats[k] for k in ("calls", "byModel", "errors", "tokensIn", "tokensOut")}})
    except Exception as e:
        log(f"   글쓰기 기록을 못 남김 ({type(e).__name__})")


if __name__ == "__main__":
    main()
