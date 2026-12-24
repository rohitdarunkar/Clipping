import { pickKey, relay, deny } from "./_key.js";

export async function POST(request) {
  const key = pickKey(request);
  if (!key) return deny();
  const form = new FormData();
  form.append("file", new Blob([await request.arrayBuffer()], { type: "audio/wav" }), "audio.wav");
  form.append("model", "whisper-large-v3-turbo");
  form.append("response_format", "verbose_json");
  form.append("timestamp_granularities[]", "word");
  form.append("timestamp_granularities[]", "segment");
  return relay("/audio/transcriptions", key, { body: form, headers: {} });
}
