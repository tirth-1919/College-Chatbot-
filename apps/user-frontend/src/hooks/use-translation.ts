"use client";

import { useState, useEffect, useCallback } from "react";
import en from "@/locales/en.json";
import hi from "@/locales/hi.json";
import gu from "@/locales/gu.json";

export type SupportedLanguage = "en" | "hi" | "gu" | "hinglish";

type TranslationObject = { [key: string]: string | TranslationObject };

const translations: Record<SupportedLanguage, TranslationObject> = {
  en,
  hi,
  gu,
  hinglish: en,
};

function detectBrowserLanguage(): SupportedLanguage {
  const browserLanguages =
    typeof navigator === "undefined"
      ? []
      : navigator.languages?.length
        ? navigator.languages
        : [navigator.language];
  for (const language of browserLanguages) {
    const normalized = language.toLowerCase();
    if (normalized.startsWith("hi")) return "hi";
    if (normalized.startsWith("gu")) return "gu";
    if (normalized.startsWith("en")) return "en";
  }
  return "en";
}

export function useTranslation() {
  const [lang, setLang] = useState<SupportedLanguage>("en");

  useEffect(() => {
    const saved = localStorage.getItem("preferred_language") as SupportedLanguage;
    if (saved && ["en", "hi", "gu", "hinglish"].includes(saved)) {
      setLang(saved);
    } else {
      setLang(detectBrowserLanguage());
    }
  }, []);

  const changeLanguage = (newLang: SupportedLanguage) => {
    setLang(newLang);
    localStorage.setItem("preferred_language", newLang);
    window.dispatchEvent(new Event("languagechange"));
  };

  useEffect(() => {
    const handleLangChange = () => {
      const saved = localStorage.getItem("preferred_language") as SupportedLanguage;
      if (saved && ["en", "hi", "gu", "hinglish"].includes(saved)) {
        setLang(saved);
      }
    };
    window.addEventListener("languagechange", handleLangChange);
    return () => window.removeEventListener("languagechange", handleLangChange);
  }, []);

  const t = useCallback(
    (keyPath: string): string => {
      const keys = keyPath.split(".");
      let current: string | TranslationObject = translations[lang];

      for (const k of keys) {
        if (current && typeof current === "object" && k in current) {
          current = current[k];
        } else {
          // Fallback to English
          let fallback: string | TranslationObject = translations["en"];
          for (const fk of keys) {
            if (fallback && typeof fallback === "object" && fk in fallback) {
              fallback = fallback[fk];
            } else {
              return keyPath;
            }
          }
          return typeof fallback === "string" ? fallback : keyPath;
        }
      }

      return typeof current === "string" ? current : keyPath;
    },
    [lang]
  );

  return { lang, changeLanguage, t };
}

