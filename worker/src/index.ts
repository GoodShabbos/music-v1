import { DurableObject } from "cloudflare:workers";

// Public API:
//   POST /convert/pdf?name=<file name>   body: PDF  -> { name, musicxml, midi (base64), warnings }
//   POST /convert/midi?name=<file name>  body: MIDI -> { name, musicxml, warnings }
//   GET  /health
// Every /convert call needs "Authorization: Bearer <API_KEY>" (set with: npx wrangler secret put API_KEY).

const PORT = 8080;
const POOL_SIZE = 3; // number of converter containers requests are spread over
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-MuseScore-Token",
  "Access-Control-Expose-Headers": "Content-Disposition",
};

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...CORS } });

async function authorized(request: Request, key: string | undefined): Promise<boolean> {
  if (!key) return false; // no key configured: refuse everything rather than run open
  const given = new TextEncoder().encode(request.headers.get("Authorization") ?? "");
  const want = new TextEncoder().encode(`Bearer ${key}`);
  return given.byteLength === want.byteLength && crypto.subtle.timingSafeEqual(given, want);
}

const MEDIA_TYPES = new Set(["img", "mp3", "midi"]);
const MEDIA_HOSTS = ["musescore.com", "ultimate-guitar.com", "ustatik.com", "wasabisys.com"];

function isAllowedMediaUrl(url: URL): boolean {
  return url.protocol === "https:" &&
    MEDIA_HOSTS.some(host => url.hostname === host || url.hostname.endsWith(`.${host}`));
}

async function getMedia(request: Request): Promise<Response> {
  let input: unknown;
  try {
    input = await request.json();
  } catch {
    return json(400, { error: "request body must be valid JSON" });
  }

  if (!input || typeof input !== "object")
    return json(400, { error: "request body must be an object" });

  const { scoreId, type, index = 0, token: bodyToken } = input as Record<string, unknown>;
  if (typeof scoreId !== "string" || !/^\d{1,20}$/.test(scoreId))
    return json(400, { error: "scoreId must be a numeric score ID" });
  if (typeof type !== "string" || !MEDIA_TYPES.has(type))
    return json(400, { error: "type must be img, mp3, or midi" });
  if (typeof index !== "number" || !Number.isInteger(index) || index < 0 || index > 999)
    return json(400, { error: "index must be an integer from 0 to 999" });
  const token = request.headers.get("X-MuseScore-Token") ?? bodyToken;
  if (token === undefined || token === null || token === "")
    return json(401, {
      code: "MUSESCORE_TOKEN_REQUIRED",
      error: "MuseScore authorization token required",
      userAction: "Ask the user for their MuseScore token, then retry with the X-MuseScore-Token header.",
    });
  if (typeof token !== "string" || token.length === 0 || token.length > 4096)
    return json(400, { error: "token must be a non-empty MuseScore authorization token" });

  const query = new URLSearchParams({ id: scoreId, index: String(index), type });
  let response: Response;
  try {
    response = await fetch(`https://musescore.com/api/jmuse?${query}`, {
      headers: { Authorization: token, Referer: "https://musescore.com/" },
    });
  } catch {
    return json(502, { error: "MuseScore media service is unavailable" });
  }
  if (!response.ok)
    return json(502, { error: "MuseScore media request failed", upstreamStatus: response.status });

  let mediaUrl: URL;
  try {
    const data = await response.json() as { status?: number; info?: { url?: string } };
    if (data.status !== 200 || typeof data.info?.url !== "string")
      return json(data.status === 422 ? 422 : 502, { error: "MuseScore did not provide this media" });
    mediaUrl = new URL(data.info.url);
  } catch {
    return json(502, { error: "MuseScore returned an invalid media response" });
  }

  if (!isAllowedMediaUrl(mediaUrl))
    return json(502, { error: "MuseScore returned an unsupported media host" });

  let media: Response;
  try {
    media = await fetch(mediaUrl, { redirect: "manual" });
  } catch {
    return json(502, { error: "media download failed" });
  }
  if (media.status >= 300 && media.status < 400)
    return json(502, { error: "media host redirected the request" });
  if (!media.ok)
    return json(502, { error: "media download failed", upstreamStatus: media.status });

  const extension = type === "mp3" ? "mp3" : type === "midi" ? "mid" : "bin";
  const disposition = type === "img" ? "inline" : "attachment";
  const headers = new Headers(CORS);
  headers.set("Content-Type", media.headers.get("Content-Type") ?? "application/octet-stream");
  headers.set("Content-Disposition", `${disposition}; filename="${scoreId}-${index}.${extension}"`);
  headers.set("X-Content-Type-Options", "nosniff");
  return new Response(media.body, { status: 200, headers });
}

export class Converter extends DurableObject<Env> {
  async fetch(request: Request): Promise<Response> {
    const container = this.ctx.container!;
    if (!container.running)
      container.start({ image: container.images.base, instance: "standard-1", enableInternet: false });
    const port = container.getTcpPort(PORT);

    // The container answers /health once the Python server is up (cold start: a few seconds).
    for (let i = 0; ; i++) {
      try {
        if ((await port.fetch("http://container/health")).ok) break;
      } catch {}
      if (i >= 120) return json(503, { error: "converter did not start" });
      await scheduler.wait(500);
    }

    const url = new URL(request.url);
    url.protocol = "http:";
    url.host = "container";
    const forwarded = new Request(url, request);
    forwarded.headers.delete("host");
    forwarded.headers.delete("authorization");
    return port.fetch(forwarded);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    if (request.method === "GET" && ["/health", "/api/v1/health"].includes(pathname))
      return json(200, { ok: true });

    const mediaPath = pathname === "/api/v1/media";
    const conversionPath = pathname.startsWith("/api/v1/convert/");
    const legacyConversionPath = ["/convert/pdf", "/convert/midi"].includes(pathname);
    if (request.method !== "POST" || (!mediaPath && !conversionPath && !legacyConversionPath))
      return json(404, { error: "not found" });
    if (!(await authorized(request, env.API_KEY))) return json(401, { error: "missing or wrong API key" });

    if (mediaPath) return getMedia(request);

    const conversionType = pathname.startsWith("/api/v1/convert/")
      ? pathname.slice("/api/v1/convert/".length)
      : pathname.slice("/convert/".length);
    if (!["pdf", "midi"].includes(conversionType))
      return json(404, { error: "not found" });

    const instance = env.CONVERTER.getByName(`pool-${Math.floor(Math.random() * POOL_SIZE)}`);
    const url = new URL(request.url);
    url.pathname = `/convert/${conversionType}`;
    const res = await instance.fetch(new Request(url, request));
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(CORS)) out.headers.set(k, v);
    return out;
  },
} satisfies ExportedHandler<Env>;
