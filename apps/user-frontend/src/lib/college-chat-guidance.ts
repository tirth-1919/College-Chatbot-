const GREETING_PATTERN =
  /^(hi|hello|hey|namaste|namaskar|kem cho|good morning|good afternoon|good evening)( there)?[.!?]*$/i;

export function getUnmatchedCollegeReply(prompt: string, lang: string = "en"): string {
  if (GREETING_PATTERN.test(prompt.trim())) {
    if (lang === "hi") {
      return "नमस्ते! मैं सत्यापित कॉलेज जानकारी के साथ आपके प्रश्नों का उत्तर दे सकता हूँ। आप किस कॉलेज के बारे में पूछना चाहते हैं?";
    }
    if (lang === "gu") {
      return "નમસ્તે! હું ચકાસાયેલ કોલેજ માહિતી સાથે તમારા પ્રશ્નોના જવાબ આપી શકું છું. તમે કઈ કોલેજ વિશે પૂછવા માંગો છો?";
    }
    if (lang === "hinglish") {
      return "Namaste! Main verified college info ke saath aapke questions ka jawab de sakta hoon. Aap kis college ke baare mein puchna chahte hain?";
    }
    return "Hello! I can answer questions using verified information for supported colleges. Which college would you like to ask about?";
  }

  if (lang === "hi") {
    return "आपके संदेश में कोई पंजीकृत कॉलेज नहीं मिला। कृपया सूचीबद्ध कॉलेज का नाम चुनें या यदि आपका कॉलेज सूची में नहीं है तो पंजीकरण अनुरोध सबमिट करें।";
  }
  if (lang === "gu") {
    return "તમારા સંદેશમાં કોઈ નોંધાયેલ કોલેજ મળી નથી. કૃપા કરીને સૂચિબદ્ધ કોલેજ પસંદ કરો અથવા જો તમારી કોલેજ સૂચિમાં ન હોય તો નોંધણી વિનંતી સબમિટ કરો.";
  }
  if (lang === "hinglish") {
    return "Aapke message mein koi registered college nahi mila. Please listed college select karein ya agar college listed nahi hai toh registration request submit karein.";
  }
  return "I couldn't find a supported college in your message. Verified information is only available for colleges in the directory. If the college isn't listed, its information isn't available yet. Please use its registered name or choose a listed college.";
}
