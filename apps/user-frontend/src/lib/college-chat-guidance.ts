const GREETING_PATTERN =
  /^(hi|hello|hey|good morning|good afternoon|good evening)( there)?[.!?]*$/i;

export function getUnmatchedCollegeReply(prompt: string): string {
  if (GREETING_PATTERN.test(prompt.trim())) {
    return "Hello! I can answer questions using verified information for supported colleges. Which college would you like to ask about?";
  }

  return "I couldn't find a supported college in your message. Verified information is only available for colleges in the directory. If the college isn't listed, its information isn't available yet. Please use its registered name or choose a listed college.";
}
