"""1단계 수집: 목록 → 고르기 → 받기 → 사실 뽑기 → 사건 묶기. 글은 아직 쓰지 않는다.

  ① 목록    켜 둔 언론사의 자체 사이트맵 · RSS에서 지난 실행 이후 새 기사(주소 · 제목 · 시각)
  ② 고르기  제목만 보고 시장 · 업종 · 기업 · 경제 정책 기사를 고르고 같은 사건끼리 이름을 맞춘다 (Gemini lite)
  ③ 받기    고른 기사 본문을 받는다 (실행당 MAX_FETCH건, 여러 곳이 다룬 사건 먼저). 본문은 메모리에서만
  ④ 사실    기사 몇 건씩 묶어 사실(누가 · 언제 · 무엇을 · 숫자 · 짧은 발언)을 뽑는다 (Gemini lite)
  ⑤ 사건    지난 36시간의 사실을 사건으로 묶고(같은 사실끼리도 묶음), 몇 곳이 썼는지 · 숫자가 두 곳 이상에서 맞는지 센다 (Gemini lite)

저장(Firestore, 비공개): articles · eventsets · runs · outlet_state · eventnames, outlets.feed, material_map(62절 재료 줄 답, 7일)
블로그 저장소(BLOG_PROJECT, 블로그가 읽기만): headlines — 고르기를 통과한 제목 묶음(본문 없음, 문서당 1,200건 · 제목마다 대상별 방향 dirs — 38절, 중립은 싣지 않음 · 재료 줄 map_* — 62절). 30일 지나면 지운다
  facts — 정기 · 가벼운 회차 ⑤의 사건별 사실(언론사 · 주소 · 제목 없음, 문서당 900KB, 15절 · 사건마다 재료 줄 map_* — 62절). 30일 지나면 지운다
시작은 Cloudflare Worker(trigger/)가 정시에 건다(44절): 정기 매일 07:00 · 17:30, 가벼운 평일 11:50 · 15:45 → 블로그 12:40 · 16:15 받기(46절)
가벼운 회차(LIGHT=1): ① 목록 · ② 고르기 · headlines, 그리고 31절 R39대로
  제목으로 이미 2곳 이상이 다룬 사건만 LIGHT_FETCH건 ③ 받기 · ④ 사실 · ⑤ 사건 → facts (글쓰기 없음).
  '이미 본 것'으로 남기지 않는다 (정기 회차 headlines · 사건 이름이 제목 전부를 보게 — 11절 Q12).
  대신 이미 사실을 뽑은 기사는 어느 회차도 본문을 다시 받지 않는다 (31절 R41, articles에 있는 기사)
공개 로그: 건수 · 글자 수 · 호출 수만. 언론사 이름 · 주소 · 제목 · 본문 · AI 입출력은 찍지 않는다.
"""
import functools
import hashlib
import html
import json
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher

import links as links_mod
import llm
import chains as chains_mod
import material_dir
import material_map
import threads
import names
import number_style
from names import famous_plain
import net
from common import clean_title, log, num_key

KST = timezone(timedelta(hours=9))
MAX_FETCH = int(os.environ.get("MAX_FETCH") or 50)     # 실행당 본문을 받을 기사 수 (하루 두 번 → 100건)
FRESH_HOURS = 36           # 이보다 오래된 목록 항목은 보지 않는다
EVENT_HOURS = 36           # 사건 묶기에 넣을 사실의 기간
SEEN_CAP = 5000            # 언론사마다 기억할 '이미 본 기사' 수
TITLE_CHUNK = 1500         # 고르기 한 번에 넣을 제목 수
PICK_EMPTY_MIN = 100       # 제목이 이만큼 넘는데 하나도 안 고르면 답이 잘못된 것으로 보고 다시 묻는다
PICK_EMPTY_RETRY = 1
PICK_MAX_OUT = 65536       # 38절: 남긴 제목마다 방향이 붙어 답이 길어져 여유로 올림 (12-04 저녁 ② 출력 32,960은 고르기 3번 + 합치기의 합, 답 하나는 1만 안팎)
DIRS = ("up", "down", "mixed", "neutral")
DIR_SIGN = {"+": "up", "-": "down", "~": "mixed", "−": "down", "±": "mixed"}   # 39절 R62 (− · ±는 모델이 잘못 쓴 꼴도 받음)
HEADLINES_PER_DOC = 1200   # headlines 문서 하나에 담을 제목 수 (Firestore 문서 1MB 한도 — 62절 재료 줄 칸으로 1,500건이면 800KB 남짓이라 줄임)
HEADLINES_DAYS = 30        # 이보다 오래된 headlines 문서는 지운다
FACTS_DOC_BYTES = 900_000  # facts 문서 하나 크기 (Firestore 1MB 한도에 여유를 둠)
CARRY_HOURS = 24           # 이 기간 실행들의 사건 이름을 이어 쓴다 (11절 Q13)
LIGHT = os.environ.get("LIGHT") == "1"
MAP_EMPTY = {"map_line": "", "map_who": "", "map_cand": [], "map_by": "AI 실패"}   # 62절: 줄을 못 붙인 것
# 58 · 59절 미국 모드: MARKET=us 회차는 market "us" 곳만 돌고, 사실 · 사건은 한국과 다른 컬렉션(_us)에 둔다
# (write.py 가 가장 최근 eventsets 를 읽어 한국 글을 쓰므로 섞이면 안 된다). 글쓰기 · headlines · 시장 전망은 하지 않는다.
MARKET = (os.environ.get("MARKET") or "kr").strip().lower()
US = MARKET == "us"
GRADE_RANK = {"primary": 3, "news": 2, "opinion": 1}     # 59절 덧붙임: news · primary 는 한 곳이어도, opinion 은 두 곳 이상
RELAY = "relay"                                           # 다른 매체 기사를 다시 싣는 곳(Yahoo 등): 원래 매체를 따른다
EXCL = re.compile(r"[\[【<〈(]\s*단독\s*[\]】>〉)]")          # 67절 K2: [단독] 기사의 사실은 1급이어도 한 곳으로는 안 씀
VIA = [("AP", 901, re.compile(r"\(AP\)|Associated Press")),              # R79: 다시 실은 통신사 기사는 그 통신사 한 출처로
       ("Reuters", 902, re.compile(r"\(Reuters\)|Thomson Reuters")),
       ("Bloomberg", 903, re.compile(r"\(Bloomberg\)|Bloomberg News"))]


# 다시 싣는 곳이 아닌 곳은 본문 머리 기사 출처 표시만 본다 — 'according to the Associated Press' 같은 인용은 자기 취재다
WIRE_DATELINE = [("AP", 901, re.compile(r"\(AP\)\s*[—–-]")), ("Reuters", 902, re.compile(r"\(Reuters\)\s*[—–-]")),
                 ("Bloomberg", 903, re.compile(r"\(Bloomberg\)\s*[—–-]"))]


def coll(name):
    return f"{name}_us" if US else name
OUTLOOK_EXTRA = 10         # 시장 전망 기사를 본문 받기에 따로 더 넣을 수 (MAX_FETCH와 따로, 25절 Q25)
LIGHT_FETCH = 20           # 가벼운 회차에 본문을 받을 기사 수 (2곳 이상 사건만, 31절 R39)
DONE_HOURS = 36            # 이 기간에 사실을 뽑은 기사는 본문을 다시 받지 않는다 (31절 R41)
PER_EVENT = 3              # 한 사건에서 본문을 받을 최대 언론사 수
FACTS_PER_ARTICLE = int(os.environ.get("FACTS_PER_ARTICLE", "20"))     # 12-23: 8 → 12 (본문 1건에서 사실 1줄만 뽑던 것 — 글 재료가 모자랐다)
FACT_TWICE = os.environ.get("FACT_TWICE", "1") == "1"        # 12-29: 첫 답을 보여 주고 '여기 없는 사실 더'를 한 번 더 묻는다 (묶음마다 AI 물음 1번)
FACT_REWRITE = os.environ.get("FACT_REWRITE", "1") == "1"    # 12-29: 기사 문장을 베낀 줄을 버리지 않고 고쳐 쓰게 한다 (12줄마다 1번)
REWRITE_N = 12
FACT_BATCH_N = 5           # 사실 뽑기 한 번에 넣을 기사 수
FACT_BATCH_CHARS = 40_000  # 사실 뽑기 한 번에 넣을 본문 글자 수 (기사를 자르지 않고 묶음을 나눈다)

CATEGORIES = ["RATES_FED", "INFLATION", "GROWTH_JOBS", "TARIFF_TRADE", "GEOPOLITICS", "OIL_ENERGY", "AI_CAPEX",
              "EARNINGS", "CORP_EVENT", "CREDIT_BANKS", "MARKET_STRUCTURE", "REGULATION", "FISCAL_POLITICS",
              "FX_GLOBAL", "CRYPTO", "REAL_ESTATE", "OTHER"]   # 유튜브 수집기 · 블로그와 같은 분류표 (데이터-설계.md)
# 정의는 alphascope-docs 이슈-분류-코드표.md를 국내 기사에 맞게 줄인 것. 코드만 주면 모델이 이름으로 짐작해 어긋난다 (11-19: 연구 성과 → EARNINGS)
CAT_DEFS = {
    "RATES_FED": "금리 · 중앙은행: 한국은행 · 연준 등 금리 결정, 통화정책, 국채 금리",
    "INFLATION": "물가: 소비자 · 생산자 물가, 임금, 기대 인플레",
    "GROWTH_JOBS": "경기 · 고용 · 소비: GDP, 고용 · 실업, 소매판매, 소비자심리",
    "TARIFF_TRADE": "관세 · 무역: 관세, 무역 협상, 수출입 실적, 공급망 재편 (수출 통제는 REGULATION)",
    "GEOPOLITICS": "지정학: 전쟁 · 휴전, 외교 · 안보, 제재, 재난",
    "OIL_ENERGY": "유가 · 에너지 · 원자재: 원유, 가스, 전력, 원전, 금 · 원자재",
    "AI_CAPEX": "AI 투자 · 반도체 수요: 데이터센터, GPU · HBM 수요, AI 설비투자, AI 사업 진출",
    "EARNINGS": "실적: 매출 · 영업이익 등 실적 발표, 가이던스, 컨센서스, 목표가. 실적 숫자가 핵심일 때만",
    "CORP_EVENT": "기업 사건: 인수합병, 상장 · 공모, 자사주, 분할, 배당, 증자 · 감자 · 사채, 경영진, 대형 계약, 신제품 · 신사업, 설비 투자, 노사",
    "REGULATION": "규제 · 산업정책: 법안, 금융당국 규제, 수출 통제, 보조금, 소송 · 판결, 인허가",
    "FISCAL_POLITICS": "재정 · 정치: 예산, 세제, 국가 부채, 선거 · 정권, 신용등급",
    "CREDIT_BANKS": "금융 시스템 · 신용: 은행 · 보험 · 카드사, 대출 · 부실, 신용 경색, 금융사고",
    "MARKET_STRUCTURE": "수급 · 시장 구조: 지수 등락 · 마감 시황, 외국인 · 기관 수급, 공매도, 지수 편입, 거래 제도",
    "FX_GLOBAL": "환율 · 해외 시장: 원 · 달러 환율, 외환 보유 · 대외 자산, 해외 증시 급변",
    "CRYPTO": "암호화폐: 비트코인, 거래소, 스테이블코인",
    "REAL_ESTATE": "부동산: 집값, 분양, 재건축, 주택 대출 금리, 리츠",
    "OTHER": "그 밖: 시장과 관련은 있으나 위 어디에도 안 맞는 것 (예: 기술 · 연구 성과)",
}
CAT_TEXT = "\n" + "\n".join(f"- {c}: {CAT_DEFS[c]}" for c in CATEGORIES)

PICK_PROMPT = """아래는 국내 언론사 기사 제목 목록입니다. 한 줄 형식: 번호|언론사번호|제목
주식 투자 블로그의 사건별 글 재료로 쓸 기사만 고르세요.

고르는 것: 국내 증시(코스피 · 코스닥)와 수급, 업종 · 산업 동향, 기업(실적 · 공시 · 투자 · 인수합병 · 신사업 · 소송),
경제 정책 · 규제 · 세제, 환율 · 금리 · 물가 · 경기지표, 해외 사건 중 국내 시장이나 기업에 영향이 드러나는 것,
증권사 · 운용사 · 은행의 시장 전망(지수 밴드 · 목표 · 환율 · 금리 전망 · 업종 비중 의견 — 종목 추천 나열이 아니면 고르세요).
빼는 것: 스포츠, 연예, 사건사고, 생활 · 건강, 시장 영향이 드러나지 않는 일반 정치, 인사 · 부고 · 동정, 행사 홍보,
사진 · 영상 안내, 칼럼 · 사설 · 기자수첩, 종목 추천 나열, 광고성 기사. 애매하면 빼세요.

고른 기사마다 event에 그 기사가 다루는 사건 이름을 붙이세요 (명사구 3 ~ 8단어, 회사 · 기관 이름이 있으면 넣기).
누구나 아는 인물(트럼프 · 이재명 · 시진핑 · 푸틴 · 젠슨 황 · 일론 머스크 · 베센트 등)은 이름만 쓰고 직위 · 직함을 붙이지 마세요(예: '트럼프 관세 예고').
다른 언론사가 같은 사건을 썼으면 반드시 똑같은 event 이름을 쓰세요.
cat은 다음 분류 코드 중 하나: {cats}

{dirs_rule}JSON만 답하세요: {{"keep":[{{"i":번호,"event":"사건 이름","cat":"코드"{dirs_json}}}]}}

목록:
{lines}
"""

PICK_PROMPT_US = """아래는 미국 언론사 기사 제목 목록입니다(영어). 한 줄 형식: 번호|언론사번호|제목
미국 주식 투자 블로그의 사건별 사실 재료로 쓸 기사만 고르세요.

고르는 것: 미국 증시(S&P 500 · 나스닥 · 다우)와 수급, 업종 · 산업 동향, 기업(실적 · 가이던스 · 투자 · 인수합병 · 신사업 · 소송 · 규제),
연준 · 금리 · 물가 · 고용 · 경기지표, 재정 · 관세 · 무역 · 규제 정책, 원자재 · 달러 · 국채 금리,
해외 사건 중 미국 시장이나 기업에 영향이 드러나는 것.
빼는 것: 스포츠, 연예, 사건사고, 생활 · 건강, 시장 영향이 드러나지 않는 일반 정치, 인사 · 부고, 행사 홍보,
사진 · 영상 안내, 칼럼 · 사설 · 의견 글, 종목 추천 · '사야 할 이유' 같은 글, 개인 재무 · 절세 · 은퇴 팁, 광고성 기사. 애매하면 빼세요.

고른 기사마다 event에 그 기사가 다루는 사건 이름을 한국어로 붙이세요 (명사구 3 ~ 8단어, 회사 · 기관 이름은 흔히 쓰는 한국어 표기: 엔비디아 · 연준 · 애플).
누구나 아는 인물(트럼프 · 파월 · 젠슨 황 · 일론 머스크 · 베센트 등)은 이름만 쓰고 직위 · 직함을 붙이지 마세요.
다른 언론사가 같은 사건을 썼으면 반드시 똑같은 event 이름을 쓰세요.
cat은 다음 분류 코드 중 하나: {cats}

{dirs_rule}JSON만 답하세요: {{"keep":[{{"i":번호,"event":"사건 이름","cat":"코드"{dirs_json}}}]}}

목록:
{lines}
"""

# 미국 회차 ④ 사실 뽑기 앞에 붙이는 말 (58절 R76 · R80). 중괄호를 쓰지 않는다(FACTS_PROMPT.format 뒤에 붙임)
US_FACTS_NOTE = """[미국 기사] 기사는 영어입니다. 사실은 한국어로 씁니다.
- what · who · sector · quote.title · quote.venue는 한국어로 쓰세요. 회사 · 기관 · 인물 이름은 흔히 쓰는 한국어 표기(엔비디아 · 연준 · 노동부 · 파월).
- quote.text만 기사 영어 원문 글자 그대로 옮깁니다. quote.speaker는 한국어 표기 이름.
- numbers.value는 기사에 적힌 숫자 글자 그대로 씁니다. 예: "$1.2 billion" → value "1.2", unit "billion USD" / "3.7%" → "3.7", "%" / "25 basis points" → "25", "bp".
  계산 · 환산하지 마세요. what 문장 안에서만 한국어 단위로 바꿔 씁니다(1.2 billion 달러 → 12억 달러).
- stocks.code에는 미국 종목 티커(예: NVDA)를 넣으세요.
- 아래 규칙 중 '한국 사람 이름' 규칙은 미국 기사에는 쓰지 않습니다. 사람은 '소속 이름 직함'으로 씁니다(누구나 아는 인물은 아래 규칙대로 이름 + 직함).
- outlooks는 언제나 빈 배열로 두세요.

"""

# 38 · 39절 대상별 방향 (R61 중립은 적지 않고 R62 짧은 꼴 — 출력을 줄여 고르기 답이 잘리지 않게)
DIRS_RULE = """고른 기사마다 d에 대상별 방향을 짧은 꼴로 다세요. 꼴: "대상+,대상-,대상~" — 대상 사이는 쉼표, 대상 이름 끝 한 글자가 방향
(+ 오를 이유 · - 내릴 이유 · ~ 두 쪽 이유가 같이). 대상 이름 안의 띄어쓰기는 그대로 둡니다(반도체 업계-).
중립(이유가 드러나지 않음)은 적지 않습니다. 적을 대상이 없으면 d를 뺍니다.
① 판정 대상마다 따로 단다. 대상 = 제목에 나온 회사마다 하나(회사 이름 그대로). 회사가 없으면 제목이 가리키는 업종 하나, 업종도 없으면 '시장' 하나.
② + = 그 대상의 주가가 오를 이유가 제목에 드러남 / - = 내릴 이유가 드러남 / ~ = 같은 대상에 두 쪽 이유가 같이 드러남 / 이유가 드러나지 않으면 적지 않음.
③ 이유 없이 주가 움직임만 적은 것(강세 · 급등 · 약세 · 보합 · 시가총액 몇 조 돌파)은 적지 않는다. 수급(외국인 · 기관 순매수 · 순매도)은 이유로 본다.
④ 주가 쪽이 드러나지 않는 회사 소식(인사 · 조직 개편 · 수상 · 순위 발표)은 적지 않는다.
⑤ 제목에 없는 연결을 만들지 않는다. 제목이 말하지 않은 업종 · 회사로 방향을 넓히지 않는다.
⑥ 한 제목에 회사가 여럿이고 쪽이 다르면 회사마다 다르게 단다.
보기: 'TSMC, 美에 132조 추가 투자…삼성 '긴장' SK하이닉스 '기대'' → "삼성전자-,SK하이닉스+"
      'SK하이닉스, 뉴욕 공장 철회설에 "확정된 바 없어"…ADR 5%대 급락' → "SK하이닉스-"
      '코스피 2%대 상승… SK하이닉스 시총 1000조 탈환' → d 없음 (적지 않음)
      'SKC, 자회사 ISC 신임 대표에 이상락 SK하이닉스 부사장 선임' → d 없음 (적지 않음)
      '젠슨 황 '中 우회 반출' 인정에 반도체 업계 긴장' → "반도체-"

"""
DIRS_JSON = ',"d":"대상+,대상-"'

MERGE_PROMPT = """아래는 여러 언론사 기사 제목에 붙인 사건 이름 목록입니다. 한 줄 형식: 번호|사건 이름|예시 제목
제목을 나눠서 따로 이름을 붙였기 때문에, 같은 소식에 다른 이름이 붙어 있을 수 있습니다.
같은 소식을 가리키는 번호끼리 묶으세요. 같은 소식이란:
- 같은 회사 · 인물 · 기관의 같은 일(같은 발표 · 같은 정책 · 같은 지표 발표 · 같은 날 같은 시장 마감)
- 그 일에 대한 직접 반응(주가 · 시장 · 업계 · 정치권 반응)과 후속 소식(조사 · 해명 · 영향 분석)
  예: "A사 대표 복귀" · "A사 대표 복귀에 주가 급등" · "A사 대표 복귀로 업종 투자심리 회복" · "A사 대표 복귀에 의회 조사 착수"는 한 묶음입니다.
묶지 않는 것: 주제만 비슷한 다른 회사 · 다른 발표, 같은 회사라도 서로 관계없는 다른 일(예: 실적 발표와 별개의 소송),
다른 날 나온 같은 정기 지표(날마다 다른 사건).
두 개 이상 묶이는 것만 답하세요. 묶음마다 소식 전체를 가장 잘 나타내는 이름의 번호를 맨 앞에 두세요.
줄 끝에 (앞 실행)이 붙은 이름은 앞선 실행에서 이미 쓴 사건 이름입니다. 같은 사건이면 그 줄과 함께 묶으세요.

JSON만 답하세요: {{"groups":[[번호,번호]]}}

목록:
{lines}
"""

FACTS_PROMPT = """아래 기사들에서 사실만 뽑으세요. 결과는 내부 재료이며, 기사 문장을 옮기면 안 됩니다.

뽑는 것: 누가 · 언제 · 무엇을 했나, 숫자(발표치 · 예상치 · 금액 · 비율 · 날짜), 누가 말했는지 분명한 직접 인용 발언(한두 문장),
그 사실의 원문 출처(공시 · 보도자료 · 정부 발표 · 통계)가 무엇인지.
뽑지 않는 것: 기자의 해석 · 전망 · 평가 · 비유, 증권사 연구원 · 전문가의 견해(짧은 발언 하나만 quote로 가능),
사진 · 그래프 · 표 설명, 기사에 없는 내용.

규칙:
- what은 사실 하나를 당신의 말로 새로 쓴 한 문장(60자 안팎). 기사 문장 · 제목을 그대로 쓰거나 어순만 바꾸지 마세요.
- what · who에 회사 · 기관은 언제나 이름을 씁니다. 기사가 뒤에서 '회사는' · '이 회사' · '동사' · '당사' · 'the company'로 받아도
  기사 제목 · 첫 문단 · 사진 설명에 나온 그 회사 이름으로 바꿔 쓰세요.
- "검토 중 · 추진 · 논의" 같은 아직 정해지지 않은 사실도 넣고 stage를 discussing으로 적으세요.
- direction은 그 사실이 관련 종목 · 업종 · 자산 가격에 주는 방향(기사에 드러난 대로) up / down / neutral. 모르면 neutral.
- 매수 · 매도를 권하는 말을 만들지 마세요.
- quote.text는 기사에서 따옴표로 직접 인용한 말만, 따옴표 안 글자 그대로 옮기세요(이것만은 기사 글자 그대로). 다듬거나 간접 인용을 직접 인용으로 바꾸지 마세요.
  speaker는 기사에 적힌 이름(이름이 없으면 "업계 관계자"처럼 기사 표현 그대로), title은 직함, venue는 말한 자리(기자간담회 · 국회 · 실적 발표 · 인터뷰 등, 모르면 빈 값).
- what · who에 한국 사람 이름은 대통령 · 국무총리 · 장관 · 국회의장 · 여야 당대표 · 한국은행 총재 · 금융위원장 · 금융감독원장 ·
  공정거래위원장 · 국세청장 · 그룹 회장만 씁니다. 그 밖의 사람은 이름 없이 '현대모비스 기획팀 부장'처럼 소속 · 직함으로 씁니다.
  외국 사람은 '엔비디아 젠슨 황 CEO'처럼 소속 · 이름 · 직함을 함께 씁니다. (quote.speaker와 people에는 이름을 그대로 적으세요.)
  단, 누구나 아는 인물(국가 정상 · 세계적 기업 창업자 · CEO: 트럼프 · 이재명 · 시진핑 · 푸틴 · 김정은 · 젠슨 황 · 일론 머스크 · 베센트 등)은
  what · who에 '이름 + 직함'으로 쓰고 직함 앞의 나라 · 회사 이름은 붙이지 않습니다. quote.speaker는 이름만, quote.title은 직함만.
  예: '트럼프 대통령이' · '젠슨 황 CEO가' (O) / '도널드 트럼프 미국 대통령이' · '젠슨 황 엔비디아 CEO가' (X).
  자리 자체가 소식이면(취임 · 사임 · 복귀) 직함을 그대로 두고, 지금 자리가 아니면 '트럼프 전 대통령'처럼 씁니다.
- people은 그 사실에 관련된, 기사에 이름이 적힌 사람 전부입니다(what에 이름을 쓰지 않았어도 넣으세요). name은 기사에 적힌 이름 그대로(성만 있으면 빈 값으로 넣지 말고 빼세요),
  org는 소속 회사 · 기관, title은 직함, foreign은 외국 사람이면 true. 사람이 없으면 빈 배열.
- 숫자는 기사에 적힌 값 그대로(단위 포함). 계산하거나 반올림하지 마세요.
- subject는 그 사실의 주체인 회사 · 기관 이름 하나(사람이면 소속 회사 · 기관), object는 그 사실이 다루는 대상을 짧은 명사 하나로
  (제품 · 사업 · 계약 상대 · 사업장 · 사고 대상 · 정책 이름 등, 예: '휴머노이드 로봇' · '온산제련소' · '이그니오 인수'). 없으면 빈 값.
- what · who {count_rule}
- when은 기사에 적힌 만큼만 씁니다. 연월만 있으면 YYYY-MM, 연도만 있으면 YYYY. 없는 월 · 일을 01로 채우지 마세요.
  '2020년 12월부터 2023년 3월까지'처럼 기간에 걸친 일이면 when은 비우고 기간을 what에 그대로 적습니다(끝난 달만 when에 쓰지 마세요).
- 숫자가 알맹이인 사실은 what에 숫자를 넣으세요. "자산총계 · 실적이 공개되었다"처럼 무엇이 나왔다는 말만 있는 문장은 쓰지 마세요.
- 기사 하나에서 본문에 있는 사실을 빠짐없이 뽑습니다(보통 3 ~ 8개, 많으면 12개). 첫 문단의 한 가지만 뽑고 멈추지 마세요.
  독자가 물을 것마다 본문에 답이 있으면 사실 하나로 씁니다: 얼마(금액 · 수량 · 비율) · 누구와(상대 · 대상) · 언제(일정 · 기한 · 다음 절차) ·
  어디서 · 어떤 조건(방식 · 기간 · 범위) · 왜(회사 · 기관이 밝힌 이유 · 목적) · 앞서 있던 일(지난 발표 · 지난 실적 · 경위).
  한 문장에 여러 사실을 몰아 쓰지 말고 사실마다 한 문장으로 나눕니다. 본문에 없으면 만들지 않습니다.
  사실이 없는 기사(칼럼 · 목록 기사 등)는 facts를 빈 배열로.
- cat은 다음 분류 코드 중 하나: {cats}

outlooks — 사실과 따로, 투자회사가 낸 시장 전망 숫자 · 결론만 기사마다 뽑습니다(없으면 빈 배열):
- 대상(target): 코스피 · 코스닥 · 원달러 · 기준금리 · 국고채3년 · 국고채10년 · 미국10년물 · 연준금리 중 하나, 또는 업종 비중이면 업종 이름.
  지수는 연간 범위(밴드) · 연말 목표 · 다음 달 범위. 종목 목표가는 넣지 않습니다.
- firm은 전망한 곳 이름(증권사 · 운용사 · 은행 · 해외 투자은행 · 리서치 회사). 사람 이름은 넣지 않습니다.
  kind: 회사면 firm, 정부 · 한국은행 · 국제기구면 official, "전문가 n%가 ~" 같은 설문이면 survey.
- 값이 하나면 value, 범위면 low · high. 기사에 적힌 숫자 그대로(쉼표는 있어도 됨, 계산 · 환산하지 않음). unit은 pt · 원 · % · 회 중 하나.
- stance는 업종 비중만: 확대 · 중립 · 축소(최선호 · 탑픽은 확대).
- horizon은 전망 기한이 끝나는 달 YYYY-MM(기사 게시일 기준: 내년 연간이면 다음 해 -12, 다음 달 범위면 그 달), period는 year · half · quarter · month.
- revised: 앞 전망을 올렸으면 up, 내렸으면 down, 아니면 빈 값. scenario: 강세 · 기본 · 약세처럼 나뉘어 있으면 그 이름, 아니면 빈 값.
- 기사에 없는 칸은 비웁니다. 지어내지 마세요.

JSON만 답하세요:
{{"articles":[{{"id":"기사 id","outlooks":[{{"firm":"","kind":"firm|official|survey","target":"","value":"","low":"","high":"",
"unit":"","stance":"","horizon":"YYYY-MM","period":"year|half|quarter|month","revised":"","scenario":""}}],"facts":[{{"what":"","who":"","subject":"","object":"","when":"YYYY-MM-DD · YYYY-MM · YYYY 또는 빈 값",
"numbers":[{{"name":"","value":"","unit":"","kind":"발표|예상|기타"}}],
"quote":{{"speaker":"","title":"","venue":"","text":""}} 또는 null,
"people":[{{"name":"","org":"","title":"","foreign":false}}],
"stocks":[{{"name":"","code":"6자리 종목코드 또는 빈 값"}}],
"sector":"","cat":"코드","direction":"up|down|neutral","stage":"confirmed|discussing",
"origin":"공시|보도자료|정부 발표|통계|없음"}}]}}]}}

기사들:
{articles}
"""

EVENTS_PROMPT = """아래는 여러 언론사 기사에서 뽑은 사실 목록입니다. 한 줄 형식: 사실id|언론사번호|분류|내용
같은 사건을 다룬 사실끼리 묶으세요. 같은 회사의 같은 발표 · 같은 정책 · 같은 지표 발표면 같은 사건입니다.
주제가 비슷해도 다른 회사 · 다른 발표면 다른 사건입니다.
모든 사실id는 정확히 한 사건에 들어가야 합니다 (사실 하나뿐인 사건도 됩니다).
한 사건 안에서는 같은 사실(다른 기사가 같은 내용 · 같은 숫자를 전한 것)끼리 한 묶음으로 넣으세요.
facts는 묶음의 목록입니다. 예: [["사실id","사실id"],["사실id"]]. 내용이 조금이라도 다르면 다른 묶음입니다.
사건마다 title을 새로 쓴 한 문장(40자 안팎)으로, cat을 아래 분류 코드 중 하나로 붙이세요. 분류: {cats}
사건마다 scheduled와 surprise도 붙이세요.
- scheduled: 미리 일정이 잡혀 있던 발표 · 결정 · 보고면 true(실적 발표 · 금통위 · FOMC · CPI · 고용 · 수출입 통계 등). 예고 없이 생긴 일이면 false.
- surprise: scheduled가 true일 때만, 시장 예상 대비 결과. -2 훨씬 나쁨 · -1 나쁨 · 0 예상과 같음 · +1 좋음 · +2 훨씬 좋음.
  사실 목록에 예상치([예상] 표시 숫자 · 컨센서스 · 전망치)가 없거나 scheduled가 false면 0. 예상치를 지어내지 마세요.
  예: 영업이익 1조 2천억 원, 시장 전망 9천억 원 → +2.

JSON만 답하세요: {{"events":[{{"title":"","cat":"코드","scheduled":false,"surprise":0,"facts":[["사실id"]]}}]}}

사실 목록:
{lines}
"""


def aid(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def norm_label(s):
    return re.sub(r"[\s·,.'\"“”‘’]+", "", (s or "").lower())


# ---------- ① 목록 ----------

def list_new(outlets, states, now, stats):
    """새 기사 후보 [{id, no, url, title, ts}]와 언론사별 새로 본 id.
    outlets 문서의 선택 칸: feeds(사람이 적은 목록 주소), freshHours(목록 시각이 하루 단위처럼 늦은 곳),
    titleFromPage(제목 없는 목록만 있는 곳: 가장 새 기사 N건의 페이지 제목을 받는다)."""
    cands, new_ids, feeds = [], {}, {}
    for o in outlets:
        notes = []
        key = f"{o['no']:02d}"
        fresh_after = (now - timedelta(hours=o.get("freshHours") or FRESH_HOURS)).timestamp()
        seen = set(states.get(o["no"], {}).get("seen", []))
        title_n = int(o.get("titleFromPage") or 0)
        try:
            feed, items = net.discover(o["host"], notes, override=o.get("feeds"), cached=o.get("feed"), need_title=True,
                                       fresh_after=fresh_after, allow_untitled=title_n > 0)
            if feed and title_n and items and not any(ti for _, _, ti in items):
                items = _titles_from_pages(items, seen, fresh_after, title_n, notes)
        except net.Blocked:
            stats["blockedList"].append(o["no"])
            stats["listNotes"][key] = notes
            continue
        except Exception as e:        # 한 곳의 오류로 전체를 멈추지 않는다
            stats["errorList"][key] = type(e).__name__
            stats["listNotes"][key] = notes
            continue
        if not feed:
            stats["noFeed"].append(o["no"])
            stats["listNotes"][key] = notes
            continue
        if feed != o.get("feed"):
            feeds[o["no"]] = feed
        got = 0
        for t, url, title in items:
            i = aid(url)
            if i in seen or (t and t < fresh_after) or not title:
                continue
            cands.append({"id": i, "no": o["no"], "url": url, "title": clean_title(title)[:200], "ts": t})
            new_ids.setdefault(o["no"], []).append(i)
            got += 1
        stats["listed"][key] = got
        if not got:
            stats["listNotes"][key] = notes
    return cands, new_ids, feeds


def _titles_from_pages(items, seen, fresh_after, n, notes):
    """제목 없는 목록: 아직 안 본 새 기사 중 가장 새 n건만 페이지에서 제목을 받는다 (같은 사이트 간격은 net이 지킨다)."""
    todo = [(t, u) for t, u, _ in items if aid(u) not in seen and not (t and t < fresh_after)][:n]
    out = []
    for t, u in todo:
        title = net.page_title(u)       # Blocked는 부르는 쪽으로
        if title:
            out.append((t, u, title))
    notes.append(f"페이지 제목 {len(out)}/{len(todo)}")
    return out


# ---------- ② 고르기 ----------

def _dirs(raw):
    """39절 짧은 꼴 "삼성전자-,SK하이닉스+,반도체 업계~" → [{"who", "dir"}] (R63 — 중립은 없음, 없는 대상은 중립).
    끝 글자가 + - ~ 가 아니거나 이름이 비면 그 대상을 뺀다. 통째로 없거나 깨지면 빈 목록 (고르기는 그대로)."""
    if isinstance(raw, list):                        # 긴 꼴로 답해도 받는다 (neutral은 버림)
        raw = ",".join(f"{d.get('who')}{ {'up': '+', 'down': '-', 'mixed': '~'}.get(d.get('dir'), '') }"
                       for d in raw if isinstance(d, dict) and d.get("who"))
    out = []
    for part in (raw if isinstance(raw, str) else "").split(","):
        part = part.strip()
        if len(part) < 2 or part[-1] not in DIR_SIGN:
            continue
        who = names.famous_plain(part[:-1].strip(" ·"))[:40]
        if who and all(x["who"] != who for x in out):
            out.append({"who": who, "dir": DIR_SIGN[part[-1]]})
    return out[:6]


def _pick_rows(chunk, out):
    """고르기 답 → 후보 목록. {"keep":[...]}가 아니라 줄 목록만 와도 받는다."""
    rows = out.get("keep", []) if isinstance(out, dict) else out if isinstance(out, list) else []
    kept = []
    for row in rows if isinstance(rows, list) else []:
        try:
            c = chunk[int(row["i"])]
        except (KeyError, ValueError, TypeError, IndexError):
            continue
        kept.append(dict(c, event=names.famous_plain(str(row.get("event") or c["title"])[:80]),   # 36절 R53
                         cat=row.get("cat") if row.get("cat") in CATEGORIES else "OTHER", dirs=_dirs(row.get("d", row.get("dirs")))))
    return kept


WORD = re.compile(r"[가-힣A-Za-z0-9]{2,}")
PLAIN_WORDS = {w[:2] for w in "국내 해외 시장 주가 증시 기업 정부 내년 올해 업계 관련 투자 사업 글로벌 미국 중국 한국 일본 실적 전망 확대 추진 "
                             "강화 최대 최고 사상 상승 하락 급등 급락 기대 우려 첫 신규 이번 오늘 지난".split()}


def _words(s):
    return {w[:2] for w in WORD.findall(s or "")} - PLAIN_WORDS


def event_fits(title, event):
    """62절 R88: 제목과 사건 이름이 앞 두 글자가 같은 낱말을 하나라도 나누면 맞는 짝으로 본다.
    12-10 · 12-11 headlines 2,490건 중 187건이 하나도 안 겹쳤다(이삭토스트 기사 → '한화오션 LNG선 수주' 등)."""
    return bool(_words(title) & _words(event))


def subject_fits(text, name):
    """12-18: 이름 맨 앞 낱말(주체 — 회사 · 기관)이 글에 있는가(그 낱말 두 글자 묶음의 절반 이상). event_fits 는 낱말 하나만
    겹쳐도 맞다고 봐서, 'HK이노엔 케이캡 계약' 기사가 '삼성바이오로직스 … 계약' 이름으로 합쳐졌다('계약'이 겹침).
    제목은 줄임말(한은 · 美 · LGD)이 많아 제목만으로는 쓰지 않고, 사실 문장(이름을 다 씀)이나 두 이름을 견줄 때 쓴다."""
    m = re.match(r"[^\s,·]+", (name or "").strip())
    subj = re.sub(r"[^0-9A-Za-z가-힣]", "", m.group(0)) if m else ""
    if len(subj) < 2:
        return True
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", text or "")
    bg = {subj[i:i + 2] for i in range(len(subj) - 1)}
    return sum(b in t for b in bg) * 2 >= len(bg)


RECHECK_CHUNK = 200


def recheck_events(kept, stats):
    """62절 R88: 고르기는 제목 1,500줄을 한 번에 넣어, 답의 번호가 이웃 줄과 어긋나는 일이 있다(그 기사 대신 옆 기사를 남기고
    옆 기사의 사건 이름을 붙임). 제목과 사건 이름이 하나도 안 겹치는 기사만 짧은 목록으로 다시 고른다 —
    다시 고르기에서 남지 않으면 뺀다(처음에 번호가 어긋나 잘못 남은 기사). 미국 회차는 영어 제목 · 한국어 이름이라 하지 않는다."""
    if US:
        return kept
    bad = [k for k, c in enumerate(kept) if not event_fits(c["title"], c["event"])]
    stats["eventMismatch"] = len(bad)
    if not bad:
        return kept
    redo, dropped = {}, set()
    for s in range(0, len(bad), RECHECK_CHUNK):
        part = bad[s:s + RECHECK_CHUNK]
        chunk = [kept[k] for k in part]
        lines = "\n".join(f"{j}|{c['no']:02d}|{c['title']}" for j, c in enumerate(chunk))
        prompt = PICK_PROMPT.format(cats=CAT_TEXT, lines=lines, dirs_rule=DIRS_RULE, dirs_json=DIRS_JSON)
        try:
            got = _pick_rows(chunk, llm.generate_json(prompt, max_out=PICK_MAX_OUT))
        except llm.LLMError:
            stats["eventRecheckFailed"] = stats.get("eventRecheckFailed", 0) + 1
            continue                                        # 못 물으면 처음 답 그대로
        by_id = {c["id"]: c for c in got}
        for k in part:
            if kept[k]["id"] in by_id:
                redo[k] = by_id[kept[k]["id"]]
            else:
                dropped.add(k)
    stats["eventRechecked"] = len(redo)
    stats["eventRecheckDropped"] = len(dropped)
    stats["eventStillMismatch"] = sum(1 for c in redo.values() if not event_fits(c["title"], c["event"]))
    return [redo.get(k, c) for k, c in enumerate(kept) if k not in dropped]


def pick(cands, stats):
    """고른 후보에 event · cat을 붙여 돌려준다.
    11-25 07:00: 제목 1,238건에 형식만 맞고 고른 게 없는 답이 와서 오류 없이 0건으로 지나갔다.
    제목이 PICK_EMPTY_MIN건 이상인데 0건이면 PICK_EMPTY_RETRY번 다시 묻고, 그래도 0건이면 경고를 남긴다."""
    kept = []
    for s in range(0, len(cands), TITLE_CHUNK):
        chunk = cands[s:s + TITLE_CHUNK]
        lines = "\n".join(f"{k}|{c['no']:02d}|{c['title']}" for k, c in enumerate(chunk))
        tmpl = PICK_PROMPT_US if US else PICK_PROMPT     # 미국 회차는 headlines 를 쓰지 않아 방향(d)을 묻지 않는다
        prompt = tmpl.format(cats=CAT_TEXT, lines=lines, dirs_rule="" if US else DIRS_RULE, dirs_json="" if US else DIRS_JSON)
        try:
            got = _pick_rows(chunk, llm.generate_json(prompt, max_out=PICK_MAX_OUT))
        except llm.LLMError as e:                      # 38절 개선안 ③: dirs 때문에 고르기가 실패하지 않게 — dirs 없이 한 번 더
            log(f"   대상별 방향 빠짐(답 깨짐: {e}) → 방향 없이 다시 묻습니다")
            stats["pickNoDirs"] = stats.get("pickNoDirs", 0) + 1
            prompt = tmpl.format(cats=CAT_TEXT, lines=lines, dirs_rule="", dirs_json="")
            got = _pick_rows(chunk, llm.generate_json(prompt, max_out=PICK_MAX_OUT))
        for _ in range(PICK_EMPTY_RETRY):
            if got or len(chunk) < PICK_EMPTY_MIN:
                break
            stats["pickRetried"] = stats.get("pickRetried", 0) + 1
            if '"d":' in prompt:                       # 39절 R64: 빈 답(PICK_EMPTY)도 방향 없는 예전 프롬프트로 다시 묻는다
                log(f"   대상별 방향 빠짐(답 비어 있음) → 방향 없이 다시 묻습니다")
                stats["pickNoDirs"] = stats.get("pickNoDirs", 0) + 1
                prompt = tmpl.format(cats=CAT_TEXT, lines=lines, dirs_rule="", dirs_json="")
            got = _pick_rows(chunk, llm.generate_json(prompt, max_out=PICK_MAX_OUT))
        if not got and len(chunk) >= PICK_EMPTY_MIN:
            stats["pickEmpty"] = stats.get("pickEmpty", 0) + 1
            log(f"   경고: 고르기 답이 비었습니다 (제목 {len(chunk):,}건, 다시 물은 뒤에도 0건)")
        kept += got
    kept = recheck_events(kept, stats)
    stats["kept"] = len(kept)
    stats["dirsTitles"] = sum(1 for c in kept if c.get("dirs"))              # 38절 Q35 확인용
    stats["dirsCount"] = dict(Counter(d["dir"] for c in kept for d in c.get("dirs", [])))
    return kept


def event_sizes(kept, stats):
    """사건마다 제목 수 (21절 R26 확인용): 제목 1개짜리 사건 비율 · 가장 큰 사건.
    11-25 15:30 가벼운 회차에서 이름 632개가 90개로 줄어 지나치게 합쳐졌는지 로그로 보려고 남긴다."""
    sizes = {}
    for c in kept:
        k = norm_label(c["event"])
        if k not in sizes:
            sizes[k] = [c["event"], 0]
        sizes[k][1] += 1
    if not sizes:
        return ""
    single = sum(1 for _, n in sizes.values() if n == 1)
    top = sorted(sizes.values(), key=lambda x: -x[1])[:3]
    stats["eventSingle"], stats["eventCount"] = single, len(sizes)
    stats["eventTop"] = [{"event": e, "titles": n} for e, n in top]
    return (f"   사건 크기: 사건 {len(sizes)}개 중 제목 1개짜리 {single}개({single / len(sizes):.0%}), "
            f"큰 사건 " + " · ".join(f"{e[:30]}({n})" for e, n in top))


def merge_events(kept, stats, prev=None):
    """고르기는 제목을 TITLE_CHUNK개씩 나눠 이름을 붙이므로 같은 사건에 다른 이름이 붙는다 (11-19: 두 곳 이상 사건 0개).
    이름 목록을 한 번 더 보여 주고 같은 사건 이름을 하나로 합친다. 실패해도 고르기는 그대로 간다.
    prev: 지난 실행들의 [(사건 이름, 예시 제목)]. 같은 사건이면 앞 실행 이름을 그대로 쓴다 (블로그가 실행 사이를 잇게, 11-22)."""
    names = {}
    for c in kept:
        names.setdefault(norm_label(c["event"]), (c["event"], c["title"]))
    stats["eventNames"] = len(names)
    old = set()
    for name, title in prev or []:
        k = norm_label(name)
        if k and k not in names:
            names[k] = (name, title)
            old.add(k)
    keys = [k for k in names if k not in old] + [k for k in names if k in old]   # 이번 이름 먼저 (나눠 넣어도 함께 보이게)
    if len(keys) < 2:
        return kept
    remap = {}
    for s in range(0, len(keys), TITLE_CHUNK):
        part = keys[s:s + TITLE_CHUNK]
        lines = "\n".join(f"{k}|{names[key][0]}|{names[key][1][:60]}" + (" (앞 실행)" if key in old else "")
                          for k, key in enumerate(part))
        try:
            out = llm.generate_json(MERGE_PROMPT.format(lines=lines), max_out=16384)
        except llm.LLMError:
            stats["mergeFailed"] = True
            continue
        groups = llm.json_rows(out, "groups")
        if groups is None:                              # 받을 수 없는 꼴 — 실패로 센다
            stats["mergeFailed"] = True
            continue
        for g in groups:
            try:
                idx = list(dict.fromkeys(int(i) for i in g if 0 <= int(i) < len(part)))   # 모델 순서 (맨 앞 = 대표 이름)
            except (TypeError, ValueError):
                continue
            if len(idx) < 2:
                continue
            first = next((i for i in idx if part[i] in old), idx[0])    # 앞 실행 이름이 있으면 그 이름으로
            head = remap.get(part[first], part[first])
            for i in idx:
                if i != first and part[i] not in old:
                    remap[part[i]] = head
    out_kept = []
    for c in kept:
        k, hops = norm_label(c["event"]), 0
        while k in remap and remap[k] != k and hops < 20:     # 합친 이름이 다시 합쳐진 경우까지 따라간다
            k, hops = remap[k], hops + 1
        if hops:
            new = names[k][0]
            # 62절 R88: 합친 이름이 이 제목과 하나도 안 겹치는데 원래 이름은 겹치면, 잘못 묶인 것으로 보고 원래 이름을 둔다
            if not US and ((not event_fits(c["title"], new) and event_fits(c["title"], c["event"]))
                           or (not subject_fits(c["title"], new) and subject_fits(c["title"], c["event"]))):
                stats["mergeRejected"] = stats.get("mergeRejected", 0) + 1
            else:
                c = dict(c, event=new)
        out_kept.append(c)
    stats["eventNamesMerged"] = len({norm_label(c["event"]) for c in out_kept})
    stats["eventNamesCarried"] = len({norm_label(c["event"]) for c in out_kept} & old)
    return out_kept


# ---------- 블로그 제목 묶음 ----------

def tok_since(snap):
    """snap 뒤로 쓴 토큰 → 로그 글자 (29절 Q27 실측용). snap = (입력, 출력)."""
    i, o = llm.stats["tokensIn"] - snap[0], llm.stats["tokensOut"] - snap[1]
    return f", 토큰 입력 {i:,} · 출력 {o:,}"


def tok_snap():
    return llm.stats["tokensIn"], llm.stats["tokensOut"]


def _kst_iso(dt):
    return dt.astimezone(KST).isoformat(timespec="seconds") if dt else None


def dedupe_titles(kept):
    """21절 R25: 제목이 SAME_TITLE 이상 같은 기사는 하나만 (가장 먼저 나온 것). [(남긴 기사, [뺀 기사 id])]를 원래 순서로."""
    order = sorted(range(len(kept)), key=lambda i: (kept[i].get("ts") or float("inf"), i))
    heads, exact = [], {}                            # heads: [(원래 자리, 제목 키, 뺀 id 목록)]
    sm = SequenceMatcher(autojunk=False)
    for i in order:
        key = _title_key(kept[i]["title"])
        hit = exact.get(key) if key else None
        if hit is None and key:
            sm.set_seq2(key)
            for h in heads:
                if not h[1]:
                    continue
                sm.set_seq1(h[1])
                if sm.real_quick_ratio() >= SAME_TITLE and sm.quick_ratio() >= SAME_TITLE and sm.ratio() >= SAME_TITLE:
                    hit = h
                    break
        if hit is not None:
            hit[2].append(kept[i]["id"])
            continue
        h = (i, key, [])
        heads.append(h)
        if key:
            exact[key] = h
    return [(kept[i], dropped) for i, _, dropped in sorted(heads, key=lambda h: h[0])]


@functools.lru_cache(maxsize=1)
def _code_of_name():
    """{상장 이름(띄어쓰기 없앰): 코드} — 회차에 한 번 받는 블로그 종목 목록(write.stock_names)에서."""
    import write
    return {re.sub(r"\s", "", n): c for c, n in write.stock_names().items()}


def headline_items(kept, names, now, stocks=None, stats=None, mmap=None, ev_of=None):
    """고르기를 통과한 제목 → headlines 항목. 본문 · 사실은 넣지 않는다 (요청-알파스코프-뉴스-글-발행 10 · 11절).
    같은 제목은 하나만 넘기고, 뺀 기사에 붙은 종목은 남긴 기사로 옮긴다 (21절 R25).
    mmap: 62절 재료 줄 {열쇠: 칸 네 개} — 있으면 기사마다 map_line · map_who · map_cand · map_by 를 붙인다.
    ev_of: {기사 id: 사건 판정} — 본문 사실이 든 사건(⑤)에 속한 제목은 제목 판정 대신 그 사건의 재료 줄 · 대상별 방향
    (map_dirs) · 사건 이름(map_event)을 물려받는다(map_from "사건"). 나머지는 제목 판정(map_from "제목")."""
    stocks = stocks or {}
    rows = dedupe_titles(kept)
    if stats is not None:
        stats["headlinesDupDropped"] = len(kept) - len(rows)
    out = []
    for c, dropped in rows:
        st = {}
        for i in [c["id"]] + dropped:
            for s in stocks.get(i, []):
                st.setdefault(s["name"], s)
        out.append({"title": html.unescape(c["title"]), "outlet": names.get(c["no"], ""), "url": c["url"],
                    "publishedAt": _kst_iso(datetime.fromtimestamp(c["ts"], timezone.utc)) if c.get("ts") else None,
                    "foundAt": _kst_iso(now), "event": c["event"], "cat": c.get("cat") or "", "dirs": c.get("dirs") or [],
                    "stocks": list(st.values())[:5]})
        if mmap is not None:
            out[-1].update(mmap.get(material_map.unit_of_headline(out[-1]["title"], c["event"])[0], MAP_EMPTY))
            out[-1]["map_from"] = "제목"
            if ev_of is not None:                         # ⑤ 뒤 다시 쓸 때: 사실 없는 제목도 사건과 같은 꼴 방향
                out[-1]["map_dirs"] = title_dirs(out[-1]["dirs"], out[-1]["stocks"], _code_of_name())
        e = next((ev_of[i] for i in [c["id"]] + dropped if i in ev_of), None) if ev_of else None
        if e:
            out[-1].update(e, map_from="사건")
    if stats is not None and ev_of is not None:
        stats["headlinesFromEvent"] = sum(1 for x in out if x.get("map_from") == "사건")
    return out


MARKET_WORDS = {"시장", "증시", "국내증시", "한국증시", "코스피", "코스닥", "주식시장", "국내주식", "코스피지수", "코스닥지수", "국내시장"}
SECTOR_ALIAS = {"은행": "금융", "저축은행": "금융", "보험": "금융", "증권": "금융", "카드": "금융", "금융지주": "금융",
                "건설": "건설", "AI": "AI·소프트웨어", "소프트웨어": "AI·소프트웨어", "인공지능": "AI·소프트웨어",
                "제약": "바이오", "제약바이오": "바이오", "바이오": "바이오", "K뷰티": "화장품", "뷰티": "화장품", "화장품": "화장품",
                "정유": "에너지", "항공사": "항공", "자동차": "자동차", "완성차": "자동차", "조선": "조선", "반도체": "반도체",
                "방산": "방산", "방위산업": "방산", "게임": "게임", "통신": "통신", "유통": "유통", "철강": "철강", "화학": "화학",
                "석유화학": "화학", "에너지": "에너지", "항공": "항공", "수출": "수출", "금융": "금융", "금융권": "금융"}
_SECTOR_TAIL = re.compile(r"(업계|업종|산업|관련주|주|株|업|사)$")
NOT_TARGET = re.compile(r"환율|달러|엔화|위안화|유로화|금리|물가|유가|국채|채권|^비트코인|^이더리움|^코인$|^가상자산|금값|^금$|은값|원자재|"
                        r"연준|^Fed$|FOMC|^한은$|^한국은행|중앙은행|일본은행|^BOJ$|^ECB$|^정부$|당국$|^금융위|^금감원|^공정위|^국회$|"
                        r"중소기업|소상공인|자영업|^가계|부동산|집값|아파트|미국증시|뉴욕증시|^나스닥|^다우$|^다우지수|^S&P|일본증시|"
                        r"중국증시|홍콩증시|유럽증시|해외증시|^기업$|^기업들$|^증권가$|^투자자$|^개미$|^외국인$|^기관$")
SECTOR_ONLY = re.compile(r"(업계|업종|관련주|테마주)$|^[가-힣A-Za-z]{1,3}주$")   # 보안 업계 · 로봇주 — 73절 업종 목록에 없는 업종은 뺌
NAME_ALIAS = {"네이버": "NAVER", "KAI": "한국항공우주", "포스코홀딩스": "POSCO홀딩스", "포스코": "POSCO홀딩스", "현대자동차": "현대차",
              "LG엔솔": "LG에너지솔루션", "삼바": "삼성바이오로직스", "삼성바이오": "삼성바이오로직스", "SKT": "SK텔레콤",
              "엔씨": "엔씨소프트", "NC": "엔씨소프트", "하이닉스": "SK하이닉스", "동아ST": "동아에스티"}


def title_dirs(dirs, item_stocks, code_of):
    """사실 없는 제목의 고르기 방향(dirs: [{who, dir}]) → 사건(73절)과 같은 꼴 map_dirs(target · kind · code · dir · why '제목' · f).
    - 종목: 블로그 종목 목록 · 제목에 붙은 종목과 이름이 맞으면 코드, 아니면 코드 빈칸(73절도 비상장 · 해외 회사는 코드 없이 둠).
    - 업종: 73절 업종 이름으로(은행주 · 건설사 · K-뷰티 → 금융 · 건설 · 화장품) · 시장: 코스피 · 코스닥 · 증시 → 시장.
    - 뺌: 환율 · 금리 · 비트코인 · 연준 · 정부처럼 회사 · 업종 · 한국 시장이 아닌 대상, 해외 증시(사용자가 처음 짚은 문제).
    - mixed = 모름. AI 호출 0: 제목을 73절 방식으로 다시 물어도 hl40 제목만 25건에서 맞음 20 · 21 대 지금 21 · 19 로 같아
      회차마다 호출 12 ~ 30번을 더 쓰지 않음."""
    out = []
    for d in dirs or []:
        raw = d.get("who") or ""
        who = re.sub(r"\s|㈜|\(주\)|주식회사|[-·]", "", raw)
        dr = {"up": "up", "down": "down"}.get(d.get("dir"), "모름")
        st = next((x for x in item_stocks or [] if x.get("code") and who and (x["name"] == who or who in x["name"])), None)
        base = _SECTOR_TAIL.sub("", who)
        alias = NAME_ALIAS.get(who, who)
        if st or alias in code_of:
            o = {"target": st["name"] if st else alias, "kind": "종목", "code": st["code"] if st else code_of[alias]}
        elif who in MARKET_WORDS:
            o = {"target": "시장", "kind": "시장", "code": ""}
        elif NOT_TARGET.search(who):
            continue
        elif who in SECTOR_ALIAS or base in SECTOR_ALIAS and base != who:
            o = material_dir.to_blog({"target": SECTOR_ALIAS.get(who) or SECTOR_ALIAS[base], "kind": "업종", "code": ""})
        elif SECTOR_ONLY.search(raw.replace(" ", "")) or SECTOR_ONLY.search(raw):
            continue
        else:
            o = {"target": NAME_ALIAS.get(who, raw.strip()), "kind": "종목", "code": ""}
        if all(x["target"] != o["target"] for x in out):
            out.append(dict(o, dir=dr, why="제목", f=[]))
    return out


def event_judgments(events, emap, dmap):
    """기사 id → 그 기사 사실이 든 사건의 판정(재료 줄 네 칸 · map_dirs · map_event · thread). 한 기사가 두 사건에 들면
    출처가 많은 사건(events 는 출처 수 차례로 놓임)."""
    out = {}
    for e in events:
        if not e["facts"]:
            continue
        r = blog_event(e, "", emap, dmap)
        if not r["facts"] or "map_line" not in r:
            continue
        info = {k: r[k] for k in ("map_line", "map_who", "map_cand", "map_by") if k in r}
        info.update(map_dirs=r.get("map_dirs", []), map_event=r["event"], **({"thread": r["thread"]} if r.get("thread") else {}))
        for f in e["facts"]:
            if f.get("article"):
                out.setdefault(f["article"], info)
    return out


def write_headlines(blog_db, run_id, items, now, light):
    """headlines/{실행 번호}-{n}: 문서당 HEADLINES_PER_DOC건. 같은 실행이 다시 쓰면 덮어쓴다."""
    parts = [items[i:i + HEADLINES_PER_DOC] for i in range(0, len(items), HEADLINES_PER_DOC)] or [[]]
    batch = blog_db.batch()
    for n, chunk in enumerate(parts, 1):
        batch.set(blog_db.collection("headlines").document(f"{run_id}-{n}"), {
            "run": str(run_id), "part": n, "parts": len(parts), "createdAt": now, "version": 1,
            "light": light, "count": len(chunk), "items": chunk})
    batch.commit()
    return len(parts)


def prune_headlines(blog_db, now, coll="headlines"):
    from google.cloud.firestore_v1.base_query import FieldFilter
    old = list(blog_db.collection(coll)
               .where(filter=FieldFilter("createdAt", "<", now - timedelta(days=HEADLINES_DAYS))).stream())
    for d in old:
        d.reference.delete()
    return len(old)


# ---------- 블로그 사건별 사실 (15절 R17 ~ R22) ----------
# 언론사가 드러나는 칸(sources · outlets · 사실의 no · article, 숫자의 outlets)은 넘기지 않는다 (9절).

def _blog_quote(q):
    if not q:
        return None
    verified = bool(q.get("verified"))                  # 확인 전 저장된 발언은 확인 안 된 것으로
    speaker = ko(q.get("speaker"))                      # 이미 저장된 사실(지난 36시간)의 한자도 여기서 고친다 (29절)
    return {"speaker": speaker, "title": ko(q.get("title")), "venue": ko(q.get("venue")),
            "text": q.get("text", "") if verified else "", "verified": verified,
            "anonymous": bool(q.get("anonymous") or ANON.search(speaker))}


def _ko_fact(f):
    """저장된 사실의 한자 섞임 고치기 (29절). 발언자가 익명 꼴이면 anonymous를 다시 붙인다."""
    q = f.get("quote")
    if q:
        sp = ko(q.get("speaker"))
        q = dict(q, speaker=sp, title=ko(q.get("title")), anonymous=bool(q.get("anonymous") or ANON.search(sp)))
    return dict(f, what=ko(f.get("what")), who=ko(f.get("who")), quote=q)


def _row_kind(f):
    """사실 줄 순서 (47절 · 48절): 0 무슨 일 · 1 숫자 · 2 발언 · 3 다음 일정."""
    q = f.get("quote") or {}
    if f.get("ahead"):
        return 3
    if q.get("verified") and not q.get("anonymous") and (q.get("text") or "").strip():
        return 2
    return 1 if f.get("numbers") else 0


def _blog_rows(rows):
    """블로그로 보낼 사실 줄 (41절 R66): 2곳 이상이 전한 줄을 BLOG_FACT_ROWS까지(많이 전한 순으로 고름),
    맨 앞은 가장 많이 전한 줄(무슨 일), 나머지는 숫자 → 발언 → 다음 일정 순. 2곳 이상 줄이 없으면 예전처럼 줄을 그대로(앞 몇 개)."""
    multi = [r for r in rows if r["eligible"]]          # 미국 59절 · 한국 67절: 등급 규칙(두 곳 이상 또는 1급 한 곳)
    pool = sorted(multi or rows, key=lambda r: -r["sources"])[:BLOG_FACT_ROWS]
    if pool:
        head, rest = pool[0], pool[1:]
        pool = [head] + sorted(rest, key=lambda r: (r["_kind"], -r["sources"]))
    for r in pool:
        r.pop("_kind", None)
    return pool


def _num_conflict(g):
    """67절 K4: 같은 사실 묶음에서 이름 · 종류가 같은 숫자를 서로 다른 기사가 다른 값으로 적었나."""
    seen = {}
    for x in g:
        for n in x.get("numbers") or []:
            k = (re.sub(r"\s", "", n.get("name") or ""), n.get("kind", ""))
            for art, n2 in seen.get(k, []):
                if art != x.get("article") and num_key(n2) != num_key(n) and not number_style.round_same(n, n2):
                    return True                          # 12-20: '636억1천만' · '636억1300만'처럼 반올림 차이는 엇갈림이 아님
            seen.setdefault(k, []).append((x.get("article"), n))
    return False


def kr_eligible(g, f, sources):
    """67절 한국판: 두 곳 이상이거나 1급(news · primary) 한 곳이면 싣는다.
    1급 한 곳이어도 안 씀 — K2 [단독] 기사 · K3 검토 중인 사실의 숫자 · K1 본문에 없는 발언. K4 두 곳 값이 다르면 안 씀.
    돌려주는 칸: grade(가장 높은 등급) · outlets(매체명) · eligible. _one · _conflict 는 로그용(블로그로 안 보냄)."""
    ok = [x for x in g if GRADE_RANK.get(x.get("grade", ""), 0) >= 2 and not x.get("excl")]
    grade = max((x.get("grade", "") for x in g), key=lambda v: GRADE_RANK.get(v, 0))
    q = f.get("quote") or {}
    one = (bool(ok) and not (f.get("stage") == "discussing" and f.get("numbers"))
           and not (q and not q.get("verified")))
    conflict = _num_conflict(g)
    return {"grade": grade, "outlets": sorted({x.get("oname", "") for x in g if x.get("oname")}),
            "eligible": not conflict and (sources >= 2 or one),
            "_one": not conflict and sources < 2 and one, "_conflict": conflict}


def _rep_fact(g):
    """같은 사실 묶음의 대표 줄 (blog_event 와 같은 고르기): 확인된 발언 · 숫자가 많은 것."""
    return max(g, key=lambda f: (bool(f.get("quote") and f["quote"].get("verified")), len(f["numbers"])))


def annotate_eligible(events):
    """67절 판정을 사실 줄마다 적어 둔다(eventsets) — write.py 가 70절 R99 로 고를 때 쓴다. blog_event 도 같은 값을 다시 낸다."""
    for ev in events:
        rows = {}
        for f in ev["facts"]:
            rows.setdefault(f.get("group", id(f)), []).append(f)
        for g in rows.values():
            f = _rep_fact(g)
            r = kr_eligible(g, f, f.get("sources", 1))
            q = f.get("quote") or {}
            detail = (not r["eligible"] and not r["_conflict"] and ev.get("sourceCount", 0) >= 2   # 12-23: 사건을 두 곳 이상이 다뤘으면
                      and not all(x.get("excl") for x in g)                                      # 한 곳만 전한 세부도 글 재료로 (write.EVENT_DETAIL).
                      and not (f.get("stage") == "discussing" and f.get("numbers"))              # K2 [단독] · K3 검토 중 숫자 · K1 본문에 없는 발언 ·
                      and not (q and not q.get("verified")))                                     # K4 값 엇갈림은 그대로 안 씀. 블로그 사실 줄(eligible)은 그대로
            for x in g:
                x["eligible"], x["oneGrade"], x["detail"] = r["eligible"], r["_one"], detail


def merge_into(a, b, same):
    """70절 R100 ① · 48절: 같은 회차에서 thread 가 같은 두 사건을 하나로. 이름 · 분류는 곳 수가 많은 a, 곳 수 · 숫자는 다시 센다."""
    off = 1 + max((f.get("group", 0) for f in a["facts"] if isinstance(f.get("group"), int)), default=-1)
    facts = a["facts"] + [dict(f, group=f["group"] + off) if isinstance(f.get("group"), int) else f for f in b["facts"]]
    srcs = list({s.get("url") or id(s): s for s in a.get("sources", []) + b.get("sources", [])}.values())
    n_src = len(set(source_ids([(s.get("no"), s.get("title", "")) for s in srcs], same or {})))
    nums = {}
    for n in a.get("numbers", []) + b.get("numbers", []):
        d = nums.setdefault(num_key(n), dict(n, outlets=[]))
        d["outlets"] = sorted(set(d["outlets"]) | set(n.get("outlets", [])))
        d["sources"] = max(d.get("sources", 0), n.get("sources", 0))
        d["agreed"] = d["sources"] >= 2
    numbers = list(nums.values())
    outlets = sorted(set(a.get("outlets", [])) | set(b.get("outlets", [])))
    dirs = [f.get("direction") for f in facts]
    return dict(a, facts=facts, sources=srcs, numbers=numbers, outlets=outlets, outletCount=len(outlets),
                sourceCount=max(n_src, a["sourceCount"], b["sourceCount"]), single=max(n_src, a["sourceCount"], b["sourceCount"]) < 2,
                agreedNumbers=sum(1 for n in numbers if n["agreed"]),
                direction=("up" if dirs.count("up") > dirs.count("down") else
                           "down" if dirs.count("down") > dirs.count("up") else "neutral"),
                stage="discussing" if all(f.get("stage") == "discussing" for f in facts) else "confirmed",
                scheduled=bool(a.get("scheduled") or b.get("scheduled")), merged=a.get("merged", 0) + 1 + b.get("merged", 0))


def link_threads(db, events, now, same):
    """69절 · 71절: 사건마다 thread · firstSeen, 같은 회차 같은 thread 는 합친다. 사실 줄마다 eligible 도 적는다."""
    annotate_eligible(events)
    past = threads.load_past(db, coll("eventsets"), now)
    groups = threads.assign(events, past, now.astimezone(KST).strftime("%Y-%m-%d"),
                            lambda e: e["sourceCount"] >= 2 or any(f.get("eligible") for f in e["facts"]))
    out = []
    for g in groups:
        ev = events[g[0]]
        for i in g[1:]:
            ev = merge_into(ev, events[i], same)
        if len(g) > 1:
            annotate_eligible([ev])
        out.append(ev)
    out.sort(key=lambda e: (-e["sourceCount"], -e["outletCount"], -len(e["facts"])))
    return out


def map_unit(row):
    """73절: 블로그 사건 줄의 재료 줄 단위 — 사건 이름 + 블로그로 보내는 사실 줄."""
    return material_map.unit_of_event_facts(row["event"], [f["what"] for f in row["facts"]])


def us_map_lines(db, events, now):
    """미국 회차: 글쓰기가 고를 사건(두 곳 이상이거나 eligible 사실이 있는 것)에만 재료 줄을 붙인다. (붙인 사건 수, 단위 수)."""
    want = [e for e in events if e["facts"] and (e["sourceCount"] >= 2 or any(f.get("eligible") for f in e["facts"]))]
    units, rows = {}, {}
    for e in want:
        r = blog_event(e)
        if r["facts"]:
            k, src, text = map_unit(r)
            units.setdefault(k, (src, text))
            rows[id(e)] = k
    if not units:
        return 0, 0
    emap = material_map.label(units, map_names(None, events), db, now)
    n = 0
    for e in want:
        m = emap.get(rows.get(id(e)))
        if m and m.get("map_line"):
            e["map_line"] = m["map_line"]
            n += 1
    return n, len(units)


def judge_events(events, emap, dmap):
    """사건마다 재료 줄 · 대상별 방향을 붙인다(write.py 질문표용 — e['map_line'] · e['map_dirs']). 붙인 사건 수."""
    n = 0
    for e in events:
        if not e["facts"]:
            continue
        r = blog_event(e, "", emap, dmap)
        if r.get("map_line"):
            e["map_line"], e["map_dirs"] = r["map_line"], r.get("map_dirs", [])
            n += 1
    return n


def blog_event(ev, post="", mmap=None, dmap=None):
    ev = dict(ev, facts=[_ko_fact(f) for f in ev["facts"]])
    rows = {}
    for f in ev["facts"]:
        rows.setdefault(f.get("group", id(f)), []).append(f)
    facts = []
    ppl = names.people(ev["facts"])                     # 사람 이름 규칙 (23절 알림 · 사용자 11-25: 사실 줄에도)
    for g in rows.values():                             # 같은 사실 묶음에서 한 줄: 확인된 발언 · 숫자가 많은 것
        f = _rep_fact(g)
        what = names.scrub_text(f["what"], ppl)
        if not what:                                    # 이름을 직함으로 못 바꾼 줄은 넘기지 않는다
            continue
        what = number_style.fix(what)[0]                # 숫자 표기 (2026-12-05): 사실 줄도 '3번' · '2곳' 꼴로
        facts.append({"what": what, "who": number_style.fix(names.scrub_text(f["who"], ppl) or "")[0], "when": f["when"],
                      "numbers": [{k: n[k] for k in ("name", "value", "unit", "kind")} for n in f["numbers"]],
                      "quote": _blog_quote(names.scrub_quote(f.get("quote"), ppl)), "stocks": f["stocks"], "sector": f["sector"],
                      "cat": f["cat"], "direction": f["direction"], "stage": f["stage"], "origin": f["origin"],
                      "sources": f.get("sources", 1), "_kind": _row_kind(f)})
        if US:                                          # 59절 덧붙임: 사실마다 보도 곳 이름 · 등급, 실을 수 있는지
            grade = max((x.get("grade", "") for x in g), key=lambda v: GRADE_RANK.get(v, 0))
            facts[-1].update(grade=grade, outlets=sorted({x.get("oname", "") for x in g if x.get("oname")}),
                             eligible=GRADE_RANK.get(grade, 0) >= 2 or facts[-1]["sources"] >= 2)
        else:                                           # 67절: 한국판 1급 한 곳 규칙 (K1 ~ K4, K5 는 사실 뽑기에서)
            facts[-1].update(kr_eligible(g, f, facts[-1]["sources"]))
    tally = {"one": 0, "conflict": sum(1 for r in facts if r.pop("_conflict", False))}
    facts = _blog_rows(facts)
    for r in facts:
        tally["one"] += bool(r.pop("_one", False))
    stocks, info = Counter(), {}
    for f in ev["facts"]:
        for st in f.get("stocks") or []:
            stocks[st["name"]] += 1
            d = info.setdefault(st["name"], {"name": st["name"], "code": ""})
            d["code"] = d["code"] or st.get("code", "")
    sectors = Counter(f["sector"].strip() for f in ev["facts"] if f.get("sector", "").strip())
    row = {"event": ev.get("event") or ev["title"], "cat": ev["cat"], "direction": ev["direction"], "stage": ev["stage"],
            "sourceCount": ev["sourceCount"], "outletCount": ev["outletCount"], "single": ev["single"],
            "scheduled": bool(ev.get("scheduled")), "surprise": ev.get("surprise", 0),
            "stocks": [info[n] for n, _ in stocks.most_common(10)],
            "sector": sectors.most_common(1)[0][0] if sectors else "",
            "numbers": [{k: n[k] for k in ("name", "value", "unit", "kind", "sources", "agreed")} for n in ev["numbers"]],
            "facts": facts, "post": post or "", "_tally": tally,
            **({"thread": ev["thread"], "firstSeen": ev.get("firstSeen", "")} if ev.get("thread") else {})}   # 69절 R94
    pubs = [x.get("publishedAt") for x in ev.get("sources") or [] if isinstance(x, dict) and x.get("publishedAt")]
    pubs = [p if isinstance(p, datetime) else datetime.fromisoformat(p) for p in pubs if isinstance(p, (datetime, str))]
    row["first_at"] = _kst_iso(min(pubs)) if pubs else None   # 73-6: 발표 시각 = 가장 이른 기사 게시 시각(KST) — 반응 날은 블로그가 정함
    if mmap is not None:                                # 62절 재료 줄 · 73절 사실 줄과 함께
        k = map_unit(row)[0]
        row.update(mmap.get(k, MAP_EMPTY))
        if dmap is not None:                            # 73절: 대상마다 방향
            row["map_dirs"] = dmap.get(k, [])
    return row


OPEN_PART = 400            # 열린 사슬 한 문서에 400개(약 100KB) — Firestore 한 문서 1MB 한도 안으로


def write_open_chains(blog_db, run_id, ov, now, today):
    """R108 열린 사슬 목록: 블로그 chains_open/kr(머리 — run · updatedAt · date · count · parts) + kr-1 … kr-n(chains 400개씩).
    회차마다 통째로 바꿔 쓰고, 지난 회차보다 조각이 줄면 남는 조각을 지운다. 일주일 약 120개 · 한 달 약 500개(74절 Q59)."""
    col = blog_db.collection("chains_open")
    parts = [ov[s:s + OPEN_PART] for s in range(0, len(ov), OPEN_PART)] or [[]]
    old = col.document("kr").get()
    for i, part in enumerate(parts, 1):
        col.document(f"kr-{i}").set({"run": str(run_id), "part": i, "parts": len(parts), "chains": part})
    for i in range(len(parts) + 1, ((old.to_dict() or {}).get("parts", 0) if old.exists else 0) + 1):
        col.document(f"kr-{i}").delete()
    col.document("kr").set({"run": str(run_id), "updatedAt": now, "date": today, "count": len(ov), "parts": len(parts)})


def write_chains(db, blog_db, run_id, events, emap, dmap, now, stats):
    """74절 R107 · R108: 사건 줄 → 사슬 줄(블로그 chains/{실행 번호}-1, 덧붙이기만) · 열린 사슬(collector chains/{cid})."""
    t0 = tok_snap()
    pairs = [(e, dict(r, _src=e["facts"])) for e, r in ((e, blog_event(e, "", emap, dmap)) for e in events if e["facts"]) if r["facts"]]
    rows = [r for _, r in pairs]
    facts = [f for e in events for f in e["facts"]]
    open_, seen, pending = chains_mod.load(db)
    out, updates = chains_mod.link(rows, facts, open_, now.isoformat(), seen, pending)
    for e, r in pairs:                                    # 글쓰기(write.py)용: 사건에 사슬 표시 — eventsets 를 다시 쓸 때 같이 감
        if r.get("_chain"):
            e["chain"] = r["_chain"]
    removed = chains_mod.prune(open_, now, seen, pending)
    chains_mod.save(db, open_, removed, seen, pending)
    if out or updates:                                    # 79절 R115: 갱신 줄(updates)은 같은 문서에 — 블로그가 rid 로 원래 줄을 고친다
        blog_db.collection("chains").document(f"{run_id}-1").set({
            "run": str(run_id), "part": 1, "parts": 1, "createdAt": now, "version": 1, "count": len(out), "rows": out,
            "updates": updates})
    today = now.astimezone(KST).strftime("%Y-%m-%d")
    write_open_chains(blog_db, run_id, chains_mod.open_view(open_, today), now, today)
    stats["chains"] = {"rows": len(out), **dict(chains_mod.stats)}
    log("   " + chains_mod.tally_line(out, open_, today) + f" (단계 코드 {chains_mod.stats['code']} · AI {chains_mod.stats['ai']} · "
        f"다시 실림 {chains_mod.stats['repeat']} · 갱신 줄 {len(updates)}){tok_since(t0)}")


def write_facts(blog_db, run_id, events, copied_dropped, now, links=None, mmap=None, dmap=None):
    """facts/{실행 번호}-{n}: 사건 전부, 문서 크기 FACTS_DOC_BYTES마다 나눈다 (버리지 않음).
    links: {사건 이름: 글 slug} (28절 R37). 같은 실행의 글은 write.py가 쓴 뒤 다시 붙인다."""
    links = links or {}
    rows = [blog_event(e, links.get(links_mod.event_name(e), ""), mmap, dmap) for e in events if e["facts"]]
    tallies = [r.pop("_tally") for r in rows]                       # 67절 로그: 1급 한 곳이라 실린 줄 · 숫자 값이 달라 뺀 줄
    big = [r for r in rows if r["sourceCount"] >= 3]                 # 47절 · 48절 확인 수치: 3곳 이상 사건의 2곳 이상 사실 줄
    lines = sorted(sum(1 for f in r["facts"] if f["sources"] >= 2) for r in big)
    write_facts.last = {"big": len(big), "oneLine": sum(1 for n in lines if n <= 1),
                        "median": lines[len(lines) // 2] if lines else 0, "max": lines[-1] if lines else 0,
                        "one": sum(t["one"] for t in tallies), "oneEvents": sum(1 for t in tallies if t["one"]),
                        "conflict": sum(t["conflict"] for t in tallies),
                        "eligibleEvents": sum(1 for r in rows if any(f.get("eligible") for f in r["facts"]))}
    parts = _parts(rows)
    batch = blog_db.batch()
    for n, chunk in enumerate(parts, 1):
        batch.set(blog_db.collection("facts").document(f"{run_id}-{n}"), {
            "run": str(run_id), "part": n, "parts": len(parts), "createdAt": now, "version": 1,
            "count": len(chunk), "copiedDropped": copied_dropped, "events": chunk, **({"market": "us"} if US else {})})
    batch.commit()
    return len(rows), len(parts)


def choose(kept, limit, same=None, multi_only=False, done=None):
    """독립 출처 여러 곳이 다룬 사건부터, 사건마다 서로 다른 출처 PER_EVENT곳까지. 남으면 한 출처만 쓴 사건을 언론사 돌아가며.
    multi_only: 2곳 이상 사건만 (가벼운 회차, 31절 R39).
    done: 이미 사실을 뽑은 기사 id (31절 R41) — 출처 수에는 세지만 다시 받지 않고, 그만큼 그 사건 몫(PER_EVENT)에서 뺀다."""
    done = done or set()
    groups = {}
    for c in kept:
        g = groups.setdefault(norm_label(c["event"]), {})
        g.setdefault(c["no"], c)                      # 한 사건에서 언론사당 한 건
    picks = {}                                        # 사건마다 출처당 가장 최근 한 건
    for key, g in groups.items():
        cs = sorted(g.values(), key=lambda c: -c["ts"])
        by_src = {}
        for c, s in zip(cs, source_ids([(c["no"], c["title"]) for c in cs], same or {})):
            by_src.setdefault(s, c)
        picks[key] = list(by_src.values())
    multi = sorted((k for k in groups if len(picks[k]) >= 2), key=lambda k: -len(picks[k]))
    chosen = []
    for k in multi:
        room = max(0, PER_EVENT - sum(1 for c in picks[k] if c["id"] in done))
        for c in [c for c in picks[k] if c["id"] not in done][:room]:
            if len(chosen) >= limit:
                return chosen, len(multi)
            chosen.append(c)
    if multi_only:
        return chosen, len(multi)
    singles = {}
    for k in groups:
        if len(picks[k]) == 1 and picks[k][0]["id"] not in done:
            c = picks[k][0]
            singles.setdefault(c["no"], []).append(c)
    for v in singles.values():
        v.sort(key=lambda c: -c["ts"])
    while len(chosen) < limit and any(singles.values()):
        for no in list(singles):
            if singles[no] and len(chosen) < limit:
                chosen.append(singles[no].pop(0))
    return chosen, len(multi)


# ---------- ③ 받기 ----------

def fetch_all(chosen, hosts, stats):
    """본문을 받는다. 언론사를 번갈아 받아 같은 사이트 간격을 겹쳐 쓴다. {id: 본문}"""
    by = {}
    for c in chosen:
        by.setdefault(c["no"], []).append(c)
    order = []
    while any(by.values()):
        for no in list(by):
            if by[no]:
                order.append(by[no].pop(0))
    texts, blocked = {}, set()
    for c in order:
        if c["no"] in blocked:
            c["fetch"] = {"verdict": "건너뜀(같은 언론사 막힘)"}
            continue
        try:
            row, text = net.get_article(c["url"], hosts[c["no"]])
        except net.Blocked as b:
            row, text = b.args[0], None
            blocked.add(c["no"])
        except Exception as e:
            row, text = {"verdict": f"오류({type(e).__name__})"}, None
        c["fetch"] = row
        if text:
            texts[c["id"]] = text
    stats["fetched"] = len(texts)
    stats["fetchFailed"] = len(chosen) - len(texts)
    stats["blockedFetch"] = sorted(blocked)
    return texts


def tag_sources(chosen, texts, grades, onames, same=None):
    """59절 · R79 (미국 회차): 기사마다 등급(grade) · 보도 곳 이름(oname) · 독립 출처 번호(srcNo)를 붙인다.
    다시 싣는 곳(grade relay)은 본문 머리에 통신사 표시가 있으면 그 통신사(news, 출처 번호 하나로), 없으면 opinion.
    한국 회차(67절): 등급이 없으면 1급 아님(""). 같은 출처 곳(sameSource, 파이낸셜뉴스 → 뉴시스)은 본문 머리에
    그 곳 이름이 있을 때만 그 곳 등급을 따른다."""
    if not US:
        same = same or {}
        for c in chosen:
            g, tgt = grades.get(c["no"], ""), same.get(c["no"])
            if not g and tgt and onames.get(tgt) and onames[tgt] in (texts.get(c["id"]) or "")[:300]:
                g = grades.get(tgt, "")
            c.update(grade=g, oname=onames.get(c["no"], ""))
        return
    for c in chosen:
        g, name, src = grades.get(c["no"], "") or "news", onames.get(c["no"], ""), c["no"]
        head = (texts.get(c["id"]) or "")[:800]
        if g == RELAY:
            hit = next(((v, n) for v, n, rx in VIA if rx.search(head)), None)
            g, name, src = ("news", hit[0], hit[1]) if hit else ("opinion", name, src)
        else:                                     # 12-19: 어느 곳이든 통신사 기사를 그대로 실었으면(본문 머리 '(AP)' 꼴) 그 통신사 한 출처로
            hit = next(((v, n) for v, n, rx in WIRE_DATELINE if rx.search(head)), None)    # (Independent · Al Jazeera 가 AP · 로이터를 다시 실음)
            if hit:
                g, name, src = "news", hit[0], hit[1]
        c.update(grade=g, oname=name, srcNo=src)


# ---------- ④ 사실 ----------

# 모델이 한글 사이에 한자를 섞어 쓰는 경우 (29절: '금감원 관계者' → 익명 검사를 빠져나감). 사실 칸만 고친다 — 발언 글자는 본문과 맞춰 보므로 그대로
HANJA_KO = str.maketrans({"者": "자", "側": "측", "等": "등", "及": "및", "對": "대"})


def ko(s):
    return str(s or "").translate(HANJA_KO)


def _clean_fact(f):
    if not isinstance(f, dict) or not str(f.get("what") or "").strip():
        return None
    q = f.get("quote") if isinstance(f.get("quote"), dict) else None
    if q and (not q.get("text") or not q.get("speaker") or len(str(q["text"])) > 200):
        q = None
    if q:
        q = {"speaker": ko(q["speaker"]).strip()[:60], "title": ko(q.get("title")).strip()[:60],
             "venue": ko(q.get("venue")).strip()[:40], "text": str(q["text"]).strip()}
    nums = []
    for n in f.get("numbers") or []:
        if isinstance(n, dict) and str(n.get("value") or "").strip():
            nums.append({"name": str(n.get("name") or "")[:60], "value": str(n["value"])[:40],
                         "unit": str(n.get("unit") or "")[:20],
                         "kind": n.get("kind") if n.get("kind") in ("발표", "예상", "기타") else "기타"})
    stocks = [{"name": str(s.get("name") or "")[:40],
               "code": s.get("code") if re.fullmatch(r"[A-Z]{1,5}(?:\.[A-Z])?" if US else r"\d{6}", str(s.get("code") or "")) else ""}
              for s in (f.get("stocks") or []) if isinstance(s, dict) and s.get("name")]
    people = [{"name": ko(p["name"]).strip()[:40], "org": ko(p.get("org")).strip()[:60],
               "title": ko(p.get("title")).strip()[:60], "foreign": p.get("foreign") is True}
              for p in (f.get("people") or []) if isinstance(p, dict) and len(str(p.get("name") or "").strip()) >= 2][:8]
    return {
        "what": ko(f["what"]).strip()[:200], "who": ko(f.get("who"))[:80], "when": str(f.get("when") or "")[:20],
        "subject": ko(f.get("subject")).strip()[:40], "object": ko(f.get("object")).strip()[:40],   # 69절 · 71절: thread 맞추기용 (블로그로 안 보냄)
        "numbers": nums, "quote": q, "people": people, "stocks": stocks, "sector": str(f.get("sector") or "")[:40],
        "cat": f.get("cat") if f.get("cat") in CATEGORIES else "OTHER",
        "direction": f.get("direction") if f.get("direction") in ("up", "down", "neutral") else "neutral",
        "stage": f.get("stage") if f.get("stage") in ("confirmed", "discussing") else "confirmed",
        "origin": f.get("origin") if f.get("origin") in ("공시", "보도자료", "정부 발표", "통계") else "",
    }


def fix_when(when, ts, what=""):
    """사실 '때'의 연도가 기사 게시일과 1년 어긋난 것을 바로잡는다 (12-07: 12-05 기사의 '3일'을 2025-12-03으로 뽑음).
    게시 연도로 바꾼 날짜가 게시일 60일 전 ~ 7일 뒤 안이고, 원래 날짜는 그 밖이면 게시 연도로. 아니면 그대로.
    사실이 스스로 '지난해 · 작년 · 2025년'이라고 적었으면 맞는 때다 (12-30 놀부: 12월 기사의 '지난해 말 기준' 2025-12 를 올해 12월로 바꿨다)."""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", when or "")
    if not m or not ts or re.search(rf"(?:지난해|작년|{m.group(1)}년)(?!\s*(?:같은|동기|동월|보다|대비))", what or ""):
        return when
    pub = datetime.fromtimestamp(ts, KST).date()
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
    if abs(y - pub.year) != 1:
        return when
    try:
        got, fixed = date(y, mo, d), date(pub.year, mo, d)
    except ValueError:
        return when
    near = lambda x: -60 <= (x - pub).days <= 7
    if near(fixed) and not near(got):
        return f"{pub.year}" + when[4:]
    return when


SAID_DAY = re.compile(r"(?<![\d~∼\-])(\d{1,2})일\)?[^.]{0,30}?(?:에 따르면|에 의하면)|(?<![\d~∼\-])(\d{1,2})일\)?[^.]{0,120}?(?:밝혔|전했|알렸|발표했|공시했)")
DONE_DAY = re.compile(r"지난\s?(달\s?)?(\d{1,2})일(?!\s*(?:간|동안|부터|기준))")
SAYING = re.compile(r"밝혔|발표|공시|전했|알렸|말했|설명했|공개")


def fix_said_day(when, what, text):
    """'28일 A사에 따르면 대법원은 지난 24일 상고를 기각했다'에서 뽑은 사실의 때가 밝힌 날(28일)이면 일이 일어난 날(24일)로 (12-30 래몽래인).
    한 문장에 밝힌 날과 '지난 n일'이 하나씩 있고, 사실이 그 문장의 일(낱말 셋 이상 같음)이며, 밝힌 것 자체가 사실이 아닐 때만."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", when or "")
    if not m or SAYING.search(what or "") or re.search(rf"(?<!\d){int(m.group(3))}일", what or ""):
        return when
    words = lambda s: {w[:2] for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", s)}
    mine = words(what)
    for s in re.split(r"(?<=다\.)\s*|\n", text or ""):
        done = {(bool(x.group(1)), int(x.group(2))) for x in DONE_DAY.finditer(s)}
        if len(done) != 1:
            continue
        said = {int(a or b) for a, b in SAID_DAY.findall(DONE_DAY.sub(" ", s))}
        if said != {int(m.group(3))} or len(mine & words(s)) < 3:
            continue
        before, d = done.pop()
        y, mo = int(m.group(1)), int(m.group(2))
        if before or d > int(m.group(3)):                  # '지난달 24일' · 월초에 쓴 '지난 28일'
            y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return when
    return when


MONTH_AFTER = re.compile(r"(?:(?:올해|지난해|작년|지난)\s*)?(?:\d{4}년\s*)?(?<!\d)(\d{1,2})월(?:에는|에)?\s+(?=[^.]{2,40}에 이어)")


def fix_after_month(when, what, text):
    """'올해 4월 출시한 A에 이어 B를 선보이며'에서 4월은 앞엣것(A)의 때인데 B의 때로 뽑힌 줄 (12-30 삼성 EHS) → (때, 사실).
    본문에 'n월 …한 A에 이어'가 있을 때만 그 달을 사실과 때에서 지운다 (B의 때는 모르므로 채우지 않음)."""
    m = MONTH_AFTER.search(what or "")
    if not m or not re.search(rf"(?<!\d){m.group(1)}월(?:에)?\s+(?:[^.,\s]+\s+){{0,2}}[가-힣]*(?:한|된|인|했던|였던|았던|었던)\s[^.,]{{1,40}}에 이어", text or ""):
        return when, what
    y = re.fullmatch(r"\d{4}-(\d{2})(?:-\d{2})?", when or "")
    return ("" if y and int(y.group(1)) == int(m.group(1)) else when), what[:m.start()] + what[m.end():]


SPAN = re.compile(r"(\d{4})년\s*(\d{1,2})월(?:\s*\d{1,2}일)?\s*(?:부터|[~∼\-])\s*(?:(\d{4})년\s*)?(\d{1,2})월(?:\s*\d{1,2}일)?(?:\s*까지)?")


def fix_span_when(when, what, text):
    """'2020년 12월부터 2023년 3월까지 288건을 요구'에서 때가 기간의 끝(2023-03)이나 처음으로 뽑혀 글이 '2023년 3월에는 288건'이 되던 줄 (12-30 다원시스) → (때, 사실).
    본문의 한 문장에 기간이 있고 사실이 그 문장의 일(낱말 셋 이상 같음)이며 때가 그 기간의 처음 · 끝 달일 때만: 때를 비우고 기간을 본문 글자 그대로 사실에 적는다."""
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-\d{2})?", when or "")
    if not m or re.search(r"부터|까지|[~∼]", what or ""):
        return when, what
    got = (int(m.group(1)), int(m.group(2)))
    words = lambda s: {w[:2] for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", s)}
    mine = words(what)
    for s in re.split(r"(?<=다\.)\s*|\n", text or ""):
        for sp in SPAN.finditer(s):
            y1, m1, y2, m2 = int(sp.group(1)), int(sp.group(2)), int(sp.group(3) or sp.group(1)), int(sp.group(4))
            if got not in ((y1, m1), (y2, m2)) or (y1, m1) == (y2, m2) or len(mine & words(SPAN.sub(" ", s))) < 3:
                continue
            if all(re.search(rf"{y}년\s*{mo}월", what) for y, mo in ((y1, m1), (y2, m2))):    # 사실이 이미 기간을 적음 ('…에서 …사이') → 때만 비움
                return "", what
            span = sp.group(0) if re.search(r"까지$|[~∼\-]", sp.group(0)) else sp.group(0) + "까지"
            day = re.search(rf"(?:{got[0]}년\s*)?(?<!\d){got[1]}월(?:\s*\d{{1,2}}일)?(?:에는|에)?", what)
            return "", (what[:day.start()] + span + what[day.end():] if day else span + " " + what)
    return when, what


def num_in(value, body):
    """숫자 글자가 본문에 그대로 있나 (쉼표 · 띄어쓰기 무시, 앞뒤가 다른 숫자에 붙지 않게). 미국 회차 원문 대조(59절)."""
    v = re.sub(r"[\s,$]", "", str(value or ""))
    if not re.search(r"\d", v):
        return True                            # 숫자 글자가 없는 값(예: '두 배')은 대조하지 않는다
    b = re.sub(r"(?<=\d),(?=\d{3})", "", body)
    return bool(re.search(rf"(?<![\d.]){re.escape(v)}(?![\d]|\.\d)", b))


def copied(what, text, n=25):
    """what에 기사 본문과 n글자 이상 같은 구간이 있나 (띄어쓰기 무시)."""
    a, b = re.sub(r"\s+", "", what), re.sub(r"\s+", "", text)
    return any(a[i:i + n] in b for i in range(0, max(0, len(a) - n + 1), 3))


_QUOTE_MARKS = re.compile(r"[\s\"'“”‘’「」『』〈〉《》·.,…]")
ANON = re.compile(r"관계\s*[자者]|업계|당국자|소식통|측근|핵심 ?인사|고위 ?인사|정통한|익명|한 인사|일각")


def quote_in(text, body):
    """발언이 본문에 글자 그대로 있나 (띄어쓰기 · 따옴표 · 문장부호 무시). copied 확인을 반대로 쓴 것."""
    a, b = _QUOTE_MARKS.sub("", text), _QUOTE_MARKS.sub("", body)
    return bool(a) and a in b


def check_quote(q, body):
    """R19 · R20: verified(본문에 그대로 있나, 없으면 text를 비움) · anonymous(이름 없는 말한 사람)."""
    ok = quote_in(q["text"], body)
    return dict(q, text=q["text"] if ok else "", verified=ok, anonymous=bool(ANON.search(q["speaker"])))


def batches(items, texts):
    cur, size = [], 0
    for c in items:
        n = len(texts[c["id"]])
        if cur and (len(cur) >= FACT_BATCH_N or size + n > FACT_BATCH_CHARS):
            yield cur
            cur, size = [], 0
        cur.append(c)
        size += n
    if cur:
        yield cur


# ---------- 시장 전망 (25절 R32 ~ R35) ----------
# 증권사 전망 기사는 대개 한 곳만 써서 본문 받기(여러 곳 사건 먼저)에서 빠진다. 제목으로 골라 OUTLOOK_EXTRA건을 따로 더 받는다.
OUTLOOK_WORD = re.compile(r"전망|밴드|목표|비중\s?확대|비중\s?축소|최선호|탑픽|톱픽|상단|하단")
OUTLOOK_FIRM = re.compile(r"증권|투자|자산운용|운용|은행|리서치|골드만|모건|JP|씨티|BofA|뱅크오브아메리카|노무라|UBS|HSBC|바클레이즈"
                          r"|도이치|맥쿼리|CLSA|블랙록|피델리티|웰스파고")
OUTLOOK_TARGETS = ["코스피", "코스닥", "원달러", "기준금리", "국고채3년", "국고채10년", "미국10년물", "연준금리"]
OUTLOOK_ALIAS = {"원달러환율": "원달러", "원화": "원달러", "환율": "원달러", "국고채3년물": "국고채3년", "국고채10년물": "국고채10년",
                 "미국채10년": "미국10년물", "미국채10년물": "미국10년물", "미국10년": "미국10년물", "미국국채10년물": "미국10년물",
                 "연방기금금리": "연준금리", "미국기준금리": "연준금리", "한국은행기준금리": "기준금리", "한국기준금리": "기준금리"}


def outlook_title(title):
    return bool(OUTLOOK_WORD.search(title or "") and OUTLOOK_FIRM.search(title or ""))


def pick_outlooks(kept, chosen, n):
    """본문 받기에 못 든 전망 제목 중 가장 새 n건."""
    have = {c["id"] for c in chosen}
    cands = sorted((c for c in kept if c["id"] not in have and outlook_title(c["title"])), key=lambda c: -(c.get("ts") or 0))
    return cands[:n]


def _num_text(v):
    v = re.sub(r"[\s,]", "", str(v or ""))
    return v if re.fullmatch(r"-?\d+(?:\.\d+)?", v) else ""


def _clean_outlook(o, body):
    """R32 칸 정리 + R33 verified (숫자가 본문에 그대로 있나 — 쉼표 · 띄어쓰기 무시)."""
    if not isinstance(o, dict) or not str(o.get("firm") or "").strip():
        return None
    t = re.sub(r"[\s·/\-]", "", str(o.get("target") or ""))
    t = OUTLOOK_ALIAS.get(t, t)
    stance = o.get("stance") if o.get("stance") in ("확대", "중립", "축소") else ""
    if not t or (t not in OUTLOOK_TARGETS and not stance):      # 업종은 비중 의견이 있을 때만
        return None
    nums = {k: _num_text(o.get(k)) for k in ("value", "low", "high")}
    if not any(nums.values()) and not stance:
        return None
    flat = re.sub(r"[\s,]", "", body or "")
    if any(nums.values()):
        ok = all(re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", flat) for v in nums.values() if v)
    else:
        ok = t in flat                                             # 숫자 없는 업종 비중: 업종 이름이 본문에 있나
    return {"firm": str(o["firm"]).strip()[:40],
            "kind": o.get("kind") if o.get("kind") in ("firm", "official", "survey") else "firm",
            "target": t[:30], **nums,
            "unit": o.get("unit") if o.get("unit") in ("pt", "원", "%", "회") else "",
            "stance": stance,
            "horizon": o.get("horizon") if re.fullmatch(r"\d{4}-\d{2}", str(o.get("horizon") or "")) else "",
            "period": o.get("period") if o.get("period") in ("year", "half", "quarter", "month") else "",
            "revised": o.get("revised") if o.get("revised") in ("up", "down") else "",
            "scenario": str(o.get("scenario") or "").strip()[:20], "verified": ok}


def build_outlooks(arts, same=None):
    """지난 EVENT_HOURS 기사의 전망을 회사 · 대상 · 기한 · 값으로 묶고, 실은 독립 출처 수를 센다 (R34, ⑤와 같은 방식)."""
    groups = {}
    for a in arts:
        for o in a.get("outlooks") or []:
            k = (re.sub(r"\s|\(주\)|㈜", "", o["firm"]), o["target"], o["horizon"], o["value"], o["low"], o["high"],
                 o["stance"], o["scenario"])
            groups.setdefault(k, []).append((a, o))
    items = []
    for rows in groups.values():
        art_list = list({a["id"]: a for a, _ in rows}.values())
        src = source_ids([(a["no"], a.get("title", "")) for a in art_list], same or {})
        pub = [a["publishedAt"] for a in art_list if a.get("publishedAt")]
        o = next((o for _, o in rows if o["verified"]), rows[0][1])
        items.append(dict(o, verified=any(x["verified"] for _, x in rows), sources=len(set(src)),
                          published=min(pub).astimezone(KST).strftime("%Y-%m-%d") if pub else ""))
    items.sort(key=lambda x: (x["target"], x["horizon"], x["firm"]))
    return items


def _parts(rows):
    """FACTS_DOC_BYTES마다 나눈 목록 (버리지 않음, 비어도 한 묶음)."""
    parts, cur, size = [], [], 0
    for r in rows:
        n = len(json.dumps(r, ensure_ascii=False).encode()) + 100
        if cur and size + n > FACTS_DOC_BYTES:
            parts.append(cur)
            cur, size = [], 0
        cur.append(r)
        size += n
    return parts + [cur] if cur or not parts else parts


def write_outlooks(blog_db, run_id, items, now):
    """outlooks/{실행 번호}-{n} (R34). 0건이어도 -1 문서는 쓴다."""
    parts = _parts(items)
    batch = blog_db.batch()
    for n, chunk in enumerate(parts, 1):
        batch.set(blog_db.collection("outlooks").document(f"{run_id}-{n}"), {
            "run": str(run_id), "part": n, "parts": len(parts), "createdAt": now, "version": 1,
            "count": len(chunk), "items": chunk})
    batch.commit()
    return len(parts)


REWRITE_PROMPT = """아래는 기사에서 뽑은 사실 줄인데, 기사 문장을 거의 그대로 옮겼습니다. 줄마다 같은 사실을 당신의 말로 새로 쓰세요.
규칙:
- 뜻 · 숫자 · 단위 · 이름(회사 · 제품 · 행사 · 사람) · 날짜는 그대로 둡니다. 빼거나 더하지 마세요. '2026 인베스터 데이'를 '행사'로 줄이지 않습니다.
- 어순만 바꾸거나 낱말 한두 개만 바꾸지 말고, 문장 틀을 바꿔 한 문장(60자 안팎)으로 다시 씁니다.
- 기사에 있던 표현을 길게(15자 넘게) 이어서 쓰지 않습니다.
JSON만 답하세요: {{"rows":[{{"n":번호,"what":"새로 쓴 문장"}}]}}

줄:
{rows}
"""

MORE_PROMPT = """

=== 이미 뽑은 사실 (기사 id마다) ===
{got}

위 기사들을 처음부터 끝까지 다시 읽고, '이미 뽑은 사실'에 없는 사실만 더 뽑으세요. 규칙 · 답 꼴은 위와 같습니다.
- 이미 뽑은 사실을 말만 바꿔 다시 쓰지 마세요. 같은 숫자 · 같은 내용이면 넣지 않습니다.
- 본문 뒤쪽 문단(조건 · 일정 · 이유 · 앞서 있던 일 · 상대 · 다른 숫자)에서 아직 안 뽑힌 것을 찾으세요.
- 더 뽑을 사실이 없는 기사는 facts를 빈 배열로. 억지로 만들지 마세요. outlooks는 빈 배열로 둡니다.
"""


def _same_what(a, b):
    return SequenceMatcher(None, re.sub(r"\s", "", a), re.sub(r"\s", "", b)).ratio() >= 0.8


def kept_names(old, new, f):
    """고쳐 쓴 문장이 숫자 · 이름을 잃지 않았나: 옛 문장의 숫자, 로마자 낱말, 주체 · 대상 · 종목 · 사람 이름이 새 문장에도 있다."""
    flat = lambda s: re.sub(r"[\s,·]", "", s).lower()
    o, w = flat(old), flat(new)
    nums = lambda s: sorted(re.findall(r"\d+(?:\.\d+)?", s.replace(",", "")))
    if nums(old) != nums(new):
        return False
    words = re.findall(r"[A-Za-z][A-Za-z0-9&\-]+", old) + [f.get("subject"), f.get("object")]
    words += [s.get("name") for s in f.get("stocks") or []] + [p.get("name") for p in f.get("people") or []]
    return all(flat(x) in w for x in words if x and flat(x) in o)


def rewrite_copied(arts, texts, stats):
    """베낀 줄(copied)을 새 문장으로. 새 문장도 베꼈거나 이름 · 숫자를 잃었으면 옛 줄(copied) 그대로 — 글에는 안 쓰인다."""
    todo = [(c, f) for c in arts for f in c.get("facts") or [] if f.get("copied")]
    for i in range(0, len(todo), REWRITE_N):
        chunk = todo[i:i + REWRITE_N]
        try:
            out = llm.generate_json(REWRITE_PROMPT.format(rows="\n".join(f"{n}. {f['what']}" for n, (_, f) in enumerate(chunk, 1))), max_out=4096)
        except llm.LLMError:
            stats["rewriteFailed"] = stats.get("rewriteFailed", 0) + 1
            continue
        got = {str(r.get("n")): ko(r.get("what")).strip()[:200] for r in llm.json_rows(out, "rows") or [] if isinstance(r, dict)}
        for n, (c, f) in enumerate(chunk, 1):
            new = got.get(str(n))
            if not new or copied(new, texts[c["id"]]):
                continue
            if not kept_names(f["what"], new, f):
                stats["rewriteLost"] = stats.get("rewriteLost", 0) + 1
                continue
            f["what"] = new
            del f["copied"]
            stats["rewritten"] = stats.get("rewritten", 0) + 1


def extract_facts(chosen, texts, stats):
    have = [c for c in chosen if c["id"] in texts]
    stats.update(facts=0, copiedFacts=0, factBatchesFailed=0, quotes=0, quotesUnverified=0, outlooks=0, outlooksUnverified=0)
    for batch in batches(have, texts):
        parts = []
        for c in batch:
            when = datetime.fromtimestamp(c["ts"], KST).strftime("%Y-%m-%d %H:%M") if c["ts"] else "모름"
            parts.append(f"=== id: {c['id']} | 언론사 {c['no']:02d} | 게시 {when} ===\n제목: {c['title']}\n{texts[c['id']]}")
        prompt = ((US_FACTS_NOTE if US else "")
                  + FACTS_PROMPT.format(cats=CAT_TEXT, count_rule=number_style.RULE_KO[2:], articles="\n\n".join(parts)))
        try:
            out = llm.generate_json(prompt, max_out=16384)
        except llm.LLMError:
            stats["factBatchesFailed"] += 1
            continue
        rows = llm.json_rows(out, "articles")
        if rows is None:                                # 받을 수 없는 꼴 — 소리 없이 버리지 않고 실패로 센다
            stats["factBatchesFailed"] += 1
            continue
        rows = [a for a in rows if isinstance(a, dict)]
        got = {str(a.get("id")): a.get("facts") or [] for a in rows}
        outs = {str(a.get("id")): a.get("outlooks") or [] for a in rows}
        for c in batch:
            if c["id"] not in got:
                continue
            ols = [o for o in (_clean_outlook(x, texts[c["id"]]) for x in outs.get(c["id"], [])) if o][:20]
            c["outlooks"] = ols
            stats["outlooks"] += len(ols)
            stats["outlooksUnverified"] += sum(1 for o in ols if not o["verified"])
            c["facts"] = take_facts(c, got[c["id"]], texts, stats)
        if FACT_TWICE:
            more_facts([c for c in batch if c["id"] in got], prompt, texts, stats)
    if FACT_REWRITE:
        rewrite_copied(have, texts, stats)
    for c in have:
        if "facts" in c:                       # 한도에 걸리면 글에 못 쓰는 베낀 줄부터 뺀다
            c["facts"] = sorted(c["facts"], key=lambda f: bool(f.get("copied")))[:FACTS_PER_ARTICLE]
            stats["facts"] += len(c["facts"])
            stats["copiedFacts"] += sum(1 for f in c["facts"] if f.get("copied"))
    for c in chosen:
        texts.pop(c["id"], None)                # 본문은 여기서 모두 버린다


def more_facts(batch, prompt, texts, stats):
    """같은 묶음에 '여기 없는 사실 더'. 못 받으면 첫 답만 쓴다."""
    lines = "\n".join(f"[{c['id']}]\n" + ("\n".join("- " + f["what"] for f in c["facts"]) or "- (없음)") for c in batch)
    try:
        out = llm.generate_json(prompt + MORE_PROMPT.format(got=lines), max_out=16384)
    except llm.LLMError:
        stats["moreFailed"] = stats.get("moreFailed", 0) + 1
        return
    rows = {str(r.get("id")): r.get("facts") or [] for r in llm.json_rows(out, "articles") or [] if isinstance(r, dict)}
    for c in batch:
        new = [f for f in take_facts(c, rows.get(c["id"], []), texts, stats) if not any(_same_what(f["what"], g["what"]) for g in c["facts"])]
        c["facts"] += new
        stats["moreFacts"] = stats.get("moreFacts", 0) + len(new)


def take_facts(c, rows, texts, stats):
    """AI 답의 사실 줄 → 정리 · 때 · 발언 · 숫자 · 베낌 확인을 마친 줄."""
    facts = []
    for f in rows:
        f = _clean_fact(f)
        if not f:
            continue
        when = fix_when(f["when"], c.get("ts"), f["what"])
        if when != f["when"]:
            stats["whenFixed"] = stats.get("whenFixed", 0) + 1
            f["when"] = when
        when = fix_said_day(f["when"], f["what"], texts[c["id"]])
        if when != f["when"]:
            stats["whenSaid"] = stats.get("whenSaid", 0) + 1
            f["when"] = when
        when, what = fix_after_month(f["when"], f["what"], texts[c["id"]])
        if what != f["what"]:
            stats["whenAfter"] = stats.get("whenAfter", 0) + 1
            f["when"], f["what"] = when, what
        when, what = fix_span_when(f["when"], f["what"], texts[c["id"]])
        if what != f["what"]:
            stats["whenSpan"] = stats.get("whenSpan", 0) + 1
            f["when"], f["what"] = when, what
        if f["quote"]:
            f["quote"] = check_quote(f["quote"], texts[c["id"]])
            stats["quotes"] += 1
            stats["quotesUnverified"] += not f["quote"]["verified"]
        if US and f["numbers"]:                # 59절: 원문 숫자 대조 — 본문에 없는 숫자는 빼고, 숫자가 모두 없으면 사실을 뺀다
            ok = [n for n in f["numbers"] if num_in(n["value"], texts[c["id"]])]
            stats["numsUnverified"] = stats.get("numsUnverified", 0) + len(f["numbers"]) - len(ok)
            if not ok:
                stats["factsNumDropped"] = stats.get("factsNumDropped", 0) + 1
                continue
            f["numbers"] = ok
        if copied(f["what"], texts[c["id"]]):
            f["copied"] = True          # 기사 문장과 겹침. 글에 쓰지 않는다 (받는 쪽이 거름)
        facts.append(f)
    return facts


# ---------- ⑤ 사건 ----------

# ---------- 서로 다른 출처 세기 ----------
# 같은 기사를 받아 실은 언론사를 두 곳으로 세면 '두 곳 이상' 확인이 무너진다 (11-19: 파이낸셜뉴스가 뉴시스 기사를 그대로 실음).
# 두 가지로 묶는다: outlets의 sameSource(같은 출처로 볼 언론사 번호), 그리고 제목이 거의 같은 기사.
SAME_TITLE = 0.85          # 제목 유사도가 이 이상이면 같은 기사를 받아 실은 것으로 본다


def _title_key(t):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", re.sub(r"\[[^\]]*\]", "", t or ""))


def source_ids(items, same):
    """items: [(언론사 번호, 제목)], same: {번호: 같은 출처 번호}. 항목마다 '독립 출처' 번호를 돌려준다."""
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    keys = [_title_key(t) for _, t in items]
    for i in range(len(items)):
        for j in range(i):
            a, b = items[i][0], items[j][0]
            if (a == b or same.get(a, a) == same.get(b, b)
                    or (keys[i] and keys[j] and SequenceMatcher(None, keys[i], keys[j]).ratio() >= SAME_TITLE)):
                parent[find(i)] = find(j)
    return [find(i) for i in range(len(items))]


def event_surprise(scheduled, surprise, facts):
    """19절 R24: 예고된 발표(scheduled)이고 사실에 예상치 숫자(kind 예상)가 있을 때만 모델 값(-2 ~ +2), 아니면 0."""
    if not scheduled or not any(n.get("kind") == "예상" for f in facts for n in f.get("numbers") or []):
        return 0
    try:
        return max(-2, min(2, int(surprise)))
    except (TypeError, ValueError):
        return 0


EVENTS_RETRY = 1           # 사건 묶기 답이 사실의 절반도 못 덮으면 이만큼 다시 묻는다
EVENTS_MAX_OUT = 65536     # 사건 묶기 출력 상한 (47절: 32,768에서 잘린 회차가 있었다, ②와 같이)
BLOG_FACT_ROWS = 4         # 블로그로 보내는 사건당 사실 줄 (2곳 이상이 전한 줄, 41절 R66 · 47절)
SAME_TEXT = 0.5            # 나눌 때 숫자가 겹치지 않으면 문장 유사도로 가까운 씨앗에 붙인다 (이 아래면 숫자 · 출처로만)


def _fact_id(x, fidx):
    """답 속 사실 id를 fidx 열쇠로. 공백 · 따옴표 · 줄 꼴의 꼬리('id|05|CAT|…')를 떼고 맞춘다. 못 맞추면 None."""
    if not isinstance(x, str):
        return None
    x = x.strip().strip("\"'`[]() ")
    if x in fidx:
        return x
    x = x.split("|")[0].strip()
    return x if x in fidx else None


def _event_groups(out, fidx):
    """사건 묶기 답 → ([(title, cat, 같은 사실 묶음들, scheduled, surprise)], 쓴 사실 id 집합).
    {"events":[...]}가 아니어도 받는다: 사건 목록만 온 답, 열쇠 이름이 다른 답({"사건":[...]} 등)."""
    if isinstance(out, dict):
        rows = out.get("events")
        if not isinstance(rows, list):
            rows = next((v for v in out.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [])
    else:
        rows = out if isinstance(out, list) else []
    groups, used = [], set()
    shape = _event_groups.shape = Counter()                  # 12-09: 모델 답의 묶음 꼴 (로그용 — 내용은 남기지 않음)
    for e in rows:
        if not isinstance(e, dict):
            continue
        same_facts = []                                      # 같은 사실 묶음 (예전 꼴 ["id", ...]도 받는다)
        for g in e.get("facts") or []:
            shape["str" if not isinstance(g, list) else "2+" if len(g) >= 2 else "1"] += 1
            g = [_fact_id(x, fidx) for x in (g if isinstance(g, list) else [g])]
            g = list(dict.fromkeys(x for x in g if x and x not in used))
            if g:
                used.update(g)
                same_facts.append(g)
        if same_facts:
            groups.append((str(e.get("title") or "")[:120], e.get("cat") if e.get("cat") in CATEGORIES else "OTHER",
                           same_facts, e.get("scheduled") is True, e.get("surprise")))
    return groups, used


def _plain_what(f):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", f.get("what") or "")


def split_same(g, fidx):
    """41절 R66 · R52 (47절): 모델이 '같은 사실' 묶음에 다른 사실까지 넣으면 대표 1줄만 남고 나머지가 빠진다
    (12-08: 3곳 이상 사건 21개 중 13개가 1줄 — LG에너지솔루션 9곳 · 숫자 26개). 확실한 증거로만 나눈다:
    한 묶음에 같은 기사의 사실이 둘 이상이면 그것들은 서로 다른 사실이다. 그 기사(가장 많이 든 기사)의 사실을 씨앗으로 삼고,
    다른 사실은 숫자가 겹치는 씨앗, 없으면 문장이 가장 닮은 씨앗(SAME_TEXT 이상)에 붙인다. 어디에도 못 붙으면 따로 둔다.
    나눈 뒤 독립 출처 2곳 이상인 묶음이 하나도 없으면 나누지 않는다(블로그는 2곳 이상 줄만 싣는다 — 지금보다 나빠지지 않게)."""
    per_art = Counter(fidx[x][0]["id"] for x in g)
    art, n = per_art.most_common(1)[0] if per_art else (None, 0)
    if n < 2:
        return [g]
    seeds = [[x] for x in g if fidx[x][0]["id"] == art]
    keys = [{num_key(m) for m in fidx[s[0]][1]["numbers"]} for s in seeds]
    texts = [_plain_what(fidx[s[0]][1]) for s in seeds]
    alone = []
    for x in g:
        if fidx[x][0]["id"] == art:
            continue
        f = fidx[x][1]
        mine = {num_key(m) for m in f["numbers"]}
        hits = [i for i, k in enumerate(keys) if mine & k]
        if hits:
            i = max(hits, key=lambda i: len(mine & keys[i]))
        else:
            t = _plain_what(f)
            score = [SequenceMatcher(None, t, s).ratio() for s in texts]
            i = max(range(len(seeds)), key=lambda i: score[i])
            if score[i] < SAME_TEXT:
                alone.append([x])
                continue
        seeds[i].append(x)
    return seeds + alone


MERGE_TEXT = 0.65          # 코드로 묶을 때 숫자 근거 없이 같은 사실로 볼 문장 유사도
MERGE_NUM_TEXT = 0.35      # 숫자(사건에 흔하지 않은 것)가 겹칠 때 필요한 문장 유사도


def merge_same(ids, fidx, src):
    """12-09 (54절): 모델이 한 사건 안 다른 출처 사실을 하나도 같은 사실로 묶지 않을 때(2곳 이상 묶음 0개, 57절 R74 —
    같은 기사 사실끼리만 묶은 답도) 코드가 모델 묶음을 버리고 사실 하나씩에서 다시 묶는다.
    다른 출처 기사의 사실 둘이 숫자(사건 사실 3분의 1 넘게에 나오는 흔한 숫자는 빼고)가 겹치고 문장이 조금 닮았거나,
    문장이 많이 닮으면 이어 준다. 두 묶음은 모든 쌍이 이어져 있을 때만 합친다(줄줄이 이어 붙지 않게), 한 출처는 한 묶음에 한 번.
    12-11 (57절 R81): 사실 3 ~ 5개인 작은 사건에서 '흔한 숫자' 빼기가 겹친 숫자를 다 지워(87시간 · 181억2300만달러) 못 잇던 것 —
    두 사실에만 나오는 숫자는 흔하지 않은 것으로 둔다. 숫자 없는 두 사실은 주체(who)와 때(when)가 같고 문장이 조금 닮으면 잇는다
    (메타 '뮤즈' 한국 출시 · 국내 서비스 시작)."""
    keys = {x: {num_key(m) for m in fidx[x][1]["numbers"]} for x in ids}
    seen = Counter(k for x in ids for k in keys[x])
    keys = {x: {k for k in keys[x] if seen[k] <= max(2, len(ids) // 3)} for x in ids}
    texts = {x: _plain_what(fidx[x][1]) for x in ids}
    who = {x: re.sub(r"\s", "", fidx[x][1].get("who") or "") for x in ids}
    when = {x: fidx[x][1].get("when") or "" for x in ids}
    link, pairs = set(), []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if src[fidx[a][0]["id"]] == src[fidx[b][0]["id"]]:
                continue
            t = SequenceMatcher(None, texts[a], texts[b]).ratio()
            same_who = (who[a] and who[a] == who[b] and when[a] == when[b]
                        and not fidx[a][1]["numbers"] and not fidx[b][1]["numbers"])
            if ((keys[a] & keys[b] or same_who) and t >= MERGE_NUM_TEXT) or t >= MERGE_TEXT:
                pairs.append((t + (0.5 if keys[a] & keys[b] else 0), a, b))
                link |= {(a, b), (b, a)}
    where = {x: [x] for x in ids}
    for _, a, b in sorted(pairs, reverse=True):
        ga, gb = where[a], where[b]
        if ga is gb or {src[fidx[x][0]["id"]] for x in ga} & {src[fidx[x][0]["id"]] for x in gb}:
            continue
        if not all((x, y) in link for x in ga for y in gb):
            continue
        ga += gb
        for x in gb:
            where[x] = ga
    return list({id(g): g for g in where.values()}.values())


def _ahead(when, published):
    """사실의 때가 기사 게시일보다 뒤면(다음 일정 — 발표일 · 재가동 예정 등) True. 47절 사실 줄 순서용."""
    if not when or not published or not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", when):
        return False
    try:
        day = published.astimezone(KST).strftime("%Y-%m-%d") if hasattr(published, "astimezone") else str(published)[:10]
    except (TypeError, ValueError):
        return False
    return when > day[:len(when)]


def round_agree(nums):
    """12-20: 이름 · 종류가 같고 반올림 차이뿐인 두 값(636억1천만 · 636억1300만달러)은 덜 자세한 값에 자세한 값의 출처도 더한다.
    두 출처가 모두 뒷받침하는 것은 덜 자세한 값이다 — 자세한 값은 제 출처만 그대로 둔다(글에 쓸 숫자는 덜 자세한 값)."""
    ds = list(nums.values())
    for a in ds:
        for b in ds:
            if a is b or re.sub(r"\s", "", a["name"] or "") != re.sub(r"\s", "", b["name"] or "") or a["kind"] != b["kind"]:
                continue
            if num_key(a) != num_key(b) and number_style.round_same(a, b):
                va, vb = number_style.amount(a)[0], number_style.amount(b)[0]
                if number_style._last_place(va) > number_style._last_place(vb):   # a 가 덜 자세함
                    a["src"] |= b["src"]
                    a["outlets"] |= b["outlets"]


LUMP_TITLE = re.compile(r"소식\s*$|기타\s?사실|기타\s?소식")   # 모음 사건 제목 ('… 등 주요 IT 기업 소식' · '기타 사실 목록'). 시황 '동향' · '현황'은 아님
LUMP_SUBJECTS = 3


def split_lump(group, fidx, stats):
    """12-23: 모델이 서로 다른 회사 소식을 한 사건으로 모은 것('… 外' 단신 모음 기사 · 답이 막힌 회차의 '기타 사실 목록')을
    주체마다 한 사건으로 나눈다. 제목이 모음 꼴이고 주체가 셋 이상일 때만 — 그렇게 묶인 사건은 thread 열쇠에 여러 회사가
    들어가, 다음 회차에 제대로 갈라져도 같은 thread 로 이어졌다(SK바이오팜 thread 에 딥노이드 허가). → 사건 묶음 목록."""
    title, cat, same_facts, scheduled, surprise = group
    if not LUMP_TITLE.search(title or ""):
        return [group]
    subj = lambda x: re.sub(r"[^0-9A-Za-z가-힣]", "", fidx[x][1].get("subject") or fidx[x][1].get("who") or "")[:12] or x
    parts = {}
    for g in same_facts:
        for x in g:
            parts.setdefault(subj(x), {}).setdefault(id(g), []).append(x)
    if len(parts) < LUMP_SUBJECTS:
        return [group]
    stats["lumpSplit"] = stats.get("lumpSplit", 0) + 1
    stats["lumpSplitEvents"] = stats.get("lumpSplitEvents", 0) + len(parts)
    log(f"   모음 사건 나눔: '{(title or '')[:40]}' 사실 {sum(len(g) for g in same_facts)}개 → 주체마다 {len(parts)}개")
    return [(fidx[next(iter(gs.values()))[0]][1]["what"][:120], fidx[next(iter(gs.values()))[0]][1]["cat"], list(gs.values()), False, 0)
            for gs in parts.values()]


def _cover(title, text):
    """사건 이름의 두 글자 조각 가운데 text 에도 있는 비율."""
    g = lambda s: {w[i:i + 2] for w in re.findall(r"[0-9A-Za-z가-힣]+", (s or "").lower()) for i in range(len(w) - 1)}
    t = g(title)
    return len(t & g(text)) / len(t) if t else 1.0


TOPIC_COVER = 0.25


def split_topics(group, fidx, stats):
    """12-29: 한 사건에 통째로 섞인 다른 회사 기사(미 의회 반도체 법안 사건에 든 '인텔 AI 칩 구매 약정' 기사 둘)를 그 회사 사건으로 뗀다.
    떼는 기사 = 사실의 절반 넘게 한 주체 이야기이고, 그 주체가 사건 이름에 없고, 기사 제목 · 그 주체의 어느 사실도 사건 이름과 거의 안 겹침.
    사건 이름에 맞는 기사가 하나라도 남을 때만. → 사건 묶음 목록."""
    title, cat, same_facts, scheduled, surprise = group
    rows = {}
    for g in same_facts:
        for x in g:
            rows.setdefault(fidx[x][0]["id"], []).append(x)
    if len(rows) < 2:
        return [group]
    flat, off, on = threads.norm(title), {}, 0
    for aid, xs in rows.items():
        c = Counter(threads.norm(fidx[x][1].get("subject")) for x in xs)
        sj, n = c.most_common(1)[0]
        near = max([_cover(title, fidx[x][1]["what"]) for x in xs] + [_cover(title, clean_title(fidx[xs[0]][0].get("title") or ""))])
        if len(sj) >= 2 and len(xs) >= 3 and n * 2 > len(xs) and sj not in flat and near < TOPIC_COVER:
            off[aid] = sj
        else:
            on += near >= TOPIC_COVER
    if not off or not on:
        return [group]
    out = [(title, cat, [k for k in ([x for x in g if fidx[x][0]["id"] not in off] for g in same_facts) if k], scheduled, surprise)]
    for sj in dict.fromkeys(off.values()):
        gs = [k for k in ([x for x in g if off.get(fidx[x][0]["id"]) == sj] for g in same_facts) if k]
        first = fidx[gs[0][0]][1]
        out.append((first["what"][:120], first["cat"], gs, False, 0))
    stats["topicSplit"] = stats.get("topicSplit", 0) + len(out) - 1
    log(f"   다른 일 떼어 냄: '{(title or '')[:40]}' 에서 기사 {len(off)}건 → 사건 {len(out) - 1}개")
    return out


def build_events(arts, stats, same=None):
    """arts: [{id, no, url, title, publishedAt, facts}] → 사건 목록.
    확인 수(sourceCount)는 언론사 수가 아니라 독립 출처 수다 (source_ids). 숫자 일치도 독립 출처 두 곳 이상이어야 한다."""
    same = same or {}
    fidx, lines = {}, []
    for a in arts:
        for j, f in enumerate(a.get("facts") or []):
            if f.get("copied"):
                continue
            fid = f"{a['id'][:10]}-{j}"
            fidx[fid] = (a, f)
            nums = "; ".join(f"{n['name']} {n['value']}{n['unit']}" + ("[예상]" if n.get("kind") == "예상" else "")
                             for n in f["numbers"])
            lines.append(f"{fid}|{a['no']:02d}|{f['cat']}|{f['what']}" + (f" ({nums})" if nums else ""))
    if not lines:
        return []
    prompt = EVENTS_PROMPT.format(cats=CAT_TEXT, lines="\n".join(lines))
    groups, used = _event_groups(llm.generate_json(prompt, max_out=EVENTS_MAX_OUT), fidx)
    for _ in range(EVENTS_RETRY):                            # 11-30 07:00: 답을 하나도 못 써서 사실이 모두 혼자 사건이 됐다
        if len(used) * 2 >= len(fidx):
            break
        stats["eventsRetried"] = stats.get("eventsRetried", 0) + 1
        g2, u2 = _event_groups(llm.generate_json(prompt, max_out=EVENTS_MAX_OUT), fidx)
        if len(u2) > len(used):
            groups, used = g2, u2
    stats["eventFacts"], stats["eventFactsCovered"] = len(fidx), len(used)
    if len(used) * 2 < len(fidx):
        log(f"   경고: 사건 묶기 답이 사실 {len(fidx)}개 중 {len(used)}개만 덮었습니다 (다시 물은 뒤). 나머지는 혼자 한 사건이 됩니다")
    for fid in fidx:                                         # 모델이 빠뜨린 사실은 혼자 한 사건
        if fid not in used:
            groups.append((fidx[fid][1]["what"][:120], fidx[fid][1]["cat"], [[fid]], False, 0))
    groups = [p for g in groups for p in split_lump(g, fidx, stats)]   # 12-23: '주요 기업 소식' · '기타 사실 목록' 모음 사건 나누기
    groups = [p for g in groups for p in split_topics(g, fidx, stats)]
    events = []
    stats["sameSplit"] = stats["sameSplitRows"] = 0
    art_in = Counter(i for _, _, sf, _, _ in groups for i in {fidx[x][0]["id"] for g in sf for x in g})   # 기사 → 갈라져 든 사건 수
    for title, cat, same_facts, scheduled, surprise in groups:
        title = famous_plain(title)                          # 36절 R53: 사건 제목도 이름만
        ids = [x for g in same_facts for x in g]
        outlets = sorted({fidx[x][0]["no"] for x in ids})
        art_list = list({fidx[x][0]["id"]: fidx[x][0] for x in ids}.values())
        src = dict(zip((a["id"] for a in art_list),
                       source_ids([(a.get("srcNo") or a["no"], a.get("title", "")) for a in art_list], same)))
        n_src = lambda g: len({src[fidx[x][0]["id"]] for x in g})
        if len(set(src.values())) >= 2 and not any(n_src(g) >= 2 for g in same_facts):   # 다른 출처끼리 안 묶음 (54절 · 57절 R74)
            stats["sameCand"] = stats.get("sameCand", 0) + 1
            merged = merge_same(ids, fidx, src)
            if any(n_src(g) >= 2 for g in merged):
                stats["sameMerged"] = stats.get("sameMerged", 0) + 1
                same_facts = merged
        split = []
        for g in same_facts:                             # 다른 사실까지 든 묶음 나누기 (split_same)
            parts = split_same(g, fidx)
            if len(parts) > 1 and (n_src(g) < 2 or any(n_src(p) >= 2 for p in parts)):
                stats["sameSplit"] += 1
                stats["sameSplitRows"] += sum(1 for p in parts if n_src(p) >= 2) - (n_src(g) >= 2)
                split += parts
            else:
                split.append(g)
        same_facts = split
        nums = {}
        for x in ids:
            a, f = fidx[x]
            for n in f["numbers"]:
                k = num_key(n)
                d = nums.setdefault(k, {"name": n["name"], "value": n["value"], "unit": n["unit"], "kind": n["kind"],
                                        "outlets": set(), "src": set()})
                d["outlets"].add(a["no"])
                d["src"].add(src[a["id"]])
        round_agree(nums)
        numbers = [dict({k: v for k, v in d.items() if k != "src"}, outlets=sorted(d["outlets"]),
                        sources=len(d["src"]), agreed=len(d["src"]) >= 2) for d in nums.values()]
        source_count = len(set(src.values()))
        dirs = [fidx[x][1]["direction"] for x in ids]
        sources = {}
        for x in ids:
            a = fidx[x][0]
            sources[a["id"]] = {"no": a["no"], "url": a["url"], "title": a["title"], "publishedAt": a.get("publishedAt")}
        names = Counter(famous_plain(a["event"]) for a in art_list if a.get("event"))   # 36절 R53: 12-02 전 기사 이름도
        hay = title + " " + " ".join(fidx[x][1].get("what", "") for x in ids) + " " + " ".join(a.get("title", "") for a in art_list)
        fit = [n for n, _ in names.most_common() if US or subject_fits(hay, n)]   # 12-18: 주체가 이 사건 사실에 없는 이름은 안 씀
        if fit and not US and all(art_in[a["id"]] >= 2 for a in art_list):   # 12-23: 여러 사건으로 갈라진 기사('… 外' 단신 모음)만으로
            own = title + " " + " ".join(fidx[x][1].get("what", "") for x in ids)   # 된 사건은 기사 제목을 빼고 사실만으로 본다 —
            fit = [n for n in fit if subject_fits(own, n)]                    # 딥노이드 사실에 'SK바이오팜 …' 이름이 붙던 것
        head = names.most_common(1)[0][0] if names else ""
        if head and not fit:
            stats["eventNameReplaced"] = stats.get("eventNameReplaced", 0) + 1
        fact_rows = []
        for k, g in enumerate(same_facts):               # 같은 사실 묶음마다 실은 곳(독립 출처) 수
            fact_rows += [dict(fidx[x][1], no=fidx[x][0]["no"], article=fidx[x][0]["id"], group=k, sources=n_src(g),
                               grade=fidx[x][0].get("grade", ""), oname=fidx[x][0].get("oname", ""),
                               excl=bool(EXCL.search(fidx[x][0].get("title") or "")),
                               ahead=_ahead(fidx[x][1].get("when"), fidx[x][0].get("publishedAt")))
                          for x in g]
        events.append({
            "title": title, "event": fit[0] if fit else title,   # event: headlines와 같은 이름(주체가 안 맞으면 사건 제목)
            **({"headlineEvent": head} if head and head != (fit[0] if fit else title) else {}),   # 바꾼 때 원래 headlines 이름
            "cat": cat, "outlets": outlets, "outletCount": len(outlets),
            "sourceCount": source_count, "single": source_count < 2,
            "facts": fact_rows,
            "numbers": numbers, "agreedNumbers": sum(1 for n in numbers if n["agreed"]),
            "direction": ("up" if dirs.count("up") > dirs.count("down") else
                          "down" if dirs.count("down") > dirs.count("up") else "neutral"),
            "stage": "discussing" if all(fidx[x][1]["stage"] == "discussing" for x in ids) else "confirmed",
            "scheduled": scheduled,
            "surprise": event_surprise(scheduled, surprise, [fidx[x][1] for x in ids]),
            "sources": list(sources.values()),
        })
    events.sort(key=lambda e: (-e["sourceCount"], -e["outletCount"], -len(e["facts"])))
    stats["events"] = len(events)
    stats["copiedDropped"] = sum(1 for a in arts for f in a.get("facts") or [] if f.get("copied"))
    stats["multiEvents"] = sum(1 for e in events if not e["single"])
    return events


# ---------- 재료 줄 (62절) ----------

def map_names(stocks=None, events=None):
    """재료 줄 파이썬 단계에서 가릴 종목 이름: 블로그 공개 종목 목록 + 이번 회차 사실에 나온 종목."""
    import write                                          # 60절 R82 종목 목록 (회차에 한 번 받음)
    out = set(write.stock_names().values())
    for sts in (stocks or {}).values():
        out.update(st.get("name", "") for st in sts)
    for e in events or []:
        for f in e.get("facts", []):
            out.update(st.get("name", "") for st in f.get("stocks") or [])
    return out


def map_tally(kind, rows, n_units, stats):
    """로그 · runs 에 남길 건수 (62절 R89: 파이썬 · AI · AI 실패, 글 하나하나 기준)."""
    c = Counter("파이썬" if r["map_by"] == "파이썬" else "AI 실패" if r["map_by"] == "AI 실패" else "AI" for r in rows)
    ms = material_map.stats
    stats.setdefault("materialMap", {})[kind] = {"rows": len(rows), "units": n_units, **dict(c)}
    stats["materialMap"]["ai"] = dict(ms)
    return (f"{kind} {len(rows):,}건(같은 글 묶어 {n_units:,}단위) — 파이썬 {c['파이썬']:,} · AI {c['AI']:,} · AI 실패 {c['AI 실패']:,}"
            f" (누적: 앞 회차 답 {ms['cached']} · 다시 물음 {ms['retried']} · 호출 {ms['calls']}번 · 호출 실패 {ms['callFailed']})")


# ---------- 실행 ----------

def main():
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter

    db = firestore.Client(project=os.environ["GCP_PROJECT"])
    blog_db = (firestore.Client(project=os.environ["BLOG_PROJECT"], database=os.environ.get("BLOG_DATABASE") or "(default)")
               if os.environ.get("BLOG_PROJECT") else None)
    now = datetime.now(timezone.utc)
    run_id = os.environ.get("GITHUB_RUN_ID") or now.strftime("local-%Y%m%d%H%M%S")
    stats = {"listed": {}, "blockedList": [], "noFeed": [], "errorList": {}, "listNotes": {}, "stage": "목록", "light": LIGHT,
             "market": MARKET}
    run_ref = db.collection("runs").document(str(run_id))
    if US:                                                # 58절 R76 · R80: 영어 요청 머리, 한국인 이름 숨김 끄기
        net.session.headers["Accept-Language"] = "en-US,en;q=0.9"
        names.HIDE = False
    hl_args = None                                    # ④ 제목 묶음 재료 (⑤ 뒤 사건 판정 물려받아 다시 쓸 때)
    try:
        outlets = sorted((o for o in (d.to_dict() for d in db.collection("outlets").stream())   # 시장 칸이 없으면 한국
                          if o.get("enabled", True) and (o.get("market") or "kr") == MARKET),
                         key=lambda o: o["no"])
        hosts = {o["no"]: o["host"] for o in outlets}
        same = {o["no"]: int(o["sameSource"]) for o in outlets if o.get("sameSource")}   # 같은 출처로 셀 언론사
        states = {}
        for o in outlets:
            s = db.collection("outlet_state").document(f"{o['no']:02d}").get()
            states[o["no"]] = s.to_dict() if s.exists else {}

        # ① 목록
        cands, new_ids, feeds = list_new(outlets, states, now, stats)
        for no, feed in feeds.items():
            db.collection("outlets").document(f"{no:02d}").update({"feed": feed, "feedAt": now})
        log(f"① 목록: 언론사 {len(outlets)}곳 중 {len(stats['listed'])}곳에서 새 기사 {len(cands):,}건 "
            f"(목록 없음 {len(stats['noFeed'])}곳, 막힘 {len(stats['blockedList'])}곳, 오류 {len(stats['errorList'])}곳)")
        if not llm.key():
            stats["stage"] = "키 없음"
            log("GEMINI_API_KEY가 없어 목록만 보고 끝냅니다 (이미 본 기사로 기록하지 않음)")
            return
        if not cands:
            stats["stage"] = "새 기사 없음"
            return

        # ② 고르기 (지난 CARRY_HOURS 실행들의 사건 이름을 이어 쓴다)
        stats["stage"] = "고르기"
        t2 = tok_snap()
        prev = []
        for d in db.collection(coll("eventnames")).where(
                filter=FieldFilter("createdAt", ">=", now - timedelta(hours=CARRY_HOURS))).stream():
            prev += [(names.famous_plain(x[0]), x[1]) for x in d.to_dict().get("names", [])   # 36절 R53: 12-02 전 이름도
                     if isinstance(x, list) and len(x) == 2]
        kept = merge_events(pick(cands, stats), stats, prev)
        pairs = {}
        for c in kept:
            pairs.setdefault(norm_label(c["event"]), [c["event"], c["title"][:60]])
        db.collection(coll("eventnames")).document(str(run_id)).set({"createdAt": now, "light": LIGHT, "names": list(pairs.values())})
        done = {d.id for d in db.collection(coll("articles")).where(          # 31절 R41: 사실을 이미 뽑은 기사
            filter=FieldFilter("extractedAt", ">=", now - timedelta(hours=DONE_HOURS))).select(["extractedAt"]).stream()}
        stats["skippedDone"] = sum(1 for c in kept if c["id"] in done)
        chosen, multi = choose(kept, LIGHT_FETCH if LIGHT else MAX_FETCH, same, multi_only=LIGHT, done=done)
        extra = [] if (LIGHT or US) else pick_outlooks([c for c in kept if c["id"] not in done], chosen, OUTLOOK_EXTRA)   # 시장 전망 기사 몫 (25절)
        stats["outlookTitles"] = sum(1 for c in kept if outlook_title(c["title"]))
        stats["outlookExtra"] = len(extra)
        chosen = chosen + extra
        stats["chosen"], stats["multiGroups"] = len(chosen), multi
        log(f"② 고르기: {len(kept):,}건 남김, 사건 이름 {stats.get('eventNames', 0)}개 → 합쳐서 {stats.get('eventNamesMerged', 0)}개 "
            f"(앞 실행 이름 이어 씀 {stats.get('eventNamesCarried', 0)}개), 두 곳 이상이 다룬 사건 {multi}개 → 본문 받기 {len(chosen)}건 "
            f"(전망 제목 {stats['outlookTitles']}건 중 따로 더함 {stats['outlookExtra']}건, 이미 사실 뽑은 기사 {stats['skippedDone']}건 뺌)"
            + (f", 고르기 다시 물음 {stats['pickRetried']}번" if stats.get("pickRetried") else "") + tok_since(t2))
        if not US:
            log(f"   제목과 사건 이름 어긋남(62절 R88): {stats.get('eventMismatch', 0)}건 → 다시 골라 고침 {stats.get('eventRechecked', 0)}건"
                f"(그래도 안 겹침 {stats.get('eventStillMismatch', 0)}) · 뺌 {stats.get('eventRecheckDropped', 0)}건"
                f", 합치기에서 이름 안 바꿈 {stats.get('mergeRejected', 0)}건")
        log(f"   대상별 방향(38절): 제목 {stats['dirsTitles']:,}건 / {len(kept):,}건, "
            + " · ".join(f"{k} {stats['dirsCount'].get(k, 0)}" for k in DIRS[:3])
            + (f", 방향 없이 다시 물음 {stats['pickNoDirs']}번" if stats.get("pickNoDirs") else ""))
        sizes = event_sizes(kept, stats)
        if sizes:
            log(sizes)
        out_names = {o["no"]: o.get("name", "") for o in outlets}
        if blog_db is not None and not US:                # 미국 회차는 headlines 를 쓰지 않는다(58절: 사실 · 사건만)
            try:
                items = headline_items(kept, out_names, now, stats=stats)
                n = write_headlines(blog_db, run_id, items, now, LIGHT)
                stats["headlines"] = len(items)
                log(f"   블로그 제목 묶음: {len(items):,}건(같은 제목 {stats['headlinesDupDropped']}건 뺌) → 문서 {n}개, "
                    f"오래된 문서 {prune_headlines(blog_db, now)}개 지움")
            except Exception as e:                        # 블로그 저장소가 안 돼도 수집은 이어 간다
                log(f"   블로그 제목 묶음을 못 씀 ({type(e).__name__})")
        # 고르기까지 끝난 기사는 '이미 본 것'으로 남긴다 (다음 실행에서 제목을 다시 넣지 않게).
        # 고르기 답이 끝내 비었으면 남기지 않는다 — 다음 실행이 같은 제목을 다시 고르게 (11-25 07:00에 1,238건을 잃음)
        if LIGHT:                                         # 가벼운 회차: '이미 본 것'으로 남기지 않는다 (위 설명)
            pass
        elif stats.get("pickEmpty"):
            log("   고르기 답이 비어 이번 기사를 '이미 본 것'으로 남기지 않습니다 (다음 실행이 다시 고름)")
        else:
            batch = db.batch()
            for no, ids in new_ids.items():
                seen = (states.get(no, {}).get("seen", []) + ids)[-SEEN_CAP:]
                batch.set(db.collection("outlet_state").document(f"{no:02d}"), {"seen": seen, "lastRunAt": now})
            batch.commit()

        # ③ 받기
        stats["stage"] = "받기"
        texts = fetch_all(chosen, hosts, stats)
        tag_sources(chosen, texts, {o["no"]: o.get("grade", "") for o in outlets}, out_names, same)
        log(f"③ 받기: 성공 {stats['fetched']}건, 실패 {stats['fetchFailed']}건, 막힌 언론사 {len(stats['blockedFetch'])}곳, "
            f"본문 평균 {sum(map(len, texts.values())) // max(1, len(texts)):,}자")

        # ④ 사실
        stats["stage"] = "사실"
        t4 = tok_snap()
        extract_facts(chosen, texts, stats)
        log(f"④ 사실: 사실 {stats['facts']}개 (기사 문장과 겹친 줄 {stats['copiedFacts']}개, 실패한 묶음 {stats['factBatchesFailed']}개, "
            f"발언 {stats['quotes']}개 중 본문에 없음 {stats['quotesUnverified']}개, "
            f"전망 {stats['outlooks']}개 중 숫자가 본문에 없음 {stats['outlooksUnverified']}개"
            f"{', 때 연도 고침 ' + str(stats['whenFixed']) + '개' if stats.get('whenFixed') else ''}"
            + (f", 원문에 없는 숫자 {stats.get('numsUnverified', 0)}개 뺌 · 숫자가 모두 없어 뺀 사실 {stats.get('factsNumDropped', 0)}개"
               if US else "") + f"){tok_since(t4)}")
        if blog_db is not None and stats.get("headlines") is not None:   # 본문을 받은 기사에는 종목을 붙여 다시 쓴다
            stocks = {}
            for c in chosen:
                seen_st = {}
                for f in c.get("facts", []):
                    for st in f.get("stocks", []):
                        seen_st.setdefault(st["name"], st)
                if seen_st:
                    stocks[c["id"]] = list(seen_st.values())[:5]
            try:
                items = headline_items(kept, out_names, now, stocks)
                mmap = None
                try:                                      # 62절 R85: 기사마다 재료 줄 (실패해도 제목 묶음은 쓴다)
                    t6 = tok_snap()
                    units = {}
                    for it in items:
                        k, src, text = material_map.unit_of_headline(it["title"], it["event"])
                        units.setdefault(k, (src, text))
                    mmap = material_map.label(units, map_names(stocks), db, now)
                    log("   재료 줄(62절): " + map_tally("기사", [mmap[material_map.unit_of_headline(it["title"], it["event"])[0]]
                                                         for it in items], len(units), stats) + tok_since(t6))
                except Exception as e:
                    log(f"   재료 줄을 못 붙임 ({type(e).__name__})")
                write_headlines(blog_db, run_id, headline_items(kept, out_names, now, stocks, mmap=mmap), now, LIGHT)
                hl_args = (kept, out_names, stocks, mmap)
            except Exception as e:
                log(f"   블로그 제목 묶음에 종목을 못 붙임 ({type(e).__name__})")
        batch = db.batch()
        for c in chosen:
            doc = {"no": c["no"], "url": c["url"], "title": c["title"],
                   "publishedAt": datetime.fromtimestamp(c["ts"], timezone.utc) if c["ts"] else None,
                   "foundAt": now, "run": str(run_id), "event": c["event"], "cat": c["cat"],
                   "fetch": c.get("fetch", {}), "facts": c.get("facts", []), "factCount": len(c.get("facts", [])),
                   "outlooks": c.get("outlooks", []),
                   "model": ",".join(llm.MODELS)}
            if US:
                doc.update(market="us", grade=c.get("grade", ""), oname=c.get("oname", ""), srcNo=c.get("srcNo", c["no"]))
            else:                                         # 67절: 한국 기사도 등급 · 보도 곳 이름 (한 곳 규칙)
                doc.update(grade=c.get("grade", ""), oname=c.get("oname", ""))
            if "facts" in c:
                doc["extractedAt"] = now
            batch.set(db.collection(coll("articles")).document(c["id"]), doc)
        batch.commit()

        # ⑤ 사건 (지난 실행의 사실까지 함께)
        stats["stage"] = "사건"
        t5 = tok_snap()
        since = now - timedelta(hours=EVENT_HOURS)
        arts = [dict(d.to_dict(), id=d.id) for d in
                db.collection(coll("articles")).where(filter=FieldFilter("extractedAt", ">=", since)).stream()]
        events = build_events(arts, stats, same)
        th_note = {}
        threads.MARKET = MARKET
        if True:                                      # 69절 · 70절 · 71절: 날짜 넘어 같은 일 잇기, 같은 회차 같은 일 합치기
            try:                                      # (12-19 미국 글쓰기: 미국 회차도 — 글 고르기 기준 eligible 을 사건 목록에 남기고 지난 글과 잇는다)
                t7 = tok_snap()
                events = link_threads(db, events, now, same)
                th = threads.stats
                th_note = {"threadFailed": th["failed"], "threadStats": dict(th)}
                log(f"   같은 일(69절): 지난 {threads.DAYS}일 사건 {th['past']}개와 견줌 — 지난 사건과 이어진 thread {th['linked']}개, "
                    f"같은 회차 합친 사건 {th['merged']}개, 작은 호출 {th['calls']}번(사건 {th['asked']}개)"
                    + (" 실패 — 1급 한 곳 글 안 씀" if th["failed"] else "") + tok_since(t7))
            except Exception as e:                    # 못 붙여도 수집은 이어 간다 (thread 없는 사건 = 블로그 임시 규칙)
                th_note = {"threadFailed": True}
                log(f"   같은 일(69절)을 못 붙임 ({type(e).__name__})")
                annotate_eligible(events)             # 고르기 기준은 잇기가 실패해도 남긴다
        if US:                                        # 미국 글쓰기: 글로 쓸 사건만 재료 줄(질문표) — 방향(73절)은 한국 업종표라 안 붙인다
            try:
                t6 = tok_snap()
                n_, k_ = us_map_lines(db, events, now)
                log(f"   재료 줄(미국 글 사건): 사건 {n_}개 · 단위 {k_}개{tok_since(t6)}")
            except Exception as e:
                log(f"   미국 재료 줄을 못 붙임 ({type(e).__name__})")
        db.collection(coll("eventsets")).document(str(run_id)).set({
            "createdAt": now, "since": since, "articles": len(arts), "events": events, **th_note,
            "edition": now.astimezone(KST).strftime("%Y-%m-%d %H시"),
        })
        log(f"⑤ 사건: 기사 {len(arts)}건에서 사건 {stats.get('events', 0)}개, 두 곳 이상 {stats.get('multiEvents', 0)}개 "
            f"(모델 답에 든 사실 {stats.get('eventFactsCovered', 0)} / 전체 {stats.get('eventFacts', 0)}"
            + (f", 다시 물음 {stats['eventsRetried']}번" if stats.get("eventsRetried") else "")
            + (f", 같은 사실 묶음 나눔 {stats['sameSplit']}개 → 2곳 이상 줄 +{stats['sameSplitRows']}" if stats.get("sameSplit") else "")
            + f", R74 조건에 든 사건 {stats.get('sameCand', 0)}개 · 코드로 묶은 사건 {stats.get('sameMerged', 0)}개"
            + f", 모델 묶음 꼴 {dict(getattr(_event_groups, 'shape', {}))}"
            + f"){tok_since(t5)}")
        if blog_db is not None:
            try:
                posts = [] if US else links_mod.recent_posts(db, blog_db, now)        # 28절 R37: 지난 36시간 글 (미국은 글 없음)
                links = links_mod.assign(events, posts) if posts else {}
                stats["factsLinked"] = len(links)
                emap = dmap = None
                if not US:                                # 62절 R85: 사건마다 재료 줄 (73절: 사실 줄과 함께)
                    try:
                        t6 = tok_snap()
                        units, rows = {}, {}
                        for e in events:
                            if e["facts"]:
                                r = blog_event(e)
                                if not r["facts"]:
                                    continue
                                k, src, text = map_unit(r)
                                units.setdefault(k, (src, text))
                                rows.setdefault(k, r)
                        emap = material_map.label(units, map_names(None, events), db, now)
                        log("   재료 줄(62절): " + map_tally("사건", list(emap.values()), len(units), stats) + tok_since(t6)
                            + f", 오래된 답 {material_map.prune(db, now)}개 지움")
                        try:                              # 73절: 대상마다 방향 (AI 는 움직임만, 방향은 8절 표로)
                            t7 = tok_snap()
                            dmap = material_dir.label({k: material_dir.event_input(r, emap[k]["map_line"]) for k, r in rows.items()},
                                                      db, now)
                            ds = material_dir.stats
                            stats["materialDir"] = {"dirs": material_dir.tally(dmap), **dict(ds)}
                            log(f"   재료 방향(73절): 사건 {len(dmap)}개 · 대상 {sum(len(v) for v in dmap.values())}개 "
                                f"{material_dir.tally(dmap)} (앞 회차 답 {ds['cached']} · 다시 물음 {ds['retried']} · "
                                f"호출 {ds['calls']}번 · 호출 실패 {ds['callFailed']} · AI 실패 {ds['failed']})" + tok_since(t7)
                                + f", 오래된 답 {material_dir.prune(db, now)}개 지움")
                        except Exception as e:
                            dmap = None
                            log(f"   재료 방향을 못 붙임 ({type(e).__name__})")
                    except Exception as e:
                        log(f"   사건 재료 줄을 못 붙임 ({type(e).__name__})")
                n, parts = write_facts(blog_db, run_id, events, stats.get("copiedDropped", 0), now, links, emap, dmap)
                if not US and emap is not None and hl_args:   # 사실 있는 사건에 속한 제목은 사건 판정을 물려받아 다시 씀
                    try:
                        k_, n_, st_, m_ = hl_args
                        write_headlines(blog_db, run_id, headline_items(k_, n_, now, st_, stats, m_, event_judgments(events, emap, dmap)),
                                        now, LIGHT)
                        log(f"   제목 묶음 다시 씀: 사건 판정 물려받은 제목 {stats['headlinesFromEvent']}건 · 나머지는 제목 판정")
                    except Exception as e:
                        log(f"   제목 묶음에 사건 판정을 못 붙임 ({type(e).__name__})")
                if not US and emap is not None:           # 74절: 같은 일의 단계 잇기(사슬)
                    try:
                        write_chains(db, blog_db, run_id, events, emap, dmap, now, stats)
                    except Exception as e:
                        log(f"   사슬을 못 붙임 ({type(e).__name__})")
                    try:                                  # 글쓰기(write.py)가 질문표 · 앞선 단계를 쓰게 사건 목록에 판정을 붙여 다시 씀
                        n_ = judge_events(events, emap, dmap)
                        db.collection(coll("eventsets")).document(str(run_id)).update({"events": events})
                        log(f"   사건 목록에 재료 줄 · 사슬 붙임: 사건 {n_}개 · 사슬 {sum(1 for e in events if e.get('chain'))}개")
                    except Exception as e:
                        log(f"   사건 목록에 판정을 못 붙임 ({type(e).__name__})")
                stats["blogFacts"] = n
                log(f"   블로그 사건별 사실: 사건 {n}개(글 이어 붙임 {len(links)}개) → 문서 {parts}개, 오래된 문서 {prune_headlines(blog_db, now, 'facts')}개 지움")
                b = write_facts.last
                log(f"   3곳 이상 사건 {b['big']}개: 2곳 이상 사실 줄 1줄 이하 {b['oneLine']}개 · 보통 {b['median']}줄 · 가장 많은 {b['max']}줄")
                if not US:
                    log(f"   1급 한 곳(67절): 실을 수 있는 사건 {b['eligibleEvents']}개, 1급 한 곳이라 실린 줄 {b['one']}개(사건 {b['oneEvents']}개), "
                        f"숫자 값이 달라 뺀 줄 {b['conflict']}개")
            except Exception as e:                        # 블로그 저장소가 안 돼도 수집은 이어 간다
                log(f"   블로그 사건별 사실을 못 씀 ({type(e).__name__})")
            if not US:                                    # 미국 회차는 시장 전망을 쓰지 않는다
                try:                                          # 시장 전망 (25절 R34, 지난 EVENT_HOURS 기사로 출처를 센다)
                    items = build_outlooks(arts, same)
                    parts = write_outlooks(blog_db, run_id, items, now)
                    stats["blogOutlooks"] = len(items)
                    log(f"   블로그 시장 전망: {len(items)}건(본문 확인 {sum(1 for x in items if x['verified'])}건, "
                        f"두 곳 이상 {sum(1 for x in items if x['sources'] >= 2)}건) → 문서 {parts}개, "
                        f"오래된 문서 {prune_headlines(blog_db, now, 'outlooks')}개 지움")
                except Exception as e:
                    log(f"   블로그 시장 전망을 못 씀 ({type(e).__name__})")
        stats["stage"] = "끝"
    except llm.LLMError as e:
        stats["llmError"] = str(e)
        log(f"Gemini 실패({stats['stage']} 단계): {e}")
        raise
    finally:
        stats["requests"] = net.stats["requests"]
        stats["llm"] = {"calls": llm.stats["calls"], "byModel": llm.stats["byModel"], "errors": llm.stats["errors"],
                        "tokensIn": llm.stats["tokensIn"], "tokensOut": llm.stats["tokensOut"]}
        stats["startedAt"], stats["finishedAt"] = now, datetime.now(timezone.utc)
        run_ref.set(stats)
        log(f"끝난 시각 {datetime.now(KST):%H:%M} KST" + (" (가벼운 회차)" if LIGHT else "") + (" (미국 회차)" if US else "") + " · "
            f"사이트 요청 {net.stats['requests']}번, Gemini 호출 {llm.stats['calls']}번 {llm.stats['byModel']}"
            + (f", 오류 {llm.stats['errors']}" if llm.stats["errors"] else ""))


if __name__ == "__main__":
    main()
