// 뉴스 수집기 시간표 (요청 문서 42 · 43 · 44절): 모든 회차를 이 Worker가 한국 시각 정시에 workflow_dispatch 로 건다.
// GitHub 예약(schedule)은 50 ~ 85분 늦게 시작해, 전에는 블로그 받기 시각보다 한참 당겨 예약했다(10:20 · 13:20 · 16:30).
// 정시에 걸면 당길 필요가 없어 블로그 받기 바로 앞에 둔다. 회차 수는 그대로 하루 4번(주말 2번).
// wrangler.toml 의 cron 이 회차 시각에만 깨우고, 여기서는 그 분에 걸 workflow 를 SLOTS 에서 찾는다.
// 언론사에 접속하는 것은 Actions 쪽이고, 여기서는 GitHub API 한 번뿐.
// 한국 공휴일은 따로 거르지 않는다.
//
// 저장소("소유자/이름")는 공개 코드에 적지 않고 Worker 비밀 값 GITHUB_REPO 로 넣는다

const DAY_MIN = 24 * 60;

// at = 한국 시각(분), weekdays = 평일만
//   07:00 정기 (밤사이 뉴스, 25분 안팎)
//   11:50 가벼운 → 블로그 12:40 받기 (46절)
//   15:45 가벼운 → 15:30 장 마감 기사, 16:12 전에 끝 → 블로그 16:15 받기 · 저녁 시황 1차(16:40)
//   17:30 정기 (장 마감 뒤, 25분 안팎) → 블로그 18:20 받기
//   06:00 미국 (58절 R78 · 59절, 미국 장 마감 뒤) — 매일(사용자 12-11: 주말에도 기사는 나온다), 20분 안팎이라 07:00 정기 전에 끝
//   09:30 · 21:00 남은 글 (12-20 사용자): 글쓰기(write.yml)는 수집이 끝나면 수집 작업이 띄우고, 못 쓴 글은 한가한 이 시각에 쓴다
//   days = 그 요일만(0 = 일, 한국 시각). 지금은 쓰는 회차 없음
//   inputs = workflow_dispatch 입력
const SLOTS = [
  { at: 6 * 60, workflow: "collect-us.yml", weekdays: false },
  { at: 7 * 60, workflow: "collect.yml", weekdays: false },
  { at: 11 * 60 + 50, workflow: "headlines.yml", weekdays: true },
  { at: 15 * 60 + 45, workflow: "headlines.yml", weekdays: true },
  { at: 17 * 60 + 30, workflow: "collect.yml", weekdays: false },
  { at: 9 * 60 + 30, workflow: "write.yml", weekdays: false, inputs: { market: "kr" } },
  { at: 9 * 60 + 30, workflow: "write.yml", weekdays: false, inputs: { market: "us" } },
  { at: 21 * 60, workflow: "write.yml", weekdays: false, inputs: { market: "kr" } },
  { at: 21 * 60, workflow: "write.yml", weekdays: false, inputs: { market: "us" } },
];

// 지금(UTC Date) 걸 회차들 (SLOTS 줄)
export function dueWorkflows(date) {
  const kst = new Date(date.getTime() + 9 * 3600 * 1000);
  const wd = kst.getUTCDay(); // 0 = 일 · 6 = 토
  const weekday = wd !== 0 && wd !== 6;
  const m = (kst.getUTCHours() * 60 + kst.getUTCMinutes()) % DAY_MIN;
  return SLOTS.filter((s) => s.at === m && (weekday || !s.weekdays) && (!s.days || s.days.includes(wd)));
}

async function dispatch(token, repo, workflow, inputs) {
  if (!token || !repo) throw new Error("비밀 값 GITHUB_TOKEN · GITHUB_REPO 가 없다");
  const res = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "news-text-trigger",
    },
    body: JSON.stringify(inputs ? { ref: "main", inputs } : { ref: "main" }),
  });
  if (res.status !== 204) throw new Error(`${workflow}: HTTP ${res.status} ${await res.text()}`);
}

export default {
  async scheduled(event, env) {
    const date = new Date(event.scheduledTime);
    for (const { workflow, inputs } of dueWorkflows(date)) {
      await dispatch(env.GITHUB_TOKEN, env.GITHUB_REPO, workflow, inputs); // 실패하면 예외가 Cloudflare 로그(Cron Events)에 남는다
      console.log(`dispatched ${workflow}${inputs ? " " + JSON.stringify(inputs) : ""} at ${date.toISOString()}`);
    }
  },
};
