import type { AiModelUsage, AiProviderUsage, AiUsage } from "@/lib/api/types";

/* Invented AI usage for tests (GET /admin/llm-usage), on 27 Dec 2026, 10:30 Vietnam time. */

const GROQ_RESET = "2026-12-28T00:00:00Z";

const amount = (used: number, limit: number | null = null) => ({
  used,
  limit,
  percent: limit === null ? null : Math.floor((used * 100) / limit),
});

export function modelUsage(
  over: Partial<Omit<AiModelUsage, "requests" | "tokens" | "audio_seconds">> & {
    requests?: [number, number?];
    tokens?: [number, number?];
    audio?: [number, number?];
  } = {},
): AiModelUsage {
  const { requests = [0], tokens = [0], audio = [0], ...rest } = over;
  return {
    provider: "groq",
    model: "openai/gpt-oss-120b",
    name: "gpt-oss-120b",
    tasks: ["question_generation", "follow_up_decision", "scoring"],
    fallback_only: false,
    errors: 0,
    resets_at: GROQ_RESET,
    ...rest,
    requests: amount(...requests),
    tokens: amount(...tokens),
    audio_seconds: amount(...audio),
  };
}

/** 14 days ending 27 Dec; `requests` fills the last ones. */
export function providerUsage(requests: number[] = [], provider: AiProviderUsage["provider"] = "groq"): AiProviderUsage {
  const filled = [...Array<number>(14 - requests.length).fill(0), ...requests];
  return {
    provider,
    resets_at: provider === "gemini" ? "2026-12-27T08:00:00Z" : GROQ_RESET,
    days: filled.map((count, i) => ({ date: `2026-12-${14 + i}`, requests: count })),
  };
}

export const whisper = (over: Parameters<typeof modelUsage>[0] = {}) =>
  modelUsage({ model: "whisper-large-v3-turbo", name: "whisper-large-v3-turbo", tasks: ["transcription"], ...over });

export function aiUsage(over: Partial<AiUsage> = {}): AiUsage {
  return {
    generated_at: "2026-12-27T03:30:00Z",
    totals: { requests: 0, tokens: 0, audio_seconds: 0, errors: 0 },
    models: [modelUsage(), whisper()],
    warnings: [],
    providers: [providerUsage(), providerUsage([], "gemini")],
    recent_errors: [],
    ...over,
  };
}

export const audioWarning: AiUsage["warnings"][number] = {
  provider: "groq",
  model: "whisper-large-v3-turbo",
  name: "whisper-large-v3-turbo",
  limit: "audio_seconds",
  percent: 86,
  resets_at: GROQ_RESET,
};

export const tokenWarning: AiUsage["warnings"][number] = {
  provider: "groq",
  model: "openai/gpt-oss-120b",
  name: "gpt-oss-120b",
  limit: "tokens",
  percent: 91,
  resets_at: GROQ_RESET,
};
