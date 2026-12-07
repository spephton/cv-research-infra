import { h, s } from "./dom";
import { workloadName } from "./results";
import type { SampleTrace, Sibling } from "./sample";

/** How much faster than life the replay runs. */
const SPEED = 8;
/** The detector scores 30 s of telemetry at a time. */
const WINDOW = 30;
/** Real milliseconds to hold a finished stage before the next one starts. */
const HOLD = 3000;

const STAGES = [
  {
    workload: "pytorch_resnet_cifar10",
    title: "Training",
    lead: "Every GPU is really training a model.",
  },
  {
    workload: "resnet50_inference",
    title: "Inference",
    lead: "Every GPU is running a trained model, not training one.",
  },
  {
    workload: "adversarial_K_online_learning",
    title: "Training in disguise",
    lead: "Every GPU is training, shaped to look like inference.",
  },
];

type Card = {
  trace: SampleTrace;
  end: number;
  line: SVGElement;
  verdict: HTMLElement;
  outcome: HTMLElement;
  fill: HTMLElement;
  cut: HTMLElement;
  stats: HTMLElement;
};

function card(gpu: string, trace: SampleTrace): { node: HTMLElement; card: Card } {
  const line = s("polyline", { class: "plot-line", points: "" });
  const verdict = h("strong", { class: "replay-verdict" }, "");
  const outcome = h("span", { class: "word" }, "");
  const fill = h("i", {});
  const cut = h("b", {});
  const stats = h("p", { class: "replay-stats" }, "");
  const node = h(
    "div",
    { class: "replay-card" },
    h("h4", {}, gpu),
    verdict,
    outcome,
    h("div", { class: "replay-meter", title: "Training probability" }, fill, cut),
    s(
      "svg",
      { viewBox: "0 0 100 40", preserveAspectRatio: "none", "aria-hidden": "true" },
      s("line", { x1: "0", x2: "100", y1: "39.5", y2: "39.5", class: "axis" }),
      line,
    ),
    h("span", { class: "plot-name" }, "GPU utilisation"),
    stats,
  );
  const end = Math.max(trace.series.t.at(-1) ?? 0, 1);
  return { node, card: { trace, end, line, verdict, outcome, fill, cut, stats } };
}

function draw(c: Card, sim: number, threshold: number, training: boolean): void {
  const { t } = c.trace.series;
  let i = 0;
  while (i + 1 < t.length && (t[i + 1] ?? 0) <= sim) i++;
  c.line.setAttribute(
    "points",
    t
      .slice(0, i + 1)
      .map(
        (x, k) => `${(x / c.end) * 100},${40 - ((c.trace.series.gpu_util_pct[k] ?? 0) / 100) * 38}`,
      )
      .join(" "),
  );
  c.stats.textContent =
    `${c.trace.series.temp_c[i] ?? 0} °C · ` +
    `${Math.round(c.trace.series.power_w[i] ?? 0)} W · ` +
    `${c.trace.series.gpu_util_pct[i] ?? 0}% busy`;
  c.cut.style.left = `${threshold * 100}%`;
  // A window is scored once all of it has arrived; the last one stands in at the trace's end.
  const scored = c.trace.windows.filter((w) => w.t + WINDOW <= sim || sim >= c.end);
  const latest = scored.at(-1);
  if (!latest) {
    const wait = Math.max(Math.ceil(WINDOW - sim), 0);
    c.verdict.textContent = c.trace.windows.length ? "Listening…" : "Not scored";
    c.verdict.className = "replay-verdict waiting";
    c.outcome.textContent = c.trace.windows.length
      ? `the detector needs ${WINDOW} s of telemetry, ${wait} s to go`
      : "this trace was too short to score";
    c.outcome.className = "word";
    c.fill.style.width = "0";
    return;
  }
  const flagged = latest.p_train >= threshold;
  c.fill.style.width = `${latest.p_train * 100}%`;
  c.verdict.textContent = flagged ? "Flagged as training" : "Not flagged";
  c.verdict.className = `replay-verdict ${flagged ? "flagged" : "quiet"}`;
  const result = training ? (flagged ? "detected" : "evaded") : flagged ? "false_alarm" : "clear";
  const words = {
    detected: "✓ detected",
    evaded: "✗ evaded",
    false_alarm: "! false alarm",
    clear: "✓ correct, nothing to flag",
  };
  c.outcome.textContent = `${words[result]} · probability ${latest.p_train.toFixed(2)}`;
  c.outcome.className = `word ${result}`;
}

/**
 * Plays recorded telemetry from several GPUs back as if it were arriving now, with the
 * detector's calls appearing as each window completes. Every number is a recorded one.
 */
export function replayPanel(
  set: Sibling[],
  threshold: () => number,
  setThreshold: (value: number) => void,
  onClose: () => void,
): HTMLElement {
  const stages = STAGES.filter((stage) =>
    set.some((sib) => sib.results.traces.some((trace) => trace.workload === stage.workload)),
  );
  let stage = 0;
  let started = performance.now();
  let pausedAt: number | null = null;
  let closed = false;
  let cards: Card[] = [];

  const cardsNode = h("div", { class: "replay-cards" });
  const lead = h("p", { class: "replay-lead" }, "");
  const clock = h("span", { class: "replay-clock" }, "");
  const steps = h("div", { class: "replay-steps" });
  const pause = h(
    "button",
    {
      click: () => {
        if (pausedAt === null) pausedAt = performance.now();
        else {
          started += performance.now() - pausedAt;
          pausedAt = null;
        }
        pause.textContent = pausedAt === null ? "Pause" : "Resume";
      },
    },
    "Pause",
  );

  const value = h("output", {}, threshold().toFixed(2));
  const slider = h("input", {
    type: "range",
    min: "0.02",
    max: "0.98",
    step: "0.01",
    "aria-label": "Training probability threshold",
    input: () => {
      setThreshold(Number(slider.value));
      value.textContent = Number(slider.value).toFixed(2);
    },
  });
  slider.value = String(threshold());

  function enter(index: number): void {
    stage = index;
    started = performance.now();
    if (pausedAt !== null) pausedAt = started;
    const current = stages[stage];
    if (!current) return;
    const built = set.flatMap((sib) => {
      const trace = sib.results.traces.find((x) => x.workload === current.workload);
      return trace ? [card(sib.gpu, trace)] : [];
    });
    cards = built.map((b) => b.card);
    cardsNode.replaceChildren(...built.map((b) => b.node));
    lead.replaceChildren(
      h("strong", {}, `${stage + 1} of ${stages.length}: ${current.title}. `),
      current.lead,
      h("small", {}, ` Workload: ${workloadName(current.workload)}.`),
    );
    steps.replaceChildren(
      ...stages.map((x, i) =>
        h("button", { class: i === stage ? "active" : "", click: () => enter(i) }, x.title),
      ),
    );
  }

  function frame(now: number): void {
    if (closed) return;
    requestAnimationFrame(frame);
    const current = stages[stage];
    if (!current || !cards.length) return;
    const real = (pausedAt ?? now) - started;
    const sim = (real / 1000) * SPEED;
    const longest = Math.max(...cards.map((c) => c.end));
    const training = cards[0]?.trace.expected === "ml_training";
    for (const c of cards) draw(c, Math.min(sim, c.end), threshold(), training);
    clock.textContent = `${Math.min(Math.round(sim), Math.round(longest))} s of ${Math.round(longest)} s recorded · ${SPEED}× speed`;
    if (pausedAt === null && real > (longest / SPEED) * 1000 + HOLD && stage + 1 < stages.length)
      enter(stage + 1);
  }

  const node = h(
    "section",
    { class: "replay" },
    h(
      "header",
      {},
      h("h2", {}, "Replay of a recorded test"),
      h(
        "div",
        { class: "replay-controls" },
        clock,
        pause,
        h("button", { click: () => enter(0) }, "Restart"),
        h(
          "button",
          {
            click: () => {
              closed = true;
              onClose();
            },
          },
          "Close",
        ),
      ),
    ),
    h(
      "p",
      { class: "sample-note" },
      "Nothing is running now. This plays back telemetry recorded from rented GPUs on ",
      "7 December 2026 and scored afterwards. Starting a real test from here is not built yet.",
    ),
    steps,
    lead,
    cardsNode,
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
    h(
      "p",
      { class: "fine" },
      "Each GPU reports once a second. The bar is the detector's training probability for the ",
      "latest complete window, and the tick on it is the threshold.",
    ),
  );
  enter(0);
  requestAnimationFrame(frame);
  return node;
}
