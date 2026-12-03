"use client";

import { Sparkles } from "lucide-react";

interface FollowUpSuggestionsProps {
  suggestions: string[];
  onSelect: (question: string) => void;
  isLoading?: boolean;
}

export function FollowUpSuggestions({
  suggestions,
  onSelect,
  isLoading = false,
}: FollowUpSuggestionsProps) {
  if (!suggestions || suggestions.length === 0 || isLoading) return null;

  return (
    <div className="flex flex-col gap-2 mt-3 ml-11 mb-1">
      <div className="flex items-center gap-1.5 text-[11px] text-[#A1A1AA]">
        <Sparkles className="h-3 w-3 text-[#6366F1]" />
        <span>Ask a follow-up</span>
      </div>
      <div className="flex flex-wrap gap-2">
        {suggestions.map((suggestion, index) => (
          <button
            key={index}
            type="button"
            onClick={() => onSelect(suggestion)}
            className="
              inline-flex items-center px-3 py-1.5
              rounded-full text-xs font-medium
              bg-[#6366F1]/10 text-[#818CF8]
              border border-[#6366F1]/30
              hover:bg-[#6366F1]/20 hover:text-[#A5B4FC] hover:border-[#6366F1]/50
              active:scale-[0.97]
              transition-all duration-150 cursor-pointer
              max-w-[280px] text-left leading-snug
            "
          >
            {suggestion}
          </button>
        ))}
      </div>
    </div>
  );
}
