# Pillow CVE-2026-137940 reachability review

**Reviewed:** 2026-12-30
**Dependency status:** Affected; no patched Pillow release is available from PyPI.
**Application reachability:** The vulnerable `PIL.ImageMath` integer divide and modulo operations are not called by this application.

## Advisory and upstream patch

GitHub's Pillow advisory lists versions through 13.0.0 as affected and 13.1.0
as patched. The defect is in `ImageMath` mode-I integer division and modulo:
`INT32_MIN / -1` and `INT32_MIN % -1` overflow a signed 32-bit integer and can
raise a hardware exception.

Pillow PR [#10641](https://github.com/python-pillow/Pillow/pull/10641) was
merged on 2026-11-27. Upstream commit
[`f1d7ae17507a9131ee5f7599dd045a6ef4d40e08`](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08)
guards the two arithmetic cases and adds upstream unit coverage. This review
does not vendor or locally patch that C extension.

The current PyPI JSON endpoint reports 13.0.0 as the latest Pillow release;
the `13.1.0` JSON endpoint returns HTTP 404. `pip index versions Pillow` also
lists no 13.1.0 package. The backend requirement remains
`Pillow>=13.0.0,<14.0.0`; no package version was invented or pinned to an
unpublished release.

## Application call paths

The repository has no `PIL.ImageMath`, `ImageMath.lambda_eval`,
`ImageMath.unsafe_eval`, or equivalent `ImageMath` invocation.

The gallery upload route accepts attacker-controlled image bytes and calls
`PIL.Image.open` in `_detect_gallery_image`. It then allows only PNG, JPEG and
WebP. A TIFF is rejected before `verify()` and is never accepted for storage.
Opening the image header is not the vulnerable operation: the advisory
requires the application to execute ImageMath integer division or modulo on
pixels from a mode-I image.

PDF/OCR is a separate route. PyMuPDF parses an uploaded PDF and renders scanned
pages to a `Pixmap`. The OCR wrapper converts that pixmap to a PNG byte stream
with `Pixmap.tobytes("png")`, opens the generated PNG with Pillow and passes
the image to Tesseract. It does not preserve a TIFF mode-I image or execute
ImageMath arithmetic. Regression tests cover rejection of a crafted mode-I
TIFF at the gallery boundary and a PDF embedding that TIFF through the
PyMuPDF-to-PNG OCR path.

Resource limits are also applied on both image paths. Gallery uploads are
limited to 5 MiB and 30 million pixels and only PNG, JPEG and WebP are accepted.
PDF uploads are limited to 50 MiB and 500 pages. OCR page rendering reduces
the nominal 200 DPI as needed to stay within a 16-million-pixel raster budget;
pages that would require less than 72 DPI skip OCR and remain subject to the
document pipeline's existing incomplete-evidence failure checks. The OCR
wrapper rejects oversized pixmaps before Pillow serialization, and each
Tesseract call retains its 60-second timeout. Oversized-image failures return
an explicit OCR error instead of entering OCR processing.

These controls establish non-reachability of this specific ImageMath defect
in the reviewed application paths; they do not patch Pillow or claim that
other Pillow vulnerabilities are unreachable.

## Audit result and follow-up

`pip-audit -r backend/requirements.txt` and
`pip-audit -r backend/requirements-dev.txt` report Pillow 13.0.0 for
CVE-2026-137940. A fresh PyPI metadata request during this review returned
13.0.0 as latest and HTTP 404 for the 13.1.0 release; `pip index versions`
also showed no 13.1.0 package. The finding remains unresolved: no
`pip-audit` ignore was added, CI security checks were not weakened, and the
application mitigations above do not patch the dependency. Re-run both audits
and update to the official fixed package once it is published and installable.

Sources: [Pillow advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9),
[upstream fix PR](https://github.com/python-pillow/Pillow/pull/10641),
[PyPI package](https://pypi.org/project/pillow/).
