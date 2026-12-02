const FALLBACK_NAME = "S.H.I.E.L.D";

/** Vietnamese given name: the last word of the full name, first letter capitalised. */
export function getGivenName(name: string | null | undefined): string {
  const parts = (name ?? "").normalize("NFC").trim().split(/\s+/).filter(Boolean);
  const given = parts.at(-1);
  if (!given) return FALLBACK_NAME;
  const [first = "", ...rest] = Array.from(given);
  return first.toLocaleUpperCase("vi-VN") + rest.join("");
}

/** Single-letter monogram taken from the given name. */
export function getInitial(name: string | null | undefined): string {
  const [first = "S"] = Array.from(getGivenName(name));
  return first.toLocaleUpperCase("vi-VN");
}
