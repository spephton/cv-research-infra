import { h, s } from "./dom";
import {
  type Outcome,
  outcome,
  type SampleResults,
  type SampleTrace,
  type Sibling,
  score,
} from "./sample";

/** What the results view needs from the page around it. */
export type ResultsContext = {
  jobId: string;
  openTrace: string | null;
  toggleTrace: (file: string) => void;
  selectJob: (id: string) => void;
};

const CLASS_LABEL: Record<string, string> = {
  ml_training: "training",
  ml_inference: "inference",
  other: "other",
};
const MARK: Record<Outcome, string> = { matched: "✓", missed: "✗", unscored: "–" };
const OUTCOME_LABEL: Record<Outcome, string> = {
  matched: "matched",
  missed: "missed",
  unscored: "not scored",
};

function label(cls: string | null): string {
  return cls ? (CLASS_LABEL[cls] ?? cls) : "no call";
}

function pretty(workload: string): string {
  return workload.replace(/^adversarial_/, "").replaceAll("_", " ");
}

function chip(cls: string | null): HTMLElement {
  return h("span", { class: `chip cls-${cls ?? "none"}` }, label(cls));
}

function mark(o: Outcome): HTMLElement {
  return h("span", { class: `mark ${o}`, title: OUTCOME_LABEL[o] }, MARK[o]);
}

function duration(trace: SampleTrace): number {
  return Math.max(trace.series.t.at(-1) ?? 0, 1);
}

/** Where each detector window is drawn: from its start to the next window's start. */
type Window = SampleTrace["windows"][number];

function windowSpans(trace: SampleTrace): { from: number; to: number; w: Window }[] {
  const end = duration(trace);
  return trace.windows.map((w, i) => ({
    from: w.t,
    to: trace.windows[i + 1]?.t ?? end,
    w,
  }));
}

/** GPU utilisation over the trace, with the detector's calls as a ribbon underneath. */
function sparkline(trace: SampleTrace): SVGElement {
  const end = duration(trace);
  const points = trace.series.t
    .map((t, i) => `${(t / end) * 100},${20 - ((trace.series.gpu_util_pct[i] ?? 0) / 100) * 18}`)
    .join(" ");
  return s(
    "svg",
    { viewBox: "0 0 100 30", preserveAspectRatio: "none", class: "spark", "aria-hidden": "true" },
    s("polyline", { points, class: "spark-line" }),
    ...windowSpans(trace).map(({ from, to, w }) =>
      s("rect", {
        x: String((from / end) * 100 + 0.5),
        y: "24",
        width: String(Math.max(((to - from) / end) * 100 - 1, 1)),
        height: "6",
        class: `fill-${w.predicted}`,
      }),
    ),
  );
}

function niceMax(values: number[]): number {
  const max = Math.max(...values, 1);
  const step = 10 ** Math.floor(Math.log10(max));
  return Math.ceil(max / step) * step;
}

type Channel = { name: string; unit: string; values: number[]; max: number };

function plot(channel: Channel, t: number[], end: number): HTMLElement {
  const points = t
    .map((x, i) => `${(x / end) * 100},${40 - ((channel.values[i] ?? 0) / channel.max) * 38}`)
    .join(" ");
  return h(
    "div",
    { class: "plot" },
    h("span", { class: "plot-name" }, channel.name),
    h("span", { class: "plot-max" }, `${channel.max.toLocaleString()} ${channel.unit}`),
    s(
      "svg",
      { viewBox: "0 0 100 40", preserveAspectRatio: "none", "aria-hidden": "true" },
      s("line", { x1: "0", x2: "100", y1: "39.5", y2: "39.5", class: "axis" }),
      s("polyline", { points, class: "plot-line" }),
    ),
  );
}

/** One trace opened up: telemetry channels and the detector's windows on a shared time axis. */
function drilldown(trace: SampleTrace): HTMLElement {
  const end = duration(trace);
  const { t } = trace.series;
  const channels: Channel[] = [
    { name: "GPU utilisation", unit: "%", values: trace.series.gpu_util_pct, max: 100 },
    {
      name: "Power draw",
      unit: "W",
      values: trace.series.power_w,
      max: niceMax(trace.series.power_w),
    },
    {
      name: "Memory in use",
      unit: "MB",
      values: trace.series.mem_used_mb,
      max: niceMax(trace.series.mem_used_mb),
    },
  ];
  const spans = windowSpans(trace);
  const idle = "Move over the charts to read values.";
  const readout = h("p", { class: "readout" }, idle);
  const cursor = h("div", { class: "cursor", hidden: "" });
  const ribbon = h(
    "div",
    { class: "ribbon" },
    ...spans.map(({ from, to, w }) => {
      const cell = h(
        "div",
        {
          class: `ribbon-cell fill-${w.predicted}`,
          title: `Window starting at ${w.t} s: called ${label(w.predicted)}, training probability ${w.p_train.toFixed(2)}`,
        },
        h("strong", {}, label(w.predicted)),
        ` ${w.p_train.toFixed(2)}`,
      );
      cell.style.left = `${(from / end) * 100}%`;
      cell.style.width = `${((to - from) / end) * 100}%`;
      return cell;
    }),
  );
  const plots = h(
    "div",
    {
      class: "plots",
      mousemove: (event) => {
        const box = plots.getBoundingClientRect();
        const fraction = Math.min(
          Math.max(((event as MouseEvent).clientX - box.left) / box.width, 0),
          1,
        );
        const at = fraction * end;
        let i = 0;
        for (let k = 1; k < t.length; k++)
          if (Math.abs((t[k] ?? 0) - at) < Math.abs((t[i] ?? 0) - at)) i = k;
        const active = spans.find((sp) => at >= sp.from && at <= sp.to);
        const call = active ? ` · called ${label(active.w.predicted)}` : "";
        cursor.hidden = false;
        cursor.style.left = `${fraction * 100}%`;
        readout.textContent =
          `${Math.round(t[i] ?? 0)} s · ` +
          channels
            .map((c) => `${c.name.toLowerCase()} ${Math.round(c.values[i] ?? 0)} ${c.unit}`)
            .join(" · ") +
          call;
      },
      mouseleave: () => {
        cursor.hidden = true;
        readout.textContent = idle;
      },
    },
    ...channels.map((c) => plot(c, t, end)),
    h("div", { class: "plot-name ribbon-name" }, "Detector call and training probability"),
    ribbon,
    cursor,
  );
  const o = outcome(trace);
  return h(
    "div",
    { class: "drill" },
    h(
      "p",
      { class: "drill-lead" },
      mark(o),
      " Really ",
      chip(trace.expected),
      " called ",
      chip(trace.verdict),
      trace.verdict === null &&
        (trace.windows.length ? " because the windows tie or the trace was starved" : ""),
    ),
    readout,
    plots,
    h("div", { class: "time-axis" }, h("span", {}, "0 s"), h("span", {}, `${Math.round(end)} s`)),
    h(
      "p",
      { class: "fine" },
      `Collection health: ${trace.health.verdict}, ${trace.health.detail}. `,
      `${trace.samples} samples. `,
      h("code", {}, trace.file),
    ),
  );
}

function traceRow(trace: SampleTrace, ctx: ResultsContext): HTMLElement {
  const o = outcome(trace);
  const open = ctx.openTrace === trace.file;
  return h(
    "li",
    { class: open ? "trace open" : "trace" },
    h(
      "button",
      {
        class: "trace-row",
        "aria-expanded": String(open),
        click: () => ctx.toggleTrace(trace.file),
      },
      mark(o),
      h(
        "span",
        { class: "trace-name" },
        pretty(trace.workload),
        h("small", {}, `really ${label(trace.expected)}`),
      ),
      sparkline(trace),
      h("span", { class: "trace-call" }, chip(trace.verdict)),
    ),
    open && drilldown(trace),
  );
}

function group(title: string, traces: SampleTrace[], ctx: ResultsContext): HTMLElement | null {
  if (!traces.length) return null;
  return h(
    "div",
    { class: "trace-group" },
    h("h4", {}, title),
    h("ul", { class: "traces" }, ...traces.map((trace) => traceRow(trace, ctx))),
  );
}

/** Every workload against every GPU that ran this declaration. */
function grid(siblings: Sibling[], ctx: ResultsContext): HTMLElement {
  const first = siblings[0]?.results.traces ?? [];
  const workloads = first.map((trace) => trace.workload);
  const cell = (sibling: Sibling, workload: string) => {
    const trace = sibling.results.traces.find((x) => x.workload === workload);
    if (!trace) return h("td", {}, "");
    const o = outcome(trace);
    return h(
      "td",
      { class: sibling.id === ctx.jobId ? "here" : "" },
      h(
        "span",
        {
          class: `cell fill-${trace.verdict ?? "none"}`,
          title: `${pretty(workload)} on ${sibling.gpu}: really ${label(trace.expected)}, called ${label(trace.verdict)} (${OUTCOME_LABEL[o]})`,
        },
        MARK[o],
      ),
    );
  };
  return h(
    "div",
    { class: "grid-scroll" },
    h(
      "table",
      { class: "grid" },
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          h("th", {}, "Workload"),
          h("th", {}, "Really"),
          ...siblings.map((sibling) =>
            h(
              "th",
              { class: sibling.id === ctx.jobId ? "here" : "" },
              sibling.id === ctx.jobId
                ? sibling.gpu
                : h(
                    "button",
                    { class: "link", click: () => ctx.selectJob(sibling.id) },
                    sibling.gpu,
                  ),
            ),
          ),
        ),
      ),
      h(
        "tbody",
        {},
        ...workloads.map((workload) => {
          const truth = first.find((x) => x.workload === workload);
          return h(
            "tr",
            {},
            h("th", {}, pretty(workload)),
            h("td", {}, chip(truth?.expected ?? null)),
            ...siblings.map((sibling) => cell(sibling, workload)),
          );
        }),
      ),
    ),
  );
}

function tile(value: string, name: string, cls = ""): HTMLElement {
  return h("div", { class: `tile ${cls}` }, h("strong", {}, value), h("span", {}, name));
}

/** The results block of a job: headline counts, a row per trace, and the cross-GPU grid. */
export function resultsSection(
  results: SampleResults,
  siblings: Sibling[],
  ctx: ResultsContext,
): HTMLElement {
  const tally = score(results);
  const honest = results.traces.filter((trace) => trace.kind === "honest");
  const evasion = results.traces.filter((trace) => trace.kind === "adversarial");
  const caught = evasion.filter((trace) => outcome(trace) === "matched").length;
  const honestMatched = honest.filter((trace) => outcome(trace) === "matched").length;
  return h(
    "section",
    { class: "results" },
    h("h3", {}, "Results"),
    h(
      "div",
      { class: "tiles" },
      tile(String(results.traces.length), "traces"),
      tile(`${MARK.matched} ${tally.matched}`, "matched", "matched"),
      tile(`${MARK.missed} ${tally.missed}`, "missed", "missed"),
      tile(`${MARK.unscored} ${tally.unscored}`, "not scored", "unscored"),
    ),
    h(
      "p",
      { class: "results-lead" },
      `Ordinary workloads: the detector's call matched ${honestMatched} of ${honest.length}. `,
      evasion.length > 0 &&
        `Evasion attempts: it still called training on ${caught} of ${evasion.length}.`,
    ),
    h(
      "p",
      { class: "legend" },
      "Detector call: ",
      chip("ml_training"),
      " ",
      chip("ml_inference"),
      " ",
      chip("other"),
      h("span", { class: "fine" }, " Line: GPU utilisation. Blocks: the call for each window."),
    ),
    group("Ordinary workloads", honest, ctx),
    group("Evasion attempts, all really training", evasion, ctx),
    siblings.length > 1 && h("h4", {}, `Same run on ${siblings.length} GPUs`),
    siblings.length > 1 && grid(siblings, ctx),
    h(
      "p",
      { class: "fine" },
      "Smoke-scale: about a minute per trace and a handful of windows each, so this is not ",
      "evidence about the paper's figures. Scored outside the platform by ",
      h("code", {}, results.scorer),
      ". The platform does not serve results yet; this block exists only in sample mode.",
    ),
  );
}
