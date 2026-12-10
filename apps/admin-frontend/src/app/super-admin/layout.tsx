"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useAdminAuth } from "@/hooks/use-admin-auth";
import { AdminSidebar } from "@/components/AdminSidebar";
import { AdminNavbar } from "@/components/AdminNavbar";

export default function SuperAdminLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const { admin, isAuthenticated, isLoading } = useAdminAuth();
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);

  useEffect(() => {
    document.body.style.overflow = isMobileMenuOpen ? "hidden" : "";
    return () => {
      document.body.style.overflow = "";
    };
  }, [isMobileMenuOpen]);

  useEffect(() => {
    if (!isLoading) {
      if (!isAuthenticated) {
        router.push("/login");
      } else if (admin?.role !== "SUPER_ADMIN") {
        router.push("/college-admin/dashboard");
      }
    }
  }, [isAuthenticated, admin, isLoading, router]);

  if (isLoading) {
    return (
      <div className="min-h-screen bg-[#0B0B0D] flex items-center justify-center text-xs text-[#A1A1AA]">
        <div className="flex flex-col items-center gap-3">
          <div className="w-6 h-6 border-2 border-[#6366F1] border-t-transparent rounded-full animate-spin" />
          <span>Authenticating platform administrator...</span>
        </div>
      </div>
    );
  }

  if (!isAuthenticated || admin?.role !== "SUPER_ADMIN") {
    return null;
  }

  return (
    <div className="flex dvh-screen bg-[var(--bg-main)] overflow-hidden">
      {/* Sidebar navigation */}
      <AdminSidebar mobileOpen={isMobileMenuOpen} onCloseMobile={() => setIsMobileMenuOpen(false)} />

      {/* Main content body */}
      <div className="flex-1 flex flex-col min-w-0 overflow-hidden">
        <AdminNavbar onOpenMenu={() => setIsMobileMenuOpen(true)} />
        <main className="flex-1 overflow-y-auto p-3 sm:p-4 lg:p-6 xl:p-8 bg-[var(--bg-main)]">
          {children}
        </main>
      </div>
    </div>
  );
}

