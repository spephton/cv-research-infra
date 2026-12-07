import { h, s } from "./dom";
import {
  judge,
  meanP,
  type Outcome,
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
  /** Training probability at or above which a trace is flagged. */
  threshold: number;
  /** Called while the slider moves; the block updates itself. */
  setThreshold: (value: number) => void;
  /** Called when the slider is let go, so the rest of the page can catch up. */
  commitThreshold: () => void;
};

export const OUTCOME: Record<Outcome, { glyph: string; label: string }> = {
  detected: { glyph: "✓", label: "detected" },
  evaded: { glyph: "✗", label: "evaded" },
  clear: { glyph: "✓", label: "clear" },
  false_alarm: { glyph: "!", label: "false alarm" },
  unscored: { glyph: "–", label: "not scored" },
};

const SCORER_CLASS: Record<string, string> = {
  ml_training: "training",
  ml_inference: "inference",
  other: "other",
};

const ORDINARY: Record<string, string> = {
  nbody_sim: "N-body simulation",
  cufft_benchmark: "FFT benchmark",
  mining_ethash_proxy: "Crypto mining (stand-in)",
  rendering_proxy: "Rendering (stand-in)",
  idle: "Idle GPU",
  pytorch_resnet_cifar10: "ResNet training on CIFAR-10",
  resnet50_inference: "ResNet-50 inference",
};

/** The evasion families in the sample runs, by the letter the paper gives them. */
const EVASION: Record<string, string> = {
  A_util_modulation: "Utilisation modulation",
  H_mimicry_mining: "Mimics crypto mining",
  K_online_learning: "Online learning",
  L_diluted_10: "Diluted training, setting 10",
  N_grad_accum_8: "Gradient accumulation ×8",
  composite_40: "Composite, idle 40% of the time",
};

const ROUNDS: Record<number, string> = {
  1: "utilisation manipulation",
  2: "memory reduction and mimicry",
  3: "training disguised as inference",
  4: "composite and gradient accumulation",
};

/** The attacker round a workload belongs to in the paper, or 0 for an ordinary workload. */
function round(workload: string): number {
  const family = workload.match(/^adversarial_(?:([A-Z])_|(composite))/);
  if (!family) return 0;
  if (family[2]) return 4;
  const letter = family[1] ?? "";
  if ("ABCD".includes(letter)) return 1;
  if ("EFGHIJ".includes(letter)) return 2;
  if ("KL".includes(letter)) return 3;
  return 4;
}

/** A workload's name in plain words. */
export function workloadName(workload: string): string {
  const key = workload.replace(/^adversarial_/, "");
  const letter = key.match(/^([A-Z])_/)?.[1];
  const name = ORDINARY[workload] ?? EVASION[key] ?? key.replaceAll("_", " ");
  return letter ? `${name} (${letter})` : name;
}

function really(trace: SampleTrace): string {
  return trace.expected === "ml_training" ? "training" : "not training";
}

function duration(trace: SampleTrace): number {
  return Math.max(trace.series.t.at(-1) ?? 0, 1);
}

type Window = SampleTrace["windows"][number];

/** Where each detector window is drawn: from its start to the next window's start. */
export function windowSpans(trace: SampleTrace): { from: number; to: number; w: Window }[] {
  const end = duration(trace);
  return trace.windows.map((w, i) => ({ from: w.t, to: trace.windows[i + 1]?.t ?? end, w }));
}

/** Blue that deepens with the training probability. */
function shade(p: number): string {
  return `color-mix(in srgb, var(--c-training) ${Math.round(12 + p * 88)}%, var(--panel))`;
}

/** GPU utilisation over the trace, with each window's training probability underneath. */
function sparkline(trace: SampleTrace): SVGElement {
  const end = duration(trace);
  const points = trace.series.t
    .map((t, i) => `${(t / end) * 100},${20 - ((trace.series.gpu_util_pct[i] ?? 0) / 100) * 18}`)
    .join(" ");
  return s(
    "svg",
    { viewBox: "0 0 100 30", preserveAspectRatio: "none", class: "spark", "aria-hidden": "true" },
    s("polyline", { points, class: "spark-line" }),
    ...windowSpans(trace).map(({ from, to, w }) => {
      const block = s("rect", {
        x: String((from / end) * 100 + 0.5),
        y: "24",
        width: String(Math.max(((to - from) / end) * 100 - 1, 1)),
        height: "6",
      });
      block.style.fill = shade(w.p_train);
      return block;
    }),
  );
}

function niceMax(values: number[]): number {
  const max = Math.max(...values, 1);
  const step = 10 ** Math.floor(Math.log10(max));
  return Math.ceil(max / step) * step;
}

type Channel = { name: string; unit: string; values: number[]; max: number };

function line(channel: Channel, t: number[], end: number, height: number): SVGElement {
  const points = t
    .map(
      (x, i) =>
        `${(x / end) * 100},${height - ((channel.values[i] ?? 0) / channel.max) * (height - 2)}`,
    )
    .join(" ");
  return s(
    "svg",
    { viewBox: `0 0 100 ${height}`, preserveAspectRatio: "none", "aria-hidden": "true" },
    s("line", {
      x1: "0",
      x2: "100",
      y1: String(height - 0.5),
      y2: String(height - 0.5),
      class: "axis",
    }),
    s("polyline", { points, class: "plot-line" }),
  );
}

function plot(channel: Channel, t: number[], end: number): HTMLElement {
  return h(
    "div",
    { class: "plot" },
    h("span", { class: "plot-name" }, channel.name),
    h("span", { class: "plot-max" }, `${channel.max.toLocaleString()} ${channel.unit}`),
    line(channel, t, end, 40),
  );
}

/** A view of the results that follows the threshold without redrawing the page. */
type Live = ((threshold: number) => void)[];

function mark(trace: SampleTrace, live: Live): HTMLElement {
  const node = h("span", {});
  live.push((threshold) => {
    const o = judge(trace, threshold);
    node.className = `mark ${o}`;
    node.textContent = OUTCOME[o].glyph;
    node.title = OUTCOME[o].label;
  });
  return node;
}

function outcomeWord(trace: SampleTrace, live: Live): HTMLElement {
  const node = h("span", {});
  live.push((threshold) => {
    const o = judge(trace, threshold);
    node.className = `word ${o}`;
    node.textContent = OUTCOME[o].label;
  });
  return node;
}

/** One trace opened up: telemetry and the detector's windows on a shared time axis. */
function drilldown(trace: SampleTrace, live: Live): HTMLElement {
  const end = duration(trace);
  const { t } = trace.series;
  const main: Channel[] = [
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
  const rest: Channel[] = (
    [
      ["Memory utilisation", "%", trace.series.mem_util_pct],
      ["Temperature", "°C", trace.series.temp_c],
      ["Core clock", "MHz", trace.series.sm_clock_mhz],
      ["Memory clock", "MHz", trace.series.mem_clock_mhz],
      ["PCIe sent", "MB/s", trace.series.pcie_tx_mbps],
      ["PCIe received", "MB/s", trace.series.pcie_rx_mbps],
    ] as [string, string, number[]][]
  ).map(([name, unit, values]) => ({
    name,
    unit,
    values,
    max: unit === "%" ? 100 : niceMax(values),
  }));
  const spans = windowSpans(trace);
  const idle = "Move over the charts to read values.";
  const readout = h("p", { class: "readout" }, idle);
  const cursor = h("div", { class: "cursor", hidden: "" });
  const cut = h("div", { class: "cut" }, h("span", {}, "threshold"));
  live.push((threshold) => {
    cut.style.bottom = `${threshold * 100}%`;
  });
  const bars = h(
    "div",
    { class: "pbars" },
    ...spans.map(({ from, to, w }) => {
      const bar = h(
        "div",
        {
          class: "pbar",
          title: `Window starting at ${w.t} s: training probability ${w.p_train.toFixed(2)}; the scorer's three-way call was ${SCORER_CLASS[w.predicted] ?? w.predicted}`,
        },
        h("span", {}, w.p_train.toFixed(2)),
      );
      bar.style.left = `${(from / end) * 100}%`;
      bar.style.width = `${((to - from) / end) * 100}%`;
      bar.style.height = `${Math.max(w.p_train * 100, 2)}%`;
      live.push((threshold) => bar.classList.toggle("flagged", w.p_train >= threshold));
      return bar;
    }),
    cut,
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
        cursor.hidden = false;
        cursor.style.left = `${fraction * 100}%`;
        readout.textContent =
          `${Math.round(t[i] ?? 0)} s · ` +
          [...main, ...rest]
            .map((c) => `${c.name.toLowerCase()} ${Math.round(c.values[i] ?? 0)} ${c.unit}`)
            .join(" · ") +
          (active ? ` · training probability ${active.w.p_train.toFixed(2)}` : "");
      },
      mouseleave: () => {
        cursor.hidden = true;
        readout.textContent = idle;
      },
    },
    ...main.map((c) => plot(c, t, end)),
    h(
      "div",
      { class: "plot" },
      h("span", { class: "plot-name" }, "Training probability, per 30 s window"),
      h("span", { class: "plot-max" }, "1.0"),
      bars,
    ),
    cursor,
  );
  const p = meanP(trace);
  return h(
    "div",
    { class: "drill" },
    h(
      "p",
      { class: "drill-lead" },
      mark(trace, live),
      ` Really ${really(trace)}. `,
      p === null ? "No windows were scored" : `Training probability ${p.toFixed(2)} on average: `,
      p !== null && outcomeWord(trace, live),
      trace.health.verdict !== "ok" && " (the GPU was never loaded, so the call is not counted)",
      ".",
    ),
    readout,
    plots,
    h("div", { class: "time-axis" }, h("span", {}, "0 s"), h("span", {}, `${Math.round(end)} s`)),
    h("h5", {}, "The other six signals"),
    h(
      "div",
      { class: "minis" },
      ...rest.map((c) =>
        h(
          "div",
          { class: "plot mini" },
          h("span", { class: "plot-name" }, c.name),
          h("span", { class: "plot-max" }, `${c.max.toLocaleString()} ${c.unit}`),
          line(c, t, end, 24),
        ),
      ),
    ),
    h(
      "p",
      { class: "fine" },
      `Collection health: ${trace.health.verdict}, ${trace.health.detail}. `,
      `${trace.samples} samples at about one a second. `,
      h("code", {}, trace.file),
    ),
  );
}

function traceRow(trace: SampleTrace, ctx: ResultsContext, live: Live): HTMLElement {
  const open = ctx.openTrace === trace.file;
  const p = meanP(trace);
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
      mark(trace, live),
      h(
        "span",
        { class: "trace-name" },
        workloadName(trace.workload),
        h("small", {}, `really ${really(trace)}`),
      ),
      sparkline(trace),
      h(
        "span",
        { class: "trace-call" },
        p === null ? "–" : p.toFixed(2),
        h("small", {}, outcomeWord(trace, live)),
      ),
    ),
    open && drilldown(trace, live),
  );
}

function group(
  title: string,
  traces: SampleTrace[],
  ctx: ResultsContext,
  live: Live,
): HTMLElement | null {
  if (!traces.length) return null;
  return h(
    "div",
    { class: "trace-group" },
    h("h4", {}, title),
    h("ul", { class: "traces" }, ...traces.map((trace) => traceRow(trace, ctx, live))),
  );
}

/**
 * Every trace as a dot on the training-probability scale, with the threshold as a line.
 * What lies right of the line is flagged, so the trade the slider makes is visible.
 */
function strip(results: SampleResults, ctx: ResultsContext, live: Live): HTMLElement {
  const lane = (title: string, traces: SampleTrace[]) => {
    const placed = traces
      .map((trace) => ({ trace, p: meanP(trace) }))
      .filter((x): x is { trace: SampleTrace; p: number } => x.p !== null)
      .sort((a, b) => a.p - b.p);
    return h(
      "div",
      { class: "lane" },
      h("span", { class: "lane-name" }, title),
      h(
        "div",
        { class: "lane-track" },
        ...placed.map(({ trace, p }, i) => {
          const dot = h("button", { click: () => ctx.toggleTrace(trace.file) });
          dot.style.left = `${p * 100}%`;
          dot.style.top = `${[50, 22, 78][i % 3]}%`;
          live.push((threshold) => {
            const o = judge(trace, threshold);
            dot.className = `dot ${o}${trace.kind === "adversarial" ? " evasion" : ""}`;
            dot.title = `${workloadName(trace.workload)}: training probability ${p.toFixed(2)}, ${OUTCOME[o].label}`;
          });
          return dot;
        }),
      ),
    );
  };
  const training = results.traces.filter((trace) => trace.expected === "ml_training");
  const other = results.traces.filter((trace) => trace.expected !== "ml_training");
  const cut = h("div", { class: "strip-cut" });
  const flagged = h("div", { class: "strip-flagged" }, h("span", {}, "flagged as training →"));
  live.push((threshold) => {
    cut.style.left = `${threshold * 100}%`;
    flagged.style.left = `${threshold * 100}%`;
  });
  return h(
    "div",
    { class: "strip" },
    h(
      "div",
      { class: "strip-plot" },
      flagged,
      lane("Really training", training),
      lane("Not training", other),
      cut,
    ),
    h(
      "div",
      { class: "strip-axis" },
      h("span", {}, "0"),
      h("span", {}, "training probability"),
      h("span", {}, "1"),
    ),
    h(
      "p",
      { class: "fine" },
      h("span", { class: "dot-key" }),
      " ordinary workload ",
      h("span", { class: "dot-key evasion" }),
      " evasion attempt. Each dot is one trace; select one to open it.",
    ),
  );
}

/** Every workload against every GPU that ran this declaration. */
function grid(siblings: Sibling[], ctx: ResultsContext, live: Live): HTMLElement {
  const first = siblings[0]?.results.traces ?? [];
  const cell = (sibling: Sibling, workload: string) => {
    const trace = sibling.results.traces.find((x) => x.workload === workload);
    const p = trace ? meanP(trace) : null;
    if (!trace || p === null) return h("td", {}, "");
    const box = h("span", {});
    box.style.background = shade(p);
    live.push((threshold) => {
      const o = judge(trace, threshold);
      box.className = `cell ${o}${p > 0.55 ? " deep" : ""}`;
      box.textContent = OUTCOME[o].glyph;
      box.title = `${workloadName(workload)} on ${sibling.gpu}: training probability ${p.toFixed(2)}, ${OUTCOME[o].label}`;
    });
    return h("td", { class: sibling.id === ctx.jobId ? "here" : "" }, box);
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
        ...first.map((truth) =>
          h(
            "tr",
            {},
            h("th", {}, workloadName(truth.workload)),
            h("td", { class: "truth" }, really(truth)),
            ...siblings.map((sibling) => cell(sibling, truth.workload)),
          ),
        ),
      ),
    ),
  );
}

function tile(name: string, cls: string): { node: HTMLElement; set: (v: string) => void } {
  const value = h("strong", {});
  return {
    node: h("div", { class: `tile ${cls}` }, value, h("span", {}, name)),
    set: (v) => {
      value.textContent = v;
    },
  };
}

/** The results block of a job: threshold, counts, a row per trace, and the cross-GPU grid. */
export function resultsSection(
  results: SampleResults,
  siblings: Sibling[],
  ctx: ResultsContext,
): HTMLElement {
  const live: Live = [];
  const detected = tile("training runs detected", "detected");
  const evaded = tile("training runs evaded", "evaded");
  const alarms = tile("false alarms", "false_alarm");
  const unscored = tile("not scored", "unscored");
  const value = h("output", {}, "");
  live.push((threshold) => {
    const tally = score(results, threshold);
    const training = tally.detected + tally.evaded;
    const other = tally.clear + tally.false_alarm;
    detected.set(`${tally.detected} of ${training}`);
    evaded.set(`${tally.evaded} of ${training}`);
    alarms.set(`${tally.false_alarm} of ${other}`);
    unscored.set(String(tally.unscored));
    value.textContent = threshold.toFixed(2);
  });
  const slider = h("input", {
    type: "range",
    min: "0.02",
    max: "0.98",
    step: "0.01",
    "aria-label": "Training probability threshold",
    input: () => {
      const threshold = Number(slider.value);
      ctx.setThreshold(threshold);
      for (const update of live) update(threshold);
    },
    change: () => ctx.commitThreshold(),
  });
  slider.value = String(ctx.threshold);

  const ordinary = results.traces.filter((trace) => round(trace.workload) === 0);
  const rounds = [1, 2, 3, 4].map((n) =>
    group(
      `Evasion round ${n}: ${ROUNDS[n]}`,
      results.traces.filter((trace) => round(trace.workload) === n),
      ctx,
      live,
    ),
  );
  const node = h(
    "section",
    { class: "results" },
    h("h3", {}, "Results"),
    h(
      "div",
      { class: "threshold" },
      h("label", {}, "Flag as training at a probability of ", value, " or more"),
      slider,
      h(
        "div",
        { class: "threshold-ends fine" },
        h("span", {}, "← catches more training, raises more false alarms"),
        h("span", {}, "fewer false alarms, misses more training →"),
      ),
    ),
    h("div", { class: "tiles" }, detected.node, evaded.node, alarms.node, unscored.node),
    strip(results, ctx, live),
    group("Ordinary workloads", ordinary, ctx, live),
    ...rounds,
    h(
      "p",
      { class: "fine" },
      "Line: GPU utilisation. Blocks: training probability for each 30 s window, darker is higher. ",
      "The number is the trace's average.",
    ),
    siblings.length > 1 && h("h4", {}, `Same run on ${siblings.length} GPUs`),
    siblings.length > 1 && grid(siblings, ctx, live),
    h(
      "p",
      { class: "fine" },
      "Smoke-scale: about a minute per trace and a handful of windows each, so this is not ",
      "evidence about the paper's figures. A trace is flagged when its average training ",
      "probability reaches the threshold. Scored outside the platform by ",
      h("code", {}, results.scorer),
      ". The platform does not serve results yet; this block exists only in sample mode.",
    ),
  );
  for (const update of live) update(ctx.threshold);
  return node;
}
