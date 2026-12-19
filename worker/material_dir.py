"""재료 방향 — 대상마다 (73절, News-text-doc material-direction/dir_v2.py 를 회차 코드로 옮김, 2026-12-18).

AI 는 '무엇이 어떻게 움직였나'만 답한다(act · obj · base · stance · view · who · sector + 근거 사실 번호 f).
주가 방향은 파이썬이 재료 줄(map_line) · 대상으로 재료 지도 8절 표에 따라 정한다 (73-3절 규칙).
대상 = 종목(코드) · 업종(SECTORS) · '시장' 셋만. 방향 = up · down · 없음 · 모름 · 유보(부인 · 미확정 해명, hold_until).

  순서: 사건마다 [사건 이름 · 재료 줄 · 블로그로 보내는 사실 줄 F1 ~ F4] → AI(BATCH 건씩, temperature 0)
        → 검수(check) 걸린 사건만 까닭을 붙여 한 번 더 → 대조(guard) · 8절 규칙(directions)
        같은 (재료 줄 · 사건 이름 · 사실 줄) 답은 material_dir 컬렉션에 CACHE_DAYS 동안 두고 다시 묻지 않는다.
  실패해도 회차를 멈추지 않는다: AI 실패 사건은 [{dir: 모름, why: AI 실패}].
  공개 로그에는 건수 · 호출 수만 (사건 · 사실 · 답은 찍지 않는다).

규칙 낱말(DENY · UNDEC · SOFT · FINAL)은 블로그 disclosure_read.py 와 두 곳 같이 고친다.
"""
import hashlib
import os
import re
from collections import Counter
from datetime import timedelta

import llm

BATCH = 25
CACHE_DAYS = 7
MAX_OUT = 8000
MODELS = [m.strip() for m in (os.environ.get("GEMINI_DIR_MODELS") or "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")
          if m.strip()]
stats = Counter()

ACTS = ["올림", "내림", "그대로", "맺음", "깸", "승인", "불허", "발생", "정상화", "출시", "연기",
        "받음", "잃음", "시작", "철회", "물러남", "없음"]
OBJS = ["물가", "고용·성장·소비", "기준금리", "시장금리", "환율", "유가", "금·원자재", "집값", "대출",
        "실적", "회사 전망", "기관 전망", "투자의견·목표가", "점유율·순위", "주가·지수", "기타", ""]
STANCES = ["죄기", "풀기", "압박", "지원", "없음"]
VIEWS = ["좋음", "나쁨", "없음"]
BASES = ["예상", "앞값", "없음"]
SECTORS = ["반도체", "금융", "건설", "에너지", "항공", "화학", "조선", "자동차", "바이오", "통신", "유통",
           "AI·소프트웨어", "철강", "방산", "화장품", "게임", "수출", ""]

PROMPT = """너는 주식 뉴스의 사건마다 '무엇이 어떻게 움직였나'만 적는다. 주가가 오를지 내릴지는 적지 않는다(파이썬이 정한다).

[입력] 사건마다: 번호 · 사건 이름 · 재료 줄(이미 정해짐) · 사실 줄 F1, F2, ...
[규칙]
1. 사건 이름이 아니라 사실 줄로 답한다. 사건 이름과 사실이 어긋나면 사실을 따른다. 사실끼리 서로 어긋나면 act "없음".
   act "없음"은 사실 줄에 일어난 일이 정말 하나도 없을 때만 쓴다. 공개 · 발표 · 체결 · 착수처럼 무슨 일이든 있으면 아래 목록에서 가장 가까운 것을 고른다.
2. f = 답의 근거가 된 사실 번호(숫자 목록). act 가 "없음"이 아니면 반드시 하나 이상.
3. act — 사실에서 일어난 일 하나:
   올림 · 내림 · 그대로 = 어떤 값이나 평가가 오르내림(obj 에 무엇인지 · base 에 무엇과 견줬는지)
   맺음(계약 · 제휴 · 협정 · 인수 합의 · 타결) · 깸(해지 · 결렬 · 무산) · 승인 · 불허 · 발생(사고 · 파업 · 유출 · 제재 · 수사가 생김)
   정상화(재가동 · 복구) · 출시(제품 · 기술 · 서비스 · 소재를 공개 · 출시 · 양산 · 실증 · 개발 · 발굴함) · 연기(미룸 · 중단) · 받음(상 · 인증 · 지원 · 순위 1위) · 잃음
   시작(새 사업 · 진출 · 매입 · 투자 · 소각 · 착수를 시작함) · 철회(계획을 거둠 · 보도나 요구를 부인 · 해명함) · 물러남(대표 사임 · 별세) · 없음
4. obj — act 가 올림 · 내림 · 그대로일 때만: 물가 · 고용·성장·소비 · 기준금리 · 시장금리 · 환율 · 유가 · 금·원자재 · 집값 · 대출 · 실적 · 회사 전망 · 기관 전망 · 투자의견·목표가 · 점유율·순위 · 주가·지수 · 기타
   - 중앙은행 금리를 올리거나 내린다는 전망 · 결정은 obj "기준금리"(기관이 낸 전망이어도). 인상 전망 · 인상 시점을 앞당김 = 올림, 인하 전망 · 인상을 미룸 = 내림.
   - 증권사가 목표주가 · 투자의견을 바꿈 = obj "투자의견·목표가". 기관이 지수 목표치 · 성장률 전망을 바꿈 = "기관 전망".
5. base — 올림 · 내림일 때 무엇과 견줬나: "예상"(예상 · 전망치 · 컨센서스보다) · "앞값"(전월 · 전년 · 기존 값보다) · "없음"(견준 값이 사실에 없음).
   올림 · 내림은 사실에 '올렸다 · 낮췄다 · 상승 · 하락 · 증가 · 감소 · 상향 · 하향 · 인상 · 인하'처럼 움직임이 글자로 있을 때만 쓴다(값만 있고 움직임 글자가 없으면 올림 · 내림 대신 다른 act 나 "없음"). 이 조건은 올림 · 내림에만 걸린다.
6. stance — 정책 · 규제 · 정부나 인물의 말일 때: 죄기(규제 강화 · 한도 축소 · 세금) · 풀기(완화 · 한도 확대) · 압박(대상에 불리한 요구 · 위협) · 지원(대상에 유리한 지원 · 해명으로 압박을 거둠) · 없음
7. view — 사실 줄이나 발언 안에 회사 · 주가에 '좋다(호재 · 수혜 · 이익 개선)' 또는 '나쁘다(부담 · 우려 · 악재)'는 평가가 글자로 있을 때만 좋음 · 나쁨. 회사가 스스로 하는 다짐 · 홍보 말은 평가가 아니다. 없으면 "없음".
8. who — 사건의 주인공 회사 이름(사실 줄에 나온 그대로). 시장 전체 · 업계 전체 · 나라 일이면 "".
9. sector — 업계 전체 일이거나 영향을 받는 업종이 사실에 드러나면 하나: {sectors}. 아니면 "".

[출력] JSON 하나만:
{{"r":[{{"i":"번호","who":"","act":"","obj":"","base":"","stance":"","view":"","sector":"","f":[1]}}]}}
모든 사건을 한 번씩, 받은 차례대로.

[사건]
{items}"""


def item_text(ev):
    out = [f"{ev['g']}. 사건: {ev['event']} [재료 줄 {ev['map_line'] or '없음'}]"]
    for j, f in enumerate(ev["facts"], 1):
        q = f" ⟨{f['quote']['who']}: {f['quote']['text'][:120]}⟩" if f.get("quote") and f["quote"].get("text") else ""
        st = " (검토 중)" if f.get("stage") == "discussing" else ""
        out.append(f"  F{j}. {f['what']}{q}{st}")
    return "\n".join(out)


def build_prompt(evs):
    return PROMPT.format(sectors=" · ".join(s for s in SECTORS if s), items="\n".join(item_text(e) for e in evs))


# ---------- 검수 ----------
MOVE_WORDS = re.compile(r"앞당|미뤘|미룬|올|오르|오른|웃돌|밑돌|내렸|내린|낮춘|낮췄|내리|내려|낮|높|상승|하락|증가|감소|늘|줄|상향|하향|인상|인하|개선|악화|둔화|급감|급증|확대|축소|앞당|떨어|뛰|보합|%")
UPWORD = re.compile(r"상승|증가|상향|인상|올라|올렸|늘었|늘어|개선|확대|급증|높였")
DOWNWORD = re.compile(r"하락|감소|하향|인하|내렸|내려|낮췄|줄었|줄어|악화|축소|급감|둔화|떨어")


def check(ans, evs):
    """AI 답 → ({번호: 답}, {번호: 까닭}). 걸린 것은 답에 넣지 않는다."""
    byid = {e["g"]: e for e in evs}
    rows = llm.json_rows(ans, "r")                     # {"r":[...]} · 맨 위 목록 꼴 둘 다 (12-18)
    if rows is None:
        return {}, {i: "답 꼴이 다름" for i in byid}
    ok, probs = {}, {}
    for r in rows:
        if not isinstance(r, dict) or str(r.get("i")) not in byid:
            continue
        i = str(r["i"]); ev = byid[i]
        f = [int(m.group()) for n in (r.get("f") or []) for m in [re.search(r"\d+", str(n))] if m]   # 1 · "1" · "F1"
        act, obj = r.get("act"), r.get("obj") or ""
        if act not in ACTS:
            probs[i] = f"없는 act {act}"
        elif obj not in OBJS or (r.get("stance") or "없음") not in STANCES or (r.get("view") or "없음") not in VIEWS \
                or (r.get("sector") or "") not in SECTORS or (r.get("base") or "없음") not in BASES:
            probs[i] = "목록에 없는 값"
        elif act != "없음" and (not f or any(n < 1 or n > len(ev["facts"]) for n in f)):
            probs[i] = "근거 사실 번호가 없거나 범위 밖"
        elif act == "없음" and any(n < 1 or n > len(ev["facts"]) for n in f):   # 12-19: '없음' 답의 범위 밖 번호가 guard 를 멈췄다
            f = [n for n in f if 0 < n <= len(ev["facts"])]
            ok[i] = dict(r, f=f)
        elif act in ("올림", "내림", "그대로") and not obj:
            probs[i] = "올림 · 내림인데 obj 없음"
        else:
            ok[i] = dict(r, f=f)
    for i in byid:
        if i not in ok and i not in probs:
            probs[i] = "답에서 빠짐"
    return ok, probs


def guard(ev, a):
    """파이썬 대조: 근거 사실에 움직임 글자가 없거나, 사건 이름과 근거 사실의 방향 낱말이 어긋나면 '모름' 까닭을 돌려준다."""
    txt = " ".join(ev["facts"][n - 1]["what"] for n in a["f"] if 0 < n <= len(ev["facts"]))
    if a["act"] in ("올림", "내림") and not MOVE_WORDS.search(txt):
        return "근거 사실에 움직임 글자가 없음"
    if a["act"] in ("올림", "내림"):
        name_up, name_dn = UPWORD.search(ev["event"]), DOWNWORD.search(ev["event"])
        f_up, f_dn = UPWORD.search(txt), DOWNWORD.search(txt)
        if (name_dn and not name_up and f_up and not f_dn) or (name_up and not name_dn and f_dn and not f_up):
            return "사건 이름과 근거 사실의 방향이 어긋남"
        if a["act"] == "올림" and f_dn and not f_up or a["act"] == "내림" and f_up and not f_dn:
            return "답과 근거 사실의 방향이 어긋남"
    return None


# ---------- 8절 규칙 ----------
POS = {"올림", "맺음", "승인", "정상화", "출시", "받음", "시작"}
NEG = {"내림", "깸", "불허", "발생", "연기", "잃음", "철회", "물러남"}
FIX_DOWN = {"A12", "A15-2", "A15-3", "A16-1", "A16-2", "A23-2", "N2", "N8", "이익 실현"}
FIX_UP = {"A17", "A19", "B7-2"}
NODIR = {"A11-2", "B1", "C①", "C⑥", "N7", "재료 아님"}
DEF_UP = {"A8-2", "A16-3", "A24"}
DEF_DOWN = {"A8-3b", "A8-3c", "A9-2"}
BY_VIEW = {"A2-2", "A5"}
UNKNOWN = {"A8-3a", "A9-1", "A20", "B10", "B5-1", "C⑩-1", "N1", "N5", "A16-4", "B3-1", "C⑨", "C⑨-1", "C⑫"}
MARKET_LINES = {"B1", "B2-1", "B2-2", "B2-3", "B2-5", "B8-1", "B9", "B10", "C⑦", "C⑨", "C⑨-1", "N1", "N2", "N4", "N5",
                "N6", "B7-1", "B7-2", "B8-2", "B8-3", "C⑪-2"}
SECTOR_LINES = {"B3-2a", "B3-2b", "B3-2c", "B3-3", "B4", "B6", "B11", "C⑧", "C⑩-1", "C⑩-2", "B3-1", "B2-4"}


BADQ = re.compile(r"연체|실업률|실업자|적자|손실|부채비율|공실|미분양|부도|파산|체납|재고")   # 오르면 나쁜 값
# 블로그 요청 · 사용자 결정(12-17): 부인 · 미확정 해명은 방향 대신 '유보' — 진위 · 결과는 뒤 사건과 이어서 판정
DENY = re.compile(r"가짜\s?뉴스|허위 보도|부인했|부인하|부인한|사실무근|사실이\s*아[니님]|오보|부정했|사실과 다르|근거 없는|전혀 없다고")
# 미확정 해명 = 회사 · 당사자가 '확정된 바 없다 · 검토 중이라고 답함' — 정부 · 회사의 정책 '검토 중' 기사 자체는 아님
UNDEC = re.compile(r"(확정|결정|정해진|확인된|구체화된)\s?된?\s?바\s?(가|는)?\s?없|확정되지 않았|결정되지 않았|정해지지 않았|아직 정해진 (것|게) 없")
HOLD_RE = [(re.compile(r"(\d+)\s*개월\s*(?:이내|내)에?\s*재공시"), "months"),
           (re.compile(r"(\d{4})\s*[.년\-]\s*(\d{1,2})\s*[.월\-]\s*(\d{1,2})\s*일?[^.]{0,12}재공시"), "date")]


# 블로그 disclosure_read.py 에서 온 낱말 넷(12-17) — '안 한다 · 계획 없다 · 전달받은 바 없다'. 정부 · 남의 일에도 흔한 말이라
# 사실 줄이 사건의 회사로 시작하거나(본문) 발언한 쪽이 사실 줄 주어일 때(발언)만 건다.
# 고칠 땐 두 곳 같이: 수집기 DENY · UNDEC · SOFT ↔ 블로그 disclosure_read.py DENY
SOFT = re.compile(r"(검토|추진|논의)(하고|한)?\s*(있지|바)\s*(않|없)|(추진|검토|진행|고려)하지\s*않|계획이?\s*없|(전달|통보|제안|요청)(받은|된)\s*바\s*(가\s*)?없")


# 블로그 12-17: 결론이 난 최종 답은 유보 아님(이미 끝난 사실 — 표대로). 고칠 땐 두 곳 같이(블로그 disclosure_read.py FINAL)
FINAL = re.compile(r"최종\s*답변|합의에\s*이르지\s*못")


def hold_fact(f, names=()):
    """부인 · 미확정 해명 줄인가. 사실 줄 본문이 그렇거나, 발언 속에만 있으면 발언한 쪽이 그 사실의 주어일 때만
    (회사 자신의 일을 회사가 '확정된 바 없다'고 답함). 남(공정위 · 정부)의 일에 회사가 반박한 발언은 새 사실이 따로 있는 것."""
    what = f["what"]
    if FINAL.search(what + " " + ((f.get("quote") or {}).get("text") or "")):
        return False
    subj = lambda n: bool(n) and re.match(r"\s*" + re.escape(n) + r"(은|는|이|가|측|의|\s)", what)
    if DENY.search(what) or UNDEC.search(what):
        return True
    if SOFT.search(what) and any(subj(n) for n in names):
        return True
    q = f.get("quote") or {}
    qt, qw = q.get("text") or "", (q.get("who") or "").split(" ")[0]
    return bool(qt and qw and (DENY.search(qt) or UNDEC.search(qt) or SOFT.search(qt)) and subj(qw))


def hold_until(ev):
    """다시 볼 날 — 기사에 'n개월 내 재공시' · 재공시 날짜가 있을 때만. 없으면 ''."""
    import datetime
    for f in ev["facts"]:
        for rx, kind in HOLD_RE:
            m = rx.search(f["what"])
            if not m:
                continue
            if kind == "date":
                return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            try:
                d0 = datetime.date.fromisoformat((ev.get("firstSeen") or "")[:10])
            except ValueError:
                return ""
            mo = d0.month - 1 + int(m.group(1))
            y, mo = d0.year + mo // 12, mo % 12 + 1
            return f"{y:04d}-{mo:02d}-{min(d0.day, 28):02d}"
    return ""


REPORT = re.compile(r"보도|풍문|루머|사실무근|사실이 아니|오보|소문")                          # 부인 · 해명의 대상이 보도 · 풍문일 때만 ▲


def cited(ev, a):
    return " ".join(ev["facts"][n - 1]["what"] for n in a.get("f", []) if 0 < n <= len(ev["facts"]))


CHANGE = re.compile(r"상향|하향|올렸|낮췄|높였|내렸|조정|낮춰|올려|높여|끌어올|끌어내")
TOPEXEC = re.compile(r"대표|회장|부회장|사장|CEO|최고경영자")
PRICE_ONLY = re.compile(r"(주가|지수|ADR|종가|시가총액)[^.]{0,40}(\d[\d,.]*\s?%|포인트)[^.]{0,20}(오른|올라|상승|내린|내려|하락|급등|급락|마감|기록)")
EVENTWORD = re.compile(r"계약|수주|발표|인수|합병|승인|출시|실적|매출|영업이익|공시|소식|우려|기대|힘입|여파|때문|영향|결정")
GOOD_EVENT_LINES = {"A3", "A4", "A6", "A7-3", "A18", "A19", "A20", "A24", "A8-2"}


def act_dir(act):
    return "up" if act in POS else "down" if act in NEG else "모름"


def flip(d):
    return {"up": "down", "down": "up"}.get(d, d)


def main_dir(line, a):
    """(방향, 까닭). 방향 = up · down · 없음 · 모름."""
    act, obj, st, view, base = a["act"], a.get("obj", ""), a.get("stance", "없음"), a.get("view", "없음"), a.get("base", "없음")
    vdir = {"좋음": "up", "나쁨": "down"}.get(view)
    if line in NODIR:
        return "없음", "재료에서 뺌 · 라벨 없음 줄"
    if not line:                                       # 고침 4: 줄이 없는 사건은 방향을 붙이지 않음
        return "모름", "재료 줄 없음"
    if act == "없음" and st == "없음" and not vdir:
        return "모름", "사실에서 일어난 일을 못 읽음"
    if line in FIX_DOWN:
        if act == "철회" and a.get("_report"):
            return "유보", "보도 · 풍문 부인 — 진위는 뒤 사건으로"
        if act == "정상화" or (st in ("풀기", "지원") and act not in NEG):
            return "up", "풀림"
        if act in POS:
            return "모름", "▼ 줄인데 사실의 일은 좋은 쪽(줄과 사실이 어긋남)"
        return ("down", "▼ 줄") if act != "없음" else ("모름", "▼ 줄이지만 일어난 일이 없음")
    if line == "B7-2":                                 # 8절: 맺는 일 ▲ · 깨지면 ▼ — 경고 · 갈등 같은 다른 일은 모름
        return {"맺음": ("up", "협정 · 합의"), "승인": ("up", "합의"), "시작": ("up", "협력 시작"),
                "깸": ("down", "깨짐"), "철회": ("down", "거둠")}.get(act, ("모름", "맺거나 깬 일이 아님"))
    if line in FIX_UP:
        if act in ("깸", "철회"):
            return "down", "깨짐"
        if act in NEG:
            return "모름", "▲ 줄인데 사실의 일은 나쁜 쪽(줄과 사실이 어긋남)"
        return ("up", "▲ 줄") if act != "없음" else ("모름", "▲ 줄이지만 일어난 일이 없음")
    if line in DEF_UP:
        return (vdir or "up"), "본값 ▲" + (" · 평가로 뒤집음" if vdir == "down" else "")
    if line in DEF_DOWN:
        return (vdir or "down"), "본값 ▼" + (" · 평가로 뒤집음" if vdir == "up" else "")
    if line in BY_VIEW:
        return (vdir, "견해") if vdir else ("모름", "견해로 정하는 줄인데 평가 없음")
    if line == "A11-1":
        return ("down", "물러남") if act == "물러남" else ((vdir, "견해") if vdir else ("모름", "새 대표 = 견해"))
    if line == "A13":
        return {"발생": ("down", "파업 · 결렬"), "깸": ("down", "결렬"), "맺음": ("up", "타결")}.get(act, ("모름", "감원 · 채용은 모름"))
    if line == "A1-1":
        if obj == "회사 전망" and act in ("올림", "내림"):
            return act_dir(act), "전망 바꿈"
        return (act_dir(act), "예상 대비") if base == "예상" and act in ("올림", "내림") else ("모름", "예상 대비가 사실에 없음")
    if line == "A1-4":
        return (act_dir(act), "실적이 늘고 · 줄고 있음") if act in ("올림", "내림") and base == "앞값" else ("모름", "실적 숫자만 있고 견줄 값이 없음")
    if line == "A1-3":
        return (act_dir(act), "목표 바꿈") if act in ("올림", "내림") and base == "앞값" else ("모름", "처음 목표 · 견줄 값 없음")
    if line in ("B2-5", "C④", "A1-2") and act in ("올림", "내림") and not CHANGE.search(a.get("_txt", "")):
        return "모름", "처음 낸 전망 · 전망을 바꿨다는 글자가 없음"
    if line in UNKNOWN:
        return "모름", "방향 모름 줄(내용 · 함께 정함)"
    if line in ("B2-1",):
        if obj == "물가" and act in ("올림", "내림"):
            return flip(act_dir(act)), "물가 낮음 = ▲"
        return "모름", "고용 · 성장 · 소비는 시장의 걱정과 함께 정함"
    if line in ("B2-2", "B2-3", "B8-1"):
        if obj in ("기준금리", "시장금리") and act in ("올림", "내림"):
            return flip(act_dir(act)), "금리 내림 = ▲"
        return {"풀기": ("up", "완화"), "죄기": ("down", "긴축")}.get(st, ("모름", "완화 · 긴축이 사실에 없음"))
    if line in ("B4", "B9", "B11"):
        if line == "B11" and obj == "집값":
            return "모름", "집값 자체는 방향 없음"
        r = {"죄기": ("down", "죄는 쪽"), "풀기": ("up", "푸는 쪽"), "지원": ("up", "지원"), "압박": ("down", "압박")}.get(st)
        if r:
            return r
        return (act_dir(act), "정책의 일(승인 · 지정 · 철회)") if act in POS | NEG and act not in ("올림", "내림", "시작") else ("모름", "죄기 · 풀기가 사실에 없음")
    if line in ("B8-2", "B8-3", "C⑪-2", "A22"):
        d = {"압박": "down", "지원": "up", "죄기": "down", "풀기": "up"}.get(st) or vdir
        if d:
            return d, "말의 방향"
        if act == "철회":
            return ("유보", "보도 · 풍문 부인 — 진위는 뒤 사건으로") if a.get("_report") else ("모름", "거둠 · 해명인데 보도 · 풍문 부인이 아님")
        if line == "A22" and act == "시작":
            return "모름", "경영진의 구상 · 제안 — 말에 좋다 · 나쁘다가 없음"
        return (act_dir(act), "말과 함께 실린 일") if act in POS | NEG else ("모름", "말의 방향이 없음")
    if line == "B2-4":
        return "모름", "금리 · 환율은 대상마다 반대(업종으로)"
    if act in ("그대로", "없음"):
        return "모름", f"act {act}"
    if act == "발생" and line in GOOD_EVENT_LINES:
        return "모름", "좋은 일 줄에 사고 · 사건이 옴(줄과 사실이 어긋남)"
    return act_dir(act), "내용으로 정함"


# 고침 3: 8절 덧붙임 — 특허 취득 · 임상 · 품목허가 신청 · 기술 도입 · 공동 연구 = 방향 없음, 학회 발표(A7-2)는 결과가 목표를 채웠나가 글자로 있어야
NOPROC = re.compile(r"특허|임상.{0,8}(신청|계획|진입|착수)|품목\s?허가.{0,6}신청|허가.{0,4}신청|공동\s?연구|기술\s?도입")
PROC_LINES = {"A4", "A6", "A7-1", "A7-2", "A7-3", "A18", "A19"}     # 계약(A3) · 투자 줄에는 걸지 않음
LICENSE = re.compile(r"라이선스|기술\s?수출|계약금|마일스톤")
OUTCOME = re.compile(r"충족|달성|유의|입증|확인했|개선|성공|실패|미달|효과")


def proc_rule(ev, a):
    line = ev["map_line"] or ""
    if line not in PROC_LINES or a is None or a["act"] not in POS:
        return None
    txt = " ".join(ev["facts"][n - 1]["what"] for n in a["f"] if 0 < n <= len(ev["facts"]))
    if NOPROC.search(txt) and not OUTCOME.search(txt) and not LICENSE.search(txt):
        return "없음", "특허 · 신청 · 공동 연구 단계(8절 덧붙임)"
    if line == "A7-2" and not OUTCOME.search(txt):
        return "모름", "학회 발표인데 결과가 목표를 채웠나가 없음"
    return None


def resolve_who(ev, who, f=()):
    """회사 → [(이름, 코드)]. 주인공 하나 + 근거 사실에 태그된 종목들(사실 줄의 stocks — 계열 · 모회사 포함).
    주인공 = AI 이름이 사건 · 사실 stocks 에 있으면 그 종목(코드), 없으면 AI 이름 그대로(코드 없음 = 비상장).
    AI 가 이름을 안 주고 근거 종목도 없으면 사건 stocks 첫째. 블로그는 코드 있는 대상에만 가격을 붙인다."""
    cited = [s for n in f for s in (ev["facts"][n - 1].get("stocks") or [])]
    allst = cited + list(ev.get("stocks") or []) + [s for x in ev["facts"] for s in (x.get("stocks") or [])]
    out = {}
    if who:
        hit = next((s for s in allst if s["name"] in who or who in s["name"]), None)
        out[hit["code"] if hit else "~" + who] = (hit["name"], hit["code"]) if hit else (who, "")
    for s in cited:
        out.setdefault(s["code"], (s["name"], s["code"]))
    if not out and allst:
        out[allst[0]["code"]] = (allst[0]["name"], allst[0]["code"])
    return list(out.values())


def directions(ev, a):
    """사건 하나 → [{대상, 종류, 코드, 방향, 까닭, f}]. 대상은 종목 · 업종 · 시장만."""
    line = ev["map_line"] or ""
    if a is None:
        return [{"target": "", "kind": "", "code": "", "dir": "모름", "why": "AI 실패", "f": []}]
    fs = [ev["facts"][n - 1] for n in a.get("f", []) if 0 < n <= len(ev["facts"])]
    if line == "A11-2" and a["act"] == "물러남" and any(TOPEXEC.search(f["what"]) for f in fs):
        line = "A11-1"; ev = dict(ev, map_line="A11-1")            # 대표 · 회장 · 부회장이 물러나면 대표 변동(▼)
    if fs and all(PRICE_ONLY.search(f["what"]) and not EVENTWORD.search(f["what"]) for f in fs):
        return [{"target": "", "kind": "", "code": "", "dir": "없음", "why": "가격 움직임만 적힌 사실(C① · B1 꼴)", "f": a.get("f", [])}]
    names = {x["name"] for x in (ev.get("stocks") or [])} | {x["name"] for f in fs for x in (f.get("stocks") or [])}
    if line not in NODIR and fs and all(hold_fact(f, names) for f in fs):
        whos = resolve_who(ev, a.get("who", ""), a.get("f", []))
        tg = [{"target": n, "kind": "종목", "code": c} for n, c in whos] if line not in MARKET_LINES | SECTOR_LINES or not whos else []
        if not tg:
            tg = [{"target": "시장", "kind": "시장", "code": ""}] if line in MARKET_LINES else \
                 [{"target": a.get("sector") or "", "kind": "업종" if a.get("sector") else "", "code": ""}]
        hu = hold_until(ev)
        return [dict(t, dir="유보", why="부인 · 미확정 해명 — 진위 · 결과는 뒤 사건과 이어서", f=a.get("f", []), hold_until=hu) for t in tg]
    g = guard(ev, a)
    out = []
    obj, act = a.get("obj", ""), a["act"]
    # 금리 · 유가 · 환율이 움직인 일은 줄과 상관없이 대상마다 반대 (8절 B2-4 · B3-1, 사용자 12-17 예: 시장 ▼ · 금융 ▲)
    if not g and obj in ("기준금리", "시장금리") and act in ("올림", "내림") and line not in NODIR:
        d = act_dir(act)
        out += [{"target": "시장", "kind": "시장", "dir": flip(d), "why": "금리 오름 = 시장 ▼"},
                {"target": "금융", "kind": "업종", "dir": d, "why": "금리 오름 = 금융 ▲"},
                {"target": "건설", "kind": "업종", "dir": flip(d), "why": "금리 오름 = 금리 민감 업종 ▼"}]
    elif not g and obj == "유가" and act in ("올림", "내림"):
        d = act_dir(act)
        out += [{"target": "에너지", "kind": "업종", "dir": d, "why": "유가 오름 = 에너지 ▲"},
                {"target": "항공", "kind": "업종", "dir": flip(d), "why": "유가 오름 = 항공 ▼"},
                {"target": "화학", "kind": "업종", "dir": flip(d), "why": "유가 오름 = 화학 ▼"}]
    elif not g and obj == "투자의견·목표가" and act in ("올림", "내림") and line not in NODIR:
        # 증권사가 한 회사의 목표주가 · 투자의견을 바꾼 일 = 그 회사에 C② · C③ 방향 (줄이 시장 · 업종 줄이어도)
        for name, code in resolve_who(ev, a.get("who", ""), a.get("f", [])) or [("", "")]:
            out.append({"target": name, "kind": "종목" if name else "", "code": code,
                        "dir": act_dir(act) if name else "모름", "why": "증권사 의견 · 목표가"})
    elif not g and obj == "환율" and act in ("올림", "내림"):
        out += [{"target": "수출", "kind": "업종", "dir": act_dir(act), "why": "환율 오름 = 수출 ▲"}]
    else:
        a = dict(a, _report=bool(REPORT.search(cited(ev, a))), _txt=cited(ev, a))
        d, why = ("모름", g) if g and line not in NODIR else (proc_rule(ev, a) or main_dir(line, a))
        if act in ("올림", "내림") and d in ("up", "down") and BADQ.search(cited(ev, a)) and obj not in ("물가", "기준금리", "시장금리"):
            d, why = flip(d), why + " · 오르면 나쁜 값(연체 · 적자 · 손실 …)"
        if line in MARKET_LINES:
            out.append({"target": "시장", "kind": "시장", "dir": d, "why": why})
            if a.get("sector") and line != "B7-1":    # 시장 줄이어도 업종이 사실에 드러나면 그 업종에도 같은 방향
                # (전쟁 · 충돌은 업종마다 반대 — 에너지 · 방산은 시장과 거꾸로 가기 쉬워 따라 붙이지 않는다, 12-18)
                out.append({"target": a["sector"], "kind": "업종", "dir": d, "why": why + " · 드러난 업종"})
        elif line in SECTOR_LINES:
            sec = a.get("sector") or ""
            if sec:
                out.append({"target": sec, "kind": "업종", "dir": d, "why": why})
            else:
                out.append({"target": "", "kind": "", "dir": "모름" if d in ("up", "down") else d,
                            "why": why + " · 업종을 못 정함"})
        else:
            whos = resolve_who(ev, a.get("who", ""), a.get("f", []))
            if not whos:
                out.append({"target": "", "kind": "", "dir": d if d == "없음" else "모름", "why": why + " · 회사를 못 정함"})
            for name, code in whos:
                out.append({"target": name, "kind": "종목", "code": code, "dir": d, "why": why})
    for o in out:
        o.setdefault("code", "")
        if o["dir"] == "유보":
            o["hold_until"] = hold_until(ev)
        o["f"] = a.get("f", [])
    return out




# ---------- 회차에서 부르기 ----------

# 73-6: 업종 이름을 블로그 이름에 맞춤 (블로그 taxonomy.py: GICS 11 업종 · 세부 업종 RECORD_SUBS, 12-18 Claude 가 정함).
# AI 프롬프트 · 8절 규칙은 시험한 이름(SECTORS) 그대로 두고, 블로그로 낼 때만 바꾼다. 값 = (블로그에 낼 이름, GICS 11 업종)
SECTOR_OUT = {
    "반도체": ("반도체", "기술"), "AI·소프트웨어": ("소프트웨어", "기술"), "금융": ("금융", "금융"),
    "에너지": ("에너지", "에너지"), "바이오": ("바이오", "헬스케어"), "항공": ("항공사", "산업재"),
    "방산": ("항공 우주 · 방산", "산업재"), "건설": ("건설", "산업재"), "조선": ("조선", "산업재"),
    "화학": ("화학", "소재"), "철강": ("철강", "소재"), "자동차": ("자동차", "경기 소비재"),
    "유통": ("소매", "경기 소비재"), "화장품": ("화장품", "필수 소비재"), "통신": ("통신", "커뮤니케이션"),
    "게임": ("게임", "커뮤니케이션"), "수출": ("수출", ""),          # 수출 = 여러 업종에 걸친 묶음(환율 규칙) — 위 업종 없음
}


def to_blog(o):
    """판정 한 줄 → 블로그 칸. 업종이면 블로그 이름 · group(GICS 11)."""
    o = {k: v for k, v in o.items() if k != "votes"}
    if o.get("kind") == "업종":
        name, group = SECTOR_OUT.get(o["target"], (o["target"], ""))
        o.update(target=name, group=group)
    return o


def event_input(row, line):
    """블로그로 보내는 사건 줄(collect.blog_event) → 판정 입력. 사실 번호 F1 ~ 는 row['facts'] 차례 그대로(블로그 f 와 같음)."""
    facts = []
    for f in row.get("facts") or []:
        q = f.get("quote") or {}
        facts.append({"what": f.get("what", ""), "stage": f.get("stage", ""), "stocks": f.get("stocks") or [],
                      "quote": {"who": q.get("speaker", ""), "text": q.get("text", "")} if q.get("text") else None})
    return {"event": row.get("event", ""), "map_line": line if line not in ("여럿", "모름", "") else "",
            "facts": facts, "stocks": row.get("stocks") or [], "firstSeen": row.get("firstSeen", "")}


def key_of(ev):
    raw = ev["map_line"] + "|" + ev["event"] + "|" + "|".join(f["what"] for f in ev["facts"])
    return hashlib.sha1(raw.encode()).hexdigest()[:24]


def _ask(evs):
    """evs: [ev(g 붙음)] → {g: 답}. 검수에 걸린 사건만 까닭을 붙여 한 번 더 (material_map 과 같은 한 번 재시도)."""
    got, pending, hint = {}, evs, {}
    for attempt in (1, 2):
        body = [dict(e, event=e["event"] + (f" (앞 답 고칠 것: {hint[e['g']]})" if e["g"] in hint else "")) for e in pending]
        try:
            ans = llm.generate_json(build_prompt(body), max_out=MAX_OUT, models=MODELS, temperature=0)
        except llm.LLMError:
            stats["callFailed"] += 1
            break
        stats["calls"] += 1
        ok, probs = check(ans, pending)
        got.update(ok)
        if not probs:
            break
        pending, hint = [e for e in pending if e["g"] in probs], probs
        if attempt == 1:
            stats["retried"] += len(pending)
    return got


def _cache_get(db, keys):
    if db is None or not keys:
        return {}
    out = {}
    for snap in db.get_all([db.collection("material_dir").document(k) for k in keys]):
        if snap.exists:
            out[snap.id] = snap.to_dict().get("dirs") or []
    return out


def _cache_put(db, rows, now):
    if db is None or not rows:
        return
    items = list(rows.items())
    for s in range(0, len(items), 400):
        batch = db.batch()
        for k, dirs in items[s:s + 400]:
            batch.set(db.collection("material_dir").document(k), {"dirs": dirs, "at": now})
        batch.commit()


def prune(db, now):
    from google.cloud.firestore_v1.base_query import FieldFilter
    old = list(db.collection("material_dir").where(filter=FieldFilter("at", "<", now - timedelta(days=CACHE_DAYS)))
               .select(["at"]).stream())
    for d in old:
        d.reference.delete()
    return len(old)


def label(evs, db=None, now=None):
    """evs: {열쇠: event_input(...)} → {열쇠: [{target, kind, code, dir, why, f, (hold_until)}]}. 실패해도 멈추지 않는다."""
    res, todo = {}, {}
    for k, ev in evs.items():
        todo.setdefault(key_of(ev), []).append(k)
    try:
        cached = _cache_get(db, list(todo))
    except Exception:                                    # 캐시가 안 돼도 묻기는 한다
        stats["cacheError"] += 1
        cached = {}
    for ck, dirs in cached.items():
        for k in todo.pop(ck):
            res[k] = dirs
        stats["cached"] += 1
    order = list(todo)
    new = {}
    for s in range(0, len(order), BATCH):
        part = order[s:s + BATCH]
        batch_evs = [dict(evs[todo[ck][0]], g=str(j + 1)) for j, ck in enumerate(part)]
        got = _ask(batch_evs)
        for e, ck in zip(batch_evs, part):
            a = got.get(e["g"])
            if a is None:
                stats["failed"] += 1
                dirs = [{"target": "", "kind": "", "code": "", "dir": "모름", "why": "AI 실패", "f": []}]
            else:
                stats["ai"] += 1
                dirs = [to_blog(o) for o in directions(e, a)]
                new[ck] = dirs
            for k in todo[ck]:
                res[k] = dirs
    try:
        _cache_put(db, new, now)
    except Exception:
        stats["cacheError"] += 1
    return res


def tally(res):
    """로그용 건수: 방향 값별 대상 수."""
    return dict(Counter(o["dir"] for dirs in res.values() for o in dirs))
