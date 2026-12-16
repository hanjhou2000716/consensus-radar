import { createRemoteJWKSet, jwtVerify } from "npm:jose@6.1.0";
const issuer = "https://token.actions.githubusercontent.com";
const jwks = createRemoteJWKSet(new URL(issuer + "/.well-known/jwks"));
const repo = "hanjhou2000716/consensus-radar";
const ref = "refs/heads/main";
const audience = "https://jpsohtutyaondeyvcjls.supabase.co/functions/v1/radar-active-chats";
const deny = () => new Response("Unauthorized", {status:401});
Deno.serve(async req => {
  if (req.method !== "POST") return deny();
  try {
    const bearer = req.headers.get("authorization") || "";
    if (!bearer.startsWith("Bearer ")) return deny();
    const {payload:p} = await jwtVerify(bearer.slice(7), jwks, {
      issuer, audience, algorithms:["RS256"], requiredClaims:["exp","iat"], maxTokenAge:"5m", clockTolerance:10
    });
    if (p.repository !== repo || p.repository_id !== "1494583706" ||
        p.repository_owner_id !== "284503384" || p.ref !== ref ||
        p.workflow_ref !== repo + "/.github/workflows/publish-consensus-telegram.yml@" + ref ||
        !["schedule","workflow_run","workflow_dispatch"].includes(String(p.event_name))) return deny();
  } catch { return deny(); }
  try {
    const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
    const base = Deno.env.get("SUPABASE_URL")! + "/rest/v1/telegram_subscriptions";
    const rows = [];
    for (;;) {
      const res = await fetch(base + "?select=chat_id,last_started_at&status=eq.active&chat_type=eq.private&order=chat_id.asc&limit=500&offset=" + rows.length,
        {headers:{apikey:key,Authorization:"Bearer "+key}});
      if (!res.ok) throw Error();
      const page = await res.json();
      if (!Array.isArray(page)) throw Error();
      if (!page.length) break;
      for (const row of page) rows.push([String(row.chat_id),row.last_started_at || ""]);
    }
    return Response.json(rows,{headers:{"Cache-Control":"private, no-store"}});
  } catch { return new Response("Subscription lookup failed",{status:503}); }
});
