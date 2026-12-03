"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, History, Plus, RefreshCw, Shield } from "lucide-react";
import { superAdminService } from "@/services/super-admin-service";
import { PromptInjectionPatternVersion } from "@/types/admin";

export default function PromptSecurityPage() {
  const [patterns, setPatterns] = useState<PromptInjectionPatternVersion[]>([]);
  const [history, setHistory] = useState<Record<string, PromptInjectionPatternVersion[]>>({});
  const [patternText, setPatternText] = useState("");
  const [editingPatternKey, setEditingPatternKey] = useState<string | null>(null);
  const [editingPatternText, setEditingPatternText] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadPatterns = async () => {
    setIsLoading(true);
    try {
      const response = await superAdminService.getPromptInjectionPatterns();
      if (!response.success || !response.data) {
        throw new Error(response.message || "Could not load prompt security patterns.");
      }
      setPatterns(response.data.patterns);
      setError(null);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "Could not load prompt security patterns.");
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    void loadPatterns();
  }, []);

  const addPattern = async (event: React.FormEvent) => {
    event.preventDefault();
    setIsSaving(true);
    setError(null);
    setNotice(null);
    try {
      const response = await superAdminService.createPromptInjectionPattern(patternText);
      if (!response.success) {
        throw new Error(response.message || "Could not submit the pattern.");
      }
      setPatternText("");
      setNotice("Pattern proposed as inactive. Activate it after reviewing the literal phrase.");
      await loadPatterns();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Could not submit the pattern.");
    } finally {
      setIsSaving(false);
    }
  };

  const togglePattern = async (pattern: PromptInjectionPatternVersion) => {
    setError(null);
    setNotice(null);
    try {
      const response = await superAdminService.updatePromptInjectionPattern(pattern.pattern_key, {
        is_active: !pattern.is_active,
      });
      if (!response.success) {
        throw new Error(response.message || "Could not update the pattern.");
      }
      setNotice(`Pattern revision ${response.data?.version ?? ""} saved.`);
      await loadPatterns();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Could not update the pattern.");
    }
  };

  const saveEditedPattern = async (patternKey: string) => {
    setError(null);
    setNotice(null);
    try {
      const response = await superAdminService.updatePromptInjectionPattern(patternKey, {
        pattern_text: editingPatternText,
      });
      if (!response.success) {
        throw new Error(response.message || "Could not save the new phrase revision.");
      }
      setEditingPatternKey(null);
      setEditingPatternText("");
      setNotice(`Pattern revision ${response.data?.version ?? ""} saved.`);
      await loadPatterns();
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Could not save the new phrase revision.");
    }
  };

  const loadHistory = async (patternKey: string) => {
    try {
      const response = await superAdminService.getPromptInjectionPatternVersions(patternKey);
      if (!response.success || !response.data) {
        throw new Error(response.message || "Could not load pattern history.");
      }
      setHistory((previous) => ({ ...previous, [patternKey]: response.data!.patterns }));
    } catch (historyError) {
      setError(historyError instanceof Error ? historyError.message : "Could not load pattern history.");
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-[#F5F5F5]">
            <Shield className="h-5 w-5 text-[#6366F1]" />
            Prompt Injection Protection
          </h1>
          <p className="mt-1 text-xs text-[#A1A1AA]">
            Manage additive literal phrases. Built-in safety patterns cannot be edited or disabled.
          </p>
        </div>
        <button
          onClick={() => void loadPatterns()}
          disabled={isLoading}
          className="rounded-lg border border-[#2A2A30] bg-[#111114] p-2 text-[#A1A1AA] hover:text-white disabled:opacity-50"
          aria-label="Refresh patterns"
        >
          <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`} />
        </button>
      </header>

      <div className="flex gap-3 rounded-xl border border-[#F59E0B]/30 bg-[#F59E0B]/10 p-4 text-xs text-[#FCD34D]">
        <AlertTriangle className="h-4 w-4 shrink-0" />
        <p>Entries are matched as plain text, never executed as regular expressions. New phrases start inactive; activating or changing one creates a new immutable version and audit record.</p>
      </div>

      {error && <p role="alert" className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">{error}</p>}
      {notice && <p role="status" className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-300">{notice}</p>}

      <form onSubmit={addPattern} className="space-y-3 rounded-2xl border border-[#2A2A30] bg-[#111114] p-5">
        <label htmlFor="pattern-text" className="block text-sm font-semibold text-[#F5F5F5]">Propose detection phrase</label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            id="pattern-text"
            value={patternText}
            onChange={(event) => setPatternText(event.target.value)}
            minLength={3}
            maxLength={200}
            required
            placeholder="Enter a literal phrase to detect"
            className="min-w-0 flex-1 rounded-lg border border-[#2A2A30] bg-[#0B0B0D] px-3 py-2 text-sm text-white outline-none focus:border-[#6366F1]"
          />
          <button
            type="submit"
            disabled={isSaving || patternText.trim().length < 3}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-[#6366F1] px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
          >
            <Plus className="h-4 w-4" />
            {isSaving ? "Saving..." : "Propose inactive"}
          </button>
        </div>
        <p className="text-[11px] text-[#71717A]">3–200 characters. No regex syntax is executed. Review and activate proposals deliberately.</p>
      </form>

      <section className="space-y-3" aria-label="Managed patterns">
        <h2 className="text-sm font-semibold text-[#F5F5F5]">Managed phrases</h2>
        {isLoading ? (
          <p className="text-xs text-[#A1A1AA]">Loading patterns…</p>
        ) : patterns.length === 0 ? (
          <p className="rounded-xl border border-[#2A2A30] bg-[#111114] p-5 text-xs text-[#A1A1AA]">No managed phrases yet. Built-in protection remains active.</p>
        ) : patterns.map((pattern) => (
          <article key={pattern.pattern_key} className="space-y-3 rounded-xl border border-[#2A2A30] bg-[#111114] p-4">
            <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <div className="min-w-0">
                <p className="break-words text-sm text-[#F5F5F5]">{pattern.pattern_text}</p>
                <p className="mt-1 text-[10px] text-[#71717A]">Version {pattern.version} · {pattern.is_active ? "Active" : "Inactive"} · {new Date(pattern.created_at).toLocaleString()}</p>
              </div>
              <div className="flex shrink-0 gap-2">
                <button
                  onClick={() => {
                    setEditingPatternKey(editingPatternKey === pattern.pattern_key ? null : pattern.pattern_key);
                    setEditingPatternText(pattern.pattern_text);
                  }}
                  className="rounded-lg border border-[#2A2A30] px-3 py-2 text-[11px] text-[#A1A1AA] hover:text-white"
                >
                  {editingPatternKey === pattern.pattern_key ? "Cancel edit" : "Edit"}
                </button>
                <button
                  onClick={() => void loadHistory(pattern.pattern_key)}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#2A2A30] px-3 py-2 text-[11px] text-[#A1A1AA] hover:text-white"
                >
                  <History className="h-3.5 w-3.5" /> History
                </button>
                <button
                  onClick={() => void togglePattern(pattern)}
                  className={`rounded-lg px-3 py-2 text-[11px] font-medium ${pattern.is_active ? "bg-[#F59E0B]/10 text-[#FCD34D]" : "bg-[#10B981]/10 text-[#6EE7B7]"}`}
                >
                  {pattern.is_active ? "Deactivate" : "Activate"}
                </button>
              </div>
            </div>
            {editingPatternKey === pattern.pattern_key && (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void saveEditedPattern(pattern.pattern_key);
                }}
                className="flex flex-col gap-2 border-t border-[#2A2A30] pt-3 sm:flex-row"
              >
                <input
                  value={editingPatternText}
                  onChange={(event) => setEditingPatternText(event.target.value)}
                  minLength={3}
                  maxLength={200}
                  required
                  aria-label="Revised literal detection phrase"
                  className="min-w-0 flex-1 rounded-lg border border-[#2A2A30] bg-[#0B0B0D] px-3 py-2 text-xs text-white"
                />
                <button
                  type="submit"
                  disabled={editingPatternText.trim().length < 3}
                  className="rounded-lg bg-[#6366F1] px-3 py-2 text-[11px] font-medium text-white disabled:opacity-50"
                >
                  Save new version
                </button>
              </form>
            )}
            {history[pattern.pattern_key] && (
              <ol className="space-y-2 border-t border-[#2A2A30] pt-3">
                {history[pattern.pattern_key].map((revision) => (
                  <li key={revision.id} className="text-[11px] text-[#A1A1AA]">
                    v{revision.version} · {revision.is_active ? "Active" : "Inactive"} · {revision.pattern_text} · {new Date(revision.created_at).toLocaleString()}
                  </li>
                ))}
              </ol>
            )}
          </article>
        ))}
      </section>
    </div>
  );
}
