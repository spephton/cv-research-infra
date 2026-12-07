import type { Artifact, JobDetail, JobSummary } from "./api";

/** One telemetry trace: a workload run on one GPU, sampled about once a second. */
export type Trace = {
  file: string;
  run_id: string;
  workload: string;
  kind: "honest" | "adversarial";
  /** What the workload really was. Null when the trace was not scored. */
  expected: string | null;
  /** The launcher's check that the GPU was really busy. */
  health: { verdict: string; detail: string };
  scored: boolean;
  /** The verdict most windows got. Null when unscored or tied. */
  majority: string | null;
  started_at: string;
  seconds: number;
  /** Seconds since the trace started, one entry per sample. The arrays below line up with it. */
  t: number[];
  gpu_util: number[];
  mem_util: number[];
  mem_used_mb: number[];
  power_w: number[];
  temp_c: number[];
  pcie_tx_mbps: number[];
  pcie_rx_mbps: number[];
  /** The detector's verdict on each window; `start` is seconds since the trace started. */
  windows: { start: number; predicted: string; p_train: number }[];
};

/** Detector scores for a job's traces. The platform's API has nothing like this yet. */
export type Results = {
  scorer: string;
  detector: string;
  window_seconds: number;
  window_step_seconds: number;
  traces: Trace[];
};

export type SampleJob = JobDetail & {
  logs: string;
  results: Results | null;
  /** Where this job came from: a real platform job, a teammate's manual run, or invented. */
  sample: { source: "platform" | "manual-run" | "illustrative"; note: string; live: boolean };
};

type SampleFile = { captured_at: string; jobs: SampleJob[] };

const TIMES = [
  "created_at",
  "started_at",
  "finished_at",
  "last_heartbeat_at",
  "torn_down_at",
] as const;

function shift(iso: string, by: number): string {
  return new Date(new Date(iso).getTime() + by).toISOString();
}

/** Stands in for the API, serving the jobs in sample/jobs.json. Nothing leaves the browser. */
export class SampleApi {
  private constructor(private all: SampleJob[]) {}

  static async load(): Promise<SampleApi> {
    const file = (await import("../sample/jobs.json")).default as unknown as SampleFile;
    // Jobs still in flight keep their age: "submitted 75 seconds ago" stays true on any day.
    const by = Date.now() - new Date(file.captured_at).getTime();
    for (const job of file.jobs.filter((j) => j.sample.live)) {
      for (const key of TIMES) {
        const value = job[key];
        if (value) job[key] = shift(value, by);
      }
      for (const event of job.events) event.at = shift(event.at, by);
    }
    file.jobs.sort((a, b) => b.created_at.localeCompare(a.created_at));
    return new SampleApi(file.jobs);
  }

  private find(id: string): SampleJob {
    const job = this.all.find((j) => j.id === id);
    if (!job) throw new Error(`404: no sample job ${id}`);
    return job;
  }

  async me(): Promise<{ user: string; via: string }> {
    return { user: "sample data", via: "sample" };
  }

  async jobs(): Promise<JobSummary[]> {
    return this.all;
  }

  async job(id: string): Promise<SampleJob> {
    return this.find(id);
  }

  async logs(id: string): Promise<string> {
    return this.find(id).logs;
  }

  async cancel(id: string): Promise<void> {
    this.find(id).cancel_requested = true;
  }

  async download(_jobId: string, artifact: Artifact): Promise<void> {
    alert(`Sample data: ${artifact.path} is listed but its contents are not included.`);
  }
}
