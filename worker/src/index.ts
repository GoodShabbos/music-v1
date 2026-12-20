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
  "Access-Control-Allow-Headers": "Authorization, Content-Type",
};

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...CORS } });

async function authorized(request: Request, key: string | undefined): Promise<boolean> {
  if (!key) return false; // no key configured: refuse everything rather than run open
  const given = new TextEncoder().encode(request.headers.get("Authorization") ?? "");
  const want = new TextEncoder().encode(`Bearer ${key}`);
  return given.byteLength === want.byteLength && crypto.subtle.timingSafeEqual(given, want);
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
    if (pathname === "/health") return json(200, { ok: true });
    if (request.method !== "POST" || !["/convert/pdf", "/convert/midi"].includes(pathname))
      return json(404, { error: "not found" });
    if (!(await authorized(request, env.API_KEY))) return json(401, { error: "missing or wrong API key" });

    const instance = env.CONVERTER.getByName(`pool-${Math.floor(Math.random() * POOL_SIZE)}`);
    const res = await instance.fetch(request);
    const out = new Response(res.body, res);
    for (const [k, v] of Object.entries(CORS)) out.headers.set(k, v);
    return out;
  },
} satisfies ExportedHandler<Env>;
