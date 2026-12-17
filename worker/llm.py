"""Gemini 호출 (REST). 텍스트를 넣고 JSON 하나를 받는다.

- 키는 이 수집기의 GEMINI_API_KEY 하나만 쓴다. 키를 더 받거나 돌려 쓰지 않는다 (시작-안내 6절).
- 모델은 GEMINI_MODELS 순서대로. 첫 모델이 404 · 429(한도) · 5xx 두 번 · JSON 깨짐 두 번이면 다음 모델로 (3.5 lite와 3.1 lite는 한도를 따로 센다).
- JSON이 깨지면 다시 물을 때 temperature 를 조금 올린다 (temperature 0 이면 같은 깨진 답이 되풀이되기 쉽다). 예비 모델은 처음 temperature 로 시작한다.
- 공개 로그에는 응답 코드 · 호출 수만 남긴다. 입력문 · 응답 원문 · 오류 본문은 찍지 않는다 (입력에 기사 본문이 들어간다).
"""
import json
import os
import re
import time

import requests

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MODELS = [m.strip() for m in (os.environ.get("GEMINI_MODELS") or "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",")
          if m.strip()]   # 저장소 변수가 비어 있으면 빈 문자열로 들어오므로 'or'로 기본값
GAP = 4.5               # 분당 15회 한도 → 4초 남짓 간격
ATTEMPTS = 4
BAD_JSON_SWITCH = 2     # JSON 깨짐이 이만큼이면 예비 모델로 (예비 모델이 있을 때)
BAD_JSON_STEP = 0.2     # JSON 깨짐 한 번마다 다시 물을 때 올리는 temperature
BAD_JSON_MAX_TEMP = 0.6
TIMEOUT = 180
stats = {"calls": 0, "byModel": {}, "errors": {}, "tokensIn": 0, "tokensOut": 0}   # 토큰: 답 받은 호출의 usageMetadata 합 (29절 Q27)
_last = 0.0


class LLMError(Exception):
    """다시 해도 안 됐다. 메시지에는 코드 · 종류만 있다."""


class _Switch(Exception):
    pass


def key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def _wait(gap=GAP):
    global _last
    left = gap - (time.monotonic() - _last)
    if _last and left > 0:
        time.sleep(left)
    _last = time.monotonic()


def _count_error(what):
    stats["errors"][what] = stats["errors"].get(what, 0) + 1


def json_rows(out, key):
    """답 → 목록. {key:[...]} 꼴도, 맨 위 목록 [...] 꼴(12-18: 3.1 lite 가 이렇게 답함)도 받는다.
    열쇠 이름이 다르면 목록 값이 하나뿐일 때만 그것을 쓴다. 받을 수 없는 꼴이면 None (부른 쪽이 실패로 센다)."""
    if isinstance(out, list):
        return out
    if isinstance(out, dict):
        v = out.get(key)
        if isinstance(v, list):
            return v
        if not out or (key in out and v is None):   # {} · {key: null} = 없음 (실패 아님)
            return []
        lists = [v for v in out.values() if isinstance(v, list)]
        if len(lists) == 1:
            return lists[0]
    return None


def extract_json(text):
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        raise ValueError("JSON 없음")
    return json.loads(text[min(starts):max(text.rfind("}"), text.rfind("]")) + 1])


def _call(model, prompt, max_out, gap=GAP, temperature=0):
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json", "maxOutputTokens": max_out},
    }
    _wait(gap)
    stats["calls"] += 1
    stats["byModel"][model] = stats["byModel"].get(model, 0) + 1
    try:
        r = requests.post(URL.format(model=model), json=body, timeout=TIMEOUT,
                          headers={"x-goog-api-key": key(), "Content-Type": "application/json"})
    except requests.RequestException as e:
        return 0, type(e).__name__, ""
    if r.status_code != 200:
        return r.status_code, "", ""
    try:
        data = r.json()
        use = data.get("usageMetadata") or {}
        stats["tokensIn"] += int(use.get("promptTokenCount") or 0)
        stats["tokensOut"] += int(use.get("candidatesTokenCount") or 0) + int(use.get("thoughtsTokenCount") or 0)
        cand = data["candidates"][0]
        finish = str(cand.get("finishReason") or "")
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        return 200, text, finish
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return 200, "", ""


def generate_json(prompt, max_out=8192, models=None, gap=GAP, temperature=0, attempts=ATTEMPTS):
    """prompt → 파싱된 JSON. 안 되면 LLMError.
    models · gap: 글쓰기(write.py)는 Hydrogen → 3.6 Flash(분당 5회라 13초 간격)를 따로 넘긴다."""
    if not key():
        raise LLMError("GEMINI_API_KEY 없음")
    models = models or MODELS
    for i, model in enumerate(models):
        has_next = i + 1 < len(models)
        try:
            return _with_model(model, prompt, max_out, has_next, gap, temperature, attempts)
        except _Switch as e:
            _count_error(f"{model} → 예비 ({e})")
            continue
    raise LLMError("모든 모델 실패")


def _with_model(model, prompt, max_out, has_next, gap=GAP, temperature=0, attempts=ATTEMPTS):
    last = ""
    bad = 0                                        # 이 모델에서 JSON 깨짐 횟수
    for attempt in range(1, attempts + 1):
        temp = temperature
        if bad:                                     # 깨진 뒤 다시 물을 때만 올린다 (원래 더 높으면 그대로)
            temp = max(temperature, min(BAD_JSON_MAX_TEMP, BAD_JSON_STEP * bad))
        code, text, finish = _call(model, prompt, max_out, gap, temp)
        if code == 200:
            try:
                out = extract_json(text)
                stats["lastModel"] = model         # 실제로 답한 모델 (write.py가 글마다 적는다)
                return out
            except ValueError:
                # 끝난 이유를 붙인다: MAX_TOKENS면 답이 잘린 것, STOP이면 형식이 틀린 것 (응답 원문은 남기지 않는다)
                last = f"JSON 깨짐({finish or '이유 없음'})"
                _count_error(last)
                bad += 1
                if has_next and bad >= BAD_JSON_SWITCH:
                    raise _Switch(last)
                continue
        last = f"응답 {code}" if code else f"접속 실패({text})"
        _count_error(last)
        if code in (400, 401, 403):
            raise LLMError(f"{last}: 키 · 요청 확인 필요")
        if has_next and (code in (404, 429) or (code >= 500 and attempt >= 2)):
            raise _Switch(last)
        if code == 404:
            raise LLMError(f"{last}: 모델 이름 확인 필요")
        time.sleep(60 if code == 429 else 15 * attempt)
    raise LLMError(f"{attempts}회 실패({last})")
