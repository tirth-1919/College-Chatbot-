"use client";

import React, { useState, ReactNode } from "react";
import { Search, ChevronLeft, ChevronRight, Inbox, X } from "lucide-react";

export interface Column<T> {
  header: string;
  accessorKey?: keyof T;
  cell?: (item: T) => ReactNode;
  className?: string;
  mobileLabel?: string;
}

interface DataTableProps<T> {
  data: T[];
  columns: Column<T>[];
  searchPlaceholder?: string;
  searchFilter?: (item: T, query: string) => boolean;
  pageSize?: number;
  emptyMessage?: string;
  actions?: ReactNode;
  filters?: ReactNode;
}

export function DataTable<T extends Record<string, any>>({
  data,
  columns,
  searchPlaceholder = "Search records...",
  searchFilter,
  pageSize = 10,
  emptyMessage = "No records found matching criteria.",
  actions,
  filters,
}: DataTableProps<T>) {
  const [searchQuery, setSearchQuery] = useState("");
  const [currentPage, setCurrentPage] = useState(1);

  const filteredData = React.useMemo(() => {
    if (!searchQuery.trim()) return data;
    const q = searchQuery.toLowerCase().trim();
    if (searchFilter) {
      return data.filter((item) => searchFilter(item, q));
    }
    return data.filter((item) =>
      Object.values(item).some(
        (val) =>
          val !== null &&
          val !== undefined &&
          String(val).toLowerCase().includes(q)
      )
    );
  }, [data, searchQuery, searchFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredData.length / pageSize));
  const safePage = Math.min(currentPage, totalPages);
  const paginatedData = React.useMemo(() => {
    const start = (safePage - 1) * pageSize;
    return filteredData.slice(start, start + pageSize);
  }, [filteredData, safePage, pageSize]);

  const renderCell = (row: T, col: Column<T>) =>
    col.cell ? col.cell(row) : col.accessorKey ? String(row[col.accessorKey] ?? "") : null;

  return (
    <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-panel)] overflow-hidden">
      {/* Search, Filters and Action Toolbar */}
      <div className="p-3 sm:p-4 border-b border-[var(--border-color)] flex flex-col lg:flex-row lg:items-center justify-between gap-3 bg-[var(--bg-panel)]">
        <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 flex-1 min-w-0">
          <div className="relative w-full sm:max-w-xs">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-[var(--text-muted)] pointer-events-none" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => {
                setSearchQuery(e.target.value);
                setCurrentPage(1);
              }}
              placeholder={searchPlaceholder}
              className="w-full bg-[var(--bg-input)] border border-[var(--border-color)] rounded-lg pl-9 pr-8 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:outline-none focus:border-indigo-500 transition min-h-[38px]"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => {
                  setSearchQuery("");
                  setCurrentPage(1);
                }}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
          {filters && <div className="flex flex-wrap items-center gap-2">{filters}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div>}
      </div>

      {/* Mobile Card View (< md) — readable without horizontal scroll or hidden columns */}
      <div className="md:hidden divide-y divide-[var(--border-color)]">
        {paginatedData.length > 0 ? (
          paginatedData.map((row, rowIdx) => (
            <div key={rowIdx} className="p-4 space-y-2.5 bg-[var(--bg-panel)]">
              {columns.map((col, colIdx) => {
                const content = renderCell(row, col);
                const label = col.mobileLabel || col.header;
                return (
                  <div
                    key={colIdx}
                    className="flex items-start justify-between gap-3 text-xs"
                  >
                    <span className="text-[11px] font-medium text-[var(--text-muted)] uppercase tracking-wider shrink-0 pt-0.5">
                      {label}
                    </span>
                    <div className="text-right text-[var(--text-primary)] min-w-0 break-words">
                      {content}
                    </div>
                  </div>
                );
              })}
            </div>
          ))
        ) : (
          <div className="py-12 px-4 text-center text-[var(--text-muted)] text-xs">
            <div className="flex flex-col items-center justify-center">
              <Inbox className="h-8 w-8 text-[var(--text-muted)] mb-2 opacity-60" />
              <span>{emptyMessage}</span>
            </div>
          </div>
        )}
      </div>

      {/* Desktop / Tablet Table View (md+) */}
      <div className="hidden md:block overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="bg-[var(--bg-input)] text-[var(--text-secondary)] uppercase tracking-wider text-[10px] font-semibold border-b border-[var(--border-color)]">
            <tr>
              {columns.map((col, idx) => (
                <th key={idx} className={`px-4 py-3 whitespace-nowrap ${col.className || ""}`}>
                  {col.header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-color)] text-[var(--text-primary)]">
            {paginatedData.length > 0 ? (
              paginatedData.map((row, rowIdx) => (
                <tr key={rowIdx} className="hover:bg-[var(--hover-subtle)]/40 transition">
                  {columns.map((col, colIdx) => (
                    <td key={colIdx} className={`px-4 py-3.5 align-middle ${col.className || ""}`}>
                      {renderCell(row, col)}
                    </td>
                  ))}
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={columns.length} className="py-12 text-center text-[var(--text-muted)]">
                  <div className="flex flex-col items-center justify-center">
                    <Inbox className="h-8 w-8 text-[var(--text-muted)] mb-2 opacity-60" />
                    <span>{emptyMessage}</span>
                  </div>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* Pagination Footer */}
      {totalPages > 1 && (
        <div className="p-3 sm:p-4 border-t border-[var(--border-color)] flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-[var(--text-secondary)] bg-[var(--bg-panel)]">
          <span>
            Showing {(safePage - 1) * pageSize + 1} -{" "}
            {Math.min(safePage * pageSize, filteredData.length)} of {filteredData.length} entries
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              disabled={safePage === 1}
              aria-label="Previous page"
              className="p-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-input)] hover:bg-[var(--hover-subtle)] disabled:opacity-40 disabled:cursor-not-allowed transition min-h-[36px] min-w-[36px] flex items-center justify-center"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <span className="px-2 whitespace-nowrap">
              Page {safePage} of {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
              disabled={safePage === totalPages}
              aria-label="Next page"
              className="p-2 rounded-lg border border-[var(--border-color)] bg-[var(--bg-input)] hover:bg-[var(--hover-subtle)] disabled:opacity-40 disabled:cursor-not-allowed transition min-h-[36px] min-w-[36px] flex items-center justify-center"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
