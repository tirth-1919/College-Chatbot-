"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/hooks/use-auth";
import {
  MessageSquare,
  Building2,
  User,
  LogOut,
  ShieldCheck,
  Clock,
  Menu,
  X,
} from "lucide-react";
import { ThemeToggle } from "@/components/ThemeToggle";

export function Navbar() {
  const pathname = usePathname();
  const { user, isAuthenticated, logout } = useAuth();
  const [mounted, setMounted] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  // When on the chatbot page (/chat), hide the top navigation bar completely (ChatGPT layout)
  if (pathname === "/chat" || pathname?.startsWith("/chat")) {
    return null;
  }

  return (
    <nav className="border-b border-[var(--border-color)] bg-[var(--bg-sidebar)]/90 backdrop-blur-md sticky top-0 z-50">
      <div className="max-w-7xl mx-auto px-3 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-2">
        <Link href="/" className="flex items-center gap-2.5 min-w-0">
          <img
            src="/logo-icon.png"
            alt="AI FAQ Chat Bot Logo"
            className="h-8 w-8 sm:h-9 sm:w-9 object-contain shrink-0 transition-transform hover:scale-105"
          />
          <span className="font-semibold text-base sm:text-lg text-[var(--text-primary)] tracking-tight truncate">
            AI FAQ Chat Bot
          </span>
        </Link>

        {/* Desktop Navigation */}
        <div className="hidden md:flex items-center gap-5">
          <Link
            href="/colleges"
            className="flex items-center gap-1.5 text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition"
          >
            <Building2 className="h-4 w-4" />
            <span>Colleges</span>
          </Link>
          <Link
            href="/chat"
            className="flex items-center gap-1.5 text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition"
          >
            <MessageSquare className="h-4 w-4" />
            <span>Chatbot</span>
          </Link>
          <Link
            href="/register-college/"
            className="flex items-center gap-1.5 text-sm text-[var(--text-secondary)] hover:text-indigo-500 transition"
          >
            <ShieldCheck className="h-4 w-4 text-indigo-500" />
            <span>Register Institution</span>
          </Link>
          <Link
            href="/registration-status"
            className="hidden lg:flex items-center gap-1.5 text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition"
          >
            <Clock className="h-4 w-4" />
            <span>Track Status</span>
          </Link>

          {!mounted ? (
            <div className="flex items-center gap-3 min-w-[120px] justify-end" />
          ) : isAuthenticated ? (
            <div className="flex items-center gap-2.5">
              <Link
                href="/dashboard"
                className="flex items-center gap-1.5 text-sm text-[var(--text-primary)] bg-[var(--bg-input)] px-3 py-1.5 rounded-lg border border-[var(--border-color)] hover:bg-[var(--hover-subtle)] transition"
              >
                <User className="h-4 w-4 text-indigo-500" />
                <span>{user?.full_name?.split(" ")[0] || "Account"}</span>
              </Link>
              <button
                type="button"
                onClick={logout}
                className="p-2 rounded-lg text-[var(--text-secondary)] hover:text-red-500 hover:bg-red-500/10 transition flex items-center gap-1"
                title="Logout"
                aria-label="Logout"
              >
                <LogOut className="h-4 w-4" />
              </button>
              <ThemeToggle />
            </div>
          ) : (
            <div className="flex items-center gap-2.5">
              <Link
                href="/login"
                className="text-sm text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition px-3 py-1.5"
              >
                Sign In
              </Link>
              <Link
                href="/register"
                className="text-sm text-white bg-indigo-600 hover:bg-indigo-700 transition px-3.5 py-2 rounded-lg font-medium"
              >
                Get Started
              </Link>
              <ThemeToggle />
            </div>
          )}
        </div>

        {/* Mobile Controls */}
        <div className="flex md:hidden items-center gap-2 shrink-0">
          <ThemeToggle />
          <button
            type="button"
            onClick={() => setMobileOpen((prev) => !prev)}
            aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
            aria-expanded={mobileOpen}
            className="h-11 w-11 flex items-center justify-center rounded-xl border border-[var(--border-color)] bg-[var(--bg-input)] text-[var(--text-primary)]"
          >
            {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </div>
      </div>

      {/* Mobile Drawer Menu */}
      {mobileOpen && (
        <div className="md:hidden border-t border-[var(--border-color)] bg-[var(--bg-sidebar)] px-4 py-3 space-y-2 shadow-lg">
          <Link
            href="/colleges"
            className="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
          >
            <Building2 className="h-4 w-4 text-indigo-500" />
            <span>Colleges</span>
          </Link>
          <Link
            href="/chat"
            className="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
          >
            <MessageSquare className="h-4 w-4 text-indigo-500" />
            <span>Chatbot</span>
          </Link>
          <Link
            href="/register-college/"
            className="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
          >
            <ShieldCheck className="h-4 w-4 text-indigo-500" />
            <span>Register Institution</span>
          </Link>
          <Link
            href="/registration-status"
            className="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm text-[var(--text-primary)] hover:bg-[var(--hover-subtle)]"
          >
            <Clock className="h-4 w-4 text-indigo-500" />
            <span>Track Status</span>
          </Link>

          <div className="h-px bg-[var(--border-color)] my-2" />

          {mounted && isAuthenticated ? (
            <div className="flex items-center justify-between gap-2 pt-1">
              <Link
                href="/dashboard"
                className="flex-1 flex items-center justify-center gap-2 px-3 py-2.5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-input)] text-sm font-medium text-[var(--text-primary)]"
              >
                <User className="h-4 w-4 text-indigo-500" />
                <span>{user?.full_name?.split(" ")[0] || "Dashboard"}</span>
              </Link>
              <button
                type="button"
                onClick={logout}
                className="px-4 py-2.5 rounded-xl border border-red-500/30 bg-red-500/10 text-red-500 text-sm font-medium flex items-center gap-1.5"
              >
                <LogOut className="h-4 w-4" />
                <span>Logout</span>
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2 pt-1">
              <Link
                href="/login"
                className="flex items-center justify-center px-3 py-2.5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-input)] text-sm font-medium text-[var(--text-primary)]"
              >
                Sign In
              </Link>
              <Link
                href="/register"
                className="flex items-center justify-center px-3 py-2.5 rounded-xl bg-indigo-600 text-white text-sm font-medium"
              >
                Get Started
              </Link>
            </div>
          )}
        </div>
      )}
    </nav>
  );
}
