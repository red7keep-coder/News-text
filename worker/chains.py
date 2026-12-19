"""사슬 — 같은 일의 단계 잇기 (74절, 블로그 요청 2026-12-18). 한국 회차만.

사건(블로그 사건 줄 + 73절 재료 줄 · 방향)마다 사슬 번호 · 단계를 붙이고, 열린 사슬에 잇는다.
블로그 공시 사슬(AlphaScope experiments/chain_records.py)과 같은 번호 · 같은 원칙:
  - 사슬 번호 = 재료 줄로(74-1 표, CHAIN_OF_LINE). 표에 없는 줄 = 사슬 아님.
  - 단계 = 추진 · 시작 · 진행 · 끝 · 끊김. 코드가 사실 줄 낱말로 먼저 읽고(STAGE_WORDS), 못 읽은 것만 AI 에 작게 묻는다.
    AI 가 실패하면 그 사건은 `못 이음`.
  - 잇기 = 같은 종목(code) · 같은 사슬 번호의 열린 사슬 가운데 ① 같은 thread(69절 — 7일 안의 같은 일) ② 열쇠(주체 · 대상)가 맞는 것.
    둘 이상이 남으면 `못 이음`, 앞 단계 없이 진행 · 끝 · 끊김이 오면 `기록 밖`. 잘못 잇는 것이 나뉘는 것보다 해롭다.
  - 같은 사슬 · 같은 단계의 다시 실림은 줄을 만들지 않고 last_seen 만 고친다(사건은 여러 회차에 다시 나온다).
  - 열린 사슬은 끝 · 끊김이 올 때까지 기한 없이 든다(collector Firestore `chains`). 닫힌 사슬도 DONE_DAYS 동안 들어
    같은 사건이 다시 나와도 새 사슬을 만들지 않는다.
  - 다른 사슬 번호끼리(투자 → 수주)는 잇지 않는다. 가격 · 방향은 보지 않는다(방향은 73절 값을 옮기기만).
쓰는 곳: collector `chains/{cid}`(열린 · 최근 닫힌 사슬), 블로그 `chains/{실행 번호}-{n}`(이번 회차 사슬 줄, 덧붙이기만).
공개 로그에는 건수만.
"""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta

import llm

PUSH, START, GO, END, BREAK = "추진", "시작", "진행", "끝", "끊김"
ORDER = {PUSH: 0, START: 1, GO: 2, END: 3, BREAK: 3}
DONE_DAYS = 30
MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

# 74-1 표: 재료 줄 → 사슬 번호 (K5 · K8 · K14 · K15 는 블로그 요청으로 뺌)
CHAIN_OF_LINE = {
    "A8-1": "K1", "A8-2": "K1|K16", "A8-3a": "K2", "A9-1": "K3", "A3": "K4", "A15-1": "K6", "A15-2": "K6",
    "A14": "K7", "A16-4": "K9", "A16-1": "K10", "A16-2": "K10", "A10": "K11", "A5": "K12", "A7-1": "K13", "A7-2": "K13",
    "A20": "K16", "A6": "N1", "B4": "N2", "B9": "N2", "B11": "N2",
}

# 사슬마다 단계 낱말 (74-1 표의 시작 · 진행 · 끝 · 끊김 칸을 기사 말로). 한 사건에 여러 단계가 걸리면 가장 늦은 단계.
_W = {
    "K1": {START: r"합병\s?(을\s?)?결정|합병\s?계약|인수\s?계약|인수하기로|합병하기로|인수\s?합의|주식\s?교환\s?결정|주식매매계약",
           GO: r"주주총회|주총|승인|기업결합\s?심사|심사|증권신고서|신고서",
           END: r"합병\s?(절차를?\s?)?(마무리|완료|종료)|인수\s?(절차를?\s?)?(마무리|완료)|통합\s?\S*\s?출범|공식\s?출범|합병\s?등기|신주\s?상장",
           BREAK: r"철회|무산|불허|포기|결렬|백지화"},
    "K2": {START: r"분할\s?(을\s?)?결정|분할하기로|물적\s?분할|인적\s?분할", GO: r"주주총회|주총|증권신고서|신고서",
           END: r"분할\s?(을\s?)?(마무리|완료)|재상장|신설\s?법인\s?출범", BREAK: r"철회|무산|백지화"},
    "K3": {START: r"유상증자\s?(를\s?)?결정|발행\s?(을\s?)?결정|발행하기로|유상증자를?\s?(실시|단행)", GO: r"발행가\s?(액)?\s?확정|청약|가격\s?확정",
           END: r"납입\s?(을\s?)?완료|납입했|신주\s?상장|발행을?\s?마쳤", BREAK: r"철회|무산|납입되지\s?않|미납"},
    "K4": {START: r"계약을?\s?체결|수주했|수주에\s?성공|공급\s?계약|수주\s?계약|계약을?\s?맺|따냈|수주했다|수주",
           GO: r"계약\s?금액\s?(을\s?)?(변경|증액|감액)|증액|계약\s?기간\s?(을\s?)?(연장|변경)",
           END: r"납품\s?(을\s?)?완료|인도\s?완료|계약\s?기간\s?(이\s?)?종료", BREAK: r"해지|취소|해제|파기"},
    "K6": {START: r"소송을?\s?제기|제소|고소|고발|손해배상\s?청구|수사에?\s?착수|조사에?\s?착수|압수수색|소송",
           GO: r"판결|선고|기소|항소|상고|변론|심리|처분\s?예고|제재\s?심의|1심|2심|항소심",
           END: r"확정\s?판결|판결이?\s?확정|형이?\s?확정|화해|취하|과징금\s?(을\s?)?(확정|부과\s?확정)|무죄\s?확정|종결", BREAK: r"$^"},
    "K7": {START: r"중단|화재|사고|폭발|멈췄|멈춰|가동\s?정지|셧다운|생산\s?차질", GO: r"원인\s?조사|일부\s?재개|부분\s?재가동|복구\s?중",
           END: r"재가동|가동을?\s?재개|생산을?\s?재개|정상화|정상\s?가동|복구\s?완료", BREAK: r"폐쇄|영구\s?중단"},
    "K9": {START: r"보도|풍문|설이?\s|루머|관측", GO: r"확정된?\s?바\s?(가\s?)?없|결정된?\s?바\s?(가\s?)?없|검토\s?중|미확정",
           END: r"확정했|공식\s?발표", BREAK: r"부인|사실무근|사실이\s?아니|오보|가짜\s?뉴스"},
    "K10": {START: r"감사의견|거절|한정|상장폐지\s?사유|자본잠식|상장\s?적격성", GO: r"관리종목|실질\s?심사|거래\s?정지|개선\s?기간",
            END: r"상장\s?폐지\s?(가\s?)?(결정|확정)|회생\s?절차|회생을?\s?신청|파산", BREAK: r"해제|사유\s?(가\s?)?해소|거래\s?재개"},
    "K11": {START: r"공개매수|경영권\s?분쟁", GO: r"주총\s?대결|표\s?대결|지분\s?(을\s?)?(늘|확대|매입)|가처분|위임장",
            END: r"최대주주\s?(가\s?)?(변경|바뀌)|공개매수\s?(가\s?)?(성공|마감|결과)|경영권을?\s?(확보|인수)", BREAK: r"철회|무산"},
    "K12": {START: r"투자\s?(를\s?)?결정|투자하기로|착공|짓기로|건설하기로|증설하기로|신설하기로|투자를?\s?확정",
            GO: r"투자\s?(규모|금액)를?\s?(확대|늘|변경|증액|축소)|기간\s?(을\s?)?(연장|변경)|확대하기로",
            END: r"준공|완공|가동을?\s?시작|가동에?\s?들어|양산을?\s?시작", BREAK: r"철회|미뤘|연기|보류|백지화|중단"},
    "K13": {START: r"임상\s?(시험\s?)?계획\s?(을\s?)?(승인|신청)|IND|임상\s?\S*\s?(진입|착수|개시)",
            GO: r"결과|톱라인|탑라인|품목\s?허가\s?(를\s?)?신청|허가를?\s?신청|발표",
            END: r"품목\s?허가\s?(를\s?)?(받|획득|승인)|허가를?\s?(받|획득)|판매\s?허가|시판\s?허가|승인을?\s?받", BREAK: r"중단|반려|자진\s?취하|실패"},
    "K16": {START: r"지분\s?(을\s?)?(취득|인수)\s?(하기로|결정)|인수하기로|인수\s?계약|주식매매계약|지분\s?투자", GO: r"승인|심사",
            END: r"인수\s?(를\s?)?(완료|마무리)|지분\s?취득\s?(을\s?)?완료|자회사로\s?편입", BREAK: r"철회|무산|불허|포기"},
    "N1": {START: r"공개|발표|선보|공개했|첫선", GO: r"사전\s?예약|사전\s?판매|예약\s?판매|사전\s?주문", END: r"출시|판매를?\s?시작|정식\s?서비스|양산",
           BREAK: r"출시\s?(를\s?)?(연기|미뤘|취소)|취소"},
    "N2": {START: r"발의|추진|발표|입법\s?예고|도입하기로|검토", GO: r"의결|통과|확정|국무회의", END: r"시행|발효|적용",
           BREAK: r"폐기|철회|백지화|무산"},
}
STAGE_WORDS = {c: {s: re.compile(rx) for s, rx in d.items()} for c, d in _W.items()}
PUSH_RX = re.compile(r"추진|검토|우선\s?협상|협상\s?중|협의\s?중|타진|임박|물밑|인수전|유력|논의")
DATE_RX = re.compile(r"(\d{4})\s*[.년\-]\s*(\d{1,2})\s*[.월\-]\s*(\d{1,2})\s*일?[^.]{0,20}?(판결|선고|주총|주주총회|시행|재공시|상장|납입|청약|발표)")
MONTHS_RX = re.compile(r"(\d+)\s*개월\s*(?:이내|내)에?\s*재공시")

stats = Counter()


def chain_of(row):
    line = row.get("map_line") or ""
    if line == "여럿":
        cs = [CHAIN_OF_LINE[c] for c in row.get("map_cand") or [] if c in CHAIN_OF_LINE]
        return cs[0] if len(set(cs)) == 1 else ""
    return CHAIN_OF_LINE.get(line, "")


def _cited(row):
    """판정에 쓸 사실 줄: 73절 첫 대상의 근거 사실(f) — 없으면 모든 사실 줄."""
    fs = row.get("facts") or []
    f = next((o.get("f") for o in row.get("map_dirs") or [] if o.get("f")), None) or []
    got = [fs[n - 1] for n in f if 0 < n <= len(fs)]
    return got or fs, [n for n in f if 0 < n <= len(fs)] or list(range(1, len(fs) + 1))


NEG_RX = re.compile(r"(철회|무산|포기|백지화|취소|해지|해제|파기|폐쇄|중단|결렬|불허)\s?(을|를|는|은)?\s?(하지|되지|할\s?계획이?|할\s?생각이?|없이|은\s?없|는\s?없)\s?(않\S*|없\S*)?")


def code_stage(chain, row):
    """(단계, by) — 코드가 못 읽으면 (None, '')."""
    facts, _ = _cited(row)
    txt = " ".join(f.get("what", "") for f in facts)
    if any(o.get("dir") == "유보" for o in row.get("map_dirs") or []):   # 73절 부인 · 미확정 해명
        return (BREAK if "부인" in txt or "사실무근" in txt or "사실이 아니" in txt else GO, "code") if chain == "K9" else (PUSH, "code")
    cs = chain.split("|")
    hits = set()
    ntxt = NEG_RX.sub(" ", txt)                           # "철회하지 않고 원안대로 추진" 의 철회는 끊김이 아님
    for c in cs:
        for st, rx in STAGE_WORDS.get(c, {}).items():
            if rx.search(ntxt if st == BREAK else txt):
                hits.add(st)
    if hits:
        if BREAK in hits:
            return BREAK, "code"
        best = max(hits, key=lambda s: ORDER[s])
        if best == START and (all(f.get("stage") == "discussing" for f in facts) or PUSH_RX.search(txt) and not re.search(r"체결|결정했|확정|맺", txt)):
            return PUSH, "code"
        return best, "code"
    if facts and all(f.get("stage") == "discussing" for f in facts) or PUSH_RX.search(txt):
        return PUSH, "code"
    return None, ""


AI_PROMPT = """너는 주식 뉴스 사건이 '같은 일의 어느 단계'인지 고른다. 사건마다 사슬(일의 종류)과 사실 줄이 주어진다.
단계 = 추진(공시 · 확정 전: 추진 · 검토 · 협상 중 · 임박) · 시작 · 진행 · 끝 · 끊김 · 아님(이 사슬의 일이 아님).
시작 · 진행 · 끝 · 끊김의 뜻은 사건마다 적힌 그 사슬의 표를 따른다(예: 수주 계약은 계약 체결 · 시공사 선정 = 시작, 납품 끝 = 끝).
사실 줄에 글자로 있는 일만 본다. 앞날 예상 · 배경 설명은 단계가 아니다.
[출력] JSON 하나만: {{"r":[{{"i":"번호","stage":"추진|시작|진행|끝|끊김|아님"}}]}}

{items}"""
# 74-1 표 (블로그 공시 사슬과 같은 칸): 사슬 → 시작 / 진행 / 끝 / 끊김
CHAIN_TABLE = {
    "K1": "합병 결정 · 계약 / 주총 · 당국 승인 · 신고서 / 합병 끝 · 새 회사 상장 / 철회 · 불허",
    "K2": "분할 결정 / 주총 · 신고서 / 분할 끝 · 재상장 / 철회",
    "K3": "증자 · 전환사채 결정 / 가격 확정 · 청약 / 납입 · 상장 / 철회 · 납입 안 됨",
    "K4": "계약 체결 / 금액 · 기간 바뀜 / 납품 끝 · 계약 기간 끝 / 해지",
    "K6": "제기 · 조사 착수 / 심급 판결 · 처분 예고 / 확정 · 화해 · 취하 · 과징금 확정 / —",
    "K7": "중단 · 화재 · 사고 / 조사 · 일부 재개 / 재가동 / 폐쇄",
    "K9": "보도 · 풍문 / 회사 미확정 답 · 검토 중 / 확정(본 일로 넘어감) / 부인 · 무산",
    "K10": "감사 의견 · 사유 발생 / 관리 종목 · 심사 / 상장 폐지 · 회생 / 해제 · 사유 해소",
    "K11": "공개매수 · 분쟁 시작 / 주총 대결 · 지분 늘림 / 결과 · 최대주주 바뀜 / 철회",
    "K12": "투자 결정 · 착공 / 금액 · 기간 바뀜 / 준공 · 가동 / 철회 · 미룸",
    "K13": "임상 신청 · 승인 / 결과 발표 · 허가 신청 / 허가 · 출시 허가 / 중단 · 반려",
    "K16": "인수 결정 · 계약 / 당국 승인 / 인수 끝 / 철회 · 불허",
    "N1": "공개 · 발표 / 예약 · 사전 판매 / 출시 / 출시 미룸 · 취소",
    "N2": "발의 · 추진 발표 / 의결 · 확정 / 시행 / 폐기 · 철회",
}
CHAIN_NAME = {"K1": "합병 · 주식 교환", "K2": "분할", "K3": "주식 · 주식 관련 사채 발행", "K4": "수주 계약", "K6": "소송 · 분쟁 · 제재",
              "K7": "생산 · 사고", "K9": "풍문", "K10": "상장 유지", "K11": "공개매수 · 경영권", "K12": "시설 투자", "K13": "임상 · 허가",
              "K16": "지분 · 사업 인수", "N1": "신제품 · 서비스", "N2": "정책 · 규제"}


def ai_stages(todo):
    """todo: [(열쇠, 사슬, row)] → {열쇠: 단계 또는 None(아님)}. 실패한 것은 빠진다(→ 못 이음)."""
    out = {}
    for s in range(0, len(todo), 30):
        part = todo[s:s + 30]
        items = []
        for j, (_, chain, row) in enumerate(part, 1):
            facts, _ = _cited(row)
            table = " | ".join(f"{CHAIN_NAME.get(c, c)}: 시작 / 진행 / 끝 / 끊김 = {CHAIN_TABLE.get(c, '')}" for c in chain.split("|"))
            items.append(f"{j}. 사슬: {table} | 사건: {row.get('event', '')}\n"
                         + "\n".join(f"  - {f.get('what', '')[:160]}" for f in facts[:4]))
        try:
            ans = llm.generate_json(AI_PROMPT.format(items="\n".join(items)), max_out=2000, models=MODELS, temperature=0)
            stats["aiCalls"] += 1
        except llm.LLMError:
            stats["aiFailed"] += 1
            continue
        for r in llm.json_rows(ans, "r") or []:
            if not isinstance(r, dict):
                continue
            try:
                j = int(re.search(r"\d+", str(r.get("i"))).group())
            except (AttributeError, ValueError):
                continue
            st = r.get("stage")
            if 1 <= j <= len(part) and st in (PUSH, START, GO, END, BREAK, "아님"):
                out[part[j - 1][0]] = None if st == "아님" else st
    return out


def _norm(s):
    return re.sub(r"\W|주식회사|\(주\)|㈜", "", str(s or ""))


def _bigrams(s):
    s = _norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


def _src_of(f, pool):
    """블로그 사실 문장 하나 → 가장 비슷한 원래 사실 줄(subject · object 가 있음, 0.4 넘을 때만)."""
    fb = _bigrams(f.get("what", ""))
    best, score = None, 0.0
    for x in pool:
        xb = _bigrams(x.get("what", ""))
        sc = len(fb & xb) / max(1, len(fb | xb))
        if sc > score:
            best, score = x, sc
    return best if best and score >= 0.4 else None


def fact_cols(row, events_facts):
    """76절 R113: 근거 사실(f 순서)마다 object(상대방 · 대상, 원래 값) · numbers(사실 줄과 같은 꼴) · origin(출처)."""
    facts, _ = _cited(row)
    pool = row.get("_src") or events_facts
    objs = []
    for f in facts:
        src = _src_of(f, pool)
        objs.append(str((src or {}).get("object") or ""))
    return {"object": objs,
            "numbers": [[{k: n.get(k) for k in ("name", "value", "unit", "kind")} for n in f.get("numbers") or []] for f in facts],
            "origin": [f.get("origin", "") for f in facts]}


def key_of(row, events_facts):
    """같은 일 열쇠 = 근거 사실의 주체:대상(71절 Q57). 원래 사실 줄(subject · object 가 있음) 가운데 블로그 사실 문장과
    가장 비슷한 줄에서 — 블로그 문장은 숫자 표기 · 이름을 다듬어 글자가 그대로 같지 않다. row['_src'] = 그 사건의 원래 사실."""
    facts, _ = _cited(row)
    pool = row.get("_src") or events_facts
    for f in facts:
        fb = _bigrams(f.get("what", ""))
        best, score = None, 0.0
        for x in pool:
            xb = _bigrams(x.get("what", ""))
            sc = len(fb & xb) / max(1, len(fb | xb))
            if sc > score:
                best, score = x, sc
        if best and score >= 0.4 and (best.get("subject") or best.get("object")):
            return f"{_norm(best.get('subject'))}:{_norm(best.get('object'))}"
    return ""


def _key_ok(a, b):
    """열쇠가 같은 일인가: 둘 중 하나가 비면 가리지 않음(True), 대상 글자 묶음이 절반 넘게 겹치면 같음."""
    if not a or not b:
        return True
    sa, sb = a.split(":", 1), b.split(":", 1)
    if sa[1] and sb[1]:
        x, y = _bigrams(sa[1]), _bigrams(sb[1])
        return len(x & y) / max(1, min(len(x), len(y))) >= 0.5
    return sa[0] == sb[0]


def code_of(row):
    for o in row.get("map_dirs") or []:
        if o.get("kind") == "종목" and o.get("code"):
            return o["code"]
    return next((s.get("code") for s in row.get("stocks") or [] if s.get("code")), "")


def next_by(row):
    first = (row.get("first_at") or "")[:10]
    for f in row.get("facts") or []:
        m = DATE_RX.search(f.get("what", ""))
        if m:
            d = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            if d >= first:
                return d
        m = MONTHS_RX.search(f.get("what", ""))
        if m and first:
            y, mo = int(first[:4]), int(first[5:7]) - 1 + int(m.group(1))
            return f"{y + mo // 12:04d}-{mo % 12 + 1:02d}-{min(int(first[8:10]), 28):02d}"
    return ""


def _gap(a, b):
    try:
        return (datetime.fromisoformat(b).date() - datetime.fromisoformat(a).date()).days
    except ValueError:
        return None


def _sig(row, chain, stage):
    """한 번 처리한 사건 표시 — 같은 사건 · 사슬 · 단계가 다음 회차에 다시 와도 줄을 만들지 않는다(R111 ①)."""
    who = row.get("thread") or hashlib.sha1(_norm(row.get("event", "")).encode()).hexdigest()[:10]
    return f"{who}|{chain}|{stage}"


def _esig(row, chain, stage):
    """사건 이름 표시 — thread 가 회차마다 새로 붙어도 같은 이름 · 사슬 · 단계면 다시 실림."""
    return "e" + hashlib.sha1(_norm(row.get("event", "")).encode()).hexdigest()[:10] + f"|{chain}|{stage}"


def _ev_sim(a, b):
    x, y = _bigrams(a), _bigrams(b)
    return len(x & y) / max(1, min(len(x), len(y)))


def _same_work(key, event, ch):
    """같은 종목 · 같은 사슬 후보가 같은 일인가: 열쇠가 둘 다 있으면 열쇠로, 하나라도 비면 사건 이름이 겹쳐야(0.3) —
    종목 코드만 같은 다른 일(리벨리온 지분 투자 ↔ 전략회의, 허쥬마 ↔ 자가면역 신약)을 잇지 않으려고."""
    if key and ch.get("key"):
        return _key_ok(key, ch["key"])
    return any(_ev_sim(event, e) >= 0.3 for e in ch.get("events") or [])


def _ask_key(row):
    """AI 단계 답 저장 열쇠 — 사건 이름 + 사실 문장이 같으면 같은 답. 값 = '시각|단계'(아님은 빈칸)."""
    return "s" + hashlib.sha1((_norm(row.get("event", "")) + "|" + "|".join(f.get("what", "") for f in row.get("facts") or [])).encode()).hexdigest()[:10]


def _key_strict(a, b):
    """종목 코드가 없는 사슬(정책 · 비상장)은 열쇠가 둘 다 있고 맞을 때만 같은 일."""
    return bool(a and b) and _key_ok(a, b)


def link(rows, events_facts, open_, now_iso, seen=None):
    """rows: 이번 회차 블로그 사건 줄(map_line · map_dirs · first_at · thread). open_: {cid: 사슬} (고쳐 씀).
    seen: {표시: 처리한 시각} (고쳐 씀). → 이번 회차 사슬 줄 목록. 사슬 = cid · chain · code · key · start · last_date · last_seen · stage · next_by · threads · stages · closed."""
    items = []
    for row in sorted(rows, key=lambda r: (r.get("first_at") or "", r.get("event", ""))):
        if row.get("market") == "us":
            continue
        chain = chain_of(row)
        if not chain:
            continue
        stage, by = code_stage(chain, row)
        items.append([row, chain, stage, by])
    seen = {} if seen is None else seen
    stats["code"] += sum(1 for it in items if it[2] is not None)
    for it in items:                                      # 앞 회차에 AI 가 읽은 단계 — 다시 묻지 않음
        if it[2] is None and _ask_key(it[0]) in seen:
            got = seen[_ask_key(it[0])].split("|")[1]
            it[2], it[3] = (got or None), "ai"
            stats["aiCached"] += 1
    todo = [(i, it[1], it[0]) for i, it in enumerate(items) if it[2] is None and it[3] != "ai"]
    if todo:
        got = ai_stages(todo)
        for i, _, _ in todo:
            if i in got:
                items[i][2], items[i][3] = got[i], "ai"
                seen[_ask_key(items[i][0])] = f"{now_iso}|{got[i] or ''}"
                stats["ai"] += 1
            else:
                items[i][3] = "ai 실패"
    out = []
    for row, chain, stage, by in items:
        sig, esig = _sig(row, chain, stage or ""), _esig(row, chain, stage or "")
        if sig in seen or esig in seen:
            stats["repeat"] += 1
            continue
        seen[sig] = seen[esig] = now_iso
        if by == "ai" and stage is None:
            stats["notChain"] += 1
            continue
        code, thread = code_of(row), row.get("thread") or ""
        key = key_of(row, events_facts)
        date = (row.get("first_at") or now_iso)[:10]
        _, fnums = _cited(row)
        base = {"date": date, "time": (row.get("first_at") or "")[11:16], "code": code, "thread": thread, "event": row.get("event", ""),
                "map_line": row.get("map_line", ""), "chain": chain, "stage": stage or "", "key": key, "f": fnums, "by": by,
                "next_by": next_by(row), **fact_cols(row, events_facts)}
        if by == "ai 실패":
            out.append(dict(base, cid=None, link="못 이음", prev="", gap=None))
            stats["못 이음"] += 1
            continue
        cs = chain.split("|")
        pool = [ch for ch in open_.values() if set(ch["chain"].split("|")) & set(cs) and ch.get("code", "") == code
                and (code or thread and thread in ch.get("threads", []) or _key_strict(key, ch.get("key", "")))]
        same_thread = [ch for ch in pool if thread and thread in ch.get("threads", [])]
        hit = []
        if same_thread:                                   # 같은 thread 로 이미 본 사슬 — 다시 실림이거나 다음 단계
            ch = max(same_thread, key=lambda c: c["last_seen"])
            if ch.get("closed") or ORDER[stage] <= ORDER[ch["stage"]]:
                ch["last_seen"] = now_iso                 # 같은 단계 · 앞 단계의 다시 실림: 줄 없음
                stats["repeat"] += 1
                _mark(row, ch, True, stage)
                continue
            hit = [ch]
        else:
            live = [ch for ch in pool if not ch.get("closed") and _same_work(key, base["event"], ch)]
            again = [ch for ch in live if ch["stage"] == stage and any(_ev_sim(base["event"], e) >= 0.6 for e in ch.get("events") or [])]
            if again:                                     # 같은 단계 · 거의 같은 사건 이름 = 다시 실림
                again[0]["last_seen"] = now_iso
                stats["repeat"] += 1
                _mark(row, again[0], True, stage)
                continue
            if stage in (PUSH, START):
                exact = [ch for ch in live if key and ch.get("key") == key and stage in ch.get("stages", [])]
                push = [ch for ch in live if ch["stage"] == PUSH]
                if exact:                                 # 열쇠까지 같은 같은 단계의 다른 thread = 같은 일 다시 실림
                    exact[0]["last_seen"] = now_iso
                    exact[0].setdefault("threads", []).append(thread)
                    stats["repeat"] += 1
                    _mark(row, exact[0], True, stage)
                    continue
                if stage == START and len(push) == 1:     # 추진 → 시작
                    hit = push
            elif len(live) == 1:
                hit = live
            elif len(live) > 1:
                keyed = [ch for ch in live if key and ch.get("key") == key]
                if len(keyed) != 1:
                    out.append(dict(base, cid=None, link="못 이음", prev="", gap=None, cands=[c["cid"] for c in live]))
                    stats["못 이음"] += 1
                    continue
                hit = keyed
        if hit:
            ch = hit[0]
            c = next(x for x in ch["chain"].split("|") if x in cs)
            line = dict(base, chain=c, cid=ch["cid"], link="이음", prev=ch.get("last_thread", ""), gap=_gap(ch["last_date"], date))
            ch.update(chain=c, stage=stage, last_date=date, last_seen=now_iso, last_thread=thread,
                      next_by=base["next_by"] or ch.get("next_by", ""))
            _mark(row, ch, False)                         # 앞 단계 이력은 이번 단계를 더하기 전에
            ch.setdefault("stages", []).append(stage)
            _step(ch, date, stage, base["event"])
            ch["events"] = (ch.get("events") or [])[-2:] + [base["event"]]
            if thread and thread not in ch.get("threads", []):
                ch.setdefault("threads", []).append(thread)
            if stage in (END, BREAK):
                ch["closed"] = now_iso
            stats["이음"] += 1
        else:
            many = len(cs) > 1 and stage in (PUSH, START)  # 후보 여럿(K1|K16)의 시작 = 후보 그대로 열어 두고, 이어질 때 좁힘
            c = chain if many else cs[0]
            cid = f"{cs[0]}-{code or 'x'}-{date}-{(thread or hashlib.sha1(row.get('event', '').encode()).hexdigest())[-6:]}"
            while cid in open_:
                cid += "b"
            lk = "새 사슬" if stage in (PUSH, START) else "기록 밖"
            line = dict(base, chain=c, cid=cid, link=lk, prev="", gap=None)
            open_[cid] = {"cid": cid, "chain": c, "code": code, "key": key, "start": date, "last_date": date, "last_seen": now_iso,
                          "stage": stage, "stages": [stage], "events": [base["event"]], "threads": [thread] if thread else [], "last_thread": thread,
                          "next_by": base["next_by"]}
            _mark(row, open_[cid], False)
            _step(open_[cid], date, stage, base["event"])
            if stage in (END, BREAK):
                open_[cid]["closed"] = now_iso
            stats[lk] += 1
        out.append(line)
    return out


STEPS_MAX = 12            # 사슬마다 단계 이력(날짜 · 단계 · 사건 이름) — write.py 가 '앞선 단계'로 글에 씀


def _step(ch, date, stage, event):
    ch["steps"] = (ch.get("steps") or [])[-(STEPS_MAX - 1):] + [{"date": date, "stage": stage, "event": event}]


def _mark(row, ch, repeat, stage=""):
    """사건 줄에 사슬 표시(row['_chain']) — 글쓰기용. prev = 이번 단계 앞의 이력(다시 실림이고 마지막 단계가 같은 단계면 이번 일 자신이라 뺌)."""
    steps = list(ch.get("steps") or [])
    if repeat and steps and steps[-1].get("stage") == stage:
        steps = steps[:-1]
    row["_chain"] = {"cid": ch["cid"], "chain": ch["chain"], "stage": ch.get("stage", ""), "repeat": repeat,
                     "start": ch.get("start", ""), "prev": steps[-5:]}


def prune(open_, now, seen=None):
    """닫힌 지 DONE_DAYS 지난 사슬 · 처리 표시를 뺀다(열린 사슬은 기한 없이). 뺀 열쇠 목록."""
    cut = (now - timedelta(days=DONE_DAYS)).isoformat()
    for k in [k for k, v in (seen or {}).items() if v < cut]:
        del seen[k]
    old = [k for k, ch in open_.items() if ch.get("closed") and ch["closed"] < cut]
    for k in old:
        del open_[k]
    return old


def open_view(open_, today):
    """R108 열린 사슬 목록 꼴: cid · key · start · last_date · last_seen · stage · next_by (+ chain · code · 열림 n일째 · 기한 지남)."""
    out = []
    for ch in open_.values():
        if ch.get("closed"):
            continue
        out.append({k: ch.get(k, "") for k in ("cid", "chain", "code", "key", "start", "last_date", "last_seen", "stage", "next_by")}
                   | {"days": _gap(ch["start"], today) or 0, "overdue": bool(ch.get("next_by") and ch["next_by"] < today)})
    return out


def load(db):
    """(열린 · 최근 닫힌 사슬, 처리 표시). 처리 표시는 chain_seen/kr 문서 하나."""
    snap = db.collection("chain_seen").document("kr").get()
    open_ = {d.id: d.to_dict() for d in db.collection("chains").stream()}
    _loaded.clear()
    _loaded.update({k: _fp(v) for k, v in open_.items()})
    return open_, (snap.to_dict() or {}).get("seen", {}) if snap.exists else {}


_loaded = {}                                              # 읽은 때의 사슬 모습 — 바뀐 사슬만 다시 쓴다


def _fp(ch):
    return json.dumps(ch, ensure_ascii=False, sort_keys=True, default=str)


def save(db, open_, removed=(), seen=None):
    items = [(k, ch) for k, ch in open_.items() if _loaded.get(k) != _fp(ch)]
    for s in range(0, len(items), 400):
        batch = db.batch()
        for k, ch in items[s:s + 400]:
            batch.set(db.collection("chains").document(k), ch)
        batch.commit()
    for k in removed:
        db.collection("chains").document(k).delete()
    if seen is not None:
        db.collection("chain_seen").document("kr").set({"seen": seen})
    _loaded.update({k: _fp(ch) for k, ch in items})
    return len(items)


def tally_line(rows, open_, today):
    c = Counter(r["link"] for r in rows)
    ov = open_view(open_, today)
    return (f"[사슬] 새 {c['새 사슬']} · 이음 {c['이음']} · 못 이음 {c['못 이음']} · 기록 밖 {c['기록 밖']} · "
            f"열린 사슬 {len(ov)} · 기한 지남 {sum(1 for o in ov if o['overdue'])}")
