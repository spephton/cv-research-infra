import type { Artifact, JobDetail, JobSummary, JobsApi } from "./api";

/** Where a sample job comes from: a real platform record, a hand-made run, or made up. */
export type SampleSource = { kind: "platform" | "reconstructed" | "synthetic"; note: string };

/** One collected trace of a sample job. The API does not serve this yet. */
export type SampleTrace = {
  file: string;
  workload: string;
  gpu: string;
  kind: "honest" | "adversarial";
  expected: string | null;
  health: { verdict: string; detail: string };
  started_at: string;
  samples: number;
  /** The call most windows got; null when nothing was scored or the top calls tie. */
  verdict: string | null;
  /** Detector windows; `t` is seconds from the trace's first sample. */
  windows: { t: number; predicted: string; p_train: number }[];
  /** Telemetry at about 1 Hz; `t` is seconds from the first sample. */
  series: {
    t: number[];
    gpu_util_pct: number[];
    mem_util_pct: number[];
    mem_used_mb: number[];
    power_w: number[];
    temp_c: number[];
    sm_clock_mhz: number[];
    mem_clock_mhz: number[];
    pcie_tx_mbps: number[];
    pcie_rx_mbps: number[];
  };
};

export type SampleResults = { scorer: string; traces: SampleTrace[] };

/**
 * How a trace comes out when everything at or above a training probability is flagged.
 * A training run is detected or evaded; anything else is clear or a false alarm.
 */
export type Outcome = "detected" | "evaded" | "clear" | "false_alarm" | "unscored";

/** The trace's training probability: the mean over its windows, or null with none. */
export function meanP(trace: SampleTrace): number | null {
  if (!trace.windows.length) return null;
  return trace.windows.reduce((sum, w) => sum + w.p_train, 0) / trace.windows.length;
}

export function judge(trace: SampleTrace, threshold: number): Outcome {
  const p = meanP(trace);
  // A starved trace never loaded the GPU, so a call on it says nothing about the detector.
  if (p === null || trace.expected === null || trace.health.verdict !== "ok") return "unscored";
  const flagged = p >= threshold;
  if (trace.expected === "ml_training") return flagged ? "detected" : "evaded";
  return flagged ? "false_alarm" : "clear";
}

export type Score = Record<Outcome, number>;

export function score(results: SampleResults, threshold: number): Score {
  const tally: Score = { detected: 0, evaded: 0, clear: 0, false_alarm: 0, unscored: 0 };
  for (const trace of results.traces) tally[judge(trace, threshold)] += 1;
  return tally;
}

/** A job that ran the same declaration, usually on another GPU. */
export type Sibling = { id: string; gpu: string; results: SampleResults };

type SampleJob = {
  source: SampleSource;
  /** In-flight sample jobs keep their distance from the present, so they stay in flight. */
  live: boolean;
  detail: JobDetail;
  logs: string;
  files?: Record<string, string>;
  results?: SampleResults;
};

type SampleFile = { anchor: string; jobs: SampleJob[] };

const SUMMARY_KEYS = [
  "id",
  "name",
  "owner",
  "state",
  "outcome",
  "reason",
  "exit_code",
  "infra",
  "accelerators",
  "created_at",
  "started_at",
  "finished_at",
  "last_heartbeat_at",
  "torn_down_at",
  "cancel_requested",
  "attention",
] as const satisfies readonly (keyof JobSummary)[];

function shifted(job: JobDetail, ms: number): JobDetail {
  const move = (iso: string | null) =>
    iso ? new Date(new Date(iso).getTime() + ms).toISOString() : null;
  return {
    ...job,
    created_at: move(job.created_at) ?? job.created_at,
    started_at: move(job.started_at),
    finished_at: move(job.finished_at),
    last_heartbeat_at: move(job.last_heartbeat_at),
    torn_down_at: move(job.torn_down_at),
    events: job.events.map((e) => ({ ...e, at: move(e.at) ?? e.at })),
  };
}

/** Serves the sample jobs in place of the platform's API. Nothing leaves the browser. */
export class SampleApi implements JobsApi {
  private constructor(private entries: SampleJob[]) {}

  static async load(): Promise<SampleApi> {
    const file = (await import("../sample/jobs.json")).default as unknown as SampleFile;
    const offset = Date.now() - new Date(file.anchor).getTime();
    const entries = file.jobs.map((e) =>
      e.live ? { ...e, detail: shifted(e.detail, offset) } : e,
    );
    entries.sort((a, b) => b.detail.created_at.localeCompare(a.detail.created_at));
    return new SampleApi(entries);
  }

  private entry(id: string): SampleJob {
    const found = this.entries.find((e) => e.detail.id === id);
    if (!found) throw new Error(`404: no such job ${id}`);
    return found;
  }

  async me(): Promise<{ user: string; via: string }> {
    return { user: "sample data", via: "sample" };
  }

  async jobs(): Promise<JobSummary[]> {
    return this.entries.map(
      (e) => Object.fromEntries(SUMMARY_KEYS.map((k) => [k, e.detail[k]])) as JobSummary,
    );
  }

  async job(id: string): Promise<JobDetail> {
    return this.entry(id).detail;
  }

  async logs(id: string): Promise<string> {
    return this.entry(id).logs.split("\n").slice(-500).join("\n");
  }

  /** Ends the sample job the way the platform records a cancel. Lasts until the page reloads. */
  async cancel(id: string): Promise<void> {
    const entry = this.entry(id);
    const now = new Date().toISOString();
    const reason = "cancelled on request";
    entry.detail = {
      ...entry.detail,
      state: "cancelled",
      outcome: "cancelled",
      reason,
      cancel_requested: true,
      attention: null,
      finished_at: now,
      torn_down_at: now,
      events: [
        ...entry.detail.events,
        { at: now, kind: "cancel_requested", message: "by sample data" },
        { at: now, kind: "cancelled", message: reason },
        { at: now, kind: "torn_down", message: "machine confirmed gone" },
      ],
    };
  }

  async download(jobId: string, artifact: Artifact): Promise<void> {
    const entry = this.entry(jobId);
    const text = artifact.path === "logs/run.log" ? entry.logs : entry.files?.[artifact.path];
    if (text === undefined) {
      throw new Error(`The sample data lists ${artifact.path} but does not hold its contents.`);
    }
    const anchor = document.createElement("a");
    anchor.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    anchor.download = artifact.path.split("/").pop() ?? "file";
    anchor.click();
  }

  /** Where the job comes from, for labelling it honestly. */
  source(id: string): SampleSource {
    return this.entry(id).source;
  }

  /** Telemetry and detector output for the job's traces, when the sample has them. */
  results(id: string): SampleResults | null {
    return this.entry(id).results ?? null;
  }

  /** How the job's traces come out at a threshold. */
  score(id: string, threshold: number): Score | null {
    const results = this.results(id);
    return results ? score(results, threshold) : null;
  }

  /** The largest set of jobs that ran one declaration on different GPUs, for the replay. */
  replaySet(): Sibling[] {
    let best: Sibling[] = [];
    for (const e of this.entries) {
      if (!e.results) continue;
      const set = this.siblings(e.detail.id);
      if (set.length > best.length) best = set;
    }
    return best;
  }

  /** The jobs with results that share this job's name, itself included, by GPU. */
  siblings(id: string): Sibling[] {
    const name = this.entry(id).detail.name;
    return this.entries
      .filter((e) => e.detail.name === name && e.results)
      .map((e) => ({
        id: e.detail.id,
        gpu: (e.results?.traces[0]?.gpu ?? "GPU").replace(/^NVIDIA (GeForce )?/, ""),
        results: e.results as SampleResults,
      }))
      .sort((a, b) => a.gpu.localeCompare(b.gpu));
  }
}
