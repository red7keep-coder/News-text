"""언론사 등록 (58절 R75 · 손으로만): workflow 입력으로 받은 목록을 Firestore `outlets`에 넣는다.

- 입력 ITEMS: "번호=호스트" 를 쉼표로 잇는다 (예: 101=example.com,102=example.org). 코드 · 로그에 이름 · 주소를 두지 않는다.
  뒤에 '|이름|등급|on 또는 off' 를 붙일 수 있다 (예: 105=example.com|Example|news|on, 59절 등급 news · primary · opinion · relay).
  이름에 쉼표 · 띄어쓰기는 쓰지 않는다(띄어쓰기는 _ 로, 넣을 때 띄어쓰기로 바꾼다).
  다섯째 칸에 목록 주소(feeds)를 적을 수 있다 — 여럿이면 ; 로 (12-19: 연준처럼 robots · 흔한 자리에 목록이 없는 곳).
- MARKET(us 등)을 `market` 칸에 적고 `enabled: false` 로 넣는다 — 켜기 전에는 collect 회차가 읽지 않는다(enabled 기본값 True 이므로 꼭 false).
- 이미 있는 번호는 같은 시장일 때만 host 를 고친다. 다른 시장(한국 곳 등)이면 건드리지 않고 건너뛴다.
  `market` 칸이 없는 곳은 한국(kr)으로 본다(67절: MARKET=kr 로 한국 곳 등급만 넣기).
- 호스트를 비우면(예: 1=||news) 이미 있는 곳의 host 는 그대로 두고 뒤 칸만 고친다. 없는 번호면 입력 오류.
- 로그에는 번호와 결과만 찍는다.
"""
import os
import re

from google.cloud import firestore


def parse(items):
    out = []
    for part in re.split(r"[,\s]+", items.strip()):
        if not part:
            continue
        no, _, rest = part.partition("=")
        host, name, grade, on, feeds = (rest.split("|") + ["", "", "", ""])[:5]
        host = host.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        if (not no.strip().isdigit() or (host and not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host))
                or grade not in ("", "news", "primary", "opinion", "relay") or on not in ("", "on", "off")
                or any(not re.fullmatch(r"https://[^\s|,;]+", f) for f in feeds.split(";") if f)):
            raise SystemExit("입력 꼴이 틀림 — '번호=호스트[|이름|등급|on·off]'를 쉼표로 이어 주세요")
        extra = {}
        if name:
            extra["name"] = name.replace("_", " ")
        if grade:
            extra["grade"] = grade
        if on:
            extra["enabled"] = on == "on"
        if feeds:
            extra["feeds"] = [f for f in feeds.split(";") if f]
        out.append((int(no), host, extra))
    return out


def main():
    market = os.environ.get("MARKET", "").strip()
    if not re.fullmatch(r"[a-z]{2}", market):
        raise SystemExit("MARKET 은 두 글자(us 등)")
    rows = parse(os.environ.get("ITEMS", ""))
    db = firestore.Client(project=os.environ["GCP_PROJECT"])
    done = {"새로": 0, "고침": 0, "건너뜀": 0}
    for no, host, extra in rows:
        ref = db.collection("outlets").document(f"{no:02d}")
        snap = ref.get()
        if snap.exists:
            cur = snap.to_dict()
            if (cur.get("market") or "kr") != market:
                print(f"언론사 {no:02d}: 다른 시장 곳이라 건너뜀", flush=True)
                done["건너뜀"] += 1
                continue
            ref.update({**({"host": host} if host else {}), **extra})
            print(f"언론사 {no:02d}: 고침({' · '.join(sorted(extra) + (['host'] if host else [])) or '없음'})", flush=True)
            done["고침"] += 1
        elif not host:
            raise SystemExit(f"언론사 {no:02d}: 없는 번호는 호스트가 있어야 함")
        else:
            ref.set({"no": no, "host": host, "market": market, "enabled": False, **extra})
            print(f"언론사 {no:02d}: 새로 넣음(꺼 둠)", flush=True)
            done["새로"] += 1
    print("끝. " + ", ".join(f"{k} {v}" for k, v in done.items()), flush=True)


if __name__ == "__main__":
    main()
