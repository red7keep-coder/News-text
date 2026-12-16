"""글쓰기 전 사실 다듬기 — 사실관계도 문장도 코드가 정하고, AI는 다듬기만 (12-13 사용자, 아직 회차에 붙이지 않음 · 목업 단계).

  ① 때 계산    AI는 기사에 적힌 때 표현을 글자 그대로(when_text: '전날' · '지난달' · '지난 7월' · '11일')만 옮기고,
                실제 날짜는 코드가 기사 게시일로 계산한다. 못 정하면 '때 모름'으로 둔다(앞 문장 날짜에 붙이지 않게).
  ② 숫자      숫자마다 누구의 값인지(subject) · 언제 값인지(when)를 붙인다. 지분율 · 순위 같은 상태값이
                사건 날짜보다 앞선 때의 값이면 '지난 값'으로 표시한다. 다른 숫자로 계산되는 숫자(차 · 곱)는 계산해 맞는지 본다.
  ③ 같은 일    주체가 같고 같은 숫자를 쓴 사실은 하나로 합친다(공시일 · 거래일이 달라 두 줄이 된 것).
  ④ 문단      원문 기사의 문단 · 순서를 따른다(12-13 사용자: 기자가 붙여 둔 원인과 결과 · 주장과 반박이 남게). 사실이 원문 어디에 있었는지는
                사실 뽑기 때 코드가 본문에서 숫자 · 발언 · 때 표현으로 찾아 번호(para · seq)만 남긴다. 번호가 없을 때만 때로 가른다(예비):
                결과(사건 날짜) · 어떻게(앞 7일) · 경과(그보다 앞, 오래된 것부터) · 지금과 입장(때 없음) · 발언.
                한 곳만 쓴 숫자는 그 숫자 구절(phrase)만 빼고, 숫자가 알맹이면 사실째 뺀다.
  ④-2 질문 묶음  (12-13 사용자: 기사처럼 다시 쓰는 것이 목적이 아니다 — 독자의 질문에 답하되, 사건마다 그 사건의 이야기로 시작한다)
                사실을 독자의 질문으로 묶는다(story_blocks): 무슨 일 · 어떻게 · 숫자로 견주면 · 앞선 흐름 · 당사자들의 말 · 함께 엮인 곳.
                이 사건만의 특징(features: 며칠 만인지 · 맞선 값 · 흐름의 길이 · 맞선 입장)을 사실에서 계산해 AI에게 이야기 재료로 준다.
                AI는 제목 · 도입 · 묶음 순서 · 소제목(이 사건에 맞는 질문)을 정하고, 코드가 초안과 견준다(story_check). 걸리면 기본 꼴로 낸다.
                질문 목록(question_status): 질문마다 필요한 재료 조건을 적어 두고 사건마다 전부 대 본다. 답이 없는 질문도 목록에 남긴다.
                AI가 기사에서 새로 뽑은 질문은 후보로 쌓고, 여러 사건에서 되풀이되면 목록에 올린다(News-text-doc 독자-질문-후보.md).
  ④의 원문 순서 문단(plan_by_source)은 기사 꼴 글의 예비로만 남긴다.
  ⑤ 문장      사실 한 줄 = 문장 하나. 날짜 넣기 · 합니다체 · 발언 따옴표 · 사람 표기를 코드가 한다(초안). AI를 부르지 않아도 글이 된다.
  ⑥ 다듬기 검사  AI가 초안을 다듬은 글(이음말 · 문장 잇기만 허용)을 초안과 견준다: 문단마다 숫자 · 날짜 · 발언이 그대로인지, 새 낱말이 없는지.
                걸리면 다시 쓰게 하지 않고 초안을 그대로 쓴다.
  ⑦ 검사      다 쓴 글에서 문장의 날짜(적힌 날짜 · '같은 날' · '이날')와 그 문장 숫자의 사실 날짜가 맞는지,
                지난 값을 때 없이 지금 일처럼 썼는지, 한 숫자가 두 날짜에 나오는지, 정도 · 평가 낱말을 코드로 본다.
"""
import re
from collections import Counter
from datetime import date, timedelta

import names

STATE_WORDS = re.compile(r"지분율|순위|점유율|잔액|보유")          # 시점이 지나면 값이 바뀌는 상태값
DEGREE_WORDS = re.compile(r"소폭|대폭|크게|급격히|가파르게|겨우|무려|불과")   # 정도 · 평가 (숫자만 쓰고 크기 판단은 독자에게)
SAME_DAY = re.compile(r"같은 날|이날|당일")
PRESENT_VERB = re.compile(r"(상승|하락|높아|낮아|늘|줄|올랐|올라|됐|되었|기록)")
HOW_DAYS = 7          # 사건 날짜 앞 이만큼은 '어떻게' 문단, 그보다 앞은 '경과' 문단


# ---------- ① 때 계산 ----------

def _shift_month(y, m, n):
    m += n
    while m < 1:
        m, y = m + 12, y - 1
    while m > 12:
        m, y = m - 12, y + 1
    return y, m


def resolve_when(text, published):
    """기사에 적힌 때 표현 → ('YYYY-MM-DD' · 'YYYY-MM' · 'YYYY' · '', 어떻게 정했는지).
    연 · 월 · 일을 따로 읽고, 빠진 것은 게시일로 채운다. 지난 일은 게시일을 넘지 않게, '오는'이 붙으면 게시일 뒤로."""
    t = (text or "").strip()
    p = published
    if not t:
        return "", "때 없음"
    m = re.search(r"(\d+)\s*일\s*전", t)
    if m:
        return (p - timedelta(days=int(m.group(1)))).isoformat(), f"'{t}' = 게시일 {m.group(1)}일 전"
    if re.search(r"오늘|이날|금일|당일", t):
        return p.isoformat(), f"'{t}' = 게시일"
    if re.search(r"전날|어제|전일", t):
        return (p - timedelta(days=1)).isoformat(), f"'{t}' = 게시일 하루 전"
    if re.search(r"그제|그저께|이틀 전", t):
        return (p - timedelta(days=2)).isoformat(), f"'{t}' = 게시일 이틀 전"
    if re.search(r"내일|익일", t):
        return (p + timedelta(days=1)).isoformat(), f"'{t}' = 게시일 다음 날"
    ahead = bool(re.search(r"오는|다음|내달|내년|예정", t))
    y = mo = d = None
    m = re.search(r"(\d{4})년", t)
    if m:
        y = int(m.group(1))
    elif re.search(r"지난해|작년|전년", t):
        y = p.year - 1
    elif re.search(r"올해|금년", t):
        y = p.year
    elif "내년" in t:
        y = p.year + 1
    m = re.search(r"(\d{1,2})월", t)
    if m:
        mo = int(m.group(1))
    elif re.search(r"지난달|전달|전월", t):
        y, mo = _shift_month(p.year, p.month, -1)
    elif re.search(r"이달|이번\s?달", t):
        y, mo = p.year, p.month
    elif re.search(r"다음\s?달|내달", t):
        y, mo = _shift_month(p.year, p.month, 1)
    m = re.search(r"(\d{1,2})일", t)
    if m:
        d = int(m.group(1))
    if mo is None and d is None:
        return (f"{y:04d}", f"'{t}' = {y}년") if y else ("", f"'{t}' → 날짜 못 정함 (때 모름)")
    if mo is None:                                            # 일만: 게시 달, 게시일을 넘으면 지난달 ('오는'이면 반대)
        if y is not None:
            return "", f"'{t}' → 날짜 못 정함 (때 모름)"
        y, mo = p.year, p.month
        if ahead and d < p.day:
            y, mo = _shift_month(y, mo, 1)
        elif not ahead and d > p.day:
            y, mo = _shift_month(y, mo, -1)
        how = f"'{t}' + 게시 달"
    elif y is None:                                           # 월(일): 게시일 앞의 가장 가까운 그 달
        if ahead:
            y = p.year if (mo, d or 31) >= (p.month, p.day) else p.year + 1
        else:
            same = mo == p.month and d is None and "지난" in t   # 12월에 쓴 '지난 12월' = 지난해 12월
            y = p.year if (mo, d or 1) <= (p.month, p.day) and not same else p.year - 1
        how = f"'{t}' = 게시일 {'뒤' if ahead else '앞'}의 {mo}월"
    else:
        how = f"'{t}' 적힌 그대로" if re.search(r"\d{4}년", t) else f"'{t}' + 게시일 기준 연 · 월"
    try:
        date(y, mo, d or 1)
    except ValueError:
        return "", f"'{t}' → 없는 날짜 (때 모름)"
    return (f"{y:04d}-{mo:02d}-{d:02d}" if d else f"{y:04d}-{mo:02d}"), how


def day_text(when, today):
    """'2026-12-10' → '10일'(이번 달) · '11월'(올해 다른 달, 일 없음) · '2025년'."""
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", when or "")
    if not m:
        return ""
    y, mo, d = int(m.group(1)), m.group(2) and int(m.group(2)), m.group(3) and int(m.group(3))
    if not mo:
        return f"{y}년"
    if not d:
        return f"{mo}월" if y == today.year else f"{y}년 {mo}월"
    if y != today.year:
        return f"{y}년 {mo}월 {d}일"
    return f"{d}일" if mo == today.month else f"{mo}월 {d}일"



# ---------- ② 숫자 ----------

def norm_num(v):
    return re.sub(r"[,\s]", "", str(v or ""))


_BIG = (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4))
_SMALL = (("천", 1000), ("백", 100), ("십", 10))
_PLAIN = re.compile(r"\d+(?:\.\d+)?")


def _part(s, units):
    total = 0.0
    for k, mul in units:
        if k in s:
            head, s = s.split(k, 1)
            x = (1.0 if units is _SMALL and not head else None) if not _PLAIN.fullmatch(head) else float(head)
            if x is None:
                x = _part(head, _SMALL) if units is _BIG else None
            if x is None:
                return None
            total += x * mul
    if s:
        x = float(s) if _PLAIN.fullmatch(s) else (_part(s, _SMALL) if units is _BIG else None)
        if x is None:
            return None
        total += x
    return total


def to_number(v):
    """'325,000' → 325000.0 · '370억5천만' → 37050000000.0 · 못 읽으면 None."""
    s = norm_num(v)
    return float(s) if _PLAIN.fullmatch(s) else (_part(s, _BIG) if s else None)


_BODY_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?(?:[조억만천백십]\d*(?:\.\d+)?)*")     # 본문 속 숫자 꼴: 32만5천 · 370억5000만 · 21.07


def num_key(v):
    """견줄 때 쓰는 값: '32만5000' · '325,000' → 같은 열쇠. 못 읽는 값은 글자 그대로."""
    x = to_number(v)
    return norm_num(v) if x is None else f"{x:.6f}".rstrip("0").rstrip(".")


def body_keys(n):
    """본문 숫자와 견줄 열쇠들: 값 그대로 + 단위 앞머리(조 · 억 · 만 · 천)를 붙인 값.
    사실 줄은 '2655' · '억원' 으로 적고 본문은 '2655억원' 이라, 값만 견주면 본문에 있는데도 없다고 나온다(12-16 HD현대일렉트릭 표본)."""
    head = re.match(r"[조억만천]+", str(n.get("unit") or ""))
    keys = {num_key(n["value"])}
    if head:
        keys.add(num_key(norm_num(n["value"]) + head.group()))
    return keys


def agreed_numbers(facts, extra=()):
    """기사 두 곳 이상이 같은 값을 쓴 숫자의 열쇠 집합 (사실의 article 칸으로 센다). extra = 따로 확인된 값."""
    seen = {}
    for f in facts:
        for n in f.get("numbers") or []:
            seen.setdefault(num_key(n["value"]), set()).add(f.get("article"))
    return {k for k, arts in seen.items() if len(arts) >= 2} | {num_key(x) for x in extra}


ONE_SOURCE_GRADES = {"news", "primary"}      # 한 곳만 써도 싣는 언론사 등급 (미국 회차 59절과 같은 이름. 한국은 사용자 12-13: 1급 언론사는 한 곳도 쓴다)


def verify_numbers(facts, body):
    """숫자마다 기사 본문에 그 값이 실제로 있는지 본다(in_body). 값으로 견준다: '325,000' = 본문의 '32만5천'.
    한 곳 숫자를 쓰려면 꼭 필요하다 — 두 곳 규칙이 걸러 주던 'AI가 잘못 옮긴 숫자'를 이것이 대신 거른다."""
    have = {num_key(x) for x in _BODY_NUM.findall(body or "")}
    return [dict(f, numbers=[dict(n, in_body=bool(body_keys(n) & have)) for n in f.get("numbers") or []]) for f in facts]


def usable_numbers(facts, grades, extra=()):
    """글에 쓸 수 있는 숫자 → ({열쇠}, {열쇠: 까닭}).
      ① 기사 두 곳 이상이 같은 값을 씀
      ② 한 곳만 썼지만 그 언론사가 1급(ONE_SOURCE_GRADES)이고 · 값이 본문에 실제로 있고 · 확정된 사실(stage 가 discussing 이 아님)
    두 곳이 같은 주체 · 같은 이름 · 같은 때의 숫자를 서로 다른 값으로 쓰면 둘 다 쓰지 않는다."""
    two = agreed_numbers(facts, extra)
    why = {k: "두 곳 이상" for k in two}
    clash, seen = set(), {}
    for f in facts:
        for n in f.get("numbers") or []:
            key = ((n.get("subject") or "")[:2], n.get("name"), n.get("when") or "")
            for art, k in seen.setdefault(key, []):
                if art != f.get("article") and k != num_key(n["value"]) and "(전)" not in (n.get("name") or ""):
                    clash |= {k, num_key(n["value"])}
            seen[key].append((f.get("article"), num_key(n["value"])))
    for f in facts:
        for n in f.get("numbers") or []:
            k = num_key(n["value"])
            if k in why or k in clash:
                continue
            if grades.get(f.get("article")) in ONE_SOURCE_GRADES and n.get("in_body") and f.get("stage") != "discussing":
                why[k] = "1급 한 곳 · 본문 대조"
    for k in clash - two:
        why.pop(k, None)
    return set(why), why


def calc_links(facts, agreed):
    """다른 숫자로 계산되는 숫자를 찾는다: %의 차(= %포인트) · 주식 수 × 주당 값(= 금액).
    → [{id, value, unit, how, ok(계산 재료가 모두 두 곳 이상인가)}]. 글에 쓸지는 따로 정한다(지금은 보여 주기만)."""
    nums = [(f["id"], n, to_number(n["value"])) for f in facts for n in f["numbers"]]
    nums = [x for x in nums if x[2] is not None]
    txt = lambda n: f"{n['value']}{n.get('unit') or ''}"
    out, seen = [], set()
    for fid, c, cv in nums:
        unit, hit = c.get("unit") or "", None
        if unit.startswith(("%p", "%포인트")):
            pct = [(n, v) for _, n, v in nums if (n.get("unit") or "") == "%"]
            hit = next(((a, b, "−") for a, av in pct for b, bv in pct if abs(av - bv - cv) < 0.005), None)
        elif unit == "원":
            hit = next(((a, b, "×") for _, a, av in nums if (a.get("unit") or "") == "주"
                        for _, b, bv in nums if (b.get("unit") or "") == "원" and b is not c and abs(av * bv - cv) <= cv * 1e-9), None)
        if hit and num_key(c["value"]) not in seen:
            seen.add(num_key(c["value"]))
            a, b, op = hit
            out.append({"id": fid, "value": c["value"], "unit": unit, "how": f"{txt(a)} {op} {txt(b)}",
                        "ok": all(num_key(x["value"]) in agreed for x in (a, b))})
    return out


# ---------- ③ 같은 일 ----------

def prepare(facts, published, main_when):
    """AI가 뽑은 사실(what · who · when_text · numbers[subject · name · value · unit · when_text]) → 때 · 숫자 시점을 정한 사실.
    main_when: 사건의 날짜(공시일 등). 상태값이 이보다 앞선 때의 값이면 stale."""
    out = []
    for i, f in enumerate(facts, 1):
        when, how = resolve_when(f.get("when_text"), published)
        g = dict(f, id=f.get("id") or f"F{i}", when=when, when_how=how, numbers=[])
        for n in f.get("numbers") or []:
            nw, nhow = resolve_when(n.get("when_text") or f.get("when_text"), published)
            state = bool(STATE_WORDS.search(n.get("name") or ""))
            stale = bool(state and nw and main_when and nw < main_when[:len(nw)])
            g["numbers"].append(dict(n, when=nw, when_how=nhow, state=state, stale=stale))
        out.append(g)
    return out


MERGE_DAYS = 3        # 주체 · 숫자가 같아도 날짜가 이보다 벌어지면 다른 일(계약 11월 2일 · 거래 마무리 12월 10일)


def _near(a, b):
    """두 때가 같은 일로 볼 만큼 가까운가: 한쪽이 없거나, 한쪽이 다른 쪽의 앞부분('2026-11' · '2026-11-04')이거나, 날짜 차가 MERGE_DAYS 안."""
    if not a or not b or a.startswith(b) or b.startswith(a):
        return True
    return len(a) == len(b) == 10 and abs((date.fromisoformat(a) - date.fromisoformat(b)).days) <= MERGE_DAYS


def _bare(t):
    return re.sub(r"[^가-힣A-Za-z0-9]", "", t or "")


def merge_same(facts):
    """같은 일을 하나로. 같은 일 = 사건 묶기가 같은 사실로 본 것(group 칸에 대표 사실 id) 또는 주체가 같고 같은 숫자를 썼고 때가 가까운 것.
    먼저 나온 사실(뼈대 기사)의 문장을 남긴다. 날짜가 다르면 둘 다 남기고(dates), 한쪽이 더 자세하면('11월' · '11월 4일') 자세한 쪽을 쓴다.
    발언 글자가 언론사마다 다르면 두 곳이 함께 쓴 앞부분만 쓴다. → (사실 목록, 합친 기록)."""
    out, log = [], []
    for f in facts:
        vals = {num_key(n["value"]) for n in f["numbers"]}
        share = lambda g: vals & {num_key(n["value"]) for n in g["numbers"]}
        hit = next((g for g in out if f.get("group") == g["id"]
                    or (g.get("who") and g.get("who") == f.get("who") and share(g) and _near(g["when"], f["when"]))), None)
        if not hit:
            out.append(dict(f, dates=[(f["when"], f.get("when_label") or "")] if f["when"] else [], merged=[], merged_pos=[]))
            continue
        mine, theirs = {num_key(n["value"]) for n in hit["numbers"]}, vals
        if f.get("group") != hit["id"] and theirs > mine:      # 같은 숫자에 다른 숫자를 더 담은 사실 → 그 문장을 남긴다
            hit.update(what=f["what"], numbers=f["numbers"], who=f.get("who") or hit.get("who"), when=f["when"],
                       dates=[(f["when"], f.get("when_label") or "")] if f["when"] else [])     # 때도 그 문장의 것으로(없으면 때 없음)
            richer = True
        else:
            richer = False
        hit["merged"].append(f["id"])
        hit["merged_pos"].append((f.get("article"), f.get("para") or 0, (f.get("seq") or 0, f.get("ord") or 0)))
        why = "사건 묶기가 같은 사실로 봄" if f.get("group") == hit["id"] else f"주체 '{f['who']}', 같은 숫자"
        if richer:
            why += " · 더 많이 담은 쪽의 문장을 남김"
        old = hit["when"]
        if f["when"] and old != f["when"] and f["when"].startswith(old):          # 더 자세한 때
            hit["when"] = f["when"]
            hit["dates"] = [(d, l) for d, l in hit["dates"] if d != old]
            for n in hit["numbers"]:
                if n["when"] == old:
                    n["when"] = f["when"]
            why += f" · 때를 더 자세한 쪽으로({old or '없음'} → {f['when']})"
        if f["when"] and all(f["when"] != d for d, _ in hit["dates"]) and not any(d.startswith(f["when"]) for d, _ in hit["dates"]):
            hit["dates"].append((f["when"], f.get("when_label") or ""))
        qa, qb = (hit.get("quote") or {}).get("text"), (f.get("quote") or {}).get("text")
        if qa and qb and _bare(qa) != _bare(qb):
            if _bare(qa).startswith(_bare(qb)):
                hit["quote"] = dict(hit["quote"], text=qb)
                why += " · 발언은 두 곳이 함께 쓴 앞부분만"
            elif not _bare(qb).startswith(_bare(qa)):
                hit["quote_differs"] = True
                why += " · 발언 글자가 언론사마다 다름"
        log.append(f"{f['id']} → {hit['id']} ({why})")
    return out, log


# ---------- ④ 문단 ----------

_Q = str.maketrans("“”‘’", "\"\"''")


def _split_body(body):
    """기사 본문 → [[문장 …] …]. 빈 줄 · 줄바꿈이 문단, '광고' 같은 짧은 줄(20자 아래)은 버린다. 따옴표 안에서는 자르지 않는다."""
    out = []
    for para in re.split(r"\n+", body or ""):
        para = para.strip().translate(_Q)
        if len(para) < 20:
            continue
        masked = re.sub(r"\"[^\"]*\"", lambda m: "_" * len(m.group()), para)
        cuts = [0] + [m.end() for m in re.finditer(r"다\.\s+", masked)] + [len(para)]
        out.append([para[a:b].strip() for a, b in zip(cuts, cuts[1:]) if para[a:b].strip()])
    return out


def locate(facts, body):
    """사실이 원문 어디에 있었는지 찾아 para(문단) · seq(기사 안 문장 순서) · ord(AI가 뽑은 순서, 같은 문장 안의 앞뒤) · pos_how 를 붙인다. 본문은 남기지 않는다.
    문장마다 점수: 발언 글자 10 · 숫자 하나 10(값으로 견줌: '32만5천' = 325,000) · 때 표현 0.5 · 낱말 겹침 0 ~ 1. 숫자 · 발언 없이 찾은 자리는 '어림'."""
    sents = [(pi, s) for pi, para in enumerate(_split_body(body), 1) for s in para]
    out = []
    for i, f in enumerate(facts, 1):
        q = ((f.get("quote") or {}).get("text") or "").translate(_Q)
        vals = [body_keys(n) for n in f.get("numbers") or []]
        best = (0, 0, 0, "", 0)
        for k, (pi, s) in enumerate(sents, 1):
            have = {num_key(x) for x in _BODY_NUM.findall(s)}
            hard = (10 if q and q[:20] in s else 0) + 10 * sum(1 for v in vals if v & have)
            ov = _overlap(s, f.get("what") or "")
            soft = (0.5 if f.get("when_text") and f["when_text"] in s else 0) + ov
            if hard + soft > best[0]:
                best = (hard + soft, pi, k, "숫자 · 발언으로 찾음" if hard else "낱말로 어림", ov)
        ok = best[0] >= 10 or best[4] >= MATCH
        out.append(dict(f, para=best[1] if ok else 0, seq=best[2] if ok else 0, ord=i, pos_how=best[3] if ok else "원문에서 못 찾음"))
    return out


LABELS = {"main": "결과", "how": "어떻게", "past": "경과", "now": "지금 · 입장", "say": "발언"}


def strip_numbers(f, agreed):
    """한 곳만 쓴 숫자를 사실 문장에서 뺀다. 숫자마다 AI가 적어 둔 '함께 빼도 되는 구절'(phrase)을 지운다.
    구절이 없거나 문장에 없으면 그 숫자가 알맹이라는 뜻 → (None, 이유): 사실째 뺀다. → (문장, [뺀 기록])."""
    w, notes, gone = f["what"], [], set()
    for n in f["numbers"]:
        v = f"{n['value']}{n.get('unit') or ''}"
        if num_key(n["value"]) in agreed:
            continue
        ph = n.get("phrase") or ""
        if ph in gone:
            notes.append(f"{v} 한 곳만 → 같은 구절로 뺌")
            continue
        if not ph or ph not in w or num_key(n["value"]) not in {num_key(x) for x in _BODY_NUM.findall(ph)}:
            return None, [f"{v} 한 곳만 썼는데 이 숫자가 알맹이 → 사실째 뺌"]
        w, _ = w.replace(ph, "", 1), gone.add(ph)
        notes.append(f"{v} 한 곳만 → '{ph.strip()}' 뺌")
    return re.sub(r"\s{2,}", " ", w).replace(" ,", ",").strip(), notes


def _role(f, main_when):
    if (f.get("quote") or {}).get("text"):
        return "say"
    w = f["when"]
    if not w or w > main_when:
        return "now"
    if w == main_when:
        return "main"
    if len(w) == 10 and (date.fromisoformat(main_when) - date.fromisoformat(w)).days <= HOW_DAYS:
        return "how"
    return "how" if w == main_when[:7] else "past"


def plan_by_source(facts, main_when, agreed):
    """원문 순서대로 문단을 짠다. 뼈대 = 자리를 아는 사실이 가장 많은 기사. 뼈대 기사에서 같은 문단이던 사실은 한 문단, 순서도 그대로.
    다른 기사에만 있는 사실은 그 기사 안의 이웃을 따라 끼운다: 그 기사에서 이 사실 가까이 있던 사실 가운데 뼈대 사실과 합쳐진 것을 찾아
    (같은 문단 먼저 · 앞쪽 먼저) 그 뼈대 사실 뒤(이웃이 뒤쪽이면 앞)에 둔다. 이웃이 없으면 같은 주체의 마지막 사실 뒤, 그것도 없으면 맨 끝.
    자리를 아는 사실이 하나도 없으면 때로 가르는 plan() 을 쓴다. → ([(자리 이름, [사실 …])], [뺀 기록])"""
    if not any(f.get("para") for f in facts):
        return plan(facts, main_when, agreed)
    count = Counter(f.get("article") for f in facts if f.get("para"))
    base = max(count, key=lambda a: (count[a], -(a or 0)) if isinstance(a, int) else (count[a], 0))
    rows, loose, dropped = [], [], []
    for f in facts:
        text, notes = strip_numbers(f, agreed)
        if text is None:
            dropped.append(f"{f['id']} {notes[0]}")
            continue
        (rows if f.get("para") and f.get("article") == base else loose).append(dict(f, text=text, cut=notes))
    rows.sort(key=lambda f: (f["para"], f["seq"]))
    for f in sorted(loose, key=lambda f: (str(f.get("article")), f.get("seq") or 0, f.get("ord") or 0)):
        me = (f.get("seq") or 0, f.get("ord") or 0)
        near = [(p, q, g["id"]) for g in rows for a, p, q in g.get("merged_pos") or [] if a == f.get("article") and q[0] and me[0]]
        pick = (max((x for x in near if x[0] == f["para"] and x[1] < me), key=lambda x: x[1], default=None)
                or min((x for x in near if x[0] == f["para"] and x[1] > me), key=lambda x: x[1], default=None)
                or max((x for x in near if x[1] < me), key=lambda x: x[1], default=None)
                or min((x for x in near if x[1] > me), key=lambda x: x[1], default=None))
        if pick:
            at, after = next(i for i, g in enumerate(rows) if g["id"] == pick[2]), pick[1] < me
            how = f"그 기사에서 {pick[2]}와 같은 일 {'뒤' if after else '앞'}에 있던 사실 → {pick[2]} {'뒤' if after else '앞'}"
        else:
            at, after = max((i for i, g in enumerate(rows) if g.get("who") == f.get("who")), default=len(rows) - 1), True
            how = "이웃을 못 찾음 → 같은 주체 사실 뒤"
        para = rows[at]["para"]
        while after and at + 1 < len(rows) and rows[at + 1].get("woven") and rows[at + 1]["para"] == para:
            at += 1                                              # 같은 자리에 먼저 끼운 사실 뒤로
        rows.insert(at + 1 if after else at, dict(f, para=para, woven=True, cut=f["cut"] + [how]))
    paras = []
    for f in rows:
        if not paras or paras[-1][0] != f["para"]:
            paras.append((f["para"], []))
        paras[-1][1].append(f)
    return [(f"뼈대 기사 {k}문단", v) for k, v in paras], dropped


def plan(facts, main_when, agreed):
    """(예비) 원문 자리를 모를 때 때로 자리를 정한다. → ([(자리 이름, [사실 …])], [뺀 기록]). 사실에는 text(숫자 가른 문장) · cut(뺀 기록)가 붙는다.
    경과는 오래된 것부터, 때 없는 사실 중 사건 주체의 것은 어떻게 문단 끝에, 발언은 맨 뒤(지금 · 입장 문단에 붙인다)."""
    box, dropped = {k: [] for k in LABELS}, []
    for f in facts:
        text, notes = strip_numbers(f, agreed)
        if text is None:
            dropped.append(f"{f['id']} {notes[0]}")
            continue
        box[_role(f, main_when)].append(dict(f, text=text, cut=notes))
    main_who = next((f.get("who") for f in box["main"] if f["numbers"]), None) or (box["main"][0].get("who") if box["main"] else "")
    box["main"].sort(key=lambda f: not f["numbers"])
    box["how"].sort(key=lambda f: f["when"])
    box["past"].sort(key=lambda f: f["when"])
    mine = [f for f in box["now"] if main_who and f.get("who") == main_who]     # 때 없는 사건 주체의 일 = 사건의 세부 → 어떻게(없으면 결과) 끝에
    box["how" if box["how"] else "main"] += mine
    box["now"] = [f for f in box["now"] if f not in mine] + box.pop("say")
    return [(LABELS[k], v) for k, v in box.items() if v], dropped


# ---------- ④-2 질문 묶음 · 이야기 ----------

BLOCKS = {     # 묶음: (기본 소제목, 독자 질문 문서의 번호 — alphascope-docs 뉴스-새-묶음-기획 3절)
    "what": ("무슨 일인가", "1 · 4"), "how": ("어떻게 이뤄졌나", "1"), "compare": ("숫자로 견주면", "6 · 13"),
    "past": ("앞선 흐름", "21 ~ 23"), "say": ("당사자들의 말", "3"), "others": ("함께 엮인 곳", "42"),
    "missing": ("보도에 나오지 않은 것", "후보"),
}
NOT_REPORTED = re.compile(r"나오지 않습니다\.$")     # '보도에 없음' 문장 — 짝이 되는 사실이 없는 것이 맞다
STANCE = re.compile(r"입장|밝히|밝혔|목적|방침|계획|해명|부인")
OPINION = re.compile(r"호재|악재|기대감|우려|전망|주목|관전|촉각|변수|가능성|것으로 보|관심이 쏠")


def _wk(f):
    return (f.get("who") or "")[:2]          # 주체 열쇠: '조원태 회장 측' · '조원태 회장' → '조원', '호반건설 측' · '호반그룹' → '호반'


def question_status(q, facts, agreed, blocks, calcs=(), outlets=0):
    """질문 하나를 지금 가진 재료에 대 본다 — 질문이 천 개여도 조건만 견주므로 바로 끝난다. → (판정, [근거 사실 id]).
    q["need"]: block(그 묶음이 있나) · text(사실 문장 정규식) · num(숫자 이름 정규식) · calc(계산으로 확인된 숫자: 'pp' = %포인트 차, 그 밖은 단위) · outlets · src('blog' = 블로그 데이터).
    판정: 답함 · 재료 있음(숫자가 한 곳뿐) · 계산으로 답할 수 있음 · 보도에 없음 · 블로그 데이터."""
    need = q.get("need") or {}
    if need.get("src") == "blog":
        return "블로그 데이터", []
    if need.get("block"):
        v = blocks.get(need["block"]) or []
        return ("답함", sorted({x["id"] for x in v})) if v else ("보도에 없음", [])
    if need.get("outlets"):
        return (f"답함 ({outlets}곳)", []) if outlets else ("보도에 없음", [])
    if need.get("calc"):
        hit = [c for c in calcs if c["unit"].startswith(("%p", "%포인트") if need["calc"] == "pp" else need["calc"])]
        ok = [c for c in hit if c["ok"]]
        return (("계산으로 답할 수 있음" if ok else "재료 있음(숫자가 한 곳뿐)") + " · " + (ok or hit)[0]["how"], [(ok or hit)[0]["id"]]) if hit else ("보도에 없음", [])
    hits = [f for f in facts if (need.get("text") and re.search(need["text"], f["what"]))
            or (need.get("num") and any(re.search(need["num"], n["name"]) for n in f["numbers"]))]
    if not hits:
        return "보도에 없음", []
    ids = [f["id"] for f in hits]
    if need.get("num"):
        nums = [n for f in hits for n in f["numbers"] if re.search(need["num"], n["name"])]
        if nums and not any(num_key(n["value"]) in agreed for n in nums):
            return "재료 있음(숫자가 한 곳뿐)", ids
    return "답함", ids


def story_blocks(facts, main_when, agreed, today, missing=(), n_articles=0, own=()):
    """사실을 독자의 질문으로 묶고 묶음마다 문장(초안)을 만든다. 사실 하나는 한 묶음에만 들어간다.
      what    사건 날짜의 일 + 때 없는 사건 주체의 일        how   사건 주체가 그 앞에 한 일(오래된 것부터)
      past    다른 주체의 앞선 일(오래된 것부터) + 그 주체의 때 없는 일     say   발언 · 입장
      compare 이름이 같은 숫자를 주체별로(코드가 문장을 만든다, 지난 값은 때와 함께)   others  그 밖(숫자가 모두 compare 에 들어간 사실은 뺀다)
    own = [(열쇠, 소제목, [사실 id])]: 질문 목록에서 답이 있는 질문이 제 묶음을 갖는다. 그 사실은 위 묶음에서 빠진다.
    → ({묶음: [{id, text, notes}]}, [뺀 기록])"""
    box, dropped = {k: [] for k in BLOCKS}, []
    own_of = {}
    for key, label, ids in own:
        BLOCKS.setdefault(key, (label, key))
        box.setdefault(key, [])
        for i in ids:
            own_of.setdefault(i, key)
    main_who = next((_wk(f) for f in facts if f["when"] == main_when and f["numbers"]), "")
    rows = []
    for f in facts:
        text, notes = strip_numbers(f, agreed)
        if text is None:
            dropped.append(f"{f['id']} {notes[0]}")
            continue
        rows.append(dict(f, text=text, cut=notes))
    for f in rows:
        k = next((own_of[i] for i in [f["id"]] + list(f.get("merged") or []) if i in own_of), None)
        if k:
            box[k].append(f)
        elif (f.get("quote") or {}).get("text"):
            box["say"].append(f)
        elif f["when"] == main_when or (not f["when"] and _wk(f) == main_who and not STANCE.search(f["text"])):
            box["what"].append(f)
        elif f["when"] and f["when"] < main_when:
            box["how" if _wk(f) == main_who else "past"].append(f)
    past_who = {_wk(f) for f in box["past"]}
    placed = {f["id"] for v in box.values() for f in v}

    for f in rows:
        if f["id"] in placed:
            continue
        box["say" if STANCE.search(f["text"]) else "past" if _wk(f) in past_who else "others"].append(f)
    box["what"].sort(key=lambda f: (not f["when"], not f["numbers"]))
    box["how"].sort(key=lambda f: f["when"])
    box["past"].sort(key=lambda f: (not f["when"], f["when"]))
    box["say"].sort(key=lambda f: bool((f.get("quote") or {}).get("text")))
    # 견주기: 이름이 같은 숫자를 둘 이상의 주체가 가진 것 (두 곳 이상이 맞춘 값만)
    names_ = {}
    for f in rows:
        for n in f["numbers"]:
            if num_key(n["value"]) in agreed and n.get("subject"):
                names_.setdefault(n["name"], []).append((f, n))
    name, pairs = max(names_.items(), key=lambda kv: len({n["subject"] for _, n in kv[1]}), default=("", []))
    out = {k: [x for p in compose([(k, v)], today) for x in p] for k, v in box.items() if v and k in ("what", "how", "past", "say", "others")}
    if len({n["subject"] for _, n in pairs}) >= 2:
        sents, seen = [], set()
        for f, n in sorted(pairs, key=lambda x: (x[1]["stale"], -(to_number(x[1]["value"]) or 0))):   # 지금 값을 큰 것부터, 지난 값은 맨 뒤(뒤 문장이 그 날짜로 읽히지 않게)
            if n["subject"] in seen:
                continue
            seen.add(n["subject"])
            v, sub = f"{n['value']}{n.get('unit') or ''}", n["subject"]
            if n["stale"]:
                sents.append({"id": f["id"], "text": f"{sub}{_josa(sub, ('은', '는'))} {day_text(n['when'], today)} {v}였습니다.", "notes": ["지난 값 → 때와 함께 · 지난 일로"]})
            elif not sents:
                sents.append({"id": f["id"], "text": f"{name}{_josa(name, ('은', '는'))} {sub}{_josa(sub, ('이', '가'))} {v}입니다.", "notes": ["코드가 만든 문장"]})
            else:
                sents.append({"id": f["id"], "text": f"{sub}{_josa(sub, ('은', '는'))} {v}입니다.", "notes": ["코드가 만든 문장"]})
        out["compare"] = sents
        used = {num_key(n["value"]) for _, n in pairs}
        if "others" in out:                                   # 숫자가 모두 견주기에 들어간 사실은 되풀이하지 않는다
            keep = {f["id"] for f in box["others"] if not f["numbers"] or any(num_key(n["value"]) not in used for n in f["numbers"])}
            out["others"] = [x for x in out["others"] if x["id"] in keep]
            if not out["others"]:
                del out["others"]
    for key, _, _ in own:
        box[key].sort(key=lambda f: (not f["when"], f["when"]))
        if box[key]:
            out[key] = [x for p in compose([(key, box[key])], today) for x in p]
    if missing:                                               # AI가 물었고 코드가 재료에서도 못 찾은 것
        out["missing"] = [{"id": "-", "text": f"{m}{_josa(m, ('은', '는'))} 기사 {n_articles}건에 나오지 않습니다.", "notes": ["질문은 있으나 답할 사실이 없음"]} for m in missing]
    order = [k for k in BLOCKS if k != "missing"] + ["missing"]
    return {k: out[k] for k in order if k in out}, dropped


def features(facts, main_when, blocks, today):
    """이 사건만의 특징 — 제목 · 도입의 재료. 사실에서 계산한 것만. → [{kind, text}] (text 의 숫자는 제목 · 도입에 써도 된다)"""
    out, by_id = [], {f["id"]: f for f in facts}
    main = date.fromisoformat(main_when)
    for k in ("past", "how"):
        for x in blocks.get(k, []):
            f = by_id.get(x["id"])
            if f and len(f["when"]) == 10:
                gap = (main - date.fromisoformat(f["when"])).days
                if gap >= 2:
                    out.append({"kind": "간격", "text": f"{x['text']} → 그로부터 {gap}일 만에 사건({day_text(main_when, today)})"})
    dated = sorted(f["when"] for f in facts if f["when"] and f["when"] <= main_when)
    if len(dated) >= 3:
        out.append({"kind": "흐름", "text": f"{day_text(dated[0], today)}부터 이어진 일 · 때를 아는 사실 {len(dated)}개"})
    if len(blocks.get("compare", [])) >= 2:
        out.append({"kind": "맞선 값", "text": blocks["compare"][0]["text"] + " " + blocks["compare"][-1]["text"]})
    sides = {_wk(by_id[x["id"]]) for x in blocks.get("say", []) if x["id"] in by_id}
    if len(sides) >= 2:
        out.append({"kind": "입장", "text": f"입장 · 발언 {len(blocks['say'])}건 (주체 {len(sides)}곳)"})
    return out


def story_default(blocks, title):
    """AI 답이 없거나 검사에 걸렸을 때의 기본 꼴: 사건 이름 · '무슨 일' 초안 · 정해진 순서 · 기본 소제목."""
    return {"title": title, "lead": " ".join(x["text"] for x in blocks.get("what", [])),
            "order": [k for k in blocks if k != "what"], "heads": {k: BLOCKS[k][0] for k in blocks if k != "what"}, "bodies": {}}


def story_check(story, blocks, feats):
    """AI가 입힌 이야기(제목 · 도입 · 묶음 순서 · 소제목 · 다듬은 묶음)를 초안과 견준다. → 걸린 것 [str].
    도입: 숫자 · 날짜는 초안이나 특징에 있는 것만, 새 낱말 없음. 제목 · 소제목: 숫자는 같은 기준, 평가 · 전망 낱말 없음.
    묶음: 빠지거나 겹치지 않음, 다듬은 묶음은 lock_check 그대로."""
    issues = []
    keys = [k for k in blocks if k != "what"]
    if sorted(story.get("order") or []) != sorted(keys):
        issues.append(f"묶음이 빠졌거나 겹침 (있어야 할 묶음: {' · '.join(BLOCKS[k][0] for k in keys)})")
    whole = " ".join(x["text"] for v in blocks.values() for x in v) + " " + " ".join(f["text"] for f in feats)
    allowed = {norm_num(x) for x in LOCK.findall(whole)}
    texts = [("제목", story.get("title") or ""), ("도입", story.get("lead") or "")] + [(f"소제목 '{h}'", h) for h in (story.get("heads") or {}).values()]
    for name, t in texts:
        extra = sorted({norm_num(x) for x in LOCK.findall(t)} - allowed)
        if extra:
            issues.append(f"{name} · 초안 · 특징에 없는 숫자 · 날짜: {' · '.join(extra)}")
        bad = sorted(set(DEGREE_WORDS.findall(t)) | set(OPINION.findall(t)))
        if bad:
            issues.append(f"{name} · 평가 · 전망 낱말: {' · '.join(bad)}")
    new = _new_words(story.get("lead") or "", whole)
    if new:
        issues.append(f"도입 · 초안에 없는 낱말: {' · '.join(new)}")
    for k, body in (story.get("bodies") or {}).items():
        if k in blocks:
            issues += [f"'{BLOCKS[k][0]}' 묶음 · {x.split(' · ', 1)[-1]}" for x in lock_check([blocks[k]], body)]
    return issues


def story_text(story, blocks):
    """→ (검사용 글: 도입 + 묶음 본문, [(소제목, 본문)])"""
    secs = [((story.get("heads") or {}).get(k) or BLOCKS[k][0], (story.get("bodies") or {}).get(k) or " ".join(x["text"] for x in blocks[k]))
            for k in story["order"] if k in blocks]
    return "\n\n".join([story.get("lead") or ""] + [b for _, b in secs]), secs


# ---------- ⑤ 문장 ----------

_ADJ_END = ("하", "르", "쁘", "프", "크", "니", "싸", "세")        # 받침 없는 형용사 · '아니다': 크다 → 큽니다 (그 밖의 '…다'는 명사 + 다: 문제다 → 문제입니다)


def _jong(ch, j=None):
    """받침 번호(0 = 없음). j를 주면 그 받침으로 바꾼 글자."""
    k = ord(ch) - 0xAC00
    if not 0 <= k < 11172:
        return -1 if j is None else ch
    return k % 28 if j is None else chr(0xAC00 + k - k % 28 + j)


def polite(s):
    """'…했다' → '…했습니다.' (합니다체). → (문장, 못 바꿨으면 이유)."""
    s = s.strip().rstrip(".")
    if len(s) >= 3 and s.endswith("니다") and _jong(s[-3]) == 17:
        return s + ".", ""
    if len(s) < 2 or not s.endswith("다"):
        return s + ".", "문체를 못 바꿈 → AI 다듬기에 맡김"
    stem, last = s[:-1], s[-2]
    j = _jong(last)
    if j == 20:                                   # 했다 · 올랐다 · 됐다
        return stem + "습니다.", ""
    if last == "는":                              # 갖는다 · 않는다
        return stem[:-1] + "습니다.", ""
    if j == 4:                                    # 한다 · 바꾼다 · 된다
        return stem[:-1] + _jong(last, 17) + "니다.", ""
    if last == "이":                              # 목적이다
        return stem[:-1] + "입니다.", ""
    if j == 0:
        return (stem[:-1] + _jong(last, 17) + "니다.", "") if last in _ADJ_END else (stem + "입니다.", "")
    if j > 0:                                     # 있다 · 없다 · 높다
        return stem + "습니다.", ""
    return s + ".", "문체를 못 바꿈 → AI 다듬기에 맡김"


def _josa(word, pair):
    return pair[0] if names._batchim(re.sub(r"[^가-힣A-Za-z0-9]", "", word)[-1:] or "가") else pair[1]


_NOT_SUBJ = re.compile(r"(을|를|에|의|로|서|고|며|한|된|던|뒤|후|때)$|[,'\"]")


def put_date(text, who, day):
    """날짜를 주어 바로 뒤에 넣는다('한진칼이 11일 …'). 주어를 못 찾으면 문장 맨 앞."""
    if not day:
        return text
    m = re.match(rf"{re.escape(who)}(?:은|는|이|가)\s", text) if who else None
    if m:
        return f"{text[:m.end()]}{day} {text[m.end():]}"
    at = 0
    for w in text.split(" ")[:3]:                             # 앞 세 낱말 안에서 '…은 · 는 · 이 · 가'로 끝나는 첫 낱말까지가 주어
        at += len(w) + 1
        if re.fullmatch(r"[가-힣A-Za-z0-9()·&]{2,}(?:은|는|이|가)", w):
            return f"{text[:at]}{day} {text[at:]}"
        if _NOT_SUBJ.search(w):                               # 목적어 · 꾸미는 말이 먼저 나오면 주어가 맨 앞이 아니다
            break
    return f"{day} {text}"


def speaker_text(q):
    """발언자 표기 (names.py 규칙): 누구나 아는 인물 '이름 직함' · 이름을 쓰는 사람 '기관 이름 직함' · 그 밖의 한국 사람은 직함만."""
    name, title = (q.get("speaker") or "").strip(), (q.get("title") or "").strip()
    p = {"name": name, "org": "", "title": title, "foreign": not names.KO_NAME.fullmatch(name.replace(" ", ""))}
    if names.is_famous(name):
        return " ".join(x for x in (name, names.short_title(title)) if x)
    if names.is_hidden(p):
        return title
    head, _, pos = title.rpartition(" ")
    return " ".join(x for x in (head, name, pos) if x)


def _back(when, last):
    """바로 앞에 쓴 때(last)보다 한참 앞선 때인가: 날짜끼리는 HOW_DAYS 넘게 앞, 달 · 해만 아는 때는 앞서기만 하면."""
    if not when or not last or when >= last or last.startswith(when):
        return False
    if len(when) == len(last) == 10:
        return (date.fromisoformat(last) - date.fromisoformat(when)).days > HOW_DAYS
    return True


def compose(paras, today):
    """문단 → 초안. 사실 한 줄이 문장 하나. → [[{id, text, notes}]].
    날짜는 주어 뒤에 넣고, 같은 문단에서 바로 앞 문장과 날짜가 같으면 빼며(지난 값이 든 문장은 늘 넣음),
    바로 앞에 쓴 날짜보다 한참 앞선 때로 돌아가는 문장은 '앞서'로 연다(원문 순서를 따르면 시간이 앞뒤로 오간다)."""
    out, last = [], ""
    for k, (role, facts) in enumerate(paras):
        para, prev = [], None
        for i, f in enumerate(facts):
            notes = list(f["cut"])
            stale = any(n["stale"] for n in f["numbers"])
            day = day_text(f["when"], today) if f["when"] and (f["when"] != prev or stale) else ""
            if f["when"] and not day:
                notes.append("앞 문장과 같은 날 → 날짜 뺌")
            elif day:
                notes.append(f"날짜 {day}" + (" (지난 값이라 꼭 넣음)" if stale else ""))
            q = f.get("quote") or {}
            if q.get("text"):
                who = speaker_text(q)
                if not who:
                    notes.append("발언자 직함을 몰라 뺌")
                    continue
                at = f"{q['venue'].strip()}에서 " if (q.get("venue") or "").strip() else ""
                text = (f"{who}{_josa(who, ('은', '는'))} {day + ' ' if day else ''}{at}\"{q['text']}\""
                        f"{_josa(q['text'], ('이라고', '라고'))} 말했습니다.")
                notes.append("발언은 따옴표 안 글자 그대로")
            else:
                text, why = polite(put_date(f["text"], f.get("who") or "", day))
                if why:
                    notes.append(why)
                if _back(f["when"], last):
                    text = "앞서 " + text
                    notes.append(f"앞 문장({day_text(last, today)})보다 앞선 일 → '앞서'")
            prev = f["when"] or prev
            last = f["when"] or last
            para.append({"id": f["id"], "text": text, "notes": notes})
        if para:
            out.append(para)
    return out


def draft_text(draft):
    return "\n\n".join(" ".join(s["text"] for s in p) for p in draft)


# ---------- ⑥ 다듬기 검사 ----------

LOCK = re.compile(r"\d[\d,]*(?:\.\d+)?(?:%포인트|%p|%|년|월|일|주|원|대|곳|개|명|번|배)?")
GLUE = set("이에 이로써 이후 이어 또한 한편 다만 그리고 이와 함께 따라 따르면 이날 같은 앞서 당시 뒤이어 이번 그 이 것 있습니다 됐습니다 했습니다 입니다 이라고 라고 "
           "그로부터 뒤인 만에 만입니다 지난 이었습니다 였습니다".split())
QUOTE = re.compile(r"\"[^\"]*\"|“[^”]*”")


def _new_words(text, base):
    """base(초안)에 없는 낱말. 활용이 달라진 말은 앞 두 글자가 같으면 같은 말로 본다. 따옴표 안은 보지 않는다."""
    bare = lambda t: re.sub(r"\d[\d,.]*[가-힣%]*", " ", QUOTE.sub(" ", t))       # 숫자 · 날짜(붙은 조사까지)는 따로 본다
    have = {w[:2] for w in _words(bare(base))} | {w[:2] for w in GLUE}
    return sorted({w for w in _words(bare(text)) if w[:2] not in have and w not in GLUE})


def lock_check(draft, body, title="", summary=""):
    """다듬은 글을 초안과 견준다. → 걸린 것 [str]. 하나라도 있으면 다듬은 글을 버리고 초안을 쓴다.
    문단 수 · 문단마다 숫자와 날짜(개수까지) · 발언 글자 · 새 낱말. 요약은 초안에 있는 숫자 · 낱말만,
    제목은 명사형으로 줄인 말이라 숫자만 본다(낱말은 지금처럼 AI 사실 확인이 본다)."""
    issues = []
    base = [" ".join(s["text"] for s in p) for p in draft]
    got = [p.strip() for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    if len(base) != len(got):
        return [f"문단 수가 다름 (초안 {len(base)} · 다듬은 글 {len(got)})"]
    for i, (a, b) in enumerate(zip(base, got), 1):
        ca, cb = Counter(norm_num(x) for x in LOCK.findall(a)), Counter(norm_num(x) for x in LOCK.findall(b))
        if ca - cb:
            issues.append(f"문단 {i} · 빠진 숫자 · 날짜: {' · '.join(sorted((ca - cb).elements()))}")
        if cb - ca:
            issues.append(f"문단 {i} · 초안에 없는 숫자 · 날짜: {' · '.join(sorted((cb - ca).elements()))}")
        for q in QUOTE.findall(a):
            if q not in b:
                issues.append(f"문단 {i} · 발언 글자가 바뀜")
        new = _new_words(b, a)
        if new:
            issues.append(f"문단 {i} · 초안에 없는 낱말: {' · '.join(new)}")
    whole = " ".join(base)
    for name, t in (("제목", title), ("요약", summary)):
        extra = Counter(norm_num(x) for x in LOCK.findall(t)) - Counter(norm_num(x) for x in LOCK.findall(whole))
        if extra:
            issues.append(f"{name} · 초안에 없는 숫자 · 날짜: {' · '.join(sorted(extra))}")
        new = _new_words(t, whole) if name == "요약" else []
        if new:
            issues.append(f"{name} · 초안에 없는 낱말: {' · '.join(new)}")
    return issues


# ---------- ⑦ 검사 ----------

def _sentences(body):
    """[(문단 번호, 문장)]. 문장 끝은 '니다.' — 따옴표 안의 '있다.'에서 자르지 않는다."""
    out = []
    for pi, para in enumerate(re.split(r"\n\s*\n|\n", body or "")):
        for sent in re.split(r"(?<=니다\.)\s+", para.strip()):
            if sent.strip():
                out.append((pi, sent.strip()))
    return out


_JOSA = re.compile(r"(에서|으로|에게|까지|부터|이라고|라고|했습니다|습니다|했다|하며|은|는|이|가|을|를|에|의|로|와|과|도|만|고)$")


def _words(s):
    """낱말 집합 — 끝의 조사 · 어미를 떼어 '회장은' · '회장이'를 같게 본다."""
    out = set()
    for w in re.findall(r"[가-힣A-Za-z]{2,}", s or ""):
        w = _JOSA.sub("", w)
        if len(w) >= 2:
            out.add(w)
    return out


def _overlap(sent, fact_text, common=frozenset()):
    a, b = {w[:2] for w in _words(sent) - common}, {w[:2] for w in _words(fact_text) - common}   # 활용이 달라도 앞 두 글자가 같으면 같은 말
    return len(a & b) / max(1, min(len(a), len(b)))


MATCH = 0.45      # 문장 낱말과 사실 낱말이 이만큼 겹치면 그 사실을 쓴 문장으로 본다 (목업 표본으로 정함)
DATE_IN = re.compile(r"(?:(\d{4})년\s*)?(?:(\d{1,2})월\s*)?(?:(\d{1,2})일(?!\s*(?:만|뒤|전|간|동안|째)))?")   # '37일 만에' · '3일 뒤'는 날짜가 아니다


def sentence_days(s, today):
    """문장에 적힌 날짜들 [(자리, 'YYYY' · 'YYYY-MM' · 'YYYY-MM-DD')]."""
    out = []
    for m in DATE_IN.finditer(s):
        y, mo, d = m.groups()
        if not (y or mo or d) or (d and int(d) > 31) or (y and not mo and not d and re.match(r"\s*(?:만|뒤|전|간|동안|째)", s[m.end():])):
            continue
        y = int(y) if y else today.year
        if d:
            out.append((m.start(), f"{y:04d}-{int(mo) if mo else today.month:02d}-{int(d):02d}"))
        elif mo:
            out.append((m.start(), f"{y:04d}-{int(mo):02d}"))
        else:
            out.append((m.start(), f"{y:04d}"))
    return out


def sentence_day(s, today):
    """문장에 처음 적힌 날짜 또는 None."""
    days = sentence_days(s, today)
    return days[0][1] if days else None


def _num_at(s, v):
    """문장에서 숫자 v의 자리 (없으면 -1)."""
    return next((m.start() for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", s) if norm_num(m.group()) == v), -1)


def _has(s, v):
    return re.search(r"(?<![\d.,])" + re.escape(v) + r"(?![\d])", norm_num(s))


def check(body, facts, today, raw_facts=None):
    """문장마다 날짜를 정한다: 적힌 날짜 > '같은 날 · 이날' = 바로 앞 문장 날짜 > 같은 문단 앞 문장의 날짜(독자가 그렇게 읽는다).
    한 문장에 날짜가 여럿이면('7월 …했고, 11월에는 …') 숫자는 그 앞의 가장 가까운 날짜에 붙는다.
    그 날짜를 문장 숫자 · 짝 사실의 때와 견준다. → 걸린 것 [{n, sentence, why}] (n=0 은 글 전체)."""
    raw_facts = raw_facts or facts
    by_key, num_fact = {}, {}
    for f in facts:
        for n in f["numbers"]:
            by_key.setdefault(num_key(n["value"]), []).append((f, n))
    for f in facts:                                           # 글에 적힌 꼴('114,000') → 그 값을 쓴 모든 사실
        for n in f["numbers"]:
            num_fact[norm_num(n["value"])] = by_key[num_key(n["value"])]
    group = {f["id"]: f["id"] for f in facts}
    for f in facts:
        for g in f.get("merged") or []:
            group[g] = f["id"]
    texts = [(g["id"], g["what"] + " " + ((g.get("quote") or {}).get("text") or ""), (g.get("who") or "")[:2]) for g in raw_facts if g["id"] in group]
    # 사건의 거의 모든 사실에 나오는 낱말(회사 · 사람 이름, '지분율')은 짝 찾기에서 뺀다
    df = {}
    for _, t, _ in texts:
        for w in _words(t):
            df[w] = df.get(w, 0) + 1
    common = frozenset(w for w, c in df.items() if c >= max(3, len(texts) * 0.3))
    issues, prev_day, para_day, cur_para, fact_days = [], None, None, -1, {}
    for i, (pi, s) in enumerate(_sentences(body), 1):
        if pi != cur_para:
            cur_para, para_day = pi, None
        days = sentence_days(s, today)
        day = days[0][1] if days else None
        if not day and SAME_DAY.search(s):
            day = prev_day
        if not day:
            day = para_day
        hits = set()
        for v, pairs in num_fact.items():
            if not _has(s, v):
                continue
            at = _num_at(s, v)
            sday, day = day, next((d for pos, d in reversed(days) if pos < at), day)   # 이 숫자의 날짜
            fit = lambda g, m: day and any(x and (day.startswith(x) or x.startswith(day)) for x in [g["when"], m["when"]] + [d for d, _ in g.get("dates") or []])
            f, n = next(((g, m) for g, m in pairs if fit(g, m)), pairs[0])              # 한 값을 여러 사실이 쓰면 날짜가 맞는 사실
            hits.add(group[f["id"]])
            if day:
                fact_days.setdefault(group[f["id"]], set()).add(day)
            ok_days = set().union(*[{d for d, _ in (g.get("dates") or [])} | {g["when"], m["when"]} for g, m in pairs])
            ok_days.discard("")
            if day and ok_days and not any(day.startswith(d) or d.startswith(day) for d in ok_days):
                issues.append({"n": i, "sentence": s, "why": f"문장 날짜 {day_text(day, today)} ≠ 숫자 {n['value']}{n.get('unit') or ''}의 때 "
                                                          + " · ".join(day_text(d, today) for d in sorted(ok_days))})
            if n["stale"] and PRESENT_VERB.search(s) and not re.search(re.escape(day_text(n["when"], today)) + r"|지난달|지난\s*\d+월|앞서", s):
                issues.append({"n": i, "sentence": s, "why": f"{n['value']}{n.get('unit') or ''}은 {day_text(n['when'], today)} 값인데 때 없이 지금 일처럼 씀"})
            day = sday
        named = {who for _, _, who in texts if who and who in s}     # 문장에 주체 이름이 있으면 그 주체의 사실만 짝 후보
        best = max(((_overlap(s, t, common), fid) for fid, t, who in texts if not named or who in named), default=(0, ""))
        if best[0] >= MATCH and not hits:                    # 숫자로 사실이 잡힌 문장은 낱말 짝을 더 찾지 않는다
            hits.add(group[best[1]])
        if not hits and not NOT_REPORTED.search(s):
            issues.append({"n": i, "sentence": s, "why": "재료에 짝이 되는 사실이 없음 → AI 사실 확인으로 넘김"})
        if day and len({d for _, d in days}) == 1:           # 날짜를 직접 적은 문장만 센다(물려받은 날짜 · 날짜가 여럿인 문장은 숫자로 잡힌 사실만, 위)
            for h in hits:
                fact_days.setdefault(h, set()).add(day)
        for w in DEGREE_WORDS.findall(s):
            issues.append({"n": i, "sentence": s, "why": f"정도 · 평가 낱말 '{w}'"})
        if day:
            prev_day = para_day = days[-1][1] if days else day
    for h, days in fact_days.items():
        if len(days) > 1:
            issues.append({"n": 0, "sentence": "", "why": f"같은 일({h})을 두 날짜({' · '.join(day_text(d, today) for d in sorted(days))})에 나눠 씀"})
    return issues
