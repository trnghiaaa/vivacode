"use client";

import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";

/*
 * The student filter on the authorship map (L8). The map is drawn on the
 * server from the address, so choosing a student loads the page for them,
 * keeping the file that is open.
 */
export function StudentFilter({
  teamId,
  file,
  value,
  options,
}: {
  teamId: string;
  file: string | null;
  value: string | null;
  options: { id: string; name: string }[];
}) {
  const t = useTranslations("authorship");
  const router = useRouter();

  // Uncontrolled, so the choice shows at once while the page loads; the key
  // resets it to the address's student once it has.
  return (
    <NativeSelect
      key={value ?? ""}
      aria-label={t("filter")}
      className="w-[200px]"
      defaultValue={value ?? ""}
      onChange={(event) => {
        const params = new URLSearchParams();
        if (event.target.value) params.set("student", event.target.value);
        if (file) params.set("file", file);
        const query = params.toString();
        router.push(`/teams/${teamId}/authorship${query ? `?${query}` : ""}`);
      }}
    >
      <NativeSelectOption value="">{t("allStudents")}</NativeSelectOption>
      {options.map((o) => (
        <NativeSelectOption key={o.id} value={o.id}>
          {o.name}
        </NativeSelectOption>
      ))}
    </NativeSelect>
  );
}
