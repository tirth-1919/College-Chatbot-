"use client";

import { useEffect, useState } from "react";
import { adminApiRequest } from "@/lib/api-client";

type Course = { id: string; course_name: string; course_code?: string | null; course_abbreviation?: string | null; course_category: string; branch_name?: string | null; program_level?: string | null; duration?: string | null; total_semesters?: number | null; eligibility?: string | null; admission_information?: string | null; admission_deadline_name?: string | null; admission_deadline?: string | null; syllabus_information?: string | null; source_document?: string | null; source_page?: number | null; active_status: boolean; verification_status: string };
type Fee = { id: string; course_id: string; semester_number?: number | null; fee_amount: string | number; currency: string; fee_type: string; academic_year?: string | null; effective_from?: string | null; effective_until?: string | null; verification_status: string; source_document?: string | null; source_page?: number | null };
type HistoryItem = { id: string; entity_type: string; entity_id: string; change_action: string; change_data: Record<string, unknown>; created_at: string };

export default function AcademicCataloguePage() {
  const [courses, setCourses] = useState<Course[]>([]);
  const [name, setName] = useState("");
  const [category, setCategory] = useState("ENGINEERING");
  const [deadlineName, setDeadlineName] = useState("");
  const [deadlineDate, setDeadlineDate] = useState("");
  const [fees, setFees] = useState<Fee[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importPreview, setImportPreview] = useState<{ courses: number; fees: number; new_courses: number } | null>(null);
  const [feeCourse, setFeeCourse] = useState("");
  const [semester, setSemester] = useState("1");
  const [amount, setAmount] = useState("");
  const [academicYear, setAcademicYear] = useState("");
  const [error, setError] = useState("");
  const load = async () => {
    const result = await adminApiRequest<Course[]>("/college-admin/academic/courses");
    if (result.success && result.data) setCourses(result.data);
    else setError(result.error || "Could not load catalogue.");
    const feeResult = await adminApiRequest<any[]>("/college-admin/academic/fees");
    if (feeResult.success && feeResult.data) setFees(feeResult.data);
    const historyResult = await adminApiRequest<HistoryItem[]>("/college-admin/academic/history?limit=100");
    if (historyResult.success && historyResult.data) setHistory(historyResult.data);
  };
  const addFee = async (event: React.FormEvent) => {
    event.preventDefault(); setError("");
    const result = await adminApiRequest("/college-admin/academic/fees", { method: "POST", body: JSON.stringify({ course_id: feeCourse, semester_number: Number(semester), fee_amount: Number(amount), academic_year: academicYear || null, fee_type: "SEMESTER", verification_status: "PENDING" }) });
    if (!result.success) { setError(result.error || "Could not save fee."); return; }
    setAmount(""); await load();
  };
  const setCourseStatus = async (course: Course, verification_status: "APPROVED" | "REJECTED") => {
    const result = await adminApiRequest(`/college-admin/academic/courses/${course.id}`, { method: "PATCH", body: JSON.stringify({ ...course, active_status: verification_status === "APPROVED", verification_status }) });
    if (result.success) await load(); else setError(result.error || "Could not update course review.");
  };
  const setFeeStatus = async (fee: Fee, verification_status: "APPROVED" | "REJECTED") => {
    const result = await adminApiRequest(`/college-admin/academic/fees/${fee.id}`, { method: "PATCH", body: JSON.stringify({ ...fee, fee_amount: Number(fee.fee_amount), verification_status }) });
    if (result.success) await load(); else setError(result.error || "Could not update fee review.");
  };
  const approveAllCourses = async () => {
    const pending = courses.filter(c => c.verification_status !== "APPROVED");
    if (!pending.length) return;
    for (const course of pending) {
      await adminApiRequest(`/college-admin/academic/courses/${course.id}`, {
        method: "PATCH",
        body: JSON.stringify({ ...course, active_status: true, verification_status: "APPROVED" })
      });
    }
    await load();
  };
  const approveAllFees = async () => {
    const pending = fees.filter(f => f.verification_status !== "APPROVED");
    if (!pending.length) return;
    for (const fee of pending) {
      await adminApiRequest(`/college-admin/academic/fees/${fee.id}`, {
        method: "PATCH",
        body: JSON.stringify({ ...fee, fee_amount: Number(fee.fee_amount), verification_status: "APPROVED" })
      });
    }
    await load();
  };
  const editCourse = async (course: Course) => {
    const course_name = window.prompt("Course name", course.course_name)?.trim();
    if (!course_name || course_name === course.course_name) return;
    const result = await adminApiRequest(`/college-admin/academic/courses/${course.id}`, { method: "PATCH", body: JSON.stringify({ ...course, course_name }) });
    if (result.success) await load(); else setError(result.error || "Could not update course.");
  };
  const editCourseDeadline = async (course: Course) => {
    const admission_deadline_name = window.prompt(
      "Verified admission deadline name",
      course.admission_deadline_name || ""
    );
    if (admission_deadline_name === null) return;
    const admission_deadline = window.prompt(
      "Verified deadline date (YYYY-MM-DD)",
      course.admission_deadline || ""
    );
    if (admission_deadline === null) return;
    const result = await adminApiRequest(`/college-admin/academic/courses/${course.id}`, {
      method: "PATCH",
      body: JSON.stringify({
        ...course,
        admission_deadline_name: admission_deadline_name.trim() || null,
        admission_deadline: admission_deadline.trim() || null,
      }),
    });
    if (result.success) await load();
    else setError(result.error || "Could not update the admission deadline.");
  };
  const editFeeAmount = async (fee: Fee) => {
    const rawAmount = window.prompt("Fee amount", String(fee.fee_amount));
    if (rawAmount === null) return;
    const fee_amount = Number(rawAmount);
    if (!Number.isFinite(fee_amount) || fee_amount < 0) { setError("Enter a valid non-negative fee amount."); return; }
    const result = await adminApiRequest(`/college-admin/academic/fees/${fee.id}`, { method: "PATCH", body: JSON.stringify({ ...fee, fee_amount }) });
    if (result.success) await load(); else setError(result.error || "Could not update fee.");
  };
  const previewImport = async () => {
    if (!importFile) return;
    setError("");
    const body = new FormData(); body.append("file", importFile);
    const result = await adminApiRequest<{ courses: number; fees: number; new_courses: number; records_will_be_created_as: string }>("/college-admin/academic/import/preview", { method: "POST", body });
    if (!result.success || !result.data) { setImportPreview(null); setError(result.error || "CSV validation failed."); return; }
    setImportPreview(result.data);
  };
  const importCatalogue = async () => {
    if (!importFile || !importPreview) return;
    setError("");
    const body = new FormData(); body.append("file", importFile);
    const result = await adminApiRequest<{ courses_created: number; fees_created: number }>("/college-admin/academic/import", { method: "POST", body });
    if (!result.success) { setError(result.error || "Could not import catalogue."); return; }
    setImportFile(null); setImportPreview(null); await load();
  };
  useEffect(() => { void load(); }, []);
  const addCourse = async (event: React.FormEvent) => {
    event.preventDefault(); setError("");
    const result = await adminApiRequest("/college-admin/academic/courses", { method: "POST", body: JSON.stringify({
      course_name: name,
      course_category: category,
      admission_deadline_name: deadlineName.trim() || null,
      admission_deadline: deadlineDate || null,
    }) });
    if (!result.success) { setError(result.error || "Could not save course."); return; }
    setName(""); setDeadlineName(""); setDeadlineDate(""); await load();
  };
  return <main className="max-w-5xl mx-auto p-6 space-y-6">
    <header><h1 className="text-2xl font-semibold">Courses & Fees</h1><p className="text-sm text-gray-500 mt-1">Only courses registered and approved for your college appear in student answers.</p></header>
    <form onSubmit={addCourse} className="rounded-xl border p-4 flex flex-wrap gap-3">
      <input className="min-w-56 flex-1 rounded-lg border bg-transparent px-3 py-2" value={name} onChange={e => setName(e.target.value)} placeholder="Course or branch name" required />
      <select className="rounded-lg border bg-transparent px-3 py-2" value={category} onChange={e => setCategory(e.target.value)}><option>ENGINEERING</option><option>DIPLOMA</option><option>COMPUTER_APPLICATIONS</option><option>POSTGRADUATE</option><option>SCIENCE</option><option>OTHER</option></select>
      <input className="min-w-48 rounded-lg border bg-transparent px-3 py-2" value={deadlineName} onChange={e => setDeadlineName(e.target.value)} placeholder="Verified deadline name (optional)" />
      <input className="rounded-lg border bg-transparent px-3 py-2" type="date" value={deadlineDate} onChange={e => setDeadlineDate(e.target.value)} aria-label="Verified admission deadline date" />
      <button className="rounded-lg bg-indigo-600 px-4 py-2 text-white">Add course</button>
    </form>
    {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    <section className="rounded-xl border p-4 space-y-3"><h2 className="font-semibold">Import catalogue CSV</h2><p className="text-xs text-gray-500">Upload the approved catalogue template. Validation is read-only; imported records are always pending and inactive until separately reviewed.</p><div className="flex flex-wrap items-center gap-3"><input type="file" accept=".csv,text/csv" onChange={e => { setImportFile(e.target.files?.[0] || null); setImportPreview(null); }} aria-label="Academic catalogue CSV"/><button type="button" disabled={!importFile} onClick={previewImport} className="rounded-lg border px-3 py-2 text-sm disabled:opacity-50">Validate CSV</button>{importPreview && <button type="button" onClick={importCatalogue} className="rounded-lg bg-indigo-600 px-3 py-2 text-sm text-white">Import {importPreview.courses} courses and {importPreview.fees} fees as pending</button>}</div>{importPreview && <p role="status" className="text-sm text-green-700">Validation passed: {importPreview.new_courses} new course records and {importPreview.fees} fee records. Nothing has been written yet.</p>}</section>
    <section className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Registered Courses</h2>
        {courses.some(c => c.verification_status !== "APPROVED") && (
          <button type="button" onClick={approveAllCourses} className="rounded-lg bg-green-600 hover:bg-green-700 px-3 py-1.5 text-xs text-white font-medium transition shadow-sm">
            Approve All Courses
          </button>
        )}
      </div>
      {/* Mobile card list */}
      <div className="md:hidden divide-y divide-[var(--border-color)]">
        {courses.map(course => (
          <div key={course.id} className="py-3 space-y-1.5 text-xs">
            <div className="flex items-start justify-between gap-2">
              <span className="font-semibold text-[var(--text-primary)]">{course.course_name}</span>
              <span className="text-[11px] text-[var(--text-secondary)] shrink-0">{course.verification_status}</span>
            </div>
            <div className="text-[var(--text-secondary)]">
              {course.course_category} · {course.active_status ? "Active" : "Inactive"}
            </div>
            <div className="text-[var(--text-muted)]">
              Deadline: {course.admission_deadline_name ? <>{course.admission_deadline_name} · {course.admission_deadline}</> : "Not set"}
            </div>
            <div className="flex flex-wrap gap-3 pt-1">
              <button onClick={() => editCourse(course)} className="text-indigo-500">Edit</button>
              <button onClick={() => editCourseDeadline(course)} className="text-indigo-500">Set deadline</button>
              {course.verification_status !== "APPROVED" && <button onClick={() => setCourseStatus(course, "APPROVED")} className="text-green-600 font-medium">Approve</button>}
              {course.verification_status !== "REJECTED" && <button onClick={() => setCourseStatus(course, "REJECTED")} className="text-red-500">Reject</button>}
            </div>
          </div>
        ))}
      </div>
      {/* Desktop table */}
      <div className="hidden md:block overflow-x-auto">
        <table className="w-full text-sm"><thead><tr className="border-b text-left"><th className="p-3">Course</th><th className="p-3">Category</th><th className="p-3">Admission Deadline</th><th className="p-3">Availability</th><th className="p-3">Verification</th><th className="p-3">Action</th></tr></thead><tbody>{courses.map(course => <tr key={course.id} className="border-b last:border-0"><td className="p-3 font-medium">{course.course_name}</td><td className="p-3">{course.course_category}</td><td className="p-3">{course.admission_deadline_name ? <>{course.admission_deadline_name} · {course.admission_deadline}</> : "Not set"}</td><td className="p-3">{course.active_status ? "Active" : "Inactive"}</td><td className="p-3">{course.verification_status}</td><td className="p-3"><div className="flex flex-wrap gap-3"><button onClick={() => editCourse(course)} className="text-indigo-500">Edit</button><button onClick={() => editCourseDeadline(course)} className="text-indigo-500">Set deadline</button>{course.verification_status !== "APPROVED" && <button onClick={() => setCourseStatus(course, "APPROVED")} className="text-green-700 font-medium">Approve</button>}{course.verification_status !== "REJECTED" && <button onClick={() => setCourseStatus(course, "REJECTED")} className="text-red-600">Reject</button>}</div></td></tr>)}</tbody></table>
      </div>
    </section>
    <form onSubmit={addFee} className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] p-4 space-y-3"><h2 className="font-semibold">Add semester fee</h2><div className="flex flex-wrap gap-3"><select required value={feeCourse} onChange={e => setFeeCourse(e.target.value)} className="w-full sm:w-auto rounded-lg border bg-transparent px-3 py-2"><option value="">Select course</option>{courses.map(c => <option key={c.id} value={c.id}>{c.course_name}</option>)}</select><input required type="number" min="1" max="16" value={semester} onChange={e => setSemester(e.target.value)} className="w-full sm:w-24 rounded-lg border bg-transparent px-3 py-2" aria-label="Semester number"/><input required type="number" min="0" step="0.01" value={amount} onChange={e => setAmount(e.target.value)} placeholder="Fee amount (INR)" className="w-full sm:w-48 rounded-lg border bg-transparent px-3 py-2"/><input value={academicYear} onChange={e => setAcademicYear(e.target.value)} placeholder="Academic year (optional)" className="w-full sm:w-auto rounded-lg border bg-transparent px-3 py-2"/><button className="w-full sm:w-auto rounded-lg bg-indigo-600 px-4 py-2 text-white">Save pending fee</button></div></form>
    <section className="rounded-xl border p-4">
      <div className="flex items-center justify-between mb-3">
        <h2 className="font-semibold">Fee schedules</h2>
        {fees.some(f => f.verification_status !== "APPROVED") && (
          <button type="button" onClick={approveAllFees} className="rounded-lg bg-green-600 hover:bg-green-700 px-3 py-1.5 text-xs text-white font-medium transition shadow-sm">
            Approve All Fees
          </button>
        )}
      </div>
      {fees.length ? <ul className="space-y-3 text-sm">{fees.map(f => <li key={f.id} className="flex flex-wrap items-center justify-between gap-2 border-b pb-2"> <span>{courses.find(c => c.id === f.course_id)?.course_name || "Course"} · {f.semester_number ? `Semester ${f.semester_number}` : f.fee_type} · {f.currency} {f.fee_amount} · {f.academic_year || "Year not set"} · {f.verification_status}</span><span className="flex gap-3"><button onClick={() => editFeeAmount(f)} className="text-indigo-500">Edit</button>{f.verification_status !== "APPROVED" && <button onClick={() => setFeeStatus(f, "APPROVED")} className="text-green-700 font-medium">Approve</button>}{f.verification_status !== "REJECTED" && <button onClick={() => setFeeStatus(f, "REJECTED")} className="text-red-600">Reject</button>}</span></li>)}</ul> : <p className="text-sm text-gray-500">No fee schedules added.</p>}
    </section>
    <section className="rounded-xl border p-4"><h2 className="font-semibold mb-3">Academic change history</h2>{history.length ? <ul className="space-y-2 text-sm">{history.map(item => <li key={item.id} className="border-b pb-2"><strong>{item.change_action}</strong> · {item.entity_type} · {item.entity_id} · {new Date(item.created_at).toLocaleString()}<pre className="mt-1 overflow-auto whitespace-pre-wrap text-xs text-gray-500">{JSON.stringify(item.change_data, null, 2)}</pre></li>)}</ul> : <p className="text-sm text-gray-500">No academic changes recorded.</p>}</section>
    <p className="text-xs text-gray-500">New fees begin pending. Approve records only after checking the official source material. Pending and rejected records are excluded from verified student answers.</p>
  </main>;
}
