"""사슬 — 같은 일의 단계 잇기 (74절, 블로그 요청 2026-12-18). 한국 회차만.

사건(블로그 사건 줄 + 73절 재료 줄 · 방향)마다 사슬 번호 · 단계를 붙이고, 열린 사슬에 잇는다.
블로그 공시 사슬(AlphaScope experiments/chain_records.py)과 같은 번호 · 같은 원칙:
  - 사슬 번호 = 재료 줄로(74-1 표, CHAIN_OF_LINE). 표에 없는 줄 = 사슬 아님.
  - 단계 = 추진 · 시작 · 진행 · 끝 · 끊김. 코드가 사실 줄 낱말로 먼저 읽고(STAGE_WORDS), 못 읽은 것만 AI 에 작게 묻는다.
    AI 가 실패하면 그 사건은 `못 이음`.
  - 세부 단계 `phase`(88절, K13 · M1 · K12 · M3 · K6) = 코드가 낱말로만 읽는다. 앞으로 갈 때만 새 줄(같은 단계 안 1상 → 2상,
    끝난 사슬의 준공 → 양산 · 허가 → 출시도). 뒤로 가거나 같으면 다시 실림. M1 공개 앞(개발 착수 · 시제품 · 시험) = 추진.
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
    "A20": "K16", "A6": "M1", "B4": "M2", "B9": "M2", "B11": "M2",
    "A4": "M3", "A8-3b": "K19",                           # 77절 R114
}
# 79절 R116: 뉴스 전용 사슬 = M1 · M2 · M3 (재료 지도 줄 이름 N1 ~ N9 와 겹치지 않게 N → M)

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
    "M1": {START: r"공개|발표|선보|공개했|첫선", GO: r"사전\s?예약|사전\s?판매|예약\s?판매|사전\s?주문", END: r"출시|판매를?\s?시작|정식\s?서비스|양산",
           BREAK: r"출시\s?(를\s?)?(연기|미뤘|취소)|취소"},
    "M2": {START: r"발의|추진|발표|입법\s?예고|도입하기로|검토", GO: r"의결|통과|확정|국무회의", END: r"시행|발효|적용",
           BREAK: r"폐기|철회|백지화|무산"},
    "M3": {START: r"양해각서|MOU|업무\s?협약|협약을?\s?(체결|맺)|제휴\s?(를\s?)?(체결|맺)|파트너십을?\s?(체결|맺)|손잡|맞손|협력하기로",
           GO: r"(범위|기간)\s?(을|를)?\s?(확대|연장|변경)|공동\s?개발에?\s?(착수|돌입|들어)|협력\s?(을\s?)?확대",
           END: r"본계약|출시|납품을?\s?시작|공급을?\s?시작|상용화", BREAK: r"해지|무산|파기|결렬|종료"},
    "K19": {START: r"매각\s?(을\s?)?(결정|하기로)|매각\s?계약|양도\s?(를\s?)?결정|양도하기로|처분\s?(을\s?)?결정|처분하기로|팔기로|주식매매계약|매각한다",
            GO: r"승인|심사", END: r"매각\s?(을\s?)?(완료|마무리)|대금\s?(을\s?)?(수령|받)|양도\s?(를\s?)?완료|거래\s?(를\s?)?종결|처분\s?(을\s?)?완료",
            BREAK: r"철회|무산|결렬|백지화"},
}
STAGE_WORDS = {c: {s: re.compile(rx) for s, rx in d.items()} for c, d in _W.items()}
PUSH_RX = re.compile(r"추진|검토|우선\s?협상|협상\s?중|협의\s?중|타진|임박|물밑|인수전|유력|논의|매물")
DATE_RX = re.compile(r"(\d{4})\s*[.년\-]\s*(\d{1,2})\s*[.월\-]\s*(\d{1,2})\s*일?[^.]{0,20}?(판결|선고|주총|주주총회|시행|재공시|상장|납입|청약|발표)")
MONTHS_RX = re.compile(r"(\d+)\s*개월\s*(?:이내|내)에?\s*재공시")

stats = Counter()

# 88절 R137 (블로그 답 88-3): 세부 단계 `phase` — `stage` 다섯 칸은 그대로 두고 덧붙이는 칸. 사슬마다 순서대로
# (이름, 낱말, 이 세부 단계만 읽혔을 때의 stage). 코드가 낱말로만 읽고(AI 0), 못 읽으면 빈 칸. 앞날 문장('3상 진입 예정')은 안 봄.
# phase 는 앞으로만 간다: 표 순서에서 뒤로 가거나 같은 세부 단계면 새 줄을 내지 않는다(다시 실린 기사).
_TRIAL = r"(?<![\d.,~])({n})[ab]?(/\d[ab]?)?\s?상(?![승장향반위태황대품여금하])"
_P = {
    "K13": [("전임상", r"전임상|비임상|독성\s?시험", PUSH),
            ("임상 신청(IND)", r"IND|(임상|시험)\s?(시험\s?)?계획서?\s?(을|를)?\s?(\S+\s?){0,3}(승인|신청|제출)", START),
            ("1상", _TRIAL.format(n="1"), START),
            ("2상", _TRIAL.format(n="2"), START),
            ("3상", _TRIAL.format(n="3"), START),
            ("결과 발표", r"톱라인|탑라인|(중간|최종|주요|시험|임상)\s?결과|결과\s?(를\s?)?(발표|공개|확인|도출)|(유효성|비열등성|안전성)을?\s?(입증|확인)", GO),
            ("허가 신청", r"(품목|판매|시판)\s?허가\s?(를\s?)?(신청|제출)|허가를?\s?신청|BLA|NDA", GO),
            ("허가", r"(품목|판매|시판|제조판매)\s?(허가|승인)\s?(를|을)?\s?(받|획득|취득)|허가를?\s?(받았|획득)", END),
            ("출시", r"출시했|출시를?\s?(시작|개시)|발매|판매를?\s?시작", END)],
    "M1": [("개발 착수", r"개발에?\s?(착수|돌입|나서|나섰|들어)|개발\s?중|개발하고\s?있", PUSH),
           ("시제품", r"시제품|프로토타입|시험\s?생산", PUSH),
           ("시험", r"(성능|실증|품질)\s?(시험|테스트)|시범\s?(운영|서비스)|베타\s?(서비스|테스트)|실증", PUSH),
           ("공개", r"공개|발표|선보|첫선", START),
           ("사전 판매", r"사전\s?(예약|판매|주문)|예약\s?판매", GO),
           ("출시", r"출시|판매를?\s?시작|정식\s?서비스|양산", END)],
    "K12": [("투자 결정", r"투자\s?(를\s?)?(결정|확정)|투자하기로|짓기로|건설하기로|증설하기로|신설하기로|착공하기로", START),
            ("착공", r"착공(?!하기로|할\s|\s?예정|\s?계획)|첫\s?삽|기공식", START),   # '내년 3월 착공하기로' = 투자 결정
            ("준공", r"준공|완공", END),
            ("시험 가동", r"시험\s?가동|시운전|시범\s?가동", END),
            ("양산", r"양산|본격\s?가동|상업\s?가동|가동을?\s?(시작|개시)|가동에?\s?들어", END)],
    "M3": [("MOU", r"양해각서|MOU|업무\s?협약|협약을?\s?(체결|맺)|제휴\s?(를\s?)?(체결|맺)|파트너십|손잡|맞손|협력하기로", START),
           ("공동 개발", r"공동\s?(개발|연구)에?\s?(착수|돌입|들어|나서)|공동\s?개발한|공동\s?개발을?\s?(마쳤|완료)|공동\s?개발\s?중", GO),
           ("시험 공급", r"(시험|샘플|시범)\s?(공급|납품|적용)|실증", GO),
           ("본계약", r"본계약", END),
           ("상용화", r"상용화|납품을?\s?시작|공급을?\s?시작|출시", END)],
    "K6": [("제기", r"소송을?\s?(제기|냈)|제소|고소|고발|손해배상\s?(을\s?)?청구", START),
           ("1심", r"1심|일심", GO),
           ("2심", r"2심|항소심|항소했|항소를?\s?제기|고등법원|고법", GO),
           ("3심", r"3심|상고심|대법원|상고했|상고를?\s?제기", GO),
           ("확정", r"확정\s?판결|판결이?\s?확정|형이?\s?확정|무죄\s?확정", END)],
}
PHASES = {c: [p for p, _, _ in ps] for c, ps in _P.items()}
PHASE_RX = {c: [(p, re.compile(rx), st) for p, rx, st in ps] for c, ps in _P.items()}
PRE_OPEN = {"개발 착수", "시제품", "시험"}                # 88-3 Q75: M1 공개 앞 단계 = stage 추진 + phase
PLAN_DOC_RX = re.compile(r"(시험|임상)\s?계획서?")      # 서류 이름 속 '계획' — 앞날 문장이 아님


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


FUTURE_RX = re.compile(r"예정|계획|목표|방침|전망|앞두")      # 앞날 문장 ('종결할 예정' · '종결 예정일은', 12-19)


def _later(f, row):
    """사실의 때가 사건의 가장 이른 기사 게시일보다 뒤인가 — '내년 1월 5일 출시한다'처럼 현재형으로 쓴 앞날.
    같은 날이면 아님('오늘 출시한다'는 일어난 일로 본다). 때가 날짜 꼴이 아니거나 게시일을 모르면 아님."""
    when, day = f.get("when") or "", (row.get("first_at") or "")[:10]
    return bool(day and re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", when) and when > day[:len(when)])


DECIDED = {"투자 결정"}                                  # '내년 3월 착공하기로 했다' — 때는 앞날이어도 결정은 지금 일어난 일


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
    done_txt = " ".join(f.get("what", "") for f in facts                # '종결할 예정' · 때가 게시일 뒤인 '출시한다'는 끝이 아님
                        if not (_later(f, row) or FUTURE_RX.search(f.get("what", ""))))
    for c in cs:
        for st, rx in STAGE_WORDS.get(c, {}).items():
            if rx.search(ntxt if st == BREAK else done_txt if st == END else txt):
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


def code_phase(chain, row):
    """88절 R137: 세부 단계 — 표 순서에서 가장 늦은 것(앞날 문장 · 부정 문장 빼고). 표에 없는 사슬 · 못 읽으면 ''."""
    rxs = PHASE_RX.get(chain)
    if not rxs:
        return ""
    facts, _ = _cited(row)
    now = [f for f in facts if not FUTURE_RX.search(PLAN_DOC_RX.sub(" ", f.get("what", "")))]   # '시험계획서 승인'은 앞날이 아님
    txt = NEG_RX.sub(" ", " ".join(f.get("what", "") for f in now if not _later(f, row)))
    late = NEG_RX.sub(" ", " ".join(f.get("what", "") for f in now if _later(f, row)))   # 때가 게시일 뒤: 지금 내린 결정만 읽음
    hits = [p for p, rx, _ in rxs if rx.search(txt) or p in DECIDED and rx.search(late)]
    if chain == "M1" and "시제품" in hits and "공개" in hits:   # '시제품을 공개' = 시제품 (제품 공개가 아님)
        hits.remove("공개")
    return hits[-1] if hits else ""


def phase_stage(chain, phase):
    return next((st for p, _, st in PHASE_RX.get(chain, []) if p == phase), None)


def phase_ahead(chain, new, old):
    """새 세부 단계가 앞 세부 단계보다 표 순서에서 뒤인가(앞으로 감). 앞 세부 단계를 모르면 아님 — 배포 전 사슬은 phase 가 없다."""
    order = PHASES.get(chain) or []
    return bool(new and old and new in order and old in order and order.index(new) > order.index(old))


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
    "M1": "공개 · 발표 / 예약 · 사전 판매 / 출시 / 출시 미룸 · 취소",
    "M2": "발의 · 추진 발표 / 의결 · 확정 / 시행 / 폐기 · 철회",
    "M3": "MOU · 업무협약 · 제휴 체결 / 범위 · 기간 바뀜 · 공동 개발 착수 / 본계약 체결 · 공동 개발 결과(출시 · 납품 시작) / 해지 · 무산 · 기한이 지나 끝남",
    "K19": "매각 결정 · 계약 / 당국 승인 / 매각 끝(대금 받음) / 철회 · 무산",
}
CHAIN_NAME = {"K1": "합병 · 주식 교환", "K2": "분할", "K3": "주식 · 주식 관련 사채 발행", "K4": "수주 계약", "K6": "소송 · 분쟁 · 제재",
              "K7": "생산 · 사고", "K9": "풍문", "K10": "상장 유지", "K11": "공개매수 · 경영권", "K12": "시설 투자", "K13": "임상 · 허가",
              "K16": "지분 · 사업 인수", "M1": "신제품 · 서비스", "M2": "정책 · 규제",
              "M3": "제휴 · MOU", "K19": "매각(지분 · 사업부 · 자산)"}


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


# 대상 칸의 흔한 말 — 이것만 겹치면 같은 일이 아님('손해배상소송' · '특허소송' · '개정안', 12-29)
COMMON_OBJ_RX = re.compile(r"손해배상|특허|침해|청구|소송|재판|판결|고소|고발|수사|조사|제재|과징금|일부|개정|제정|의결|통과|발의|에관한|법률안?|법안"
                           r"|공급|수주|계약|체결|업무협약|협약|제휴|협력|지분|인수|합병|매각|투자|유상증자|신제품|서비스|정책|규제|안$|법$")


def _own_obj(key):
    """열쇠의 대상에서 흔한 말을 뺀 나머지 (한 글자만 남으면 '')."""
    s = COMMON_OBJ_RX.sub("", key.split(":", 1)[1])
    return s if len(s) >= 2 else ""


def _key_strict(a, b, event, ch):
    """종목 코드가 없는 사슬(정책 · 비상장)이 같은 일인가: 열쇠가 둘 다 있고 맞아야 하고, 거기에
    ① 사건 이름이 거의 같거나(0.6) ② 주체가 같고, 대상이 흔한 말을 빼고도 겹치거나 사건 이름이 겹치거나(0.3)
    ③ 주체가 다르면 대상이 흔한 말을 빼고도 겹치고 사건 이름도 겹칠 때만."""
    if not (a and b) or not _key_ok(a, b):
        return False
    sim = max((_ev_sim(event, e) for e in ch.get("events") or []), default=0)
    if sim >= 0.6:
        return True
    oa, ob = _own_obj(a), _own_obj(b)
    x, y = _bigrams(oa), _bigrams(ob)
    own = bool(oa and ob) and len(x & y) / min(len(x), len(y)) >= 0.5
    sa, sb = a.split(":", 1)[0], b.split(":", 1)[0]
    if sa and sb and (sa in sb or sb in sa):
        return own or sim >= 0.3
    return own and sim >= 0.3


BIG_DEAL_RX = re.compile(r"본계약")


def _to_mou_end(row, chain, open_, events_facts):
    """77-1: MOU 뒤 본계약 기사는 K4 · K16 줄이 아니라 M3 `끝` 한 줄 — 같은 종목 · 같은 일의 열린 M3 사슬이 있을 때만."""
    if not set(chain.split("|")) & {"K4", "K16", "K1"}:
        return False
    if not BIG_DEAL_RX.search(" ".join(f.get("what", "") for f in row.get("facts") or [])):
        return False
    code, key = code_of(row), key_of(row, events_facts)
    return any(ch["chain"] == "M3" and not ch.get("closed") and ch.get("code", "") == code and code
               and _same_work(key, row.get("event", ""), ch) for ch in open_.values())


def _owner(row, chain, open_):
    """이미 처리한 사건이 든 사슬: 같은 종목 · 사슬 번호에 thread 가 같거나 사건 이름이 거의 같은 것(가장 최근)."""
    code, thread, cs = code_of(row), row.get("thread") or "", set(chain.split("|"))
    hits = [ch for ch in open_.values() if set(ch["chain"].split("|")) & cs and ch.get("code", "") == code
            and (thread and thread in ch.get("threads", []) or any(_ev_sim(row.get("event", ""), e) >= 0.6 for e in ch.get("events") or []))]
    return max(hits, key=lambda c: c.get("last_seen", "")) if hits else None


def _rid(sig):
    """79절 R115: 사슬 줄 번호 — 같은 사건 · 사슬 · 단계면 언제 다시 계산해도 같다."""
    return hashlib.sha1(sig.encode()).hexdigest()[:12]


def _dir_of(row, code):
    return next((o.get("dir") for o in row.get("map_dirs") or [] if o.get("kind") == "종목" and o.get("code") == code), "")


def _holds(row, ch, code, now_iso, updates):
    """79-1: 73절 `유보` 방향 줄을 사슬에 걸어 두고, 사슬이 다음 단계로 가면 그 사건의 방향으로 갱신 줄을 낸다.
    row 가 다음 단계를 연 사건이면 걸린 유보를 풀고, row 자신이 유보면 새로 건다."""
    d = _dir_of(row, code)
    if d and d not in ("유보", "모름"):
        for h in ch.pop("holds", []):
            updates.append({"of": "facts", "update_of": h["thread"], "event": h["event"], "code": h["code"],
                            "set": {"dir": d}, "why": f"같은 사슬({ch['cid']})의 다음 단계: {row.get('thread') or row.get('event', '')}",
                            "at": now_iso})
            stats["유보 풀림"] += 1
    if d == "유보" and (row.get("thread") or row.get("event")):
        h = {"thread": row.get("thread", ""), "event": row.get("event", ""), "code": code}
        if h not in ch.get("holds", []):
            ch.setdefault("holds", []).append(h)


def link(rows, events_facts, open_, now_iso, seen=None, pending=None):
    """rows: 이번 회차 블로그 사건 줄(map_line · map_dirs · first_at · thread). open_: {cid: 사슬} (고쳐 씀).
    seen: {표시: 처리한 시각} (고쳐 씀). pending: {사건|사슬: 못 이음 줄} (고쳐 씀, 79절 R115).
    → (이번 회차 사슬 줄 목록, 갱신 줄 목록). 사슬 = cid · chain · code · key · start · last_date · last_seen · stage · next_by · threads · stages · closed · holds."""
    pending = {} if pending is None else pending
    updates = []
    items = []
    for row in sorted(rows, key=lambda r: (r.get("first_at") or "", r.get("event", ""))):
        if row.get("market") == "us":
            continue
        chain = chain_of(row)
        if not chain:
            continue
        if _to_mou_end(row, chain, open_, events_facts):
            items.append([row, "M3", END, "code", code_phase("M3", row)])
            stats["본계약 → M3 끝"] += 1
            continue
        stage, by = code_stage(chain, row)
        ph = code_phase(chain, row)                       # 88절: 세부 단계 (표에 없는 사슬 · 후보 여럿이면 '')
        if ph:
            if chain == "M1" and ph in PRE_OPEN and stage not in (END, BREAK):
                stage, by = PUSH, "code"                  # 88-3 Q75: 개발 착수 · 시제품 · 시험 = 추진 + phase
            elif stage is None:
                stage, by = phase_stage(chain, ph), "code"   # 세부 단계 낱말로 단계를 읽음 (AI 안 부름)
            stats["phase"] += 1
        items.append([row, chain, stage, by, ph])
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
    for row, chain, stage, by, ph in items:
        sk = (stage or "") + (f"/{ph}" if ph else "")    # 88절: 세부 단계가 바뀐 사건은 다시 본다(앞으로 갔으면 줄)
        sig, esig = _sig(row, chain, sk), _esig(row, chain, sk)
        pkey = sig.rsplit("|", 1)[0]                      # 사건|사슬 — 단계를 못 읽은 줄과 다음에 읽은 줄을 맞대는 열쇠
        late = pending.get(pkey) if pending.get(pkey, {}).get("kind") == "ai" else None
        owner = _owner(row, chain, open_) if stage else None
        legacy = ph and (_sig(row, chain, stage or "") in seen or _esig(row, chain, stage or "") in seen) \
            and not (owner and phase_ahead(chain, ph, owner.get("phase", "")))   # 배포 전 표시(세부 단계 없음)로 이미 본 사건
        if sig in seen or esig in seen or legacy:
            stats["repeat"] += 1
            if owner:                                     # 12-19 확인: 다시 온 사건에도 사슬 표시 — 글은 최근 회차 사건 목록으로 쓴다
                if ph and not owner.get("phase") and chain in PHASES:
                    owner["phase"] = ph                   # 88절: 배포 전 사슬에 세부 단계를 처음 적어 둠 (줄은 안 냄)
                _mark(row, owner, True, stage)
            continue
        if by == "ai 실패" and late:                      # 이미 못 이음으로 보낸 사건 — 다음 회차에 다시 묻는다
            stats["repeat"] += 1
            continue
        if by != "ai 실패":                               # 단계를 못 읽은 사건은 표시하지 않는다: 다음 회차에 다시 묻도록
            seen[sig] = seen[esig] = now_iso
        if by == "ai" and stage is None:
            stats["notChain"] += 1
            if late:
                pending.pop(pkey)
                updates.append({"of": "chains", "update_of": late["rid"], "set": {"link": "사슬 아님"},
                                "why": "다음 회차에 다시 읽으니 이 사슬의 일이 아님", "at": now_iso})
            continue
        code, thread = code_of(row), row.get("thread") or ""
        key = key_of(row, events_facts)
        date = (row.get("first_at") or now_iso)[:10]
        _, fnums = _cited(row)
        base = {"rid": _rid(sig), "date": date, "time": (row.get("first_at") or "")[11:16], "code": code, "thread": thread,
                "event": row.get("event", ""), "map_line": row.get("map_line", ""), "chain": chain, "stage": stage or "", "key": key,
                "phase": ph, "f": fnums, "by": by, "next_by": next_by(row), **fact_cols(row, events_facts)}
        if by == "ai 실패":
            out.append(dict(base, cid=None, link="못 이음", prev="", gap=None))
            pending[pkey] = {"kind": "ai", "rid": base["rid"], "at": now_iso}
            stats["못 이음"] += 1
            continue

        def again_of(ch):                                 # 다시 실림 — 앞 회차에 못 이음으로 보낸 줄이면 그 줄을 고친다
            ch["last_seen"] = now_iso
            stats["repeat"] += 1
            if ph and not ch.get("phase") and chain in PHASES:   # 배포 전 사슬 · 못 읽은 사슬: 다시 실린 기사로 세부 단계를 처음 적어 둠
                ch["phase"] = ph
            _mark(row, ch, True, stage)
            _holds(row, ch, code, now_iso, updates)
            if late:
                pending.pop(pkey)
                updates.append({"of": "chains", "update_of": late["rid"],
                                "set": {"stage": stage, "chain": ch["chain"], "cid": ch["cid"], "link": "다시 실림", "by": by},
                                "why": "다음 회차에 단계를 다시 읽으니 이미 적은 단계의 다시 실림", "at": now_iso})
        cs = chain.split("|")
        pool = [ch for ch in open_.values() if set(ch["chain"].split("|")) & set(cs) and ch.get("code", "") == code
                and (code or thread and thread in ch.get("threads", []) or _key_strict(key, ch.get("key", ""), row.get("event", ""), ch))]
        same_thread = [ch for ch in pool if thread and thread in ch.get("threads", [])]
        hit = []
        if same_thread:                                   # 같은 thread 로 이미 본 사슬 — 다시 실림이거나 다음 단계
            ch = max(same_thread, key=lambda c: c["last_seen"])
            ahead = phase_ahead(chain, ph, ch.get("phase", ""))
            if ch.get("closed"):
                if not (ahead and stage == END and ch["stage"] == END):   # 88절: 끝 뒤 세부 단계(준공 → 양산 · 허가 → 출시)만 줄
                    again_of(ch)
                    continue
            elif ORDER[stage] <= ORDER[ch["stage"]] and not ahead:
                again_of(ch)                              # 같은 단계 · 앞 단계의 다시 실림: 줄 없음 (세부 단계가 앞으로 갔으면 줄)
                continue
            hit = [ch]
        else:
            live = [ch for ch in pool if not ch.get("closed") and _same_work(key, base["event"], ch)]
            ahead = [ch for ch in live if phase_ahead(chain, ph, ch.get("phase", ""))]   # 88절: 세부 단계가 앞으로 간 사슬
            again = [ch for ch in live if ORDER[stage] <= ORDER[ch["stage"]] and ch not in ahead
                     and any(_ev_sim(base["event"], e) >= 0.6 for e in ch.get("events") or [])]
            if again:                                     # 같은 단계 · 앞 단계에 거의 같은 사건 이름 = 다시 실림 (12-19: 시작 뒤 '추진' 기사가 새 사슬을 열었다)
                again_of(again[0])
                continue
            if stage in (PUSH, START):
                exact = [ch for ch in live if key and ch.get("key") == key and stage in ch.get("stages", []) and ch not in ahead]
                push = [ch for ch in live if ch["stage"] == PUSH]
                if exact:                                 # 열쇠까지 같은 같은 단계의 다른 thread = 같은 일 다시 실림
                    exact[0].setdefault("threads", []).append(thread)
                    again_of(exact[0])
                    continue
                if stage == START and len(push) == 1:     # 추진 → 시작
                    hit = push
                elif len(ahead) == 1:                     # 88절: 개발 착수 → 시제품(둘 다 추진) · 1상 → 2상(둘 다 시작)
                    hit = ahead
            elif len(live) == 1:
                hit = live
            elif len(live) > 1:
                keyed = [ch for ch in live if key and ch.get("key") == key]
                if len(keyed) != 1:
                    out.append(dict(base, cid=None, link="못 이음", prev="", gap=None, cands=[c["cid"] for c in live]))
                    pending[pkey] = {"kind": "cands", "rid": base["rid"], "cands": [c["cid"] for c in live], "key": key,
                                     "date": date, "at": now_iso}
                    stats["못 이음"] += 1
                    continue
                hit = keyed
            if not hit and not live and stage == END and ph:   # 88절: 끝난 사슬의 다음 세부 단계(준공 → 양산 · 허가 → 출시)
                done = [ch for ch in pool if ch.get("closed") and ch["stage"] == END and _same_work(key, base["event"], ch)
                        and ch.get("phase") in PHASES.get(chain, [])]
                fwd = [ch for ch in done if phase_ahead(chain, ph, ch["phase"])]
                if len(fwd) == 1:
                    hit = fwd
                elif done and not fwd:                    # 끝난 사슬의 같은 · 앞 세부 단계 = 다시 실림 (기록 밖 새 사슬을 열지 않음)
                    again_of(max(done, key=lambda c: c["last_seen"]))
                    continue
        if hit:
            ch = hit[0]
            c = next(x for x in ch["chain"].split("|") if x in cs)
            old_ph = ch.get("phase", "")
            line_ph = ph if (not old_ph or phase_ahead(c, ph, old_ph)) else ""   # phase 는 앞으로만 (88-3 R137)
            line = dict(base, chain=c, phase=line_ph, cid=ch["cid"], link="이음", prev=ch.get("last_thread", ""), gap=_gap(ch["last_date"], date))
            if line_ph:
                ch["phase"] = line_ph
                stats["phase 이음"] += 1
            ch.update(chain=c, stage=stage, last_date=date, last_seen=now_iso, last_thread=thread,
                      next_by=base["next_by"] or ch.get("next_by", ""), key=ch.get("key") or key)
            _mark(row, ch, False)                         # 앞 단계 이력은 이번 단계를 더하기 전에
            ch.setdefault("stages", []).append(stage)
            _step(ch, date, stage, base["event"], thread, line_ph)
            _holds(row, ch, code, now_iso, updates)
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
                          "next_by": base["next_by"], "phase": ph}
            _mark(row, open_[cid], False)
            _step(open_[cid], date, stage, base["event"], thread, ph)
            _holds(row, open_[cid], code, now_iso, updates)
            if stage in (END, BREAK):
                open_[cid]["closed"] = now_iso
            stats[lk] += 1
        if late:                                          # 앞 회차의 못 이음 줄을 이 값으로 고친다 (새 줄은 내지 않음)
            pending.pop(pkey)
            updates.append({"of": "chains", "update_of": late["rid"],
                            "set": {k: line.get(k) for k in ("stage", "chain", "cid", "link", "prev", "gap", "by")},
                            "why": "다음 회차에 단계를 다시 읽음", "at": now_iso})
            continue
        out.append(line)
    updates += _settle(open_, pending, now_iso)
    return out, updates


def _settle(open_, pending, now_iso):
    """후보가 여럿이라 못 이음이던 줄: 후보 가운데 열쇠가 같은 사슬이 하나로 가려지면 갱신 줄 (79-1 표 첫 줄)."""
    ups = []
    for pk, p in list(pending.items()):
        if p.get("kind") != "cands" or not p.get("key"):
            continue
        keyed = [open_[c] for c in p["cands"] if c in open_ and open_[c].get("key") == p["key"]]
        if len(keyed) != 1:
            continue
        ch = keyed[0]
        prior = [st for st in ch.get("steps") or [] if st.get("date", "") <= p["date"]]
        ups.append({"of": "chains", "update_of": p["rid"],
                    "set": {"cid": ch["cid"], "link": "이음", "prev": prior[-1].get("thread", "") if prior else "",
                            "gap": _gap(prior[-1]["date"], p["date"]) if prior else None},
                    "why": f"후보 가운데 열쇠가 맞는 사슬이 하나로 가려짐({ch['cid']})", "at": now_iso})
        del pending[pk]
        stats["못 이음 풀림"] += 1
    return ups


STEPS_MAX = 12            # 사슬마다 단계 이력(날짜 · 단계 · 사건 이름) — write.py 가 '앞선 단계'로 글에 씀


def _step(ch, date, stage, event, thread="", phase=""):
    st = {"date": date, "stage": stage, "event": event, "thread": thread}
    ch["steps"] = (ch.get("steps") or [])[-(STEPS_MAX - 1):] + [dict(st, phase=phase) if phase else st]


def _mark(row, ch, repeat, stage=""):
    """사건 줄에 사슬 표시(row['_chain']) — 글쓰기용. prev = 이번 단계 앞의 이력(다시 실림이고 마지막 단계가 같은 단계면 이번 일 자신이라 뺌)."""
    steps = list(ch.get("steps") or [])
    if repeat and steps and steps[-1].get("stage") == stage:
        steps = steps[:-1]
    row["_chain"] = {"cid": ch["cid"], "chain": ch["chain"], "stage": ch.get("stage", ""), "phase": ch.get("phase", ""), "repeat": repeat,
                     "start": ch.get("start", ""), "prev": steps[-5:]}


def prune(open_, now, seen=None, pending=None):
    """닫힌 지 DONE_DAYS 지난 사슬 · 처리 표시 · 못 이음 줄을 뺀다(열린 사슬은 기한 없이). 뺀 열쇠 목록.
    DONE_DAYS 동안 풀리지 않은 못 이음 줄은 못 이음으로 남는다(갱신 없음)."""
    cut = (now - timedelta(days=DONE_DAYS)).isoformat()
    for k in [k for k, v in (seen or {}).items() if v < cut]:
        del seen[k]
    for k in [k for k, v in (pending or {}).items() if v.get("at", "") < cut]:
        del pending[k]
    old = [k for k, ch in open_.items() if ch.get("closed") and ch["closed"] < cut]
    for k in old:
        del open_[k]
    return old


def open_view(open_, today):
    """R108 열린 사슬 목록 꼴: cid · key · start · last_date · last_seen · stage · phase(88절) · next_by (+ chain · code · 열림 n일째 · 기한 지남)."""
    out = []
    for ch in open_.values():
        if ch.get("closed"):
            continue
        out.append({k: ch.get(k, "") for k in ("cid", "chain", "code", "key", "start", "last_date", "last_seen", "stage", "phase", "next_by")}
                   | {"days": _gap(ch["start"], today) or 0, "overdue": bool(ch.get("next_by") and ch["next_by"] < today)})
    return out


def load(db):
    """(열린 · 최근 닫힌 사슬, 처리 표시, 못 이음 줄). 처리 표시 · 못 이음 줄은 chain_seen/kr 문서 하나."""
    snap = db.collection("chain_seen").document("kr").get()
    open_ = {d.id: d.to_dict() for d in db.collection("chains").stream()}
    _loaded.clear()
    _loaded.update({k: _fp(v) for k, v in open_.items()})
    got = (snap.to_dict() or {}) if snap.exists else {}
    return open_, got.get("seen", {}), got.get("pending", {})


_loaded = {}                                              # 읽은 때의 사슬 모습 — 바뀐 사슬만 다시 쓴다


def _fp(ch):
    return json.dumps(ch, ensure_ascii=False, sort_keys=True, default=str)


def save(db, open_, removed=(), seen=None, pending=None):
    items = [(k, ch) for k, ch in open_.items() if _loaded.get(k) != _fp(ch)]
    for s in range(0, len(items), 400):
        batch = db.batch()
        for k, ch in items[s:s + 400]:
            batch.set(db.collection("chains").document(k), ch)
        batch.commit()
    for k in removed:
        db.collection("chains").document(k).delete()
    if seen is not None:
        db.collection("chain_seen").document("kr").set({"seen": seen, "pending": pending or {}})
    _loaded.update({k: _fp(ch) for k, ch in items})
    return len(items)


def tally_line(rows, open_, today):
    c = Counter(r["link"] for r in rows)
    ov = open_view(open_, today)
    return (f"[사슬] 새 {c['새 사슬']} · 이음 {c['이음']} · 못 이음 {c['못 이음']} · 기록 밖 {c['기록 밖']} · "
            f"열린 사슬 {len(ov)} · 기한 지남 {sum(1 for o in ov if o['overdue'])}")
