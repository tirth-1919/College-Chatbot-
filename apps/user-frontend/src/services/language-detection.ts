export type DetectedTypingLanguage = "en" | "hi" | "gu" | "hinglish";

const HINGLISH_MARKERS = new Set([
  "aap",
  "batao",
  "hai",
  "hain",
  "haan",
  "hoga",
  "hogi",
  "ho",
  "kab",
  "kahan",
  "kahaan",
  "kaise",
  "kaisa",
  "kaisi",
  "kitna",
  "kitne",
  "kitni",
  "kyu",
  "kyun",
  "kya",
  "mera",
  "mere",
  "meri",
  "mujhe",
  "nahin",
  "nahi",
  "raha",
  "rahe",
  "rahi",
  "tum",
]);

export function detectTypedLanguage(text: string): DetectedTypingLanguage | null {
  const value = text.trim();
  if (!value) return null;
  if (/[\u0A80-\u0AFF]/.test(value)) return "gu";
  if (/[\u0900-\u097F]/.test(value)) return "hi";

  const latinWords = value.toLowerCase().match(/[a-z]+/g) ?? [];
  if (latinWords.some((word) => HINGLISH_MARKERS.has(word))) return "hinglish";
  return latinWords.length > 0 ? "en" : null;
}
