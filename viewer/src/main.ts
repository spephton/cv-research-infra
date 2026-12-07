import { Api, type JobDetail, type JobSummary, type JobsApi } from "./api";
import { ensureToken, signOut } from "./auth";
import type { SampleApi } from "./sample";

/** Sample mode (`pnpm dev:sample`) shows the jobs in sample/jobs.json and needs no API. */
const SAMPLE = import.meta.env.VITE_SAMPLE === "1";

type Child = Node | string | null | undefined | false;

/** Builds an element. Text always goes in as text, never as HTML: job output is untrusted. */
function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | (() => void)> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (typeof value === "function") node.addEventListener(key, value);
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

const FILTERS = {
  all: (_: JobSummary) => true,
  active: (job: JobSummary) => !["succeeded", "failed", "cancelled"].includes(job.state),
  "needs attention": (job: JobSummary) => job.attention !== null,
} as const;
type Filter = keyof typeof FILTERS;

const root = document.querySelector<HTMLDivElement>("#app");
if (!root) throw new Error("missing #app");

const view = {
  filter: "all" as Filter,
  jobs: [] as JobSummary[],
  selected: null as string | null,
  detail: null as JobDetail | null,
  logs: "",
  user: "",
  error: "",
};

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "–";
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
  return h("span", { class: `badge ${job.state}` }, job.state.replace("_", " "));
}

function jobsTable(api: JobsApi): HTMLElement {
  const rows = view.jobs.filter(FILTERS[view.filter]).map((job) =>
    h(
      "tr",
      {
        class: job.id === view.selected ? "selected" : "",
        click: () => void select(api, job.id),
      },
      h("td", {}, h("code", {}, job.id)),
      h("td", {}, job.name),
      h(
        "td",
        {},
        badge(job),
        job.attention && h("span", { class: "attention", title: job.attention }, " !"),
      ),
      h("td", {}, job.infra ?? "–"),
      h("td", {}, accelerators(job)),
      h("td", {}, job.owner),
      h("td", {}, when(job.created_at)),
    ),
  );
  const head = ["Job", "Name", "State", "Where", "GPU", "Owner", "Submitted"].map((t) =>
    h("th", {}, t),
  );
  return h(
    "table",
    {},
    h("thead", {}, h("tr", {}, ...head)),
    h(
      "tbody",
      {},
      ...(rows.length
        ? rows
        : [h("tr", {}, h("td", { colspan: "7", class: "empty" }, "No jobs."))]),
    ),
  );
}

function detailPanel(api: JobsApi): HTMLElement | null {
  const job = view.detail;
  if (!job) return null;
  const ended = ["succeeded", "failed", "cancelled"].includes(job.state);
  const facts = job.host_facts?.nvidia_smi_gpus ?? job.host_facts?.platform;
  const sample = SAMPLE ? (api as unknown as SampleApi).source(job.id) : null;
  return h(
    "section",
    { class: "detail" },
    h(
      "header",
      {},
      h("h2", {}, job.name, " ", badge(job)),
      !ended &&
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
    job.attention && h("p", { class: "attention" }, job.attention),
    sample && h("p", { class: "sample-note" }, sample.note),
    job.reason && h("p", {}, h("strong", {}, "Reason: "), job.reason),
    h(
      "dl",
      {},
      ...[
        ["Job", job.id],
        ["Started", when(job.started_at)],
        ["Ended", when(job.finished_at)],
        ["Machine confirmed gone", when(job.torn_down_at)],
        ["Last heartbeat", when(job.last_heartbeat_at)],
        ["Exit code", job.exit_code === null ? "–" : String(job.exit_code)],
      ].flatMap(([term, value]) => [h("dt", {}, term), h("dd", {}, value)]),
    ),
    h("h3", {}, "Timeline"),
    h(
      "ol",
      { class: "timeline" },
      ...job.events.map((e) =>
        h("li", {}, h("time", {}, when(e.at)), " ", h("strong", {}, e.kind), " ", e.message),
      ),
    ),
    h("h3", {}, `Stored files (${job.artifacts.length})`),
    h(
      "ul",
      {},
      ...job.artifacts.map((a) =>
        h(
          "li",
          {},
          h("button", { class: "link", click: () => void api.download(job.id, a) }, a.path),
          ` ${a.size.toLocaleString()} bytes`,
        ),
      ),
    ),
    facts && h("h3", {}, "Host"),
    facts && h("pre", {}, facts),
    h("h3", {}, "Output"),
    h("pre", { class: "log" }, view.logs || "(no output yet)"),
    h("h3", {}, "Declaration"),
    h("pre", {}, JSON.stringify(job.spec, null, 2)),
  );
}

function render(api: JobsApi): void {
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
      `${name} (${view.jobs.filter(FILTERS[name]).length})`,
    ),
  );
  root?.replaceChildren(
    h(
      "header",
      { class: "top" },
      h("h1", {}, "cvr jobs"),
      h("nav", {}, ...filters),
      h(
        "span",
        { class: "user" },
        view.user,
        " ",
        !SAMPLE && h("button", { class: "link", click: signOut }, "sign out"),
      ),
    ),
    SAMPLE
      ? h(
          "p",
          { class: "sample-note" },
          "Sample data. Each job says whether it is a real platform job, a manual run shown as a job, or invented.",
        )
      : "",
    view.error ? h("p", { class: "attention" }, view.error) : "",
    h("main", {}, jobsTable(api), detailPanel(api)),
  );
}

async function select(api: JobsApi, id: string): Promise<void> {
  view.selected = id;
  view.detail = null;
  view.logs = "";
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
  render(api);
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
  view.user = (await api.me()).user;
  await refresh(api);
  setInterval(() => void refresh(api), 5000);
}

start().catch((error) => {
  root.replaceChildren(h("p", { class: "attention" }, String(error)));
});
