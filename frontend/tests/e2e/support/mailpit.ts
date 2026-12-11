import { expect, request, type APIRequestContext } from "@playwright/test";

/*
 * Reads the emails the backend sends to Mailpit (docker-compose.yml), so a test
 * opens an invite or reset link the way a person would. 127.0.0.1, not
 * localhost: Compose publishes Mailpit on 127.0.0.1 only, and localhost can
 * resolve to ::1 first.
 */
const MAILPIT_URL = process.env.E2E_MAILPIT_URL ?? "http://127.0.0.1:8025";

type MessageSummary = { ID: string };

/**
 * One address's mailbox. Open it before the action that sends the email:
 * nextLink then waits for an email that arrived after that, so an older invite
 * or reset email to the same address is never picked up by mistake.
 */
export class Inbox {
  private readonly seen = new Set<string>();

  private constructor(
    private readonly mailpit: APIRequestContext,
    private readonly to: string,
  ) {}

  static async open(to: string): Promise<Inbox> {
    const inbox = new Inbox(await request.newContext({ baseURL: MAILPIT_URL }), to);
    for (const id of await inbox.messageIds()) inbox.seen.add(id);
    return inbox;
  }

  /** The first link to `pathPrefix` in a new email, as a path (`/invite/abc`) for page.goto. */
  async nextLink(pathPrefix: string): Promise<string> {
    let link: string | undefined;
    await expect
      .poll(
        async () => {
          for (const id of await this.messageIds()) {
            if (this.seen.has(id)) continue;
            this.seen.add(id);
            link = await this.linkIn(id, pathPrefix);
            if (link) return link;
          }
          return undefined;
        },
        { message: `a new email to ${this.to} with a ${pathPrefix} link`, timeout: 20_000 },
      )
      .toBeTruthy();
    return link!;
  }

  async dispose(): Promise<void> {
    await this.mailpit.dispose();
  }

  private async messageIds(): Promise<string[]> {
    const response = await this.mailpit.get("/api/v1/search", { params: { query: `to:"${this.to}"` } });
    expect(response.ok(), `Mailpit at ${MAILPIT_URL} answered ${response.status()}`).toBe(true);
    const { messages } = (await response.json()) as { messages: MessageSummary[] };
    return messages.map((message) => message.ID);
  }

  private async linkIn(id: string, pathPrefix: string): Promise<string | undefined> {
    const response = await this.mailpit.get(`/api/v1/message/${id}`);
    expect(response.ok()).toBe(true);
    const { Text } = (await response.json()) as { Text: string };
    for (const match of Text.matchAll(/https?:\/\/[^\s<>"')]+/g)) {
      const url = new URL(match[0]);
      if (url.pathname.startsWith(pathPrefix)) return `${url.pathname}${url.search}`;
    }
    return undefined;
  }
}
