"""여러 모듈이 같이 쓰는 작은 함수. 다른 worker 모듈은 숫자 표기(number_style, 아무것도 안 불러옴)만 불러온다 (어디서든 불러 쓸 수 있게)."""
import html
import re
from datetime import timedelta

import number_style


def log(msg):
    print(msg, flush=True)


def clean_title(t):
    """목록 제목에 남은 HTML 기호(&apos; · 두 번 감싼 &amp;quot;)를 푼다."""
    t = t or ""
    for _ in range(2):
        t = html.unescape(t)
    return t.strip()


def num_key(n):
    """값과 단위를 붙여 띄어쓰기 · 쉼표를 뺀다. '1조 달러' · '1조달러' · ('1조', '달러')를 같은 숫자로 본다.
    12-30: 한국 큰 수는 값으로 — '3억 3,300만 원' · '3억3천300만원' · '약 3억3300만원'은 같은 숫자."""
    a = number_style.amount(n)
    if a:
        return f"{a[0].normalize():f}{a[1]}"
    return re.sub(r"[\s,]", "", f"{n.get('value', '')}{n.get('unit', '')}")


def event_key(ev):
    """사건을 이루는 기사 주소들 (글과 사건을 잇는 열쇠)."""
    return sorted({s.get("url") for s in ev.get("sources", []) if s.get("url")})


# ---------- Firestore 답 캐시 (material_map · material_dir) ----------
def cache_put(db, coll, docs):
    """docs: [(문서 번호, 내용)] 을 400개씩 묶어 쓴다."""
    if db is None or not docs:
        return
    for s in range(0, len(docs), 400):
        batch = db.batch()
        for doc_id, data in docs[s:s + 400]:
            batch.set(db.collection(coll).document(doc_id), data)
        batch.commit()


def cache_prune(db, coll, now, days):
    """at 이 days 일보다 오래된 문서를 지운다. 지운 개수."""
    from google.cloud.firestore_v1.base_query import FieldFilter
    old = list(db.collection(coll).where(filter=FieldFilter("at", "<", now - timedelta(days=days)))
               .select(["at"]).stream())
    for d in old:
        d.reference.delete()
    return len(old)
