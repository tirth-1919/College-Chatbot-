"use client";

import { useEffect, useState } from "react";
import { adminApiRequest, resolveApiAssetUrl } from "@/lib/api-client";

type GalleryImage = { id: string; image_url: string; image_title: string; image_description?: string; image_category: string; source_url?: string; verification_status: string; is_active: boolean; event_name?: string; event_date?: string; storage_managed?: boolean };

export default function CollegeGalleryPage() {
  const [images, setImages] = useState<GalleryImage[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState(""); const [url, setUrl] = useState(""); const [eventName, setEventName] = useState(""); const [eventDate, setEventDate] = useState(""); const [category, setCategory] = useState("CAMPUS"); const [error, setError] = useState("");
  const load = async () => { const r = await adminApiRequest<GalleryImage[]>("/college-admin/academic/images"); if (r.success && r.data) setImages(r.data.map(image => ({ ...image, image_url: resolveApiAssetUrl(image.image_url) || image.image_url }))); else setError(r.error || "Could not load gallery."); };
  useEffect(() => { void load(); }, []);
  const add = async (e: React.FormEvent) => { e.preventDefault(); setError(""); let r; if (file) { const body = new FormData(); body.append("file", file); body.append("image_title", title); body.append("image_category", category); body.append("event_name", eventName); if (eventDate) body.append("event_date", eventDate); r = await adminApiRequest("/college-admin/academic/images/upload", { method: "POST", body }); } else if (url) { r = await adminApiRequest("/college-admin/academic/images", { method: "POST", body: JSON.stringify({ image_url: url, source_url: url, image_title: title, image_category: category, event_name: eventName || null, event_date: eventDate || null }) }); } else { setError("Choose an image file or enter an image URL."); return; } if (!r.success) { setError(r.error || "Could not add image."); return; } setTitle(""); setUrl(""); setFile(null); setEventName(""); setEventDate(""); await load(); };
  const review = async (image: GalleryImage, verification_status: "APPROVED" | "REJECTED", is_active: boolean) => { const r = await adminApiRequest(`/college-admin/academic/images/${image.id}`, { method: "PATCH", body: JSON.stringify({ image_url: image.image_url, source_url: image.source_url || image.image_url, image_title: image.image_title, image_description: image.image_description, image_category: image.image_category, event_name: image.event_name, event_date: image.event_date, verification_status, is_active }) }); if (r.success) await load(); else setError(r.error || "Could not update image review."); };
  const replaceFile = async (image: GalleryImage, nextFile: File) => { const body = new FormData(); body.append("file", nextFile); const r = await adminApiRequest(`/college-admin/academic/images/${image.id}/upload`, { method: "PUT", body }); if (!r.success) setError(r.error || "Could not replace image."); else await load(); };
  const removeImage = async (image: GalleryImage) => { const r = await adminApiRequest(`/college-admin/academic/images/${image.id}`, { method: "DELETE" }); if (!r.success) setError(r.error || "Could not delete image."); else await load(); };
  const approveAllImages = async () => {
    const unapproved = images.filter(img => !img.is_active || img.verification_status !== "APPROVED");
    if (!unapproved.length) return;
    for (const image of unapproved) {
      await adminApiRequest(`/college-admin/academic/images/${image.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          image_url: image.image_url,
          source_url: image.source_url || image.image_url,
          image_title: image.image_title,
          image_description: image.image_description,
          image_category: image.image_category,
          event_name: image.event_name,
          event_date: image.event_date,
          verification_status: "APPROVED",
          is_active: true
        })
      });
    }
    await load();
  };
  return <main className="max-w-6xl mx-auto p-6 space-y-6">
    <header className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold">College Image Gallery</h1>
        <p className="text-sm text-gray-500 mt-1">Upload PNG, JPEG, or WebP files, or add an authorized external image URL. Add an event name to make event photos searchable. Only approved, active images appear in chat.</p>
      </div>
      {images.some(img => !img.is_active || img.verification_status !== "APPROVED") && (
        <button type="button" onClick={approveAllImages} className="self-start sm:self-auto rounded-lg bg-green-600 hover:bg-green-700 px-3.5 py-2 text-xs font-medium text-white transition shadow-sm">
          Approve All Images
        </button>
      )}
    </header>
    <form onSubmit={add} className="rounded-xl border p-4 flex flex-wrap gap-3"><input required value={title} onChange={e => setTitle(e.target.value)} placeholder="Image caption" className="min-w-48 flex-1 rounded-lg border bg-transparent px-3 py-2"/><input type="file" accept="image/png,image/jpeg,image/webp" onChange={e => setFile(e.target.files?.[0] || null)} className="min-w-64 flex-[2] rounded-lg border bg-transparent px-3 py-2"/><span className="self-center text-xs text-gray-500">or</span><input type="url" value={url} onChange={e => setUrl(e.target.value)} placeholder="External image URL" className="min-w-64 flex-[2] rounded-lg border bg-transparent px-3 py-2"/><input value={eventName} onChange={e => setEventName(e.target.value)} placeholder="Event name (optional)" className="min-w-48 flex-1 rounded-lg border bg-transparent px-3 py-2"/><input type="date" value={eventDate} onChange={e => setEventDate(e.target.value)} aria-label="Event date (optional)" className="rounded-lg border bg-transparent px-3 py-2"/><select value={category} onChange={e => setCategory(e.target.value)} className="rounded-lg border bg-transparent px-3 py-2">{["CAMPUS","COLLEGE_BUILDING","ENTRANCE","LIBRARY","LABORATORY","CLASSROOM","AUDITORIUM","HOSTEL","CANTEEN","SPORTS","ADMISSIONS","EVENTS","TECHNICAL_FESTIVAL","CULTURAL_FESTIVAL","WORKSHOP","SEMINAR","DEPARTMENT","FACULTY","OTHER"].map(c => <option key={c}>{c}</option>)}</select><button className="rounded-lg bg-indigo-600 px-4 py-2 text-white">Add for review</button></form>
    {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
    <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{images.map(image => <article key={image.id} className="overflow-hidden rounded-xl border"><img src={image.image_url} alt={image.image_title} loading="lazy" className="aspect-[4/3] w-full object-cover"/><div className="p-3"><h2 className="font-medium">{image.image_title}</h2><p className="text-xs text-gray-500 mt-1">{image.image_category} · {image.verification_status} · {image.is_active ? "Published" : "Not published"}</p>{image.source_url && <a href={image.source_url} target="_blank" rel="noreferrer" className="text-xs text-indigo-500 break-all">View source</a>}<div className="mt-3 flex gap-3">{image.is_active ? <button onClick={() => review(image, "APPROVED", false)} className="rounded-lg border px-3 py-1.5 text-xs">Unpublish</button> : <button onClick={() => review(image, "APPROVED", true)} className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs text-white">Approve and publish</button>}{image.verification_status !== "REJECTED" && <button onClick={() => review(image, "REJECTED", false)} className="rounded-lg border border-red-500/40 px-3 py-1.5 text-xs text-red-600">Reject</button>}</div><div className="mt-3 flex flex-wrap gap-3"><label className="cursor-pointer rounded-lg border px-3 py-1.5 text-xs">Replace file<input aria-label={`Replace ${image.image_title}`} type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" onChange={e => { const selected = e.target.files?.[0]; if (selected) void replaceFile(image, selected); e.currentTarget.value = ""; }}/></label><button onClick={() => void removeImage(image)} className="rounded-lg border border-red-500/40 px-3 py-1.5 text-xs text-red-600">Delete</button></div><div className="mt-3 flex flex-wrap gap-3"><label className="cursor-pointer rounded-lg border px-3 py-1.5 text-xs">Replace file<input aria-label={`Replace ${image.image_title}`} type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" onChange={e => { const selected = e.target.files?.[0]; if (selected) void replaceFile(image, selected); e.currentTarget.value = ""; }}/></label><button onClick={() => void removeImage(image)} className="rounded-lg border border-red-500/40 px-3 py-1.5 text-xs text-red-600">Delete</button></div></div></article>)}</section>
  </main>;
}
