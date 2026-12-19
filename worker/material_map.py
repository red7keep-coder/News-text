"""재료 지도 줄 번호 (62절 R85 · R87, 블로그 요청 2026-12-13): 기사 · 사건마다 map_line · map_who · map_cand · map_by.

순서 세 단계 (방송 수집기 News-sub 와 같은 규칙 · 같은 줄 번호 — 줄 번호 · 프롬프트 · 검수는 62절 부록 그대로, 바꾸지 않는다)
  1. 파이썬: PRE 가운데 한 줄만 걸리면 AI 에 보내지 않고 그 줄(map_by '파이썬'). 둘 이상이면 AI 로.
     종목 이름을 가린 뒤 찾고, 낱말은 어절 첫머리에서만(WB).
  2. AI: 40건씩, PROMPT 그대로(73절: [한국 사건 + 사실] 규칙 한 줄 더함, 사건은 사실 줄을 같이 줌) · temperature 0 · JSON. 같은 글(같은 사건)은 한 번만 보내고 결과를 나눠 쓴다.
     앞 회차에서 받은 답(material_map 컬렉션, CACHE_DAYS)은 다시 묻지 않는다.
  3. 파이썬 검수(check): 걸린 글만 한 번 더 — 글 뒤에 '(앞 답 고칠 것: <까닭>)'. 그래도 걸리면 map_line '' · map_by 'AI 실패'.
공개 로그에는 건수 · 호출 수만 (글 · 답은 찍지 않는다).
"""
import hashlib
import os
import re
from collections import Counter, OrderedDict
from datetime import timedelta

import llm

BATCH = 40
CACHE_DAYS = 7
MAX_OUT = 4000
# 블로그 시험 모델 = Gemini 3.1 Flash Lite (62절). 한도가 막히면 다음 모델로 — 실제 답한 모델을 map_by 에 적는다
MODELS = [m.strip() for m in (os.environ.get("GEMINI_MAP_MODELS") or "gemini-3.1-flash-lite,gemini-3.5-flash-lite").split(",")
          if m.strip()]

LINES = """A1-1 정기 실적 발표 · 실적 예상 대비 · 실적과 함께 낸 전망
A1-2 실적 철이 아닌 때 회사가 전망을 바꾸거나 미리 알림
A1-3 회사의 중장기 목표(몇 년 뒤 매출 · 이익 · ROE 목표, 비전 20XX)
A1-4 실적 수준 — 매출 · 이익이 늘고 있나(분기 재무 흐름)
A2-1 정기 판매 발표(월 판매량 · 분기 인도량)
A2-2 회사가 정한 값(제품 가격 · 요금 · 대출금리 · 수수료) 인상 · 인하
A2-3 점유율 · 흥행 · 판매 순위(남이 낸 통계)
A3 수주 · 공급 계약 체결 · 해지
A4 회사끼리 제휴 · 협력 · MOU · 공동 개발
A5 회사의 투자 · 증설 · 공장 · 데이터센터 짓기 결정
A6 신제품 · 새 서비스 · 신기술 공개 · 출시 · 양산
A7-1 의약품 · 의료기기의 임상 결과 · 허가 결정(FDA · 식약처 · EMA)
A7-2 학회 · 논문 발표
A7-3 의약품 · 의료기기가 아닌 인허가(통신 인증 · 원전 재가동 · 금융업 인가 · 사업 면허)
A8-1 인수 · 합병 — 인수당하는 쪽
A8-2 인수 · 합병 — 인수하는 쪽
A8-3a 회사분할 · 분사
A8-3b 자산 · 사업부 · 지분 매각
A8-3c 사업 접기 · 철수
A9-1 주식 발행(유상증자 · 전환사채 · 신주인수권부사채)
A9-2 빚 조달(회사채 · 차입)
A9-3 주주환원(자사주 · 배당) · 주식 수 바꾸기(분할 · 병합 · 무상증자 · 감자)
A10 대주주 · 임원 지분 사고팔기 · 경영권 분쟁 · 공개매수
A11-1 대표 · 회장 · CEO 교체 · 선임 · 사임 · 별세
A11-2 그 밖 임원 인사 · 조직 개편 · 사명 변경 · 본사 이전
A12 지배구조 · 경영진 논란 · 내부 갈등
A13 노사 · 파업 · 감원 · 희망퇴직 · 채용
A14 사고 · 해킹 · 개인정보 유출 · 화재 · 생산 · 가동 · 건설 중단 · 리콜 · 재가동
A15-1 예정된 판결 · 선고 · 결정
A15-2 회사가 당한 수사 · 압수수색 · 기소 · 제소 · 손해배상 소송
A15-3 한 회사를 겨냥한 규제 · 과징금 · 제재
A16-1 회계 문제(재무제표 고침 · 감사인 변경 · 감사의견)
A16-2 상장 유지 위험(관리종목 · 거래정지 · 상장폐지 · 회생 · 파산)
A16-3 신규 상장 · 자회사 상장 · 공모 · 상장 철회
A16-4 풍문 해명 · 조회공시 답
A17 정부가 특정 회사를 지원(국책 과제 선정 · 보조금 · 정책 자금)
A18 회사의 수상 · 인증 획득 · 평가 등급 · 순위
A19 회사의 신사업 · 새 시장 진출
A20 다른 회사 지분 투자 · 출자 · 합작
A21 재무 상태 · 유동성 위기 · 손상 · 자본잠식
A22 회사 대표 · CEO · 경영진의 발언 · 경영 방침
A23-1 지수 편입 · 편출(코스피200 · MSCI · S&P 500 등)
A23-2 보호예수 · 의무보유 해제
A24 회사가 협력사 · 가맹점 · 대리점을 지원
B1 시장 전체 흐름(지수 마감 · 개장 시황)
B2-1 경제 지표 발표(물가 · 고용 · 성장률 · 수출입 · 소비)
B2-2 중앙은행의 기준금리 결정
B2-3 중앙은행 긴급 회의 · 비정기 조치
B2-4 시장 금리 · 국채 금리 · 환율 움직임
B2-5 기관의 경제 전망(IMF · OECD · 정부 · 연구소 성장률 전망)
B3-1 원자재 · 가상자산 시세(유가 · 금 · 구리 · 비트코인)
B3-2a 업계 경기 조사(BSI)
B3-2b 업계 통계 발표(생산 · 수출 · 출하 통계)
B3-2c 업계 수익성(업종 전체 이익률)
B3-3 뉴스 속 업황(업계 수요 · 제품 값 · 공급 부족 · 사이클)
B4 업계 전체에 걸리는 정책 · 규제 · 법안 · 관세 · 수출 통제
B5-1 경쟁사에 생긴 일이 이 회사에 미침
B5-2 거래처(고객 · 공급사)에 생긴 일이 이 회사에 미침
B5-3 해외 같은 업종 회사의 일
B6 업계 공통 사건으로 여러 회사가 함께 수혜 · 피해(직격탄)
B7-1 전쟁 · 충돌 · 공습 · 휴전
B7-2 나라 사이 협정 · 정상회담 · 외교 · 통상 합의
B8-1 중앙은행 인사(총재 · 의장 · 위원)의 발언
B8-2 미국 대통령의 발언 · 글 · 조치
B8-3 그 밖 정부 · 정치 인물(장관 · 총리 · 의원)의 발언
B9 증시 제도 · 증시 부양책 · 주식 세금
B10 나라 살림(예산 · 국채 발행 · 셧다운 · 국가 신용등급)
B11 부동산 시장 · 집값 · 부동산 정책
C② 증권사 · 투자은행의 투자의견 · 종목 추천 · 유망주 선정
C③ 증권사 목표주가 변경
C④ 증권사 실적 추정치 변경 · 컨센서스
C⑤ 신용평가사의 회사 신용등급 변경
C⑥ 외국인 · 기관 · 개인 투자자의 사고팔기
C⑦ 지수 전망 · 투자 전략(증권사 · 기관이 시장 전체를 보는 말)
C⑧ 테마 · 관련주 · 수혜주 묶음 기사 · 업종 사이 돈 이동
C⑨ 신용잔고 · 예탁금 · 공매도 잔고
C⑨-1 파생 시장(선물 · 옵션 사고팔기 · 풋콜)
C⑩-1 ETF · 펀드 새 상품 · 상품 소식 · 연기금 운용 성과
C⑩-2 ETF 로 들어오고 나간 돈
C⑪-1 유명 투자자 · 큰손의 보유 공개 · 사고판 내역(13F 등)
C⑪-2 유명 투자자의 발언
C⑫ 회사채 · 가산금리 · 부도보험료 · 주가 수준 진단(비싸다 · 싸다)
N1 수급 달력(옵션 · 선물 만기 · 지수 정기 변경 · 배당 기준일 · 연말 매도)
N2 강제 매매(반대매매 · 마진콜 · 강제 청산 · 캐리 트레이드 청산 · ELS 손실 구간)
N3 공매도 투자사 · 언론 탐사팀 · 조사 회사가 직접 낸 보고서(공매도 보고서 · 탐사 보도 · 공급망 점검). 정부 조사 · 의혹 보도는 아님
N4 시장 전체 돌발 사건(전염병 · 자연재해 · 한파 · 금융기관 파산)
N5 한국 · 미국 국내 정치 사건(탄핵 · 계엄 · 선거 · 특검)
N6 해외 시장에서 넘어온 흐름(간밤 뉴욕증시 · 해외 증시 급변)
N7 개인 투자자 쏠림 · 빚투 · 밈 주식 · 숏 스퀴즈
N8 매물 부담(블록딜 · 대량 매각 · 오버행)
이익 실현 오른 뒤 계기 없이 차익 매물"""

PROMPT = """너는 주식 재료 분류기다. 아래 [글]마다 [줄 목록]에서 줄 번호 하나를 고른다.

[판정 순서]
1. 글이 말하는 중심 사건 하나를 찾는다 = 제목이 알리는 '새로 일어난 일'. 배경 설명 · 앞날 예상 · "주가 급등" 같은 반응 문구는 중심이 아니다.
2. 그 일을 한 주체(s)를 고른다: 회사 / 정부(정부 · 국회 · 지자체 · 규제 기관 · 외국 정부 · 국제기구) / 중앙은행 / 증권사(증권사 · 투자은행 · 신용평가사 · 분석가) / 시장(지수 · 투자자 전체) / 없음.
3. 주체와 일에 맞는 줄(l)을 고른다. 회사가 한 일 = A 줄, 회사 밖의 일 = B 줄, 시장과 투자자의 반응 = C 줄.
4. 사건 없이 주가 움직임만 = "C①". 투자 권유 · 추천 목록("~3선" · "살까" · "더 나은 투자처") · 종목 비교 · 시장 규모 전망 보고서 · 인물 신변 · 스포츠 · 연예 · 행사 · 캠페인 · 사회 공헌 = "재료 아님".
5. 서로 다른 두 사건이 같은 무게로 나오면 l = "여럿", c = 후보 줄 2 ~ 3개.
6. 목록 어디에도 맞지 않거나 글만으로 알 수 없으면 l = "모름". 짐작해서 붙이지 않는다.

[헷갈리는 경우 — 꼭 지킨다]
- [방송] 글은 사건이 아니라 방송에서 다룬 주제다(예: "부동산 시장과 신용 여건 압박" = B11). 주제가 가리키는 재료 줄을 고른다. 방송 주제에는 "재료 아님"을 쓰지 않는다 — 투자 권유 · 생활 이야기 · 사회 문제처럼 주식과 상관없는 것만 예외.
- 주가 움직임과 그 까닭이 된 사건이 같이 적혀 있으면 그 사건의 줄을 고른다("매각에 12% 급등" = A8-3b). C① 은 까닭이 된 사건이 하나도 없을 때만.
- 원자재 · 가상자산 시세(유가 · 금 · 구리 · 비트코인) = B3-1, 시장 금리 · 환율 = B2-4, 해외 증시 흐름 = N6. 이런 시세가 중심인 글은 C① 이 아니다 — C① 은 종목 · 지수의 주가 움직임만 적은 글.
- 나라 전체 통계(물가 · 고용 · 성장률 · 소매판매 · 나라 전체 수출입) = B2-1. 한 업계의 통계(반도체 수출 · 자동차 생산 · 업계 출하) = B3-2b.
- [한국 기사]의 "사건:" 이 제목과 다른 일이면 제목을 따른다.
- [한국 사건 + 사실] 글은 사건 이름 아래에 확인된 사실 줄이 붙어 있다. 줄은 사실 줄이 말하는 일로 고른다. 사건 이름과 사실 줄이 서로 다른 일이면 사실 줄을 따른다(사건 이름은 틀릴 수 있다). 사실 줄끼리 서로 다른 두 일이면 "여럿".
- 증권사 · 투자은행이 종목을 유망주로 선정 · 추천 · 최선호주로 꼽음 = C② (A18 수상이 아니다). 목표주가 = C③.
- 소송 · 손해배상 청구를 당함 = A15-2. 판결 · 선고 = A15-1. 과징금 · 제재 = A15-3. 개인정보 유출 자체 = A14.
- 공장 · 데이터센터의 건설 중단 · 가동 중단 = A14. A5 는 회사가 돈을 넣어 짓거나 늘리기로 한 결정만.
- 은행 · 카드사 · 보험사가 대출금리 · 수수료 · 요금을 바꿈 = A2-2. 중앙은행의 기준금리 결정 = B2-2. 시장 금리 · 환율 움직임 = B2-4.
- 정부 · 지자체 · 공공기관의 사업 · 지원 정책 = B4. 정부 지원을 특정 회사가 받음 = A17.
- 나라끼리의 협력 · 정상회담 = B7-2. A4 는 회사끼리만.
- 증자 대금 납입 · 전환사채 발행 = A9-1. 회사가 남의 회사 지분을 삼 = A20(경영권을 사면 A8-2).
- 말이 중심인 글: 회사 대표 · CEO = A22, 장관 · 정치인 = B8-3, 미국 대통령 = B8-2, 중앙은행 인사 = B8-1, 유명 투자자 = C⑪-2.
- 업계 전체 수요 · 제품 값 · 업황 = B3-3. 한 사건으로 여러 회사가 함께 피해 · 수혜 = B6. '관련주 · 테마주'로 묶은 기사 = C⑧.
- 외국의 국내 정치(다른 나라 선거 · 정권 교체)는 N5 가 아니다 — B7-2 또는 재료 아님.
- 회사가 연루된 의혹 · 스캔들 = A12, 수사 · 기소 · 조사로 이어진 것 = A15-2.
- 회사가 배당 · 자사주를 발표함 = A9-3. 배당주 소개 · 배당 수익률 비교 글 = 재료 아님.
- 기사 끝의 증권사 · 언론사 이름은 주체가 아니다(예: "...수혜 전망-밸류파인더").

[줄 목록] (줄 번호 + 뜻)
{lines}
C① 사건 없이 주가 움직임만 적은 글

[출력] JSON 하나만, 다른 글 없이:
{{"r":[{{"i":"글 번호","s":"주체","l":"줄 번호","c":[]}}]}}
- 모든 글 번호를 한 번씩, 받은 차례대로. c 는 l 이 "여럿"일 때만 채운다.
- l 은 [줄 목록]의 줄 번호 그대로(예: "A8-3b", "C②") 또는 "C①" · "재료 아님" · "여럿" · "모름".
- s 는 회사 · 정부 · 중앙은행 · 증권사 · 시장 · 없음 중 하나.

[글]
{items}"""

LINE_IDS = [re.match(r"^(이익 실현|\S+)", l).group(1) for l in LINES.split("\n")]
EXTRA = ["C①", "재료 아님", "여럿", "모름"]
WHO = ["회사", "정부", "중앙은행", "증권사", "시장", "없음"]

WB = r"""(?:(?<=^)|(?<=[\s·,\'"‘’“”…()\[\]/\-<>「」『』:;!?…0-9]))"""
PRE = [
    ("C③", r"목표(주)?가\S{0,2} (상향|하향|유지|제시|올려|내려)"),
    ("C②", r"투자의견\S{0,2} (상향|하향)|커버리지 개시"),
    ("A9-1", r"유상증자|전환사채|신주인수권부사채"),
    ("A9-3", r"자사주\S{0,2} (매입|소각|취득)|무상증자|현금배당"),
    ("A7-1", r"FDA (승인|허가)|품목허가|임상 ?[123]상"),
    # A14(개인정보 유출 · 해킹)는 64절 R90 으로 뺌 — 정부 규제 · 과징금 · 보안 정책 글까지 회사 사고로 정해서. AI 가 판정한다
    ("B2-1", r"소비자물가|CPI|비농업|실업률"),
    ("A3", r"단일판매|공급계약 체결|규모 수주"),
    ("재료 아님", r"FA 계약|입단|보상선수|프로야구|K리그"),
    ("재료 아님", r"\S*\s?시장(\s규모)?\S{0,2} .{0,25}\d{4}년(까지)?.{0,40}(달러|원)\s?(규모|전망|성장|도달|기록)"),
]
PRE = [(line, re.compile(WB + "(?:" + rx + ")")) for line, rx in PRE]
# 파이썬이 정한 줄의 주체 (62절에 따로 없어 줄 뜻대로: 증권사 줄 · 회사 줄 · 지표 = 정부 · 재료 아님 = 없음)
PRE_WHO = {"C③": "증권사", "C②": "증권사", "B2-1": "정부", "재료 아님": "없음"}

PERSON = [
    ("B8-1", re.compile(r"연준|Fed|FOMC|파월|워시|한은|한국은행|금통위|총재|중앙은행|ECB|BOJ|일본은행|인민은행|영란은행"),
     "글에 중앙은행 인물이 없으니 B8-1 이 아니다"),
    ("B8-2", re.compile(r"트럼프|대통령|백악관"), "글에 미국 대통령이 없으니 B8-2 가 아니다"),
    ("B2-2", re.compile(r"연준|Fed|FOMC|한은|한국은행|금통위|중앙은행|ECB|BOJ|일본은행|기준금리|인민은행|영란은행"),
     "글에 중앙은행이 없으니 B2-2 가 아니다"),
]

stats = Counter()


def mask(text, names):
    """종목 이름을 가린다 (회사 이름 속 낱말을 걸지 않게). names 는 긴 것부터."""
    for n in names:
        if n in text:
            text = text.replace(n, "□")
    return text


def pre_line(text, names):
    hits = {line for line, rx in PRE if rx.search(mask(text, names))}
    return hits.pop() if len(hits) == 1 else None


def check(ans, ids, texts):
    """AI 답 → ({글 번호: 답}, {글 번호: 까닭}). 걸린 글은 답에 넣지 않는다 (62절 검수)."""
    probs, out = {}, {}
    rows = llm.json_rows(ans, "r")                  # {"r":[...]} · 맨 위 목록 꼴 둘 다 (3.1 lite 가 [...] 로 답함)
    if rows is None:
        return {}, {i: "답 꼴이 {\"r\":[...]} 이 아니었다" for i in ids}
    seen = Counter(str(r.get("i")) for r in rows if isinstance(r, dict))
    for r in rows:
        if not isinstance(r, dict):
            continue
        i, l, s, c = str(r.get("i")), r.get("l"), r.get("s"), r.get("c") or []
        if i not in ids:
            continue                                        # 없는 글 번호: 그 줄은 버린다
        if seen[i] > 1:
            probs[i] = "같은 글 번호가 두 번 나왔다"
        elif l not in LINE_IDS + EXTRA:
            probs[i] = f"줄 목록에 없는 줄 {l}"
        elif s not in WHO:
            probs[i] = f"없는 주체 {s}"
        elif l == "여럿" and (not isinstance(c, list) or len(c) < 2 or any(x not in LINE_IDS + ["C①"] for x in c)):
            probs[i] = "여럿인데 후보 줄이 2개 미만이거나 목록에 없다"
        elif any(l == line and not rx.search(texts[i]) for line, rx, _ in PERSON):
            probs[i] = next(why for line, rx, why in PERSON if l == line)
        elif l == "B2-2" and s != "중앙은행":
            probs[i] = f"B2-2 인데 주체가 {s}"
        elif l.startswith("A") and s in ("정부", "중앙은행", "시장") and l not in ("A15-2", "A15-3", "A17"):
            probs[i] = f"회사 줄 {l} 인데 주체가 {s}"
        elif l in ("C②", "C③", "C④", "C⑤") and s not in ("증권사", "회사"):
            probs[i] = f"증권사 줄 {l} 인데 주체가 {s}"
        else:
            out[i] = {"map_line": l, "map_who": s, "map_cand": list(c) if l == "여럿" else []}
    for i in ids:
        if i not in out and i not in probs:
            probs[i] = "답에서 빠졌다"
    return out, probs


def _ask(units):
    """units: [{id, src, text}] → {id: 답}. 걸린 글만 까닭을 붙여 한 번 더, 그래도 걸리면 빠진다 (AI 실패)."""
    got, hint, pending = {}, {}, units
    for attempt in (1, 2):
        body = "\n".join(f"{u['id']}. [{u['src']}] {u['text']}" + (f" (앞 답 고칠 것: {hint[u['id']]})" if u["id"] in hint else "")
                         for u in pending)
        ids = {u["id"] for u in pending}
        try:
            ans = llm.generate_json(PROMPT.format(lines=LINES, items=body), max_out=MAX_OUT, models=MODELS, temperature=0)
            model = llm.stats.get("lastModel", MODELS[0])
        except llm.LLMError:
            stats["callFailed"] += 1
            break
        stats["calls"] += 1
        ok, probs = check(ans, ids, {u["id"]: u["text"] for u in pending})
        for i, r in ok.items():
            got[i] = dict(r, map_by=model)
        if attempt == 2:
            stats["afterRetry"] += len(ok)
        pending = [u for u in pending if u["id"] in probs]
        hint = probs
        if not pending:
            break
        stats["retried"] += len(pending)
    return got


def _cache_get(db, keys):
    if db is None or not keys:
        return {}
    refs = {k: db.collection("material_map").document(hashlib.sha1(k.encode()).hexdigest()[:24]) for k in keys}
    out = {}
    for snap in db.get_all(list(refs.values())):
        if snap.exists:
            d = snap.to_dict()
            if d.get("key") in refs:
                out[d["key"]] = {k: d[k] for k in ("map_line", "map_who", "map_cand", "map_by")}
    return out


def _cache_put(db, rows, now):
    if db is None or not rows:
        return
    items = list(rows.items())
    for s in range(0, len(items), 400):
        batch = db.batch()
        for k, r in items[s:s + 400]:
            batch.set(db.collection("material_map").document(hashlib.sha1(k.encode()).hexdigest()[:24]),
                      dict(r, key=k, at=now))
        batch.commit()


def prune(db, now):
    from google.cloud.firestore_v1.base_query import FieldFilter
    old = list(db.collection("material_map").where(filter=FieldFilter("at", "<", now - timedelta(days=CACHE_DAYS)))
               .select(["at"]).stream())
    for d in old:
        d.reference.delete()
    return len(old)


def norm(s):
    return re.sub(r"\W", "", s or "")


def unit_of_headline(title, event):
    """[한국 기사] 꼴 (62절 R85): 같은 사건은 한 단위 — 열쇠 = 사건 이름(없으면 제목)."""
    text = f"{title} / 사건: {event}" if event and event != title else title
    return "kr|" + norm(event or title), "한국 기사", text


def unit_of_event(event):
    return "한국 사건|" + norm(event), "한국 사건", event


def unit_of_event_facts(event, facts):
    """73절: 사건 이름 + 블로그로 보내는 사실 줄로 줄을 고른다(시험: 줄 맞음 32 → 46 / 50). 열쇠에 사실 줄을 넣어
    사실이 바뀌면 다시 묻는다. facts: 사실 문장들."""
    facts = [f for f in facts if f][:6]
    if not facts:
        return unit_of_event(event)
    body = " / ".join(f"F{j}. {f[:200]}" for j, f in enumerate(facts, 1))
    key = "한국 사건F|" + norm(event) + "|" + hashlib.sha1("|".join(facts).encode()).hexdigest()[:12]
    return key, "한국 사건 + 사실", f"사건: {event} || 사실: {body}"


def label(units, names, db=None, now=None):
    """units: {열쇠: (출처, 글)} → {열쇠: {map_line, map_who, map_cand, map_by}}. 실패해도 회차를 멈추지 않는다.
    names: 가릴 종목 이름들."""
    names = sorted({n for n in names if n and len(n) >= 2}, key=len, reverse=True)
    res, ask = {}, OrderedDict()
    for k, (src, text) in units.items():
        line = pre_line(text.split(" || 사실:")[0], names)     # 73절: 파이썬 낱말은 사건 이름에만 (사실 줄 속 배경 낱말에 안 걸리게)
        if line:
            res[k] = {"map_line": line, "map_who": PRE_WHO.get(line, "회사"), "map_cand": [], "map_by": "파이썬"}
            stats["python"] += 1
        else:
            ask[k] = (src, text)
    try:
        cached = _cache_get(db, list(ask))
    except Exception as e:                                  # 캐시가 안 돼도 묻기는 한다
        stats["cacheError"] += 1
        cached = {}
    for k, r in cached.items():
        res[k] = r
        stats["cached"] += 1
    todo = [k for k in ask if k not in cached]
    new = {}
    for s in range(0, len(todo), BATCH):
        part = todo[s:s + BATCH]
        units_ = [{"id": str(j + 1), "src": ask[k][0], "text": ask[k][1]} for j, k in enumerate(part)]
        got = _ask(units_)
        for j, k in enumerate(part):
            r = got.get(str(j + 1))
            if r:
                new[k] = r
                stats["ai"] += 1
            else:
                stats["failed"] += 1
    res.update(new)
    try:
        _cache_put(db, new, now)
    except Exception:
        stats["cacheError"] += 1
    for k in units:
        res.setdefault(k, {"map_line": "", "map_who": "", "map_cand": [], "map_by": "AI 실패"})
    return res
