// A visitor's own key wins. The shared key works only with the access code.
export function pickKey(request) {
  const own = request.headers.get("x-groq-key");
  if (own) return own;
  const { GROQ_API_KEY, ACCESS_CODE } = process.env;
  return GROQ_API_KEY && ACCESS_CODE && request.headers.get("x-code") === ACCESS_CODE ? GROQ_API_KEY : null;
}

export async function relay(path, key, options) {
  const r = await fetch("https://api.groq.com/openai/v1" + path, {
    method: "POST", ...options, headers: { Authorization: "Bearer " + key, ...options.headers },
  });
  return new Response(await r.text(), {
    status: r.status,
    headers: { "content-type": "application/json", "retry-after": r.headers.get("retry-after") || "" },
  });
}

export const deny = () => Response.json({ error: { message: "Enter a valid access code or your own Groq key." } }, { status: 401 });
