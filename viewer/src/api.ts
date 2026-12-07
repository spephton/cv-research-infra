import { signOut } from "./auth";

export type JobSummary = {
  id: string;
  name: string;
  owner: string;
  state: string;
  outcome: string | null;
  reason: string | null;
  exit_code: number | null;
  infra: string | null;
  accelerators: string | Record<string, number> | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  last_heartbeat_at: string | null;
  torn_down_at: string | null;
  cancel_requested: boolean;
  attention: string | null;
};

export type Artifact = { id: number; path: string; size: number; sha256: string };

export type JobDetail = JobSummary & {
  spec: unknown;
  host_facts: Record<string, string | null> | null;
  events: { at: string; kind: string; message: string }[];
  artifacts: Artifact[];
};

/** What the viewer needs from a source of jobs: the real API, or sample data. */
export type JobsApi = Pick<Api, "me" | "jobs" | "job" | "logs" | "cancel" | "download">;

export class Api {
  constructor(private token: string) {}

  private async request(path: string, init: RequestInit = {}): Promise<Response> {
    const response = await fetch(path, {
      ...init,
      headers: { ...init.headers, Authorization: `Bearer ${this.token}` },
    });
    if (response.status === 401) signOut();
    if (!response.ok) {
      const detail = await response.text();
      throw new Error(`${response.status}: ${detail.slice(0, 300)}`);
    }
    return response;
  }

  async me(): Promise<{ user: string; via: string }> {
    return (await this.request("/v1/me")).json();
  }

  async jobs(): Promise<JobSummary[]> {
    const body = (await (await this.request("/v1/jobs?limit=200")).json()) as {
      jobs: JobSummary[];
    };
    return body.jobs;
  }

  async job(id: string): Promise<JobDetail> {
    return (await this.request(`/v1/jobs/${id}`)).json();
  }

  async logs(id: string): Promise<string> {
    return (await this.request(`/v1/jobs/${id}/logs?tail=500`)).text();
  }

  async cancel(id: string): Promise<void> {
    await this.request(`/v1/jobs/${id}/cancel`, { method: "POST" });
  }

  /** Saves a stored file: through a storage link when there is one, else through the API. */
  async download(jobId: string, artifact: Artifact): Promise<void> {
    const link = (await (
      await this.request(`/v1/jobs/${jobId}/artifacts/${artifact.id}`)
    ).json()) as {
      url: string;
      needs_auth: boolean;
    };
    let href = link.url;
    if (link.needs_auth) {
      const blob = await (await this.request(new URL(link.url).pathname)).blob();
      href = URL.createObjectURL(blob);
    }
    const anchor = document.createElement("a");
    anchor.href = href;
    anchor.download = artifact.path.split("/").pop() ?? "file";
    anchor.click();
  }
}
