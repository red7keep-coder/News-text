"""날짜 넘어 같은 일 잇기 — thread (News-text-doc 41절 R65 · 69절 R94 ~ R98 · 71절, 2026-12-15).

같은 일인지는 사건 이름이 아니라 본문에서 뽑은 사실의 주체(subject) + 대상(object) + 숫자로 본다 (69절 R95).
  1. 후보: 지난 DAYS일 사건(비공개 eventsets) · 이번 회차 다른 사건 가운데 종목 코드나 주체를 같이 가진 것만.
  2. 코드: 주체가 같고 대상이 같거나(한쪽이 다른 쪽을 품음 포함) 같은 숫자가 이어지면 같은 일.
           주체가 같아도 둘 다 대상이 있고 대상끼리 겹치는 글자가 없으면 다른 일 (냉장고 공개 ≠ 휴머노이드 공개).
  3. 그 밖의 후보만 작은 호출 한 번(회차당 0 ~ 1번)으로 고르게 한다. 실패하면 새 thread (잘못 잇기보다 나뉘는 쪽).
같은 회차에서 thread 가 같아진 사건들은 한 사건으로 합친다 (48절 · 70절 R100 ① — 합치기는 collect.py 가 한다).
제목 · 사건 이름 낱말은 판정에 쓰지 않는다. 공개 로그에는 건수만.
"""
import hashlib
import re
from collections import Counter
from datetime import timedelta, timezone

import llm
from common import num_key

KST = timezone(timedelta(hours=9))
DAYS = 7                   # 지난 며칠 사건과 잇나 (41절 R65)
CAND_MAX = 3               # 작은 호출에서 사건 하나에 보일 후보 수
ASK_MAX = 30               # 작은 호출에 넣을 이번 사건 수 (곳 수 많은 순)
LINES_MAX = 3              # 사건 하나에 보일 사실 줄 수
OBJ_SAME = 0.5             # 대상 두 글자 조각이 이만큼 겹치면 같은 대상
stats = {}

ASK_PROMPT = """아래 '이번 사건'마다, 후보 사건 가운데 같은 일의 이어지는 소식이 있는지 고르세요.
같은 일 = 같은 주체(회사 · 기관)가 같은 대상(제품 · 사업 · 계약 상대 · 사업장 · 사고 대상)을 두고 이어 가는 소식입니다.
  예: 발생 → 조사 → 재가동, 발표 → 반응, 계약 → 정정 → 해지, 같은 의혹에 대한 반박 · 재반박.
같은 회사라도 대상이 다르면 다른 일입니다. 예: 냉장고 신제품 공개 ≠ 휴머노이드 로봇 공개, A사 수주 ≠ B사 수주.
사건 이름이나 낱말이 비슷한 것만으로 고르지 말고 사실 줄의 주체 · 대상 · 숫자 · 때를 보세요. 확실하지 않으면 고르지 마세요.
한 줄 형식: 주체 / 대상 / 내용 (숫자) [때]

{blocks}

JSON만 답하세요. 같은 일인 것만 적습니다(없으면 빈 배열): {{"same":[{{"event":이번 사건 번호,"cand":"후보 기호"}}]}}
"""

_CORP = re.compile(r"\(주\)|㈜|주식회사|[\s·,.'\"“”‘’()\[\]-]")


def norm(s):
    return _CORP.sub("", str(s or "")).lower()


def _grams(s):
    return {s[i:i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


CORE_SHARE = 0.25          # 사건 사실 줄의 이만큼이 그 주체 이야기면 중심 주체


def core_rows(ev):
    """맞추기에 쓸 줄 = 중심 주체(사건 이름에 들었거나 줄의 1/4 이상)의 줄. 12-29: 사실을 많이 뽑자 곁가지 주체 하나('엔비디아')만 겹쳐도
    미 의회 법안 · 인텔 구매 약정 · S&P 등급 하향이 한 사건으로 이어졌다. 줄이 넷보다 적거나 중심이 없으면 다 쓴다."""
    rows = ev.get("facts") or []
    if len(rows) < 4:
        return rows
    subj = [norm(f.get("subject")) or norm(f.get("who"))[:20] for f in rows]
    tn = norm(ev.get("title")) + " " + norm(ev.get("event"))
    core = {s for s in subj if len(s) >= 2 and (s in tn or subj.count(s) >= CORE_SHARE * len(rows))}
    return [f for f, s in zip(rows, subj) if s in core] or rows


TITLE_SAME = 0.4          # 사건 이름의 두 글자 조각이 (짧은 쪽의) 이만큼 겹치면 곁가지 줄까지 다 놓고 견준다


def keys(ev):
    """맞추기 열쇠 — 중심 주체의 줄(core_rows)로. full = 모든 줄의 열쇠, title = 사건 이름 조각 (relate 가 이름이 비슷할 때 씀)."""
    core = core_rows(ev)
    k = _keys(core)
    k["full"] = _keys(ev.get("facts") or []) if len(core) < len(ev.get("facts") or []) else k
    k["title"] = set().union(*[_grams(norm(w)) for w in re.findall(r"[0-9A-Za-z가-힣]+", ev.get("title") or "") if len(w) >= 2] or [set()])
    return k


def _keys(rows):
    """사건 → 맞추기 열쇠. subject 가 없는 옛 사실(첫 적용 전)은 who 를 주체로 쓰고 대상은 비운다 (71절 첫 7일)."""
    subj, obj, nums, codes = set(), set(), set(), set()
    old = False
    for f in rows:
        s = norm(f.get("subject"))
        if not s:
            old = True
            s = norm(f.get("who"))[:20]
        if len(s) >= 2:
            subj.add(s)
        o = norm(f.get("object"))
        if len(o) >= 2:
            obj.add(o)
        for n in f.get("numbers") or []:
            k = num_key(n)
            if len(re.sub(r"\D", "", f"{n.get('value', '')}{n.get('unit', '')}")) >= 2:         # '1%' · '3곳' 같은 흔한 한 자리 숫자는 열쇠로 안 씀
                nums.add(k)
        for st in f.get("stocks") or []:
            if st.get("code"):
                codes.add(st["code"])
    return {"subj": subj, "obj": obj, "nums": nums, "codes": codes, "old": old}


def _obj_rel(a, b):
    """대상끼리: 'same'(같음 · 품음 · 많이 겹침) · 'none'(겹치는 두 글자 조각 없음) · 'part'(그 사이)."""
    best, any_gram = 0.0, False
    for x in a:
        for y in b:
            if x in y or y in x:
                return "same"
            gx, gy = _grams(x), _grams(y)
            hit = len(gx & gy)
            any_gram |= hit > 0
            best = max(best, hit / max(1, min(len(gx), len(gy))))
    return "same" if best >= OBJ_SAME else "part" if any_gram else "none"


TITLE_NEAR = 0.5          # 대상이 하나도 안 겹치고 같은 숫자가 하나뿐이면 사건 이름도 이만큼은 겹쳐야 같은 일


def _one_num(a, b):
    return bool(a["obj"] and b["obj"]) and len(a["nums"] & b["nums"]) == 1 and _obj_rel(a["obj"], b["obj"]) == "none"


def relate(a, b):
    """두 사건의 열쇠 → None(후보 아님) · 'same' · 'diff' · 'ask'."""
    got = _relate(a, b)
    ta, tb = a.get("title") or set(), b.get("title") or set()
    if got == "same" and ta and tb and _one_num(a, b) and len(ta & tb) / min(len(ta), len(tb)) < TITLE_NEAR:
        got = "ask"                                         # 12-31: 슈퍼마이크로 밀반출 = 자사주 매입(200억 달러) · 셀트리온 허가 = 비만약(39%) — 우연히 같은 숫자 하나로 이어졌다
    if got != "same" and ta and tb and len(ta & tb) / min(len(ta), len(tb)) >= TITLE_SAME:   # 코픽스 공시 · 생산자물가처럼 이름이 비슷한 일
        full = _relate(a.get("full", a), b.get("full", b))
        return full or got
    return got


def _relate(a, b):
    subj = a["subj"] & b["subj"]
    if not subj and not (a["codes"] & b["codes"]):
        return None
    nums = a["nums"] & b["nums"]
    rel = _obj_rel(a["obj"], b["obj"]) if a["obj"] and b["obj"] else ""
    if subj and (rel == "same" or nums):
        return "same"
    if subj and rel == "none" and not nums:
        return "diff"
    return "ask"


def _closeness(a, b):
    return 2 * len(a["subj"] & b["subj"]) + len(a["codes"] & b["codes"]) + len(a["nums"] & b["nums"])


MARKET = "kr"              # 미국 회차는 collect 가 "us" 로 (코드 없는 thread 의 가운데 칸)


def new_id(ev, day):
    """처음 나온 날 + 종목 코드(없으면 kr · 미국 회차는 us) + 짧은 해시. 영문 · 숫자 · 하이픈만 (41절 R65)."""
    code = next((st["code"] for f in ev.get("facts") or [] for st in f.get("stocks") or [] if st.get("code")), MARKET)
    h = hashlib.sha1(f"{day}|{ev.get('event') or ev.get('title') or ''}".encode("utf-8")).hexdigest()[:6]
    return f"{day}-{code}-{h}"


def _first_day(ev, fallback):
    days = []
    for s in ev.get("sources") or []:
        p = s.get("publishedAt")
        if hasattr(p, "astimezone"):
            days.append(p.astimezone(KST).strftime("%Y-%m-%d"))
    return min(days) if days else fallback


def load_past(db, coll_name, now):
    """지난 DAYS일 eventsets 의 사건 → {thread: {keys, first, at, ev}}. thread 가 없는 옛 사건은 보도 첫날로 번호를 지어 둔다."""
    from google.cloud.firestore_v1.base_query import FieldFilter
    past = {}
    for d in db.collection(coll_name).where(filter=FieldFilter("createdAt", ">=", now - timedelta(days=DAYS))).stream():
        doc = d.to_dict()
        at = doc.get("createdAt")
        day = at.astimezone(KST).strftime("%Y-%m-%d") if hasattr(at, "astimezone") else ""
        for e in doc.get("events") or []:
            if not e.get("facts"):
                continue
            first = e.get("firstSeen") or _first_day(e, day)
            th = e.get("thread") or new_id(e, first)
            rec = past.get(th)
            if rec is None or (at and rec["at"] and at > rec["at"]):
                past[th] = {"keys": keys(e), "first": min(first, rec["first"]) if rec else first, "at": at, "ev": e}
    return past


def _line(f):
    nums = ", ".join(f"{n.get('value', '')}{n.get('unit', '')}" for n in (f.get("numbers") or [])[:3])
    s = f.get("subject") or f.get("who") or ""
    return (f"- {s[:20]} / {(f.get('object') or '')[:20]} / {(f.get('what') or '')[:80]}"
            + (f" ({nums})" if nums else "") + (f" [{f['when']}]" if f.get("when") else ""))


def _lines(ev):
    seen, out = set(), []
    for f in sorted(ev.get("facts") or [], key=lambda f: -f.get("sources", 1)):
        g = f.get("group", id(f))
        if g in seen:
            continue
        seen.add(g)
        out.append(_line(f))
        if len(out) >= LINES_MAX:
            break
    return "\n".join(out)


def assign(events, past, today, showable):
    """events 마다 thread · firstSeen 을 붙이고, 같은 thread 가 된 이번 회차 사건 묶음 [[번호, …]] 을 돌려준다 (큰 사건 먼저).
    showable(ev): 블로그에 실릴 수 있는 사건(2곳 이상 · 1급) — 작은 호출은 이런 사건에만 쓴다.
    stats: linked(지난 thread 와 이어짐) · merged(합쳐 없어질 사건) · asked · calls · failed."""
    stats.clear()
    stats.update(linked=0, merged=0, asked=0, calls=0, failed=False, past=len(past))
    n = len(events)
    ks = [keys(e) for e in events]
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    link = [None] * n                                   # 이어진 지난 thread
    asks = []                                           # [(이번 번호, [(기호, 'p'|'c', 열쇠)])]
    order = sorted(range(n), key=lambda i: (-events[i].get("sourceCount", 0), -len(events[i].get("facts") or [])))
    for pos, i in enumerate(order):
        same_p, same_c, ask = [], [], []
        for th, rec in past.items():
            r = relate(ks[i], rec["keys"])
            if r == "same":
                same_p.append((_closeness(ks[i], rec["keys"]), th))
            elif r == "ask":
                ask.append((_closeness(ks[i], rec["keys"]), "p", th))
        for j in order[:pos]:                           # 이번 회차의 더 큰 사건
            r = relate(ks[i], ks[j])
            if r == "same":
                same_c.append((_closeness(ks[i], ks[j]), j))
            elif r == "ask":
                ask.append((_closeness(ks[i], ks[j]), "c", j))
        if same_c:
            parent[find(i)] = find(max(same_c)[1])
        if same_p:
            link[i] = max(same_p)[1]
        if not same_c and not same_p and ask and showable(events[i]):
            asks.append((i, sorted(ask, reverse=True)[:CAND_MAX]))
    asks = sorted(asks, key=lambda a: order.index(a[0]))[:ASK_MAX]
    if asks:
        blocks, cmap = [], {}
        for k, (i, cands) in enumerate(asks, 1):
            part = [f"[이번 사건 {k}]\n{_lines(events[i])}"]
            for m, (_, kind, ref) in enumerate(cands):
                sym = f"{k}{'ABC'[m]}"
                cmap[(k, sym)] = (i, kind, ref)
                part.append(f"  후보 {sym}:\n" + "\n".join("  " + x for x in
                                                         _lines(past[ref]["ev"] if kind == "p" else events[ref]).split("\n")))
            blocks.append("\n".join(part))
        stats["asked"] = len(asks)
        stats["calls"] = 1
        try:
            out = llm.generate_json(ASK_PROMPT.format(blocks="\n\n".join(blocks)), max_out=4096)
            same = llm.json_rows(out, "same")
            if same is None:                            # 받을 수 없는 꼴 — 실패와 같게 둔다
                stats["failed"] = True
                same = []
            for row in same:
                try:
                    k = int(row.get("event"))
                except (TypeError, ValueError, AttributeError):
                    continue
                hit = cmap.get((k, str(row.get("cand") or "").strip().upper()))
                if not hit:
                    continue
                i, kind, ref = hit
                if kind == "c":
                    parent[find(i)] = find(ref)
                elif link[i] is None:
                    link[i] = ref
        except llm.LLMError:
            stats["failed"] = True                      # 실패한 회차: 새 thread (write.py 는 1급 한 곳 사건 글을 안 쓴다)
    groups = {}
    for i in order:
        groups.setdefault(find(i), []).append(i)
    out, used = [], set()
    for g in groups.values():
        g.sort(key=order.index)                         # 큰 사건 먼저
        th = next((link[i] for i in g if link[i]), None)
        if th:
            first = past[th]["first"]
            stats["linked"] += 1
        else:
            first = today
            th = new_id(events[g[0]], today)
            if th in used:                              # 12-31: 한 기사 묶음에서 갈린 사건은 묶음 이름(event)이 같아 번호도 같았다 → 글쓰기에서 도로 합쳐짐
                th = new_id(dict(events[g[0]], event=f"{events[g[0]].get('event') or ''}|{events[g[0]].get('title') or ''}"), today)
            used.add(th)
        for i in g:
            events[i]["thread"], events[i]["firstSeen"] = th, first
        stats["merged"] += len(g) - 1
        out.append(g)
    return out
