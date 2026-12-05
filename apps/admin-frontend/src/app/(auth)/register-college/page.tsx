import React from "react";
import { CANONICAL_COLLEGE_REGISTRATION_URL } from "@/lib/registration-links";

export default function RegisterCollegeRedirect() {
  return (
    <>
      <meta
        httpEquiv="refresh"
        content={`0;url=${CANONICAL_COLLEGE_REGISTRATION_URL}`}
      />
      <main className="flex min-h-screen items-center justify-center p-6 text-center">
        <p>
          Redirecting to the college registration form.{" "}
          <a
            href={CANONICAL_COLLEGE_REGISTRATION_URL}
            className="text-[#6366F1] underline"
          >
            Continue to registration
          </a>
        </p>
      </main>
    </>
  );
}
