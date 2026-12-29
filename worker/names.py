"""사람 이름 규칙 (사용자 11-25) — 글(write.py)과 블로그 사실 줄(collect.py facts)이 함께 쓴다.

한국 사람: 국가 요직 · 경제 · 금융 수장 · 대기업 총수만 실명. 나머지는 '회사 · 부서 직함'으로만.
외국 사람: '회사 + 이름 + 직함'을 함께.
"""
import re

# 이름을 써도 되는 한국 사람의 직함 (소속 + 직함에서 찾는다)
VIP_TITLE = re.compile(r"대통령|총리|장관|국회의장|당\s?대표|대표최고위원|(?<!부)총재|금융위원장|금융감독원장|금감원장"
                       r"|공정거래위원장|공정위원장|국세청장|그룹\s?회장|(?<![부명예])회장|총수")
NOT_VIP = re.compile(r"협회|연합회|조합|학회|재단|단체|위원회 위원|부회장|명예회장|대행")
KO_NAME = re.compile(r"[가-힣]{2,4}")
NOT_NAME = {"관계자", "대변인", "당국자", "소식통"}
# 외국인 직함의 다른 표기: 어느 쪽을 써도 직함을 쓴 것으로 본다
TITLE_ALIAS = [("CEO", "최고경영자"), ("CFO", "최고재무책임자"), ("CTO", "최고기술책임자"), ("COO", "최고운영책임자"),
               ("Chairman", "의장"), ("President", "대통령"), ("Governor", "총재")]
# 이름 바로 앞 · 뒤에 오면 '직함이 이미 있다'고 보는 말
TITLE_WORD = re.compile(r"(대표|사장|부사장|회장|부회장|의장|이사|전무|상무|부장|차장|과장|팀장|실장|본부장|센터장|원장|청장|국장"
                        r"|장관|차관|위원장|위원|의원|총재|부총재|교수|연구원|애널리스트|CEO|CFO|CTO|COO)")


# ---------- 누구나 아는 인물은 이름 + 짧은 직함 (36절 R53 ~ R55, 사용자 12-02 → 12-06 바꿈) ----------
# 12-06 사용자: 다른 언론처럼 '트럼프 대통령' · '젠슨 황 CEO'로 쓴다. 나라 · 회사 이름('미국' · '엔비디아')만 떼고 직함은 남긴다.
# 명단 · 규칙은 블로그 안전망 experiments/famous_names.py (alphascope 38a07c8b)와 같게 둔다. 바꾸면 블로그에 알린다 (R55).
# 이름 꼴(띄어쓰기 있고 없고 · 표기 흔들림). 긴 꼴을 먼저 — `도널드 트럼프`가 `트럼프`보다 먼저 잡히게.
FAMOUS = [
    r"도[널날]드\s?트럼프", r"트럼프",
    r"일론\s?머스크", r"머스크",
    r"젠슨\s?황",
    r"이재명", r"김정은", r"시진핑",
    r"블라디미르\s?푸틴", r"푸틴",
    r"볼로디미르\s?젤렌스키", r"젤렌스키",
    r"스콧\s?베센트", r"베센트",                                  # 12-06 사용자: '베센트 장관'
    r"팀\s?쿡", r"마크\s?저커버그", r"저커버그", r"샘\s?올트먼", r"워런\s?버핏",
]
FAMOUS_NAME = "(?:" + "|".join(FAMOUS) + ")"
_FAMOUS_FULL = re.compile(FAMOUS_NAME)
# 직함 앞에 붙는 나라 · 회사 이름(없어도 됨)
_WHERE = (r"(?:(?:미국|미|美)\s?재무부|재무부|미국|미|美|러시아|러|中|중국|북한|北|우크라이나|한국|韓|엔비디아|테슬라|스페이스X|xAI|애플|메타|오픈AI|"
          r"버크셔\s?해서웨이|버크셔|더불어민주당|노동당)")
_CORE = (r"(?:대통령\s?당선인|대통령|국가주석|주석|국무위원장|총비서|위원장|"
         r"재무장관|장관|최고경영자\s?\(CEO\)|최고경영자|CEO|공동\s?창업자|창업자|회장|대표)")
_TITLE = rf"(?:{_WHERE}\s?)?{_CORE}"
_TITLES = rf"{_TITLE}(?:\s?(?:겸|·|,)\s?{_TITLE})*"   # `국무위원장 겸 총비서`
# 조사 — (받침 있는 이름, 받침 없는 이름). 긴 것 먼저.
_PARTICLES = [("이라고", "라고"), ("이라며", "라며"), ("이었", "였"), ("으로", "로"), ("이며", "며"), ("이나", "나"),
              ("이자", "자"), ("이다", "다"), ("이", "가"), ("은", "는"), ("을", "를"), ("과", "와")]
_P_RE = "(?:" + "|".join(sorted({p for pair in _PARTICLES for p in pair}, key=len, reverse=True)) + ")"
_P_KEY = {p: i for i, pair in enumerate(_PARTICLES) for p in pair}
_PAREN_AFTER = re.compile(rf"({FAMOUS_NAME})\s?\(\s?({_TITLES})\s?\)")               # 트럼프(미국 대통령)
_KEEP = r"(?:의|에게|에|도|만|께서|부터|까지|처럼|보다|조차|마저)"
# R54 ①: 직함 자체가 소식이면 그대로 — 바로 뒤 몇 글자 안에 `복귀 · 취임 …`
_ROLE_NEWS = r"(?![^.,\n]{0,8}?(?:복귀|승계|사임|취임|선임|해임|교체|퇴임|퇴진|자리|직에|직을|후보|임기|재선|당선|선출|연임|권한))"
# R54 ②: `트럼프 전 대통령`은 그대로
# 글의 강조 표시(** · ==)가 직함과 조사 사이에 끼어도 조사를 맞춘다 ('**트럼프 미국 대통령**이' → '**트럼프**가')
_AFTER = re.compile(rf"({FAMOUS_NAME})\s(?!전\s)({_TITLES}){_ROLE_NEWS}(\*\*|==)?({_P_RE})?(?={_KEEP}?(?:[^가-힣]|$))")   # 트럼프 미국 대통령이
# 이름 앞 직함은 나라 · 회사 이름이 붙은 꼴만 — 다른 사람 직함을 지우지 않게
_BEFORE = re.compile(rf"(?<![가-힣])(?<!전\s){_WHERE}\s?({_CORE})\s({FAMOUS_NAME})(\*\*|==)?({_P_RE})?(?={_KEEP}?(?:[^가-힣]|$))")   # 미국 대통령 트럼프가
_WHERE_RE = re.compile(rf"{_WHERE}\s?(?={_CORE})")
_CEO_RE = re.compile(r"최고경영자\s?\(CEO\)|최고경영자")


def short_title(title):
    """직함에서 나라 · 회사 이름을 떼고 CEO는 짧게 (12-06): '미국 대통령' → '대통령' · '엔비디아 최고경영자(CEO)' → 'CEO'."""
    t = _WHERE_RE.sub("", (title or "").strip())
    return re.sub(r"\s+", " ", _CEO_RE.sub("CEO", t)).strip()


def _famous_particle(name, p):
    if not p:
        return ""
    pair = _PARTICLES[_P_KEY[p]]
    ch = name.strip()[-1]
    b = (ord(ch) - 0xAC00) % 28 if "가" <= ch <= "힣" else 0
    if pair == ("으로", "로"):
        return "으로" if b and b != 8 else "로"
    return pair[0] if b else pair[1]


def is_famous(name):
    """누구나 아는 인물인가 (명단의 이름 꼴 그대로)."""
    return bool(name) and bool(_FAMOUS_FULL.fullmatch(name.strip()))


def famous_plain(text):
    """누구나 아는 인물은 '이름 + 짧은 직함'으로 (12-06): '도널드 트럼프 미국 대통령이' → '도널드 트럼프 대통령이',
    '미국 대통령 트럼프가' → '트럼프 대통령이', '젠슨 황 엔비디아 최고경영자(CEO)는' → '젠슨 황 CEO는'. 문자열이 아니면 그대로."""
    if not isinstance(text, str) or not text:
        return text
    t = _PAREN_AFTER.sub(lambda m: f"{m.group(1)} {short_title(m.group(2))}", text)
    t = _BEFORE.sub(lambda m: (lambda st: f"{m.group(2)} {st}{m.group(3) or ''}{_famous_particle(st, m.group(4))}")(short_title(m.group(1))), t)
    return _AFTER.sub(lambda m: (lambda st: f"{m.group(1)} {st}{m.group(3) or ''}{_famous_particle(st, m.group(4))}")(short_title(m.group(2))), t)


def org_names(facts):
    """사실들에 나오는 회사 · 기관 이름 (사람 소속 · 종목 칸). who 칸은 사람 이름도 들어 있어 넣지 않는다."""
    out = set()
    for f in facts or []:
        out |= {(p.get("org") or "").strip() for p in f.get("people") or []}
        out |= {(s.get("name") or "").strip() for s in f.get("stocks") or []}
    out.discard("")
    return out


def people(facts):
    """사실들에 나오는 사람 [{name, org, title, foreign}]. ④ people 칸(11-25부터)과 발언자를 합친다 (이름마다 하나).
    12-07: 발언자 칸에 든 회사 이름('엔비디아' · '바이낸스')은 사람이 아니다 — 한글 4자라 숨길 한국인으로 보여
    글에서 회사 이름이 통째로 금지되고 '회사 측'이 됐다. 소속 · 종목에 있거나, 사람 칸에 없고 직함 없이 사실 문장 맨 앞 주어로 나오면 뺀다."""
    out = {}
    orgs = org_names(facts)
    persons = {(p.get("name") or "").strip() for f in facts or [] for p in f.get("people") or []}
    for f in facts or []:
        for p in f.get("people") or []:
            name = (p.get("name") or "").strip()
            if name and name not in NOT_NAME and name not in orgs:
                d = out.setdefault(name, {"name": name, "org": "", "title": "", "foreign": False})
                d["org"], d["title"] = d["org"] or (p.get("org") or "").strip(), d["title"] or (p.get("title") or "").strip()
                d["foreign"] = d["foreign"] or p.get("foreign") is True
        q = f.get("quote") or {}
        name = (q.get("speaker") or "").strip()
        is_org = name in orgs or (not (q.get("title") or "").strip() and name not in persons   # 사람 칸에 없고 직함 없이
                                   and re.match(rf"{re.escape(name)}(?:은|는|이|가|도|의|측)", (f.get("what") or "").strip()))  # 문장 주어
        is_org = bool(is_org)
        if name and name not in NOT_NAME and not q.get("anonymous") and not is_org:
            d = out.setdefault(name, {"name": name, "org": "", "title": "", "foreign": not KO_NAME.fullmatch(name)})
            d["title"] = d["title"] or (q.get("title") or "").strip()
    return list(out.values())


def is_vip(p):
    role = f"{p.get('org', '')} {p.get('title', '')}"
    return bool(VIP_TITLE.search(role)) and not NOT_VIP.search(role)


HIDE = True        # 58절 R80: 미국 회차(collect MARKET=us)는 False — 한국인 숨김 규칙을 쓰지 않는다


def is_hidden(p):
    """이름을 쓰면 안 되는 한국 사람인가 (한글 이름, 띄어쓰기 빼고 2 ~ 4자, 세 부류가 아님)."""
    return HIDE and (not p["foreign"] and bool(KO_NAME.fullmatch(p["name"].replace(" ", ""))) and not is_vip(p)
            and not is_famous(p["name"]))                    # 김정은 등 누구나 아는 인물은 이름을 쓴다 (R53)


def role(p):
    """소속 + 직함 (직함에 소속이 이미 들어 있으면 한 번만)."""
    org, title = p.get("org", ""), p.get("title", "")
    if org and title.startswith(org):
        return title
    return " ".join(x for x in (org, title) if x)


def hidden_names(facts):
    """{이름: 소속 직함} — 글 · 사실 줄에 쓰면 안 되는 이름."""
    return {p["name"]: role(p) for p in people(facts) if is_hidden(p)}


def has_title(text, title):
    if title in text:
        return True
    for a, b in TITLE_ALIAS:
        if (a in title or b in title) and (a in text or b in text):
            return True
    return False


# ---------- 사실 줄 고치기 (블로그 facts — 고쳐 쓰기 호출 없이 코드로) ----------

JOSA = [("으로", "로"), ("은", "는"), ("이", "가"), ("을", "를"), ("과", "와")]


def _batchim(ch):
    if "가" <= ch <= "힣":
        return (ord(ch) - 0xAC00) % 28 != 0
    return ch.upper() in "LMNR013678"


def _fix_josa(prev, right):
    """right 맨 앞 조사를 prev(앞 낱말 끝 글자)에 맞춘다."""
    for a, b in JOSA:
        for x in (a, b):
            if right.startswith(x) and (len(right) == len(x) or not ("가" <= right[len(x)] <= "힣")):
                return (a if _batchim(prev) else b) + right[len(x):]
    return right


ORG_MARK = "\ue000"       # 소속 이름 자리 표시 (글에 나오지 않는 글자)


def _drop_name(text, name, who):
    """한 문장에서 이름을 뺀다. 앞뒤에 직함 · 소속이 있으면 이름만 지우고, 없으면 소속 직함으로 바꾼다. 못 고치면 None.
    소속 이름 속에 사람 이름이 든 경우('존리' · '존리의투자학교')는 소속을 가려 두고 찾는다 — 넣은 소속에서 이름이 또 걸려
    끝없이 돌았다(12-26 ~ 12-27 회차 넷이 90분 넘어 취소됨)."""
    org0 = who["org"]
    if org0 and name in org0:
        who = dict(who, org=ORG_MARK, title=who["title"].replace(org0, ORG_MARK))
        text = text.replace(org0, ORG_MARK)
    if name in who["title"]:                                  # 직함에도 이름이 들어 있으면 바꿔 쓸 말이 없다
        return None
    while name in text:
        i = text.index(name)
        left, right = text[:i].rstrip(), text[i + len(name):]
        nxt = re.match(r"\s+(\S+)", right)
        if nxt and (TITLE_WORD.match(nxt.group(1)) or (who["org"] and nxt.group(1).startswith(who["org"]))):
            org = who["org"] if who["org"] and who["org"] not in text else ""   # 소속이 문장에 없으면 이름 자리에
            text = (left + " " if left else "") + org + right if org else left + right   # '현대모비스 이규석 대표는' → '현대모비스 대표는'
        elif left and TITLE_WORD.search(left.split()[-1]) and not right[:1].isspace():
            text = left + _fix_josa(left[-1], right)              # '현대모비스 대표이사 이규석은' → '현대모비스 대표이사는'
        elif role(who):
            r = role(who)
            if who["org"] and left.endswith(who["org"]):
                r = who["title"] or r
            if not r:
                return None
            text = (left + " " if left else "") + r + _fix_josa(r.replace(ORG_MARK, org0)[-1], right)
        else:
            return None
    return re.sub(r"\s{2,}", " ", text.replace(ORG_MARK, org0)).strip()


def _full_foreign(text, p):
    """외국 사람을 처음 쓴 곳에 소속 · 직함을 붙인다 ('젠슨 황은' → '엔비디아 젠슨 황 CEO는')."""
    if p["name"] not in text or is_famous(p["name"]):       # 누구나 아는 인물은 이름만 (R53)
        return text
    full = p["name"]
    i = text.index(p["name"])
    if p["org"] and p["org"] not in text:
        full = f"{p['org']} {full}"
    if p["title"] and not has_title(text, p["title"]):
        full = f"{full} {p['title']}"
    if full == p["name"]:
        return text
    right = text[i + len(p["name"]):]
    return text[:i] + full + _fix_josa(full[-1], right)


def scrub_text(text, ppl):
    """사실 줄 글에 이름 규칙을 적용한다. 못 고치면 None (그 줄은 넘기지 않는다)."""
    for p in ppl:
        if not text:
            break
        if is_hidden(p) and p["name"] in text:
            text = _drop_name(text, p["name"], p)
            if text is None:
                return None
        elif p["foreign"]:
            text = _full_foreign(text, p)
    return famous_plain(text)


def scrub_quote(q, ppl):
    """발언자 칸: 이름을 쓰면 안 되는 사람은 이름 대신 소속 직함(직함 칸은 비움). 소속 · 직함을 모르면 발언을 뺀다(None)."""
    if not q or not q.get("speaker"):
        return q
    sp = famous_plain(q["speaker"].strip())
    if is_famous(sp):                                       # 누구나 아는 인물: 발언자는 이름, 직함 칸은 짧은 직함 (12-06)
        return dict(q, speaker=sp, title=short_title(q.get("title")))
    p = next((x for x in ppl if x["name"] == q["speaker"].strip()), None)
    if p is None or not is_hidden(p):
        if p and p["foreign"] and p["org"] and p["org"] not in (q.get("title") or ""):
            return dict(q, title=f"{p['org']} {q.get('title') or p['title']}".strip())
        return q
    r = role(p) or (q.get("title") or "").strip()
    return dict(q, speaker=r, title="") if r else None
