# AlphaScope experiments/number_style.py 에서 그대로 복사 (2026-12-05, 블로그 커밋 70282472 — 수집기의 뉴스 문장 고침을 블로그가 받아 넣은 판). 고칠 때는 블로그 쪽과 같이 고친다.
# 수집기에서 바꾼 것 1곳: _JOSA 에서 "요" 를 뺌 (`두 주요 은행` → `2주요` 를 막음). 블로그 쪽에도 같이 넣을 것.
"""숫자 표기 — 수를 세는 말은 아라비아 숫자 + 단위 (`3번` · `2곳` · `3개월` · `3거래일`).

AI 글 프롬프트에 넣는 규칙 문장(RULE_KO · RULE_EN)과, 글이 나온 뒤 기계적으로 바로잡는 fix() · 남은 것을 찾는 problems().
`한 ~`(한 번 · 한 달 · 한 줄)과 `둘 다` · `둘 중 하나` 는 그대로 둔다 — 수를 세는 말이 아니라 우리말 관용.

    python worker/number_style.py "세 번 오르고 석 달 뒤 사흘째"   → 3번 오르고 3개월 뒤 3일째
"""
import re
import sys
from decimal import Decimal, ROUND_HALF_UP

RULE_KO = ("- 수를 세는 말은 아라비아 숫자 + 단위로 쓴다: `3번` · `2곳` · `5개` · `3가지` · `2명` · `3개월` · `3거래일` · `2번째`. "
           "`세 번` · `두 곳` · `석 달` · `사흘` · `셋` · `둘째` 같은 한글 수사와 `3회` 는 쓰지 않는다(`한 번` · `한 달` · `둘 다` 는 그대로).")
RULE_EN = ("- Counts in Korean: Arabic numeral + counter (3번, 2곳, 5개, 3가지, 2명, 3개월, 3거래일, 2번째). "
           "Never Korean number words (세 번, 두 곳, 석 달, 사흘, 둘째) and never 회 for times (3회 → 3번). 한 번 · 한 달 · 둘 다 stay as they are.")

_NUM = {"두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "스무": 20, "서른": 30}
_UNIT = ["번째", "번", "곳", "개", "가지", "명", "건", "차례", "배", "종목", "편", "단계", "줄", "칸", "장", "주"]   # `분기`(3분기 = 셋째 분기) · `날` 은 뜻이 바뀌어 뺌
_GAE = ["업종", "항목", "지수", "회사", "시장", "테마", "나라", "분기"]   # `세 업종` → `3개 업종` (숫자만 붙이면 `3분기` 처럼 뜻이 바뀌거나 어색)
_UNIT_TEN = {"번째", "번", "곳", "개", "가지", "명", "건", "차례", "배"}                                          # `열` 은 동사(열 줄 · 열 장)와 헷갈려 좁게
# 단위 뒤에는 조사 · 어미만 이어지고 낱말이 끝나야 바꾼다 — `두 주요 은행` · `세 편의점` · `두 배당주` · `두 회사채` 는 그대로
_JOSA = ["입니다", "이었다", "이었습니다", "였다", "였습니다", "이다", "에서", "에게", "으로", "까지", "부터", "보다", "처럼", "만큼",
         "마다", "동안", "이나", "이고", "이며", "뿐", "로", "나", "은", "는", "이", "가", "을", "를", "의", "에", "도", "만",
         "씩", "꼴", "째", "간", "과", "와", "월", "국", "다", "인데", "이라"]   # 수집기: "요" 뺌 — `두 주요 은행` 이 `2주요` 가 됨 (블로그 쪽도 같이 뺄 것)
_END = r"(?=(?:" + "|".join(sorted(_JOSA, key=len, reverse=True)) + r")*(?![가-힣]))"
_KR = re.compile(r"(?<![가-힣])(" + "|".join(sorted(_NUM, key=len, reverse=True)) + r") ?(" + "|".join(_UNIT) + r")" + _END)
_KRG = re.compile(r"(?<![가-힣])(" + "|".join(sorted(_NUM, key=len, reverse=True)) + r") (" + "|".join(_GAE) + r")" + _END)
_HAE = re.compile(r"(?<![가-힣])(두|세|네|다섯|열|스무|서른) 해(?![가-힣])")
_MONTH = re.compile(r"(?<![가-힣])(두|석|넉|다섯|여섯|열) ?달")
_DAYS = {"이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "열흘": 10}
_DAY = re.compile(r"(?<![가-힣])(" + "|".join(_DAYS) + r")")
_ORD = {"둘째": 2, "셋째": 3, "넷째": 4, "다섯째": 5}
_ORDRE = re.compile(r"(?<![가-힣])(" + "|".join(_ORD) + r")(?! 날)")
_ONE = re.compile(r"(\d+(번|명|곳|개|가지|일|개월|년) ?(중|가운데)) 한 ?(번|명|곳|개|가지)")
_TENOF = re.compile(r"(?<![가-힣])열에 (하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉)(?: ?번)?")   # `열에 여덟` → `10번 중 8번`
_TENN = {"하나": 1, "둘": 2, "셋": 3, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_HOE = re.compile(r"(?<!제)(?<!\d)(\d+)회(차)?(?![사의계복원장견담전귀피수식선고])")
_MON = {"두": 2, "석": 3, "넉": 4, "다섯": 5, "여섯": 6, "열": 10}


def _kr(m):
    n, u = _NUM[m.group(1)], m.group(2)
    if n == 10 and u not in _UNIT_TEN:
        return m.group(0)
    return f"{n}{u}"


def fix(text):
    """기계적으로 바꿀 수 있는 것만 바꾼다 → (고친 글, 바꾼 것 목록)."""
    if not text:
        return text, []
    done = []

    def rec(f):
        def g(m):
            r = f(m)
            if r != m.group(0):
                done.append(f"{m.group(0)} → {r}")
            return r
        return g
    t = _TENOF.sub(rec(lambda m: f"10번 중 {_TENN[m.group(1)]}번"), text)
    t = _HOE.sub(rec(lambda m: f"{m.group(1)}번째" if m.group(2) else f"{m.group(1)}번"), t)
    t = _MONTH.sub(rec(lambda m: f"{_MON[m.group(1)]}개월"), t)
    t = _HAE.sub(rec(lambda m: f"{_NUM[m.group(1)]}년"), t)
    t = _DAY.sub(rec(lambda m: f"{_DAYS[m.group(1)]}일"), t)
    t = _ORDRE.sub(rec(lambda m: f"{_ORD[m.group(1)]}번째"), t)
    t = _KR.sub(rec(_kr), t)
    t = _ONE.sub(rec(lambda m: f"{m.group(1)} 1{m.group(4)}"), t)
    t = _KRG.sub(rec(lambda m: f"{_NUM[m.group(1)]}개 {m.group(2)}"), t)
    return t, done


def problems(text):
    """fix() 가 바꿀 곳 = 규칙에 어긋난 곳 목록 (검사만)."""
    return fix(text)[1]


if __name__ == "__main__":
    out, what = fix(" ".join(sys.argv[1:]))
    print(out)
    for w in what:
        print("  ·", w)


# 12-20: 같은 값을 다른 꼴로 쓴 숫자('1877000000000원' · '1조8770억원' · '1조 8,770억 원', '12만6200' · '126,200')를 값으로 견준다.
# 숫자 조각만 견주면 '1' · '8,770'이 재료에 없다고 걸렸다(12-20 한국 글 5편).
KO_AMT = re.compile(r"\d[\d,]*(?:\.\d+)?(?:\s?[조억만천백]+\s?\d[\d,]*(?:\.\d+)?)*(?:\s?[조억만천백]+)?")
KO_BIG = (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4))


def _small(x):
    """'7천800' · '8천' · '6200' · '' → Decimal (만 아래 자리)."""
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)?천)?(?:(\d+(?:\.\d+)?)?백)?(\d+(?:\.\d+)?)?", x)
    if not m:
        return None
    th, hu, rest = m.groups()
    v = Decimal(0)
    if "천" in x:
        v += Decimal(th or 1) * 1000
    if "백" in x:
        v += Decimal(hu or 1) * 100
    return v + Decimal(rest or 0)


def ko_value(s):
    """'1조 8,770억' · '12만6200' · '5억8천만' · '10660억' → 값(Decimal). 못 읽으면 None."""
    s = re.sub(r"[\s,]", "", s or "")
    if not s or not re.fullmatch(r"[\d.조억만천백]+", s):
        return None
    total = 0
    for big, mul in KO_BIG:
        if big in s:
            part, s = s.split(big, 1)
            v = _small(part) if part else 1
            if v is None:
                return None
            total += v * mul
    v = _small(s) if s else 0
    return None if v is None else Decimal(total) + v


VALUE_UNIT = re.compile(r"(?:약|총)?\s*(\d[\d,.\s조억만천백]*?)\s*(%p|%|원|달러|엔|위안|유로|주|건|명|대|개|가구)")


def amount(n):
    """숫자 칸 {value, unit} → (값, 남은 단위) — 단위 앞 조 · 억 · 만('억원')은 값에 넣는다. 못 읽으면 None.
    12-30: 값 칸에 단위 · '약'까지 든 것('약 58억원' · '3억3천300만원' + '원')도 읽는다 — 못 읽어 두 곳이 쓴 과징금이 '한 곳 숫자'가 됐다.
    '50억원대' · '100개 이상'처럼 딱 그 값이 아닌 것은 읽지 않는다."""
    unit = (n.get("unit") or "").strip()
    own = VALUE_UNIT.fullmatch(str(n.get("value") or "").strip())
    if own and (not unit or re.sub(r"\s", "", unit).lstrip("조억만천백") == own.group(2)):
        v = ko_value(own.group(1))
        return None if v is None else (v, own.group(2))
    lead = re.match(r"([조억만천백]+)", unit)
    v = ko_value(str(n.get("value") or "") + (lead.group(1) if lead else ""))
    if v is None:
        return None
    return v, re.sub(r"\s", "", unit[lead.end():] if lead else unit)


ROUND_REL = Decimal("0.05")   # 반올림으로 볼 차이 한도 (5%) — 덜 자세한 값이 유효숫자 두 자리 이상일 때만 (4000억 ≠ 4300억 · 100 ≠ 101)


def _last_place(v):
    """값의 마지막 0 아닌 자리 (636억1천만 → 10^7, 366.3 → 0.1)."""
    t = v.normalize().as_tuple()
    return Decimal(1).scaleb(t.exponent)


def round_same(a, b):
    """두 숫자 칸이 반올림 차이뿐인가: 단위가 같고, 자세한 값을 덜 자세한 값의 자리로 반올림하면 같고, 덜 자세한 값이 유효숫자 두 자리 이상.
    12-20: 마이크론 매출 '636억1천만' · '636억1300만'달러를 값이 엇갈린다고 보아 실적 사실이 모두 글에서 빠졌다."""
    x, y = amount(a), amount(b)
    if not x or not y or x[1] != y[1] or x[0] == 0 or y[0] == 0:
        return x is not None and x == y
    (va, _), (vb, _) = x, y
    if va == vb:
        return True
    if abs(va - vb) > ROUND_REL * max(abs(va), abs(vb)):
        return False
    coarse, fine = (va, vb) if _last_place(va) >= _last_place(vb) else (vb, va)
    if len(coarse.normalize().as_tuple().digits) < 2:
        return False
    place = _last_place(coarse)
    return (fine / place).quantize(Decimal(1), rounding=ROUND_HALF_UP) * place == coarse
