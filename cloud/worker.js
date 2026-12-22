// 心里有数 · 手机页的云端（Cloudflare Worker + KV）。
// 只存取 Mac 上传的这几个文件；页面里的数据在 Mac 上已经加密，这里看不到明文。
// 上传要带 Authorization: Bearer <UPLOAD_TOKEN>（wrangler secret put UPLOAD_TOKEN）。
const FILES = {
  "index.html": "text/html; charset=utf-8",
  "manifest.webmanifest": "application/manifest+json",
  "icon-512.png": "image/png",
};
const MAX = 5_000_000;

async function sameToken(got, want) {
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([got, want].map((s) => crypto.subtle.digest("SHA-256", enc.encode(s))));
  return crypto.subtle.timingSafeEqual(a, b);
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.protocol !== "https:") {   // 明文 http 能被中途改页面、偷口令：只许 https
      if (req.method !== "GET" && req.method !== "HEAD") return new Response("HTTPS only", { status: 403 });
      url.protocol = "https:";
      return Response.redirect(url.toString(), 301);
    }
    const name = url.pathname.slice(1) || "index.html";
    const type = Object.hasOwn(FILES, name) ? FILES[name] : null;   // 不能用 FILES[name]：constructor、__proto__ 这类名字会沿原型链混进来
    if (!type) return new Response("Not found", { status: 404 });
    if (req.method === "GET" || req.method === "HEAD") {
      const body = await env.FILES.get(name, "arrayBuffer");
      if (body === null) return new Response("还没有上传", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });
      return new Response(req.method === "HEAD" ? null : body, {
        headers: { "content-type": type, "cache-control": "no-store", "x-robots-tag": "noindex", "referrer-policy": "no-referrer", "x-content-type-options": "nosniff",
                   "strict-transport-security": "max-age=31536000", "x-frame-options": "DENY", "content-security-policy": "frame-ancestors 'none'" },
      });
    }
    if (req.method === "PUT") {
      if (!env.UPLOAD_TOKEN || !(await sameToken(req.headers.get("authorization") || "", "Bearer " + env.UPLOAD_TOKEN))) {
        return new Response("Unauthorized", { status: 401 });
      }
      if (Number(req.headers.get("content-length") || 0) > MAX) return new Response("Too large", { status: 413 });
      const body = await req.arrayBuffer();
      if (body.byteLength > MAX) return new Response("Too large", { status: 413 });
      await env.FILES.put(name, body);
      return new Response("ok");
    }
    return new Response("Method not allowed", { status: 405, headers: { allow: "GET, HEAD, PUT" } });
  },
};
