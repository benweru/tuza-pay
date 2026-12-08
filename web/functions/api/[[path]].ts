interface PagesEnv {
  API_ORIGIN?: string;
}

interface PagesContext {
  request: Request;
  env: PagesEnv;
}

/**
 * Same-origin `/api/*` proxy for Cloudflare Pages.
 *
 * Forwards `/api/<path>` to `env.API_ORIGIN/<path>` so HTTP-only session cookies
 * (`xmoney_session` and `xmoney_staff_session`) stay first-party with no CORS hacks.
 */
export async function onRequest(context: PagesContext): Promise<Response> {
  const origin = context.env.API_ORIGIN?.replace(/\/+$/, "");
  if (!origin) {
    return new Response(
      JSON.stringify({
        error: "not_configured",
        message: "API_ORIGIN is not configured on Cloudflare Pages.",
      }),
      {
        status: 503,
        headers: {
          "content-type": "application/json",
          "x-sandbox": "true",
          "x-moves-real-money": "false",
        },
      },
    );
  }

  const incomingUrl = new URL(context.request.url);
  const strippedPath = incomingUrl.pathname.replace(/^\/api(?=\/|$)/, "") || "/";
  const upstreamUrl = `${origin}${strippedPath}${incomingUrl.search}`;

  const headers = new Headers(context.request.headers);
  headers.delete("host");
  const clientIp = context.request.headers.get("cf-connecting-ip");
  if (clientIp) {
    const existing = headers.get("x-forwarded-for");
    headers.set("x-forwarded-for", existing ? `${existing}, ${clientIp}` : clientIp);
  }

  const method = context.request.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD";

  try {
    const upstream = await fetch(upstreamUrl, {
      method,
      headers,
      body: hasBody ? context.request.body : undefined,
      redirect: "manual",
    });

    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: upstream.headers,
    });
  } catch {
    return new Response(
      JSON.stringify({
        error: "waking",
        message: "The demo server is waking up. Try again in a moment.",
      }),
      {
        status: 503,
        headers: {
          "content-type": "application/json",
          "retry-after": "15",
          "x-sandbox": "true",
          "x-moves-real-money": "false",
        },
      },
    );
  }
}
