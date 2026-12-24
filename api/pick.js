import { pickKey, relay, deny } from "./_key.js";

export async function POST(request) {
  const key = pickKey(request);
  if (!key) return deny();
  const text = String((await request.json()).text || "").slice(0, 9000);
  const prompt = "You pick clips for YouTube Shorts and Reels. From this timestamped transcript (seconds), choose up to 3 " +
    "self-contained moments of 20-60 seconds with a strong opening line and a clear payoff. " +
    'Reply as JSON: {"clips":[{"start":0,"end":30,"score":80,"title":"..."}]}\n\n' + text;
  return relay("/chat/completions", key, {
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      model: process.env.GROQ_MODEL || "openai/gpt-oss-120b",
      messages: [{ role: "user", content: prompt }],
      response_format: { type: "json_object" }, reasoning_effort: "low", max_completion_tokens: 2000,
    }),
  });
}
