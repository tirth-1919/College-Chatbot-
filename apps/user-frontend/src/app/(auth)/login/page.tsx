"use client";

import { useState, useEffect, Suspense } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { authService } from "@/services/auth-service";
import { Lock, Mail, AlertCircle, ArrowRight, Eye, EyeOff } from "lucide-react";

function LoginContent() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(
    searchParams.get("session_expired") === "1" ? "Your session expired. Please sign in again." : null
  );
  const [forgotSent, setForgotSent] = useState(false);

  useEffect(() => {
    try {
      const rememberedEmail = sessionStorage.getItem("remembered_email");
      if (rememberedEmail) {
        setEmail(rememberedEmail);
        setRememberMe(true);
      }
      localStorage.removeItem("remembered_email");
    } catch (error) {
      console.warn("Unable to access temporary remembered login details.", error);
    }
  }, []);

  const performLogin = async (loginEmail: string, loginPass: string) => {
    setError(null);
    setLoading(true);

    const res = await authService.login({ email: loginEmail, password: loginPass });

    setLoading(false);

    if (res.success && res.data) {
      try {
        if (rememberMe) sessionStorage.setItem("remembered_email", loginEmail);
        else sessionStorage.removeItem("remembered_email");
      } catch (error) {
        console.warn("Unable to remember the login email for this tab.", error);
      }
      
      const requestedDestination = searchParams.get("redirect") || "/chat";
      let destination = "/chat";
      try {
        const parsedDestination = new URL(requestedDestination, window.location.origin);
        if (parsedDestination.origin === window.location.origin) {
          destination = `${parsedDestination.pathname}${parsedDestination.search}${parsedDestination.hash}`;
        }
      } catch {}
      window.location.assign(destination);
    } else {
      setError(res.error || "Failed to sign in. Please verify your credentials.");
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    performLogin(email, password);
  };

  const handleForgotPassword = () => {
    if (!email) {
      setError("Please enter your email address to request a reset link.");
      return;
    }
    setForgotSent(true);
    setError(null);
  };

  return (
    <div className="flex items-center justify-center min-h-[calc(100vh-4rem)] px-4">
      <div className="w-full max-w-md p-8 rounded-2xl border border-[#2A2A30] bg-[#111114] shadow-2xl">
        <div className="flex justify-center mb-4">
          <img
            src="/logo.png"
            alt="AI FAQ Chat Bot"
            className="h-20 w-auto object-contain drop-shadow"
          />
        </div>

        <h2 className="text-2xl font-bold tracking-tight mb-2 text-center text-[#F5F5F5]">
          Sign In to Your Account
        </h2>
        <p className="text-xs text-[#A1A1AA] text-center mb-6">
          Access your personal conversation history and verified institutional knowledge
        </p>

        {error && (
          <div className="flex items-center gap-2 p-3 mb-6 rounded-lg bg-[#EF4444]/10 border border-[#EF4444]/30 text-[#EF4444] text-xs">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {forgotSent && (
          <div className="p-3 mb-6 rounded-lg bg-[#10B981]/10 border border-[#10B981]/30 text-[#10B981] text-xs">
            If an account exists for {email}, a password reset link has been dispatched.
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-medium text-[#A1A1AA] mb-1.5">Email Address</label>
            <div className="relative">
              <Mail className="absolute left-3.5 top-3 h-4 w-4 text-[#A1A1AA]" />
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="student@gmail.com"
                className="w-full pl-10 pr-4 py-2.5 rounded-lg bg-[#1F1F23] border border-[#2A2A30] text-[#F5F5F5] placeholder-[#A1A1AA]/50 text-xs focus:outline-none focus:border-[#6366F1] transition"
              />
            </div>
          </div>

          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="block text-xs font-medium text-[#A1A1AA]">Password</label>
              <button
                type="button"
                onClick={handleForgotPassword}
                className="text-[11px] text-[#6366F1] hover:underline"
              >
                Forgot password?
              </button>
            </div>
            <div className="relative">
              <Lock className="absolute left-3.5 top-3 h-4 w-4 text-[#A1A1AA]" />
              <input
                type={showPassword ? "text" : "password"}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••••••"
                className="w-full pl-10 pr-10 py-2.5 rounded-lg bg-[#1F1F23] border border-[#2A2A30] text-[#F5F5F5] placeholder-[#A1A1AA]/50 text-xs focus:outline-none focus:border-[#6366F1] transition"
              />
              <button
                type="button"
                onClick={() => setShowPassword(!showPassword)}
                className="absolute right-3 top-2.5 text-[#A1A1AA] hover:text-[#F5F5F5] transition cursor-pointer"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <div className="flex items-center justify-between text-xs text-[#A1A1AA]">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={rememberMe}
                onChange={(e) => setRememberMe(e.target.checked)}
                className="rounded border-[#2A2A30] bg-[#1F1F23] text-[#6366F1] focus:ring-0"
              />
              <span>Remember this browser</span>
            </label>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 px-4 rounded-lg bg-[#1F1F23] hover:bg-[#2A2A30] border border-[#2A2A30] text-[#F5F5F5] text-xs font-semibold flex items-center justify-center gap-2 transition disabled:opacity-50 mt-2 cursor-pointer"
          >
            {loading ? "Signing In..." : "Sign In with Email"}
            <ArrowRight className="h-4 w-4" />
          </button>
        </form>

        <div className="mt-5 text-center text-xs text-[#A1A1AA]">
          Don&apos;t have an account yet?{" "}
          <Link href="/register" className="text-[#6366F1] hover:underline font-medium">
            Register as a Student
          </Link>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="min-h-[calc(100vh-4rem)] flex items-center justify-center text-xs text-[#A1A1AA]">Loading...</div>}>
      <LoginContent />
    </Suspense>
  );
}
