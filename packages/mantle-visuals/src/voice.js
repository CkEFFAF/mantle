// Narration (docs/specs/0012 §4d, m31 §4.9): every step has a spoken line, the picture waits for the
// voice, and cues circle things when the voice reaches a word ("说到哪儿圈到哪儿").
//
// Engines: the browser's speechSynthesis (default, free, offline); inside Mantle the host can supply
// audio from a speech API (via the model gateway, cached by text hash) or a local voice model on a device.
// Nothing here calls a network: it prepares text, timings and cues; players and hosts do the speaking.

export const CHARS_PER_SECOND = 4.4; // Chinese at rate 1.0; Latin letters count ~0.45 of a character
export const MAX_SPEEDUP = 1.12;     // a long line is sped up at most 12%, then the next step waits
export const GAP_S = 0.35;           // breath between lines

const READ = [
  [/\[\[[^|\n]+?\|([^\]\n]+)\]\]/g, "$1"],
  [/√\s*d\s*[ₖk]/g, "根号 d k"],
  [/√\s*([A-Za-z0-9]+)/g, "根号 $1"],
  [/([A-Za-z])ᵀ/g, "$1 转置"],
  [/ᵀ/g, " 转置"],
  [/d\s*ₖ/g, "d k"],
  [/([A-Za-z])ₖ/g, "$1 k"],
  [/([A-Za-z])ᵢ/g, "$1 i"],
  [/([A-Za-z])ⱼ/g, "$1 j"],
  [/²/g, " 平方"],
  [/³/g, " 立方"],
  [/≤/g, "小于等于"],
  [/≥/g, "大于等于"],
  [/≠/g, "不等于"],
  [/≈/g, "约等于"],
  [/×/g, " 乘 "],
  [/÷/g, " 除以 "],
  [/·/g, " 点乘 "],
  [/→/g, "，然后，"],
  [/←/g, "，来自，"],
  [/∑/g, "求和"],
  [/∞/g, "无穷"],
  [/\bmin\s*\(/g, "取较小值（"],
  [/\bmax\s*\(/g, "取较大值（"],
  [/\bO\(([^)]+)\)/g, "大 O $1"],
  [/_{2,}/g, "空格"],
];

// Text as it should be read aloud.
export function speakable(text) {
  let s = String(text || "");
  for (const [re, to] of READ) s = s.replace(re, to);
  return s.replace(/\s+/g, " ").trim();
}

function weight(text) {
  let n = 0;
  for (const ch of String(text)) n += /[⺀-￿]/.test(ch) ? 1 : /[A-Za-z0-9]/.test(ch) ? 0.45 : /[，。！？、；：,.!?;:]/.test(ch) ? 0.6 : 0.15;
  return n;
}
// Estimated speaking time (seconds) of a line at a rate.
export function estimate(text, rate = 1) {
  return weight(speakable(text)) / (CHARS_PER_SECOND * Math.max(0.5, rate));
}

// A stable key for caching generated audio (same text, voice and rate → same file).
export function audioKey(text, voice = "", rate = 1) {
  const src = `${speakable(text)}␟${voice}␟${Math.round(rate * 100)}`;
  let h1 = 0x811c9dc5, h2 = 0x01000193;
  for (let i = 0; i < src.length; i++) { const c = src.charCodeAt(i); h1 = Math.imul(h1 ^ c, 16777619); h2 = Math.imul(h2 ^ c, 2246822519); }
  return (h1 >>> 0).toString(16).padStart(8, "0") + (h2 >>> 0).toString(16).padStart(8, "0");
}

// The narration of a visual: one line per step (step.narrate, else step.say), plus the in-figure
// question when there is one; cues carry the character offset where they fire in the spoken text.
export function narration(spec, { explanation = null, fromExplanation = false, voice = "", rate = 1 } = {}) {
  return (spec.steps || []).map((s, k) => {
    const said = s.narrate || (fromExplanation && explanation && Array.isArray(explanation.steps) ? explanation.steps[k] : null) || s.say || s.caption || "";
    const text = speakable(said);
    const cues = (s.cues || []).map((c, i) => {
      const word = speakable(c.word || "");
      const at = word ? text.indexOf(word) : -1;
      return { index: i, word, char: at, show: c.show || [], hi: c.hi || [], o: c.o || [], x: c.x || [] };
    });
    const question = s.ask && s.ask.q ? speakable(s.ask.q) : "";
    return { step: k, text, question, cues, seconds: estimate(text, rate), key: text ? audioKey(text, voice, rate) : null };
  });
}

// Step starts and durations when narrated: a step lasts as long as its line (with a breath), never
// shorter than the silent step time; lines longer than that are sped up at most 12% first.
export function voiceTimeline(spec, lines, { stepSeconds = 3.2, durations = null } = {}) {
  const starts = [], lengths = [], rates = [];
  let t = 0;
  (spec.steps || []).forEach((s, k) => {
    const base = stepSeconds * (s.pause ? 2 : 1);
    const said = durations && durations[k] != null ? durations[k] : (lines[k] ? lines[k].seconds : 0);
    let rate = 1, need = said + GAP_S;
    if (need > base) { rate = Math.min(MAX_SPEEDUP, need / base); need = said / rate + GAP_S; }
    const len = Math.max(base, need);
    starts.push(t); lengths.push(len); rates.push(Math.round(rate * 100) / 100);
    t += len;
  });
  return { starts, lengths, rates, duration: t };
}

// Cues active at a character position of the current step's line.
export function activeCues(line, charIndex) {
  return (line ? line.cues : []).filter((c) => c.char >= 0 && charIndex >= c.char);
}
