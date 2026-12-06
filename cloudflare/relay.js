// Job agent relay - a free Cloudflare Worker that runs once a minute.
// If your Telegram bot has new messages or button taps, it starts the "Telegram bot" job on GitHub
// (unless one is already running or waiting). It reads nothing else and uses no AI.
//
// Secrets (set with `wrangler secret put`): TELEGRAM_BOT_TOKEN, GITHUB_TOKEN (fine-grained, Actions: write
// on this one repo). Variable in wrangler.toml: REPO.

export default {
  async scheduled(event, env, ctx) {
    // 01:30 UTC = 07:00 IST: start the daily job search on time (GitHub's own schedule is often hours late).
    const job = event.cron === "30 1 * * *" ? startDaily(env) : check(env);
    ctx.waitUntil(
      job
        .then((r) => console.log("relay:", JSON.stringify(r)))
        .catch((e) => console.log("relay error:", String(e)))
    );
  },
  async fetch(request, env) {
    // Health check: open the worker's URL to see what it would do right now.
    const r = await check(env);
    return new Response(JSON.stringify(r, null, 1), { headers: { "content-type": "application/json" } });
  },
};

async function startDaily(env) {
  const d = await fetch(`https://api.github.com/repos/${env.REPO}/actions/workflows/daily.yml/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "job-agent-relay",
      "content-type": "application/json",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  return { daily_search_started: d.status === 204, status: d.status };
}

async function check(env) {
  // Peek at pending Telegram updates without marking them as read (no offset).
  const tg = await fetch(
    `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/getUpdates?timeout=0&limit=1`
  ).then((r) => r.json());
  if (!tg.ok) return { ok: false, step: "telegram", error: tg.description };
  if (!tg.result.length) return { ok: true, pending: 0 };

  const gh = (path, init = {}) =>
    fetch(`https://api.github.com/repos/${env.REPO}${path}`, {
      ...init,
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "job-agent-relay",
        ...(init.headers || {}),
      },
    });

  // Don't start a second bot job if one is already running or waiting its turn.
  for (const status of ["in_progress", "queued", "waiting", "pending", "requested"]) {
    const res = await gh(`/actions/workflows/bot.yml/runs?status=${status}&per_page=1`);
    if (!res.ok) return { ok: false, step: "github", status: res.status };
    const runs = await res.json();
    if (runs.total_count > 0) return { ok: true, pending: true, waiting: `bot job already ${status}` };
  }

  const d = await gh(`/actions/workflows/bot.yml/dispatches`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ ref: "main" }),
  });
  return { ok: d.status === 204, pending: true, started_bot_job: d.status === 204, status: d.status };
}
