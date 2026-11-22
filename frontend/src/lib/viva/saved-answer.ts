import { del, get, set } from "idb-keyval";

import type { AnswerMeta } from "@/lib/api/viva-session";

/*
 * An answer kept in the browser (IndexedDB) from the moment recording ends
 * until the server has it, so a dropped connection or a reload does not
 * lose it (design section 13, ST4: "a recording saved in the browser
 * uploads first"). One per viva: the next answer cannot start before it is
 * saved.
 */
export type SavedAnswer = { audio: Blob; meta: AnswerMeta };

const key = (vivaId: string) => `vivacode:answer:${vivaId}`;

export async function keepAnswer(vivaId: string, answer: SavedAnswer): Promise<void> {
  try {
    await set(key(vivaId), answer);
  } catch {
    // Private windows can refuse storage; the answer is still in memory.
  }
}

export async function savedAnswer(vivaId: string): Promise<SavedAnswer | null> {
  try {
    return (await get<SavedAnswer>(key(vivaId))) ?? null;
  } catch {
    return null;
  }
}

export async function forgetAnswer(vivaId: string): Promise<void> {
  try {
    await del(key(vivaId));
  } catch {
    // Nothing to remove.
  }
}
