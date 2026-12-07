import { Api, type JobDetail, type JobSummary, type JobsApi } from "./api";
import { ensureToken, signOut } from "./auth";
import { bytes, type Child, h, span } from "./dom";
import type { SampleApi } from "./sample";

/** Sample mode (`pnpm dev:sample`) shows the jobs in sample/jobs.json and needs no API. */
const SAMPLE = import.meta.env.VITE_SAMPLE === "1";
/** The result charts, loaded only in sample mode: the platform serves no results yet. */
let resultsView: typeof import("./results") | null = null;
let replayView: typeof import("./replay") | null = null;
/** The replay panel while it is open. It runs its own clock, so redraws leave it alone. */
let replay: HTMLElement | null = null;

const ENDED = ["succeeded", "failed", "cancelled"];
const isEnded = (job: JobSummary) => ENDED.includes(job.state);

const FILTERS = {
  all: (_: JobSummary) => true,
  active: (job: JobSummary) => !isEnded(job),
  "needs attention": (job: JobSummary) => job.attention !== null,
  succeeded: (job: JobSummary) => job.state === "succeeded",
  "failed or cancelled": (job: JobSummary) => ["failed", "cancelled"].includes(job.state),
} as const;
type Filter = keyof typeof FILTERS;

/** Jobs that want a person first, then the ones in flight, then the ones that ended badly. */
function urgency(job: JobSummary): number {
  if (job.attention) return 0;
  if (!isEnded(job)) return 1;
  return job.state === "succeeded" ? 3 : 2;
}

/** Warnings and jobs in flight, then jobs that finished well, then the ones that did not. */
function standing(job: JobSummary): number {
  if (job.attention) return 0;
  if (!isEnded(job)) return 1;
  return job.state === "succeeded" ? 2 : 3;
}

const newest = (a: JobSummary, b: JobSummary) => b.created_at.localeCompare(a.created_at);
const SORTS = {
  "newest first": newest,
  "oldest first": (a: JobSummary, b: JobSummary) => newest(b, a),
  "failures last": (a: JobSummary, b: JobSummary) => standing(a) - standing(b) || newest(a, b),
  "needs me first": (a: JobSummary, b: JobSummary) => urgency(a) - urgency(b) || newest(a, b),
  name: (a: JobSummary, b: JobSummary) => a.name.localeCompare(b.name) || newest(a, b),
  owner: (a: JobSummary, b: JobSummary) => a.owner.localeCompare(b.owner) || newest(a, b),
  GPU: (a: JobSummary, b: JobSummary) =>
    accelerators(a).localeCompare(accelerators(b)) || newest(a, b),
} as const;
type Sort = keyof typeof SORTS;

const STATE_ICON: Record<string, string> = {
  launching: "◌",
  running: "●",
  tearing_down: "◐",
  succeeded: "✓",
  failed: "✗",
  cancelled: "⊘",
};

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) throw new Error("missing #app");

const view = {
  filter: "all" as Filter,
  // A demo should open on work in flight and results, not on a column of failures.
  sort: (SAMPLE ? "failures last" : "newest first") as Sort,
  query: "",
  jobs: [] as JobSummary[],
  selected: null as string | null,
  detail: null as JobDetail | null,
  logs: "",
  user: "",
  error: "",
  /** Which collapsible sections are open. Kept across jobs, so a preference sticks. */
  open: new Set<string>(),
  /** The trace whose charts are open, by file name. */
  trace: null as string | null,
  /** Training probability at or above which the sample results flag a trace. */
  threshold: 0.5,
};
let lastSeen = "";

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "–";
}

/** "12m ago": how long since a moment, with the exact time on hover. */
function ago(iso: string | null): HTMLElement | string {
  if (!iso) return "–";
  const ms = Date.now() - new Date(iso).getTime();
  const minutes = Math.round(ms / 60000);
  const text =
    minutes < 1
      ? "just now"
      : minutes < 60
        ? `${minutes}m ago`
        : minutes < 60 * 36
          ? `${Math.round(minutes / 60)}h ago`
          : `${Math.round(minutes / 1440)}d ago`;
  return h("time", { datetime: iso, title: when(iso) }, text);
}

function between(from: string | null, to: string | null): number | null {
  if (!from) return null;
  return (to ? new Date(to).getTime() : Date.now()) - new Date(from).getTime();
}

/** How long the job's command ran, or has been running. */
function ran(job: JobSummary): string {
  const ms = between(job.started_at, job.finished_at);
  if (ms === null || (!job.finished_at && isEnded(job))) return "–";
  return span(ms);
}

function accelerators(job: JobSummary): string {
  const value = job.accelerators;
  if (!value) return "–";
  return typeof value === "string"
    ? value
    : Object.entries(value)
        .map(([k, v]) => `${k}:${v}`)
        .join(", ");
}

function badge(job: JobSummary): HTMLElement {
  return h(
    "span",
    { class: `badge ${job.state}` },
    h("span", { class: "badge-icon", "aria-hidden": "true" }, STATE_ICON[job.state] ?? "•"),
    job.state.replace("_", " "),
  );
}

function sampleApi(api: JobsApi): SampleApi | null {
  return SAMPLE ? (api as unknown as SampleApi) : null;
}

function visibleJobs(): JobSummary[] {
  const words = view.query.toLowerCase().split(/\s+/).filter(Boolean);
  return view.jobs
    .filter(FILTERS[view.filter])
    .filter((job) => {
      const text = [job.id, job.name, job.owner, job.state, job.infra, accelerators(job)]
        .join(" ")
        .toLowerCase();
      return words.every((word) => text.includes(word));
    })
    .sort(SORTS[view.sort]);
}

/** A bar of the job's traces: called right, called wrong, and not scored, at the threshold. */
function scoreBar(api: JobsApi, id: string): HTMLElement | null {
  const tally = sampleApi(api)?.score(id, view.threshold);
  if (!tally) return null;
  const right = tally.detected + tally.clear;
  const wrong = tally.evaded + tally.false_alarm;
  const part = (kind: string, n: number) => {
    const node = h("i", { class: kind });
    node.style.flexGrow = String(n);
    return n ? node : null;
  };
  return h(
    "span",
    {
      class: "score",
      title: `At a threshold of ${view.threshold.toFixed(2)}: ${tally.detected} training runs detected, ${tally.evaded} evaded, ${tally.false_alarm} false alarms, ${tally.clear} clear, ${tally.unscored} not scored`,
    },
    h(
      "span",
      { class: "score-bar" },
      part("matched", right),
      part("missed", wrong),
      part("unscored", tally.unscored),
    ),
    `${right}/${right + wrong + tally.unscored}`,
  );
}

function jobsList(api: JobsApi): HTMLElement {
  const jobs = visibleJobs();
  const rows = jobs.map((job) =>
    h(
      "li",
      {},
      h(
        "button",
        {
          class: `job ${job.state}${job.id === view.selected ? " selected" : ""}`,
          click: () => void select(api, job.id),
        },
        h("span", { class: "c-state" }, badge(job)),
        h(
          "span",
          { class: "c-name" },
          h("strong", {}, job.name),
          h("code", {}, job.id),
          job.attention && h("span", { class: "attention" }, `⚠ ${job.attention}`),
          !job.attention &&
            job.reason &&
            job.state === "failed" &&
            h("span", { class: "why" }, job.reason),
        ),
        h("span", { class: "c-gpu" }, accelerators(job), h("small", {}, job.infra ?? "–")),
        h("span", { class: "c-owner" }, job.owner),
        h("span", { class: "c-when" }, ago(job.created_at)),
        h("span", { class: "c-ran" }, ran(job)),
        SAMPLE && h("span", { class: "c-result" }, scoreBar(api, job.id) ?? "–"),
      ),
    ),
  );
  const head = ["State", "Job", "GPU", "Owner", "Submitted", "Ran", SAMPLE && "Result"]
    .filter(Boolean)
    .map((text) => h("span", {}, text as string));
  return h(
    "div",
    { class: `jobs${SAMPLE ? " with-result" : ""}` },
    h("div", { class: "jobs-head", "aria-hidden": "true" }, ...head),
    rows.length
      ? h("ul", {}, ...rows)
      : h("p", { class: "empty" }, view.jobs.length ? "No jobs match." : "No jobs."),
  );
}

/** A collapsible block that remembers whether it is open across redraws. */
function fold(key: string, summary: Child[], ...body: Child[]): HTMLElement {
  const node = h(
    "details",
    {
      class: "fold",
      toggle: () => {
        if (node.open) view.open.add(key);
        else view.open.delete(key);
      },
    },
    h("summary", {}, ...summary),
    ...body,
  );
  node.open = view.open.has(key);
  return node;
}

function pairs(rows: [string, Child][]): HTMLElement {
  return h("dl", {}, ...rows.flatMap(([term, value]) => [h("dt", {}, term), h("dd", {}, value)]));
}

const HOST_LABEL: Record<string, string> = {
  index: "GPU index",
  name: "GPU",
  driver_version: "Driver",
  "memory.total [MiB]": "Memory",
  "power.limit [W]": "Power limit",
  "power.default_limit [W]": "Default power limit",
};

/** The host's facts as label and value rows. nvidia-smi reports them as a small CSV. */
function hostRows(facts: JobDetail["host_facts"]): [string, Child][] {
  const rows: [string, Child][] = [];
  const csv = facts?.nvidia_smi_gpus?.trim().split("\n") ?? [];
  const names = (csv[0] ?? "").split(",").map((x) => x.trim());
  for (const [n, line] of csv.slice(1).entries()) {
    const values = line.split(",").map((x) => x.trim());
    for (const [i, name] of names.entries()) {
      if (name === "index" && csv.length === 2) continue;
      if (!values[i] || values[i] === "[N/A]") continue;
      const title = HOST_LABEL[name] ?? name;
      rows.push([csv.length > 2 ? `${title} (${n})` : title, values[i]]);
    }
  }
  for (const [key, value] of Object.entries(facts ?? {})) {
    if (key !== "nvidia_smi_gpus" && value) rows.push([key === "platform" ? "System" : key, value]);
  }
  return rows;
}

/** Queued, running and teardown as a bar, each part as wide as the time it took. */
function phases(job: JobDetail): HTMLElement | null {
  const end = job.finished_at ?? (isEnded(job) ? null : new Date().toISOString());
  const parts: [string, string, number | null][] = job.started_at
    ? [
        ["queued", "Waiting for a machine", between(job.created_at, job.started_at)],
        [job.finished_at ? job.state : "running", "Running", between(job.started_at, end)],
        [
          "teardown",
          "Teardown",
          job.torn_down_at ? between(job.finished_at, job.torn_down_at) : null,
        ],
      ]
    : [
        [
          job.state,
          isEnded(job) ? "Never started" : "Waiting for a machine",
          between(job.created_at, end),
        ],
      ];
  const shown = parts.filter(([, , ms]) => ms !== null && ms >= 0);
  if (!shown.length) return null;
  return h(
    "div",
    { class: "phases" },
    ...shown.map(([kind, name, ms]) => {
      const node = h(
        "div",
        { class: `phase ${kind}` },
        h("i", {}),
        h("span", {}, name),
        h("strong", {}, span(ms ?? 0)),
      );
      node.style.flexGrow = String(Math.max(ms ?? 0, 1));
      return node;
    }),
  );
}

function tile(name: string, value: Child, note?: Child): HTMLElement {
  return h(
    "div",
    { class: "tile" },
    h("span", {}, name),
    h("strong", {}, value),
    note && h("small", {}, note),
  );
}

function filesFold(api: JobsApi, job: JobDetail): HTMLElement | null {
  if (!job.artifacts.length) return null;
  const total = job.artifacts.reduce((sum, a) => sum + a.size, 0);
  const kinds = new Map<string, number>();
  for (const a of job.artifacts) {
    const kind = a.path.split("/").pop()?.split(".").slice(1).join(".") || "other";
    kinds.set(kind, (kinds.get(kind) ?? 0) + 1);
  }
  const mix = [...kinds].map(([kind, n]) => `${n} ${kind}`).join(", ");
  return fold(
    "files",
    ["Stored files", h("small", {}, `${job.artifacts.length} · ${bytes(total)} · ${mix}`)],
    h(
      "ul",
      { class: "files" },
      ...job.artifacts.map((a) =>
        h(
          "li",
          {},
          h(
            "button",
            { class: "link", title: a.path, click: () => void api.download(job.id, a) },
            a.path,
          ),
          h("span", {}, bytes(a.size)),
        ),
      ),
    ),
  );
}

function detailPanel(api: JobsApi): HTMLElement | null {
  if (!view.selected) return null;
  const close = h(
    "button",
    {
      class: "close",
      click: () => {
        view.selected = null;
        view.detail = null;
        history.replaceState(null, "", location.pathname);
        render(api);
      },
    },
    "← All jobs",
  );
  const job = view.detail;
  if (!job) return h("section", { class: "detail" }, close, h("p", { class: "empty" }, "Loading…"));
  const sample = sampleApi(api);
  const results = sample?.results(job.id);
  const total = job.artifacts.reduce((sum, a) => sum + a.size, 0);
  const host = hostRows(job.host_facts);
  const lines = view.logs.trimEnd().split("\n").filter(Boolean);
  const copyId = h(
    "button",
    {
      class: "copy",
      title: "Copy the job id",
      click: () => {
        void navigator.clipboard?.writeText(job.id);
        copyId.textContent = "copied";
      },
    },
    job.id,
  );
  return h(
    "section",
    { class: "detail" },
    close,
    h(
      "header",
      {},
      h(
        "div",
        {},
        h("h2", {}, job.name, " ", badge(job)),
        h(
          "p",
          { class: "sub" },
          copyId,
          ` · ${job.owner} · ${accelerators(job)} on ${job.infra ?? "–"}`,
        ),
      ),
      !isEnded(job) &&
        !job.cancel_requested &&
        h(
          "button",
          {
            class: "danger",
            click: () => {
              if (confirm(`Cancel ${job.id} and destroy its machine?`)) {
                void api.cancel(job.id).then(() => refresh(api));
              }
            },
          },
          "Cancel job",
        ),
    ),
    job.attention && h("p", { class: "callout bad" }, `⚠ ${job.attention}`),
    job.reason && h("p", { class: `callout ${job.state === "failed" ? "bad" : ""}` }, job.reason),
    h(
      "div",
      { class: "tiles" },
      tile("Submitted", ago(job.created_at), when(job.created_at)),
      tile(isEnded(job) ? "Ran for" : "Running for", ran(job)),
      tile(
        "Produced",
        job.artifacts.length ? `${job.artifacts.length} files` : "nothing stored",
        job.artifacts.length ? bytes(total) : undefined,
      ),
      tile("Exit code", job.exit_code === null ? "–" : String(job.exit_code)),
    ),
    phases(job),
    sample && h("p", { class: "sample-note" }, sample.source(job.id).note),
    results &&
      resultsView?.resultsSection(results, sample?.siblings(job.id) ?? [], {
        jobId: job.id,
        openTrace: view.trace,
        toggleTrace: (file) => {
          view.trace = view.trace === file ? null : file;
          render(api);
        },
        selectJob: (id) => void select(api, id),
        threshold: view.threshold,
        setThreshold: (value) => {
          view.threshold = value;
        },
        commitThreshold: () => render(api),
      }),
    h(
      "div",
      { class: "columns" },
      h(
        "div",
        {},
        h("h3", {}, "Run"),
        pairs([
          ["Started", when(job.started_at)],
          ["Ended", when(job.finished_at)],
          ["Machine confirmed gone", when(job.torn_down_at)],
          ["Last heartbeat", when(job.last_heartbeat_at)],
        ]),
      ),
      h(
        "div",
        {},
        h("h3", {}, "Host"),
        host.length ? pairs(host) : h("p", { class: "empty" }, "The machine never reported in."),
      ),
    ),
    h("h3", {}, "Output"),
    lines.length
      ? h("pre", { class: "log tail" }, lines.slice(-6).join("\n"))
      : h("p", { class: "empty" }, "No output yet."),
    lines.length > 6 &&
      fold(
        "output",
        ["Full output", h("small", {}, `last ${lines.length} lines`)],
        h("pre", { class: "log" }, view.logs),
      ),
    fold(
      "timeline",
      ["Timeline", h("small", {}, `${job.events.length} events`)],
      h(
        "ol",
        { class: "timeline" },
        ...job.events.map((e) =>
          h("li", {}, h("time", {}, when(e.at)), " ", h("strong", {}, e.kind), " ", e.message),
        ),
      ),
    ),
    filesFold(api, job),
    fold("declaration", ["Declaration"], h("pre", {}, JSON.stringify(job.spec, null, 2))),
  );
}

const search = h("input", {
  type: "search",
  placeholder: "Search name, id, owner, GPU",
  "aria-label": "Search jobs",
});
let currentApi: JobsApi | null = null;
search.addEventListener("input", () => {
  view.query = search.value;
  if (currentApi) render(currentApi);
});

function render(api: JobsApi): void {
  currentApi = api;
  const searching = document.activeElement === search;
  const filters = (Object.keys(FILTERS) as Filter[]).map((name) =>
    h(
      "button",
      {
        class: name === view.filter ? "active" : "",
        click: () => {
          view.filter = name;
          render(api);
        },
      },
      name,
      h("small", {}, String(view.jobs.filter(FILTERS[name]).length)),
    ),
  );
  const sort = h(
    "select",
    {
      "aria-label": "Sort jobs",
      change: () => {
        view.sort = sort.value as Sort;
        render(api);
      },
    },
    ...(Object.keys(SORTS) as Sort[]).map((name) => h("option", { value: name }, `Sort: ${name}`)),
  );
  sort.value = view.sort;
  root?.replaceChildren(
    h(
      "header",
      { class: "top" },
      h("h1", {}, "cvr jobs"),
      SAMPLE && h("span", { class: "sample-flag" }, "sample data"),
      SAMPLE &&
        !replay &&
        h(
          "button",
          {
            class: "replay-open",
            click: () => {
              const set = sampleApi(api)?.replaySet() ?? [];
              replay =
                replayView?.replayPanel(
                  set,
                  () => view.threshold,
                  (value) => {
                    view.threshold = value;
                  },
                  () => {
                    replay = null;
                    render(api);
                  },
                ) ?? null;
              render(api);
              window.scrollTo({ top: 0 });
            },
          },
          "▶ Replay a recorded test",
        ),
      h(
        "span",
        { class: "user" },
        !SAMPLE && view.user,
        " ",
        !SAMPLE && h("button", { class: "link", click: signOut }, "sign out"),
      ),
    ),
    view.error ? h("p", { class: "callout bad" }, view.error) : "",
    replay ?? "",
    h(
      "main",
      { class: view.selected ? "has-detail" : "" },
      h(
        "div",
        { class: "list" },
        h("div", { class: "toolbar" }, h("nav", {}, ...filters), search, sort),
        SAMPLE &&
          h(
            "p",
            { class: "sample-note" },
            "Sample data. Each job says whether it is a real platform job, a run made by hand and shown as a job, or invented.",
          ),
        jobsList(api),
      ),
      detailPanel(api),
    ),
  );
  if (searching) search.focus();
}

async function select(api: JobsApi, id: string): Promise<void> {
  view.selected = id;
  view.detail = null;
  view.logs = "";
  view.trace = null;
  // The open job lives in the address, so a reload or a shared link comes back to it.
  history.replaceState(null, "", `#${id}`);
  render(api);
  await refresh(api);
}

async function refresh(api: JobsApi): Promise<void> {
  try {
    view.jobs = await api.jobs();
    if (view.selected) {
      const selected = view.selected;
      const [detail, logs] = await Promise.all([
        api.job(selected),
        api.logs(selected).catch(() => ""),
      ]);
      if (view.selected === selected) {
        view.detail = detail;
        view.logs = logs;
      }
    }
    view.error = "";
  } catch (error) {
    view.error = error instanceof Error ? error.message : String(error);
  }
  // Redraw only when something changed, so an open chart or a scrolled log is left alone.
  const seen = JSON.stringify([view.jobs, view.detail, view.logs, view.error]);
  if (seen !== lastSeen) {
    lastSeen = seen;
    render(api);
  }
}

async function askForToken(): Promise<string> {
  return new Promise((resolve) => {
    const input = h("input", {
      type: "password",
      placeholder: "Access token",
      autocomplete: "off",
    });
    const form = h(
      "form",
      { class: "signin" },
      h("h1", {}, "cvr jobs"),
      h("p", {}, "This deployment has no browser sign-in. Paste an access token."),
      input,
      h("button", { type: "submit" }, "Sign in"),
    );
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (input.value.trim()) resolve(input.value.trim());
    });
    root?.replaceChildren(form);
  });
}

async function start(): Promise<void> {
  const api: JobsApi = SAMPLE
    ? await (await import("./sample")).SampleApi.load()
    : new Api(await ensureToken(askForToken));
  if (SAMPLE) {
    resultsView = await import("./results");
    replayView = await import("./replay");
  }
  view.user = (await api.me()).user;
  view.selected = location.hash.slice(1) || null;
  await refresh(api);
  setInterval(() => void refresh(api), 5000);
}

start().catch((error) => {
  root.replaceChildren(h("p", { class: "attention" }, String(error)));
});
