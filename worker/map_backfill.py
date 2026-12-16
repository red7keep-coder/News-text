"""재료 줄 지난 회차 소급 (72절 R102 ~ R106, 블로그 요청 2026-12-16).

블로그 저장소의 한국 headlines.items · facts.events 가운데 map_line 칸이 없는 문서에
지금 회차와 같은 판정(material_map.label: 파이썬 말 → AI 40건씩 → 검수, 같은 프롬프트 · 같은 모델)으로
map_line · map_who · map_cand · map_by 를 붙이고, 소급한 줄에는 map_back(붙인 날, KST 'YYYY-MM-DD')을 더한다.

- R103: 칸이 하나라도 있는 문서는 건드리지 않는다(다시 판정 · 덮어쓰기 없음).
- 가장 앞 문서(createdAt)부터. 미국 facts(market us)는 넘긴다.
- R105: 회차당 AI 호출 상한(MAX_CALLS). 정기 회차 시간대(아래 BUSY)에는 시작하지도 이어 가지도 않는다 —
  같은 키 · 같은 분당 한도를 나눠 쓰므로 정기 회차 판정이 'AI 실패'가 되지 않게.
  호출 실패(한도 · 연결)가 난 문서는 쓰지 않고 거기서 멈춘다 → 다음 회차가 그 문서부터 다시.
- 문서 크기가 1MB 한도에 가까우면 쓰지 않고 건수만 남긴다.
- COUNT=1: 쓰지 않고 소급한 줄을 센다(R106 답용 — 날짜 범위 · 글 수 · 판정 단위 수 · 남은 문서).
- DRY=1: 판정까지 하고 쓰지 않는다.
공개 로그에는 건수 · 호출 수만 (글 · 답은 찍지 않는다).
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import llm
import material_map
import write

KST = timezone(timedelta(hours=9))
MAX_CALLS = int(os.environ.get("MAX_CALLS") or 200)
DOC_LIMIT = 1_040_000          # Firestore 문서 1MB(1,048,576) — 이름 · 색인 몫으로 조금 남긴다
# 정기 회차 시간대(KST, 시작 10분 전 ~ 보통 끝나는 때 + 여유): 미국 06:00 · 정기 07:00 · 가벼운 11:50 · 15:45 · 정기 17:30
BUSY = [((5, 50), (6, 30)), ((6, 50), (7, 50)), ((11, 40), (12, 30)), ((15, 35), (16, 30)), ((17, 20), (18, 20))]
KINDS = (("headlines", "items", "기사"), ("facts", "events", "사건"))


def log(msg):
    print(msg, flush=True)


def busy(now=None):
    t = (now or datetime.now(KST)).astimezone(KST)
    hm = (t.hour, t.minute)
    return any(a <= hm < b for a, b in BUSY)


def unit_key(kind, row):
    if kind == "headlines":
        return material_map.unit_of_headline(row.get("title", ""), row.get("event", ""))
    return material_map.unit_of_event(row.get("event") or row.get("title", ""))


def has_map(rows):
    return any("map_line" in r for r in rows)


def row_names(rows):
    out = set()
    for r in rows:
        out.update(st.get("name", "") for st in r.get("stocks") or [])
        for f in r.get("facts") or []:
            out.update(st.get("name", "") for st in f.get("stocks") or [])
    return out


def by(r):
    return "파이썬" if r["map_by"] == "파이썬" else "AI 실패" if r["map_by"] == "AI 실패" else "AI"


def doc_size(d):
    return len(json.dumps(d, ensure_ascii=False, default=str).encode())


def docs(blog_db, coll):
    """오래된 것부터. 미국 facts 는 넘긴다."""
    for snap in blog_db.collection(coll).order_by("createdAt").stream():
        d = snap.to_dict()
        if d.get("market") == "us":
            continue
        yield snap, d


def count(blog_db):
    """R106: 소급한 줄(map_back 있음) · 아직 칸 없는 문서."""
    for coll, field, kind in KINDS:
        rows, units, c, left, days, backs = 0, 0, Counter(), 0, set(), Counter()
        for snap, d in docs(blog_db, coll):
            rs = d.get(field) or []
            if rs and not has_map(rs):
                left += 1
                continue
            got = [r for r in rs if r.get("map_back")]
            if not got:
                continue
            rows += len(got)
            seen = {}
            for r in got:
                seen.setdefault(unit_key(coll, r)[0], r)
            units += len(seen)
            c.update(by(r) for r in seen.values())
            backs.update(r["map_back"] for r in got)
            days.add(d["createdAt"].astimezone(KST).strftime("%Y-%m-%d"))
        rng = f"{min(days)} ~ {max(days)}" if days else "없음"
        log(f"{kind}({coll}): 소급한 회차 날짜 {rng} · 글 {rows:,}건 · 판정 단위 {units:,}"
            f"(파이썬 {c['파이썬']:,} · AI {c['AI']:,} · AI 실패 {c['AI 실패']:,}) · 붙인 날 {dict(sorted(backs.items()))}"
            f" · 아직 칸 없는 문서 {left}개")


def main():
    from google.cloud import firestore

    db = firestore.Client(project=os.environ["GCP_PROJECT"])          # 앞 회차 답(material_map) 저장 · 재사용
    blog_db = firestore.Client(project=os.environ["BLOG_PROJECT"], database=os.environ.get("BLOG_DATABASE") or "(default)")
    if os.environ.get("COUNT") == "1":
        count(blog_db)
        return
    dry = os.environ.get("DRY") == "1"
    now = datetime.now(timezone.utc)
    back = now.astimezone(KST).strftime("%Y-%m-%d")
    if busy() and os.environ.get("FORCE") != "1":
        log("정기 회차 시간대라 시작하지 않음 (R105)")
        return
    base = {n for n in write.stock_names().values()}
    log(f"재료 줄 소급(72절): 모델 {','.join(material_map.MODELS)} · 회차당 호출 상한 {MAX_CALLS}번 · 붙인 날 {back}"
        + (" · 쓰지 않음(DRY)" if dry else ""))
    tally = {kind: Counter() for _, _, kind in KINDS}
    skipped, stop = Counter(), ""
    for coll, field, kind in KINDS:
        for snap, d in docs(blog_db, coll):
            rows = d.get(field) or []
            if not rows:
                continue
            if has_map(rows):
                skipped[kind] += 1                                    # R103: 이미 칸이 있는 회차는 그대로
                continue
            if material_map.stats["calls"] >= MAX_CALLS:
                stop = "호출 상한"
                break
            if busy() and os.environ.get("FORCE") != "1":
                stop = "정기 회차 시간대"
                break
            units = {}
            for r in rows:
                k, src, text = unit_key(coll, r)
                units.setdefault(k, (src, text))
            failed0 = material_map.stats["callFailed"]
            mmap = material_map.label(units, base | row_names(rows), db, now)
            if material_map.stats["callFailed"] > failed0:              # 한도 · 연결 문제: 이 문서는 쓰지 않고 멈춘다
                stop = "호출 실패"
                break
            new = []
            for r in rows:
                m = mmap[unit_key(coll, r)[0]]
                new.append(dict(r, **m, map_back=back))
            day = d["createdAt"].astimezone(KST).strftime("%m-%d %H시")
            c = Counter(by(mmap[k]) for k in units)
            if doc_size(dict(d, **{field: new})) > DOC_LIMIT:
                skipped["크기"] += 1
                log(f"   {kind} {day}: 문서가 1MB 한도를 넘어 쓰지 않음 (글 {len(rows):,}건)")
                continue
            if not dry:
                snap.reference.update({field: new})
            t = tally[kind]
            t["docs"] += 1
            t["rows"] += len(rows)
            t["units"] += len(units)
            t.update(c)
            log(f"   {kind} {day}: 글 {len(rows):,}건 · {len(units):,}단위 — 파이썬 {c['파이썬']} · AI {c['AI']} · AI 실패 {c['AI 실패']}"
                f" (누적 호출 {material_map.stats['calls']}번)")
        if stop:
            break
    ms = material_map.stats
    for kind, t in tally.items():
        log(f"{kind}: 문서 {t['docs']}개 · 글 {t['rows']:,}건 · {t['units']:,}단위 — 파이썬 {t['파이썬']:,} · AI {t['AI']:,} · AI 실패 {t['AI 실패']:,}"
            f" · 이미 칸 있어 둔 문서 {skipped[kind]}개")
    log(f"끝: {'멈춤 — ' + stop if stop else '칸 없는 문서를 다 돎'} · 크기로 못 쓴 문서 {skipped['크기']}개 · "
        f"호출 {ms['calls']}번(앞 회차 답 {ms['cached']} · 다시 물음 {ms['retried']} · 호출 실패 {ms['callFailed']}) · "
        f"Gemini {llm.stats['byModel']} · 오류 {llm.stats['errors']} · 토큰 입력 {llm.stats['tokensIn']:,} · 출력 {llm.stats['tokensOut']:,}")


if __name__ == "__main__":
    sys.exit(main())
