import { NextRequest } from "next/server";

export async function proxyToBackend(req: NextRequest): Promise<Response> {
  const origin = process.env.API_INTERNAL_URL || "http://127.0.0.1:8000";
  const target = `${origin}${req.nextUrl.pathname}${req.nextUrl.search}`;

  const headers = new Headers();
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const cookie = req.headers.get("cookie");
  if (cookie) headers.set("cookie", cookie);

  const method = req.method.toUpperCase();
  const body = method === "GET" || method === "HEAD" ? undefined : await req.arrayBuffer();

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method,
      headers,
      body,
      redirect: "manual",
    });
  } catch {
    return Response.json({ detail: "The Sutton API is not reachable right now. Retry in a moment." }, { status: 502 });
  }

  const outHeaders = new Headers();
  // content-disposition carries the dossier/notebook download file name.
  for (const key of ["content-type", "content-disposition", "cache-control", "x-robots-tag", "x-content-type-options"]) {
    const v = upstream.headers.get(key);
    if (v) outHeaders.set(key, v);
  }
  const setCookies = typeof upstream.headers.getSetCookie === "function" ? upstream.headers.getSetCookie() : [];
  for (const sc of setCookies) {
    outHeaders.append("set-cookie", sc);
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers: outHeaders,
  });
}
