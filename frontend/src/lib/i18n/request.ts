import { getRequestConfig } from "next-intl/server";

/*
 * Interface text lives in messages/<locale>.json (engineering guide 4.3).
 * English only for now; Vietnamese (S2) becomes a second locale here.
 */
export const defaultLocale = "en";

export default getRequestConfig(async () => {
  const locale = defaultLocale;
  return {
    locale,
    timeZone: "Asia/Ho_Chi_Minh",
    messages: (await import(`../../../messages/${locale}.json`)).default,
  };
});
