# AI FAQ College Chat Bot

An enterprise-grade, multi-tenant AI-powered college information SaaS platform. Students and visitors can ask questions regarding courses, admissions, fees, hostel, faculty, and departments, receiving accurate answers grounded strictly in official college websites, verified PDF documents, and college-admin approved knowledge bases with source citations and verification badges.

---

## Quick Start (One Command / Start Button)

You can launch all applications concurrently (PostgreSQL, Redis, FastAPI backend on port 8000, Celery worker and Beat scheduler, Student portal on port 3000, and Admin portal on port 3001) using any of the following methods:

### Method 1: Standard `npm run dev` (Recommended)
From the project root directory, run:
```bash
npm run dev
```
This command:
- Starts PostgreSQL, Redis, Backend API, Celery Worker, and Beat scheduler via Docker Compose
- Starts Student and Admin frontends locally
- Auto-opens browser with auto-login URLs

### Method 2: Windows One-Click Start Button
Double-click `start.bat` in File Explorer, or run:
```cmd
start.bat
```

### Method 3: PowerShell Runner
```powershell
powershell scripts/run_dev.ps1
```

### Targeted Execution
- Run all services with Docker: `npm run dev`
- Run all services without browser auto-open: `npm run dev:no-open`
- Run without Docker (local Python required): `npm run dev:no-docker`
- Run only Backend API (local): `npm run dev:backend`
- Run only Worker (local): `npm run dev:worker`
- Run only Student Portal: `npm run dev:user`
- Run only Admin Portal: `npm run dev:admin`
- Install all dependencies: `npm run install:all`

---

## Port Allocation Matrix

| Application | Technology | URL | Description |
| :--- | :--- | :--- | :--- |
| **PostgreSQL** | pgvector/pgvector:pg17 | localhost:5432 | Database with pgvector extension (Docker) |
| **Redis** | redis:7-alpine | localhost:6379 | Celery broker & cache (Docker) |
| **Backend API** | FastAPI / Python | [http://localhost:8000](http://localhost:8000) | REST API, Multi-tenant guard, pgvector search (Docker) |
| **Swagger Docs** | OpenAPI | [http://localhost:8000/docs](http://localhost:8000/docs) | Interactive API exploration |
| **Celery Worker** | Celery | Running in Docker | Background task processing (crawling, OCR, embeddings, session archiving, and conversation summaries) |
| **Student Web** | Next.js 14+ | [http://localhost:3000](http://localhost:3000) | Student chatbot, college selector, saved answers, prior-conversation suggestions, evidence-checked reuse for similar questions, and local typing-language detection |
| **Admin Web** | Next.js 14+ | [http://localhost:3001](http://localhost:3001) | College Admin & Super Admin governance |

---

## High-Level System Architecture

```
[ Student / User Browser ]           [ College Admin & Super Admin Browser ]
           │                                            │
           ▼                                            ▼
   apps/user-frontend                           apps/admin-frontend
 (Next.js 14+ App Router)                     (Next.js 14+ App Router)
           │                                            │
           └─────────────────────┬──────────────────────┘
                                 ▼
                     FastAPI Backend (REST API /v1)
                                 │
         ┌───────────────────────┼───────────────────────┐
         ▼                       ▼                       ▼
   Authentication          Multi-Tenant              RAG Engine
   & RBAC Guard           Enforcement Layer       (Hybrid Retrieval)
         │                       │                       │
         ├───────────────────────┴───────────────────────┤
         ▼                                               ▼
  Supabase PostgreSQL                           AI Providers Layer
  (pgvector + Tables + RLS)                     - Google Gemini API (Primary)
         ▲                                      - Backup Fallback Provider
         │
   Supabase Storage (Private PDFs)
         ▲
         │
  Celery Background Workers (Redis Broker)
  - Playwright & HTTPX Website Crawler
  - PyMuPDF, pdfplumber & Tesseract OCR
  - Chunking & Vector Embedding Pipeline
  - Tenant-scoped conversation summaries and scheduled session archiving
```

---

## Documentation Links

- [System Architecture Specification](docs/ARCHITECTURE.md)
- [Database Schema & ER Diagram](docs/DATABASE_SCHEMA.md)
- [Use Case Specifications](docs/USE_CASES.md)
- [Phase Implementation Roadmap](docs/ROADMAP.md)
