// 장 마감 뒤 가벼운 회차 (요청 문서 42절 R70 · 43절): 평일 15:45 KST 정시에 headlines.yml 을 workflow_dispatch 로 건다.
// GitHub 예약(schedule)은 50 ~ 85분 늦게 시작해 16:12 마감(블로그 16:15 kr-facts 받기)에 맞출 수 없다.
// 1분마다 깨어 "지금이 그 분인가"만 본다. 언론사에 접속하는 것은 Actions 쪽이고, 여기서는 GitHub API 한 번뿐.
// 한국 공휴일은 따로 거르지 않는다 (headlines.yml 의 10:20 · 13:20 예약과 같음).

// 저장소("소유자/이름")는 공개 코드에 적지 않고 Worker 비밀 값 GITHUB_REPO 로 넣는다
const WORKFLOW = "headlines.yml";

// 평일(월 ~ 금) 한국 시각, 분 단위
const TIMES = [15 * 60 + 45];

// 지금(UTC Date)이 걸 분인가
export function due(date) {
  const kst = new Date(date.getTime() + 9 * 3600 * 1000);
  const wd = kst.getUTCDay(); // 0 = 일 · 6 = 토
  if (wd === 0 || wd === 6) return false;
  return TIMES.includes(kst.getUTCHours() * 60 + kst.getUTCMinutes());
}

async function dispatch(token, repo) {
  if (!token || !repo) throw new Error("비밀 값 GITHUB_TOKEN · GITHUB_REPO 가 없다");
  const res = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "news-text-close-trigger",
    },
    body: JSON.stringify({ ref: "main", inputs: { close: "true" } }),
  });
  if (res.status !== 204) throw new Error(`${WORKFLOW}: HTTP ${res.status} ${await res.text()}`);
}

export default {
  async scheduled(event, env) {
    const date = new Date(event.scheduledTime);
    if (!due(date)) return;
    await dispatch(env.GITHUB_TOKEN, env.GITHUB_REPO); // 실패하면 예외가 Cloudflare 로그(Cron Events)에 남는다
    console.log(`dispatched ${WORKFLOW} (close) at ${date.toISOString()}`);
  },
};
