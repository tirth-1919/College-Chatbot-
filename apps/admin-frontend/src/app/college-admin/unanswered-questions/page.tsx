"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertCircle, CheckCircle2, Clock3, RefreshCw, ShieldCheck } from "lucide-react";
import { collegeAdminService } from "@/services/college-admin-service";
import { AutoFaqCandidate, KnowledgeChunk } from "@/types/college-admin";

type Gap = {
  id: string | null;
  question_key: string;
  question_text: string;
  occurrence_count: number;
  status: "OPEN" | "IN_REVIEW" | "ANSWER_PROPOSED" | "RESOLVED" | "DISMISSED";
  answer_chunk_id: string | null;
};
type ReviewHistoryEntry = {
  id: string;
  action: string;
  previous_status?: string | null;
  new_status: string;
  created_at: string;
  details?: { notes?: string | null } | null;
};

export default function UnansweredQuestionsPage() {
  const [items, setItems] = useState<Gap[]>([]);
  const [evidence, setEvidence] = useState<KnowledgeChunk[]>([]);
  const [autoFaqCandidates, setAutoFaqCandidates] = useState<AutoFaqCandidate[]>([]);
  const [filter, setFilter] = useState("OPEN");
  const [selected, setSelected] = useState<Gap | null>(null);
  const [answer, setAnswer] = useState("");
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [autoFaqError, setAutoFaqError] = useState("");
  const [history, setHistory] = useState<ReviewHistoryEntry[] | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError("");
    setAutoFaqError("");
    try {
      const [gaps, knowledge] = await Promise.all([
        collegeAdminService.getUnansweredQuestionReviews(),
        collegeAdminService.getKnowledge({ status: "PUBLISHED", limit: 100 }),
      ]);
      if (!gaps.success || !gaps.data) throw new Error(gaps.error || gaps.message || "Could not load questions.");
      if (!knowledge.success || !knowledge.data) throw new Error(knowledge.error || knowledge.message || "Could not load published evidence.");
      setItems(gaps.data as Gap[]);
      setEvidence(knowledge.data);
      try {
        const candidates = await collegeAdminService.getAutoFaqCandidates();
        if (!candidates.success || !candidates.data) {
          throw new Error(candidates.error || candidates.message || "Could not load verified FAQ candidates.");
        }
        setAutoFaqCandidates(candidates.data);
      } catch (candidateError) {
        setAutoFaqError(candidateError instanceof Error ? candidateError.message : "Could not load verified FAQ candidates.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load the unanswered question queue.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  const runAction = async (action: () => Promise<{ success: boolean; message?: string; error?: string }>, message: string) => {
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await action();
      if (!result.success) throw new Error(result.error || result.message || "The request was rejected.");
      setNotice(message); setSelected(null); setAnswer(""); setSourceIds([]); await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The action could not be completed.");
    } finally { setBusy(false); }
  };

  const beginReview = (item: Gap) => runAction(async () => {
    if (item.id) return collegeAdminService.updateUnansweredQuestionReview(item.id, "IN_REVIEW");
    return collegeAdminService.startUnansweredQuestionReview(item.question_text);
  }, "Review started.");

  const createFaqDraft = async (item: Gap) => {
    setBusy(true); setError(""); setNotice("");
    try {
      let reviewId = item.id;
      if (!reviewId) {
        const started = await collegeAdminService.startUnansweredQuestionReview(item.question_text);
        if (!started.success || !started.data?.id) {
          throw new Error(started.error || started.message || "Could not start the FAQ draft.");
        }
        reviewId = started.data.id;
      } else if (item.status === "OPEN" || item.status === "DISMISSED") {
        const reopened = await collegeAdminService.updateUnansweredQuestionReview(
          reviewId,
          "IN_REVIEW",
          "Started FAQ draft from the top unanswered questions list."
        );
        if (!reopened.success) {
          throw new Error(reopened.error || reopened.message || "Could not reopen this question.");
        }
      }

      setSelected({ ...item, id: reviewId, status: "IN_REVIEW" });
      setAnswer("");
      setSourceIds([]);
      setNotice("FAQ draft started. Add an answer grounded in published evidence; it will remain unpublished until approved.");
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create the FAQ draft.");
    } finally {
      setBusy(false);
    }
  };

  const submitAnswer = async () => {
    if (!selected?.id) return;
    if (!sourceIds.length) { setError("Select at least one published evidence source."); return; }
    await runAction(() => collegeAdminService.proposeUnansweredQuestionAnswer(selected.id!, answer, sourceIds), "Answer staged. It remains unavailable to students until it passes knowledge review and is published.");
  };

  const createVerifiedFaqDraft = async (candidate: AutoFaqCandidate) => {
    await runAction(
      () => collegeAdminService.createAutoFaqDraft(candidate.question_key),
      "FAQ draft created. It remains inactive until a College Admin reviews and publishes it.",
    );
  };

  const showHistory = async (reviewId: string) => {
    setError("");
    const response = await collegeAdminService.getUnansweredQuestionHistory(reviewId);
    if (!response.success || !response.data) {
      setError(response.error || response.message || "Review history could not be loaded.");
      return;
    }
    setHistory(response.data);
  };

  const visible = items.filter(item => item.status === filter);
  const topTen = [...items]
    .filter(item => item.occurrence_count > 0 && item.status !== "RESOLVED" && item.status !== "DISMISSED")
    .sort((left, right) => right.occurrence_count - left.occurrence_count)
    .slice(0, 10);

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-6 text-[#F5F5F5]">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold"><AlertCircle className="h-5 w-5 text-amber-400"/>Unanswered Questions</h1>
          <p className="mt-1 text-sm text-[#A1A1AA]">Review questions that lacked reliable evidence. Proposed answers require published evidence and the separate knowledge review before students can receive them.</p>
        </div>
        <div className="flex gap-2">
          <Link className="rounded-lg border border-[#34343B] px-3 py-2 text-sm hover:bg-[#1B1B20]" href="/college-admin/reviews">Knowledge review queue</Link>
          <button onClick={() => void reload()} className="rounded-lg border border-[#34343B] p-2" aria-label="Refresh"><RefreshCw className="h-4 w-4"/></button>
        </div>
      </header>
      {notice && <p role="status" className="rounded-lg border border-emerald-700 bg-emerald-950/40 p-3 text-sm text-emerald-300">{notice}</p>}
      {error && <p role="alert" className="rounded-lg border border-red-800 bg-red-950/40 p-3 text-sm text-red-300">{error}</p>}
      <section className="space-y-3 rounded-xl border border-[#2A2A30] bg-[#111114] p-5" aria-labelledby="top-unanswered-heading">
        <div>
          <h2 id="top-unanswered-heading" className="font-semibold">Top 10 unanswered questions</h2>
          <p className="mt-1 text-xs text-[#A1A1AA]">Ranked by repeated unanswered occurrences in this college. New FAQ answers stay as drafts until the separate knowledge approval step.</p>
        </div>
        {loading ? <p role="status" className="text-sm text-[#A1A1AA]">Loading question rankings…</p> : topTen.length === 0 ? <p className="rounded-lg border border-dashed border-[#34343B] p-4 text-sm text-[#A1A1AA]">No repeated unanswered questions are available.</p> : (
          <ol className="space-y-2">
            {topTen.map((item, index) => <li key={item.question_key} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-[#0B0B0D] p-3">
              <div className="min-w-0 flex-1">
                <p className="text-sm"><span className="mr-2 text-[#A1A1AA]">{index + 1}.</span>{item.question_text}</p>
                <p className="mt-1 text-xs text-[#A1A1AA]">{item.occurrence_count} unanswered occurrence(s)</p>
              </div>
              {item.status === "ANSWER_PROPOSED" ? <span className="text-xs text-amber-300">FAQ draft awaiting review</span> : <button disabled={busy || item.status === "IN_REVIEW" && !item.id} onClick={() => void createFaqDraft(item)} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs disabled:opacity-50">{item.status === "IN_REVIEW" ? "Continue FAQ draft" : "Create FAQ"}</button>}
            </li>)}
          </ol>
        )}
      </section>
      <section className="space-y-3 rounded-xl border border-[#2A2A30] bg-[#111114] p-5" aria-labelledby="verified-faq-heading">
        <div>
          <h2 id="verified-faq-heading" className="font-semibold">Auto-draft FAQs from verified answers</h2>
          <p className="mt-1 text-xs text-[#A1A1AA]">Repeated questions are shown only when their verified answers still cite active, published evidence from this college. Drafts require review before students can see them.</p>
        </div>
        {autoFaqError && <p role="alert" className="rounded-lg border border-red-800 bg-red-950/40 p-3 text-sm text-red-300">Verified FAQ candidates unavailable: {autoFaqError}</p>}
        {loading ? <p role="status" className="text-sm text-[#A1A1AA]">Finding verified FAQ candidates…</p> : autoFaqCandidates.length === 0 ? <p className="rounded-lg border border-dashed border-[#34343B] p-4 text-sm text-[#A1A1AA]">No repeated, evidence-backed answers are ready to draft.</p> : (
          <ul className="space-y-3">
            {autoFaqCandidates.map(candidate => <li key={candidate.question_key} className="rounded-lg bg-[#0B0B0D] p-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">{candidate.question_text}</p>
                  <p className="mt-1 text-xs text-[#A1A1AA]">{candidate.occurrence_count} verified answers · {candidate.evidence_chunk_ids.length} active evidence source(s)</p>
                  <p className="mt-2 line-clamp-3 text-xs text-[#D4D4D8]">{candidate.answer_text}</p>
                </div>
                <button disabled={busy} onClick={() => void createVerifiedFaqDraft(candidate)} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs disabled:opacity-50">Create draft</button>
              </div>
            </li>)}
          </ul>
        )}
      </section>
      <div className="flex flex-wrap items-center gap-2" aria-label="Filter questions by review state">
        {["OPEN", "IN_REVIEW", "ANSWER_PROPOSED", "RESOLVED", "DISMISSED"].map(status => <button key={status} onClick={() => setFilter(status)} className={`rounded-full px-3 py-1.5 text-xs ${filter === status ? "bg-indigo-600 text-white" : "bg-[#1B1B20] text-[#A1A1AA]"}`}>{status.replaceAll("_", " ")}</button>)}
      </div>
      {loading ? <p role="status" className="text-sm text-[#A1A1AA]">Loading question queue…</p> : visible.length === 0 ? <div className="rounded-xl border border-[#2A2A30] p-8 text-center text-sm text-[#A1A1AA]">No questions in this review state.</div> : (
        <section className="space-y-3">
          {visible.map(item => <article key={item.question_key} className="rounded-xl border border-[#2A2A30] bg-[#111114] p-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{item.question_text}</p>
                <p className="mt-2 flex items-center gap-2 text-xs text-[#A1A1AA]"><Clock3 className="h-3.5 w-3.5"/>{item.occurrence_count} observed unanswered occurrence(s) · {item.status.replaceAll("_", " ")}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                {item.status === "OPEN" && <button disabled={busy} onClick={() => void beginReview(item)} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs disabled:opacity-50">Start review</button>}
                {item.status === "IN_REVIEW" && item.id && <button onClick={() => { setSelected(item); setError(""); }} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs">Propose grounded answer</button>}
                {item.status === "IN_REVIEW" && item.id && <button disabled={busy} onClick={() => void runAction(() => collegeAdminService.updateUnansweredQuestionReview(item.id!, "DISMISSED", "Reviewed; no answer should be added."), "Question dismissed.")} className="rounded-lg border border-[#34343B] px-3 py-2 text-xs">Dismiss</button>}
                {item.status === "DISMISSED" && item.id && <button disabled={busy} onClick={() => void runAction(() => collegeAdminService.updateUnansweredQuestionReview(item.id!, "OPEN", "Reopened for review."), "Question reopened.")} className="rounded-lg border border-[#34343B] px-3 py-2 text-xs">Reopen</button>}
                {item.status === "RESOLVED" && <span className="flex items-center gap-1 rounded-lg bg-emerald-950/50 px-3 py-2 text-xs text-emerald-300"><CheckCircle2 className="h-3.5 w-3.5"/>Published answer</span>}
                {item.id && <button onClick={() => void showHistory(item.id!)} className="rounded-lg border border-[#34343B] px-3 py-2 text-xs">History</button>}
              </div>
            </div>
          </article>)}
        </section>
      )}
      {selected && <section className="space-y-4 rounded-xl border border-indigo-700/60 bg-[#111114] p-5">
        <div><h2 className="font-semibold">Propose an evidence-backed answer</h2><p className="mt-1 text-xs text-[#A1A1AA]">Only published evidence from this college is selectable. Submitting stages an inactive pending FAQ chunk; approval and publication are separate steps.</p></div>
        <p className="rounded-lg bg-[#0B0B0D] p-3 text-sm">{selected.question_text}</p>
        <label className="block text-xs font-medium">Draft answer<textarea value={answer} onChange={e => setAnswer(e.target.value)} minLength={10} maxLength={12000} rows={5} className="mt-2 w-full rounded-lg border border-[#34343B] bg-[#0B0B0D] p-3 text-sm" placeholder="Write only what the selected official evidence supports."/></label>
        <div className="space-y-2"><h3 className="flex items-center gap-2 text-xs font-semibold"><ShieldCheck className="h-4 w-4 text-emerald-400"/>Published evidence from this college</h3>{evidence.length === 0 ? <p className="text-xs text-amber-300">No published evidence is available. Publish verified source material before proposing an answer.</p> : evidence.map(source => <label key={source.id} className="flex cursor-pointer items-start gap-3 rounded-lg border border-[#2A2A30] p-3 text-xs"><input type="checkbox" checked={sourceIds.includes(source.id)} onChange={e => setSourceIds(current => e.target.checked ? [...current, source.id].slice(0, 5) : current.filter(id => id !== source.id))}/><span><span className="font-medium">{source.heading || source.source_type}</span><span className="mt-1 block line-clamp-3 text-[#A1A1AA]">{source.chunk_text}</span></span></label>)}</div>
        <div className="flex gap-2"><button disabled={busy || answer.trim().length < 10 || sourceIds.length === 0} onClick={() => void submitAnswer()} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm disabled:opacity-50">Stage pending answer</button><button onClick={() => setSelected(null)} className="rounded-lg border border-[#34343B] px-4 py-2 text-sm">Cancel</button></div>
      </section>}
      {history && <section className="space-y-3 rounded-xl border border-[#34343B] bg-[#111114] p-5" aria-label="Question review history">
        <div className="flex items-center justify-between"><h2 className="font-semibold">Review history</h2><button onClick={() => setHistory(null)} className="rounded border border-[#34343B] px-3 py-1 text-xs">Close</button></div>
        {history.length === 0 ? <p className="text-xs text-[#A1A1AA]">No history entries.</p> : history.map(event => <div key={event.id} className="rounded-lg bg-[#0B0B0D] p-3 text-xs"><span className="font-semibold">{event.action.replaceAll("_", " ")}</span><span className="ml-2 text-[#A1A1AA]">{event.previous_status || "NEW"} → {event.new_status}</span><time className="ml-2 text-[#71717A]">{new Date(event.created_at).toLocaleString()}</time>{event.details?.notes && <p className="mt-1 text-[#A1A1AA]">{event.details.notes}</p>}</div>)}
      </section>}
    </main>
  );
}
