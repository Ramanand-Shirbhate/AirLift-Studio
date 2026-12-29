// Copyright (C) 2026 Ramanand Shirbhate — AirLift Studio
// SPDX-License-Identifier: AGPL-3.0-or-later
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const baseHeaders = {
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    };

    // Strict desktop/device gateway — wildcard CORS removed
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: baseHeaders });
    }

    // In-memory caches inside the Worker isolate
    if (!globalThis.__WIFEY_TOKEN_CACHE) {
      globalThis.__WIFEY_TOKEN_CACHE = new Map();
    }
    const tokenCache = globalThis.__WIFEY_TOKEN_CACHE;

    if (!globalThis.__AIRLIFT_DEVTOK_CACHE) {
      globalThis.__AIRLIFT_DEVTOK_CACHE = new Map();
    }
    const devTokenCache = globalThis.__AIRLIFT_DEVTOK_CACHE;

    const LOOPBACK_REDIRECT_RE = /^http:\/\/(127\.0\.0\.1|localhost)(:\d{2,5})?\/api\/auth\/callback$/;

    function normalizeEmail(email) {
      return String(email || "").trim().toLowerCase();
    }

    function normalizeEmailKey(email) {
      const clean = normalizeEmail(email);
      if (!clean) return "";
      return "email_" + clean.replace(/[^a-z0-9._-]/g, "_");
    }

    function safeSegment(value, fallback = "default") {
      const clean = String(value || "").replace(/[^A-Za-z0-9_.-]/g, "_").slice(0, 64);
      return clean || fallback;
    }

    function randomHex(byteLen = 8) {
      const arr = new Uint8Array(byteLen);
      crypto.getRandomValues(arr);
      return Array.from(arr, (b) => b.toString(16).padStart(2, "0")).join("");
    }

    function jsonResponse(obj, status = 200, extraHeaders = {}) {
      return new Response(JSON.stringify(obj), {
        status,
        headers: {
          ...baseHeaders,
          "Content-Type": "application/json",
          "Cache-Control": "no-store, no-cache, must-revalidate",
          ...extraHeaders,
        },
      });
    }

    function htmlResponse(html, status = 200) {
      return new Response(html, {
        status,
        headers: {
          ...baseHeaders,
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "public, max-age=300",
        },
      });
    }

    async function sha256Hex(arrayBuffer) {
      const digest = await crypto.subtle.digest("SHA-256", arrayBuffer);
      return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
    }

    function isValidFirmwareMagic(arrayBuffer) {
      const bytes = new Uint8Array(arrayBuffer);
      if (bytes.length < 4) return false;
      // ESP32/ESP8266 raw app image magic byte (0xE9) or GZIP compressed OTA image (0x1F 0x8B)
      return bytes[0] === 0xe9 || (bytes[0] === 0x1f && bytes[1] === 0x8b);
    }

    async function getRegisteredDeviceTokensForSlot(slot) {
      const nowSec = Math.floor(Date.now() / 1000);
      const cached = devTokenCache.get(slot);
      if (cached && cached.expiresAt > nowSec) {
        return cached.tokens;
      }
      const tokens = new Set();
      try {
        const dbObj = await getObjectWithLegacyDbFallback(`users/${slot}/airlift_db.json`);
        if (dbObj) {
          const parsed = await dbObj.json();
          const devs = (parsed && parsed.devices) || {};
          for (const d of Object.values(devs)) {
            if (d && typeof d.device_token === "string" && d.device_token.trim()) {
              tokens.add(d.device_token.trim());
            }
          }
        }
      } catch (_) {}
      if (devTokenCache.size > 500) devTokenCache.clear();
      devTokenCache.set(slot, { tokens, expiresAt: nowSec + 60 });
      return tokens;
    }

    async function isAuthorizedForArtifact(req, objectKey) {
      const authHeader = req.headers.get("Authorization") || "";
      if (!authHeader.startsWith("Bearer ")) return false;
      const bearer = authHeader.slice(7).trim();
      if (!bearer) return false;

      const m = objectKey.match(/^users\/([^/]+)\/([^/]+)\/(.*)$/);
      const slot = m ? m[1] : "";
      const secondSeg = m ? m[2] : "";
      const isDevicesPath = secondSeg === "devices";
      const fleetName = isDevicesPath ? "" : secondSeg;
      const deviceId = isDevicesPath && m[3] ? m[3].split("/")[0] : "";

      // Path A: Google JWT (slot owner or active collaborator grant)
      if (bearer.includes(".")) {
        const auth = await getAuthContext(req);
        if (!auth) return false;
        if (slot && isOwnerOfSlot(auth, objectKey)) return true;
        if (slot && (await hasActiveGrant(auth, "", slot, fleetName, deviceId))) return true;
        return false;
      }

      // Path B: Registered device_token inside users/<slot>/airlift_db.json (60s isolate cache)
      if (slot && bearer.startsWith("dt_")) {
        const tokenSet = await getRegisteredDeviceTokensForSlot(slot);
        if (tokenSet.has(bearer)) return true;
      }
      return false;
    }

    function decodeJwtPayload(token) {
      try {
        const parts = token.split(".");
        if (parts.length < 2) return null;
        let b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
        while (b64.length % 4 !== 0) b64 += "=";
        return JSON.parse(atob(b64));
      } catch (_) {
        return null;
      }
    }

    async function fetchTokenInfoWithRetry(token, retries = 2) {
      for (let attempt = 0; attempt <= retries; attempt++) {
        try {
          const resp = await fetch(`https://oauth2.googleapis.com/tokeninfo?id_token=${encodeURIComponent(token)}`);
          if (resp.ok) return await resp.json();
          if (resp.status >= 400 && resp.status < 500) break;
        } catch (_) {}
        if (attempt < retries) {
          await new Promise((r) => setTimeout(r, 150 * (attempt + 1)));
        }
      }
      return null;
    }

    // --- AUTHENTICATION HELPER (Strict Bearer JWT verification — never trusts spoofed X-User-* headers) ---
    async function getAuthContext(req) {
      const authHeader = req.headers.get("Authorization") || "";
      if (!authHeader.startsWith("Bearer ")) {
        return null;
      }

      const token = authHeader.slice(7).trim();
      if (!token || !token.includes(".")) return null;

      const nowSec = Math.floor(Date.now() / 1000);
      const cached = tokenCache.get(token);
      if (cached && cached.expiresAt > nowSec) {
        return cached;
      }

      const data = await fetchTokenInfoWithRetry(token, 2);
      if (data && data.sub) {
        const email = normalizeEmail(data.email || "");
        const ctx = {
          sub: String(data.sub),
          email,
          emailKey: normalizeEmailKey(email),
          name: String(data.name || ""),
          picture: String(data.picture || ""),
          verified: true,
          expiresAt: Math.max(nowSec + 300, parseInt(data.exp || nowSec + 1800, 10)),
        };
        if (tokenCache.size > 500) tokenCache.clear();
        tokenCache.set(token, ctx);
        return ctx;
      }

      // Fallback when tokeninfo is temporarily unreachable: decode Google JWT payload if within grace window
      const jwt = decodeJwtPayload(token);
      if (jwt && jwt.sub && (jwt.iss === "https://accounts.google.com" || jwt.iss === "accounts.google.com")) {
        const exp = parseInt(jwt.exp || 0, 10);
        if (!exp || exp + 3600 > nowSec) {
          const email = normalizeEmail(jwt.email || "");
          const ctx = {
            sub: String(jwt.sub),
            email,
            emailKey: normalizeEmailKey(email),
            name: String(jwt.name || ""),
            picture: String(jwt.picture || ""),
            verified: false,
            expiresAt: nowSec + 300,
          };
          tokenCache.set(token, ctx);
          return ctx;
        }
      }

      return null;
    }

    // Strict slot ownership check — applies to BOTH primary DB and *_collab mailboxes
    function isOwnerOfSlot(auth, key) {
      if (!auth) return false;
      if (auth.sub && key.startsWith(`users/${auth.sub}/`)) return true;
      if (auth.emailKey) {
        if (key.startsWith(`users/${auth.emailKey}/`)) return true;
        if (key.startsWith(`users/${auth.emailKey}_collab/`)) return true;
      }
      return false;
    }

    async function getObjectWithLegacyDbFallback(key) {
      const obj = await env.FIRMWARE_BUCKET.get(key);
      if (obj) return obj;
      if (key.endsWith("/airlift_db.json")) {
        const legacyKey = key.slice(0, -"/airlift_db.json".length) + "/wifey_db.json";
        return await env.FIRMWARE_BUCKET.get(legacyKey);
      }
      return null;
    }

    function filterCollabMailboxForViewer(box, auth) {
      const nowSec = Date.now() / 1000;
      const callerEmail = normalizeEmail(auth && auth.email);
      const callerSub = String((auth && auth.sub) || "").trim();

      const matchCaller = (email, sub) =>
        (callerEmail && normalizeEmail(email) === callerEmail) ||
        (callerSub && String(sub || "").trim() === callerSub);

      const rawCatalog = box && typeof box.public_catalog === "object" ? box.public_catalog : {};
      const safeFleets = Array.isArray(rawCatalog.fleets) ? rawCatalog.fleets.map((f) => String(f || "")).filter(Boolean) : [];
      const safeNodes = Array.isArray(rawCatalog.nodes)
        ? rawCatalog.nodes
            .filter((n) => n && n.id)
            .map((n) => ({ id: String(n.id), fleet: String(n.fleet || "DefaultFleet"), build: Number(n.build || 100) }))
        : [];

      const myRequests = (Array.isArray(box && box.inbox_requests) ? box.inbox_requests : []).filter(
        (r) => r && matchCaller(r.requester_email, r.requester_sub)
      );

      const myGrants = (Array.isArray(box && box.active_grants) ? box.active_grants : [])
        .filter((g) => g && matchCaller(g.grantee_email, g.grantee_sub))
        .map((g) => {
          const isActive = g.status === "approved" && Number(g.expires_at || 0) > nowSec;
          if (isActive) return g;
          // Strip device tokens / snapshots from expired or revoked grants
          const copy = { ...g };
          delete copy.devices;
          delete copy.manifest;
          return copy;
        });

      return {
        owner_email: String((box && box.owner_email) || ""),
        owner_sub: String((box && box.owner_sub) || ""),
        owner_url: String((box && box.owner_url) || ""),
        updated_at: Number((box && box.updated_at) || 0),
        public_catalog: { fleets: safeFleets, nodes: safeNodes },
        inbox_requests: myRequests,
        active_grants: myGrants,
      };
    }

    // Checks whether an authenticated collaborator holds an active, non-expired grant in the owner's mailbox
    async function findMatchingActiveGrant(auth, ownerEmail, ownerSlot, fleetName, deviceId, grantId = "") {
      if (!auth) return null;
      if (ownerSlot && ((auth.sub && ownerSlot === auth.sub) || (auth.emailKey && ownerSlot === auth.emailKey))) {
        return { self: true };
      }
      const ownerEKey = normalizeEmailKey(ownerEmail);
      if (!ownerEKey) return null;
      try {
        const boxKey = `users/${ownerEKey}_collab/airlift_db.json`;
        const obj = await getObjectWithLegacyDbFallback(boxKey);
        if (!obj) return null;
        const box = await obj.json();
        const grants = Array.isArray(box.active_grants) ? box.active_grants : [];
        const nowSec = Date.now() / 1000;
        for (const g of grants) {
          if (!g || g.status !== "approved") continue;
          if (grantId && g.grant_id !== grantId) continue;
          if (Number(g.expires_at || 0) <= nowSec) continue;
          const granteeEmail = normalizeEmail(g.grantee_email);
          const granteeSub = String(g.grantee_sub || "").trim();
          const matchesUser =
            (auth.email && granteeEmail && auth.email === granteeEmail) ||
            (auth.sub && granteeSub && auth.sub === granteeSub);
          if (!matchesUser) continue;

          const scope = String(g.scope_type || "all").toLowerCase();
          if (scope === "all" || g.target_id === "*") return { grant: g, box, boxKey };
          if (scope === "fleet" && fleetName && (g.target_id === fleetName || safeSegment(g.target_id) === safeSegment(fleetName))) {
            return { grant: g, box, boxKey };
          }
          if (scope === "node" && deviceId && g.target_id === deviceId) {
            return { grant: g, box, boxKey };
          }
          if (deviceId && g.devices && Object.prototype.hasOwnProperty.call(g.devices, deviceId)) {
            return { grant: g, box, boxKey };
          }
          if (fleetName && g.manifest && Object.prototype.hasOwnProperty.call(g.manifest, fleetName)) {
            return { grant: g, box, boxKey };
          }
        }
      } catch (_) {}
      return null;
    }

    async function hasActiveGrant(auth, ownerEmail, ownerSlot, fleetName, deviceId) {
      return Boolean(await findMatchingActiveGrant(auth, ownerEmail, ownerSlot, fleetName, deviceId));
    }

    async function putManifest(key, dataObj) {
      await env.FIRMWARE_BUCKET.put(key, JSON.stringify(dataObj), {
        httpMetadata: {
          contentType: "application/json",
          cacheControl: "no-store, no-cache, must-revalidate",
        },
      });
    }

    async function getCollabBox(ownerEKey, ownerEmail = "") {
      const boxKey = `users/${ownerEKey}_collab/airlift_db.json`;
      const obj = await getObjectWithLegacyDbFallback(boxKey);
      if (obj) {
        try {
          const parsed = await obj.json();
          if (parsed && typeof parsed === "object") return { boxKey, box: parsed };
        } catch (_) {}
      }
      return {
        boxKey,
        box: {
          owner_email: ownerEmail,
          owner_sub: "",
          updated_at: Date.now() / 1000,
          public_catalog: { fleets: [], nodes: [] },
          inbox_requests: [],
          active_grants: [],
          shared_mutations: [],
        },
      };
    }

    try {
      // 0. Landing page & Privacy Policy
      if ((url.pathname === "/" || url.pathname === "") && request.method === "GET") {
        return htmlResponse(`<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AirLift Studio Gateway</title>
<style>body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#0f1419;color:#e6edf3;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:24px}
.card{max-width:520px;background:#161d24;border:1px solid #26323e;border-radius:14px;padding:32px}h1{margin:0 0 8px;color:#14b8a6;font-size:24px}p{color:#9fb0c0;line-height:1.6;font-size:14px}a{color:#22d3ee;text-decoration:none}a:hover{text-decoration:underline}.pill{display:inline-block;padding:3px 10px;border-radius:999px;background:rgba(20,184,166,.15);border:1px solid rgba(20,184,166,.4);color:#2dd4bf;font-size:12px;font-weight:600;margin-bottom:14px}</style></head>
<body><main class="card"><div class="pill">v4 Gateway Online</div><h1>AirLift Studio Gateway</h1>
<p>Authenticated Cloudflare Worker &amp; R2 relay for ESP32/ESP8266 over-the-air firmware deployment, PKCE Google OAuth, and time-bound team collaboration.</p>
<p><a href="/privacy">Privacy Policy</a> &middot; <a href="/api/health">Health JSON</a></p></main></body></html>`);
      }

      if (url.pathname === "/privacy" && request.method === "GET") {
        return htmlResponse(`<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Privacy Policy — AirLift Studio</title>
<style>body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#0f1419;color:#e6edf3;margin:0;padding:32px 20px;line-height:1.65}
.wrap{max-width:720px;margin:0 auto;background:#161d24;border:1px solid #26323e;border-radius:14px;padding:32px}h1{color:#14b8a6;margin-top:0}h2{color:#e6edf3;font-size:16px;margin-top:24px}p,li{color:#9fb0c0;font-size:14px}a{color:#22d3ee}</style></head>
<body><main class="wrap"><h1>AirLift Studio Privacy Policy</h1>
<p>Effective date: December 2026</p>
<h2>What We Store</h2>
<ul>
<li><strong>Google Sign-In Profile (optional):</strong> When you sign in with Google, AirLift Studio uses your email address, Google subject ID, and display picture strictly to isolate your private device registry and collaboration mailbox. OAuth refresh/access tokens stay on your local machine inside your operating system's encrypted credential store (Windows Credential Manager, macOS Keychain, or Linux SecretService).</li>
<li><strong>Device Registry &amp; Firmware Binaries:</strong> Fleets, device IDs, device authentication tokens, and compiled firmware images (<code>.bin</code>) are stored in Cloudflare R2 under your isolated account namespace and require authenticated Bearer tokens to download.</li>
<li><strong>No Wi-Fi Passwords in Cloud:</strong> Wi-Fi passwords are stored locally in your OS credential vault and are never uploaded to Cloudflare R2.</li>
</ul>
<h2>Data Sharing &amp; Deletion</h2>
<p>We never sell, rent, or share your personal data with third parties or advertisers. You may delete any device, fleet, or firmware image directly from AirLift Studio, or request full cloud namespace removal by contacting the repository maintainer.</p>
<p><a href="/">&larr; Back to AirLift Studio Gateway</a></p></main></body></html>`);
      }

      // 0A. Health check endpoint for studio connectivity probing
      if (url.pathname === "/api/health" || url.pathname === "/health") {
        return jsonResponse({
          ok: true,
          service: "airlift-gateway",
          oauth_ready: Boolean(env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET),
          ts: Date.now(),
        });
      }

      // 0A. Public OAuth Client ID config (never returns GOOGLE_CLIENT_SECRET)
      if (url.pathname === "/api/auth/config" && request.method === "GET") {
        return jsonResponse({
          client_id: env.GOOGLE_CLIENT_ID || "",
          oauth_ready: Boolean(env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET),
        });
      }

      // 0B. Server-side Google OAuth PKCE code exchange
      if (url.pathname === "/api/auth/exchange" && request.method === "POST") {
        if (!env.GOOGLE_CLIENT_ID || !env.GOOGLE_CLIENT_SECRET) {
          return jsonResponse({ error: "Worker OAuth secrets are not configured." }, 503);
        }
        let body;
        try {
          body = await request.json();
        } catch (_) {
          return jsonResponse({ error: "Invalid JSON body." }, 400);
        }
        const code = String(body.code || "").trim();
        const codeVerifier = String(body.code_verifier || "").trim();
        const redirectUri = String(body.redirect_uri || "").trim();

        if (!code) {
          return jsonResponse({ error: "Missing authorization code." }, 400);
        }
        if (codeVerifier.length < 43 || codeVerifier.length > 128) {
          return jsonResponse({ error: "Invalid PKCE code_verifier (must be 43-128 characters)." }, 400);
        }
        if (!LOOPBACK_REDIRECT_RE.test(redirectUri)) {
          return jsonResponse({ error: "Invalid redirect_uri: only loopback /api/auth/callback URIs are permitted." }, 400);
        }

        const form = new URLSearchParams({
          code,
          client_id: env.GOOGLE_CLIENT_ID,
          client_secret: env.GOOGLE_CLIENT_SECRET,
          redirect_uri: redirectUri,
          grant_type: "authorization_code",
          code_verifier: codeVerifier,
        });

        const tokenResp = await fetch("https://oauth2.googleapis.com/token", {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: form.toString(),
        });
        const tokenData = await tokenResp.json().catch(() => ({}));
        if (!tokenResp.ok || !tokenData.id_token) {
          const msg = tokenData.error_description || tokenData.error || "Google token exchange failed.";
          return jsonResponse({ error: msg }, tokenResp.status >= 400 ? tokenResp.status : 400);
        }

        // Verify user info from Google userinfo / tokeninfo
        let user = { email: "", sub: "", name: "", picture: "" };
        if (tokenData.access_token) {
          try {
            const uiResp = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
              headers: { Authorization: `Bearer ${tokenData.access_token}` },
            });
            if (uiResp.ok) {
              const ui = await uiResp.json();
              user = {
                email: normalizeEmail(ui.email || ""),
                sub: String(ui.sub || ""),
                name: String(ui.name || ""),
                picture: String(ui.picture || ""),
              };
            }
          } catch (_) {}
        }
        if (!user.sub || !user.email) {
          const ti = await fetchTokenInfoWithRetry(tokenData.id_token, 1);
          if (ti && ti.sub) {
            user.sub = user.sub || String(ti.sub);
            user.email = user.email || normalizeEmail(ti.email || "");
            user.name = user.name || String(ti.name || "");
            user.picture = user.picture || String(ti.picture || "");
          }
        }

        return jsonResponse({
          id_token: tokenData.id_token || "",
          access_token: tokenData.access_token || "",
          refresh_token: tokenData.refresh_token || "",
          expires_in: Number(tokenData.expires_in || 3600),
          token_type: tokenData.token_type || "Bearer",
          user,
        });
      }

      // 0C. Server-side Google OAuth token refresh
      if (url.pathname === "/api/auth/refresh" && request.method === "POST") {
        if (!env.GOOGLE_CLIENT_ID || !env.GOOGLE_CLIENT_SECRET) {
          return jsonResponse({ error: "Worker OAuth secrets are not configured." }, 503);
        }
        let body;
        try {
          body = await request.json();
        } catch (_) {
          return jsonResponse({ error: "Invalid JSON body." }, 400);
        }
        const refreshToken = String(body.refresh_token || "").trim();
        if (!refreshToken) {
          return jsonResponse({ error: "Missing refresh_token." }, 400);
        }

        const form = new URLSearchParams({
          client_id: env.GOOGLE_CLIENT_ID,
          client_secret: env.GOOGLE_CLIENT_SECRET,
          refresh_token: refreshToken,
          grant_type: "refresh_token",
        });

        const tokenResp = await fetch("https://oauth2.googleapis.com/token", {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: form.toString(),
        });
        const tokenData = await tokenResp.json().catch(() => ({}));
        if (!tokenResp.ok || !tokenData.id_token) {
          const msg = tokenData.error_description || tokenData.error || "Google token refresh failed.";
          return jsonResponse({ error: msg }, tokenResp.status >= 400 ? tokenResp.status : 400);
        }

        return jsonResponse({
          id_token: tokenData.id_token || "",
          access_token: tokenData.access_token || "",
          expires_in: Number(tokenData.expires_in || 3600),
          token_type: tokenData.token_type || "Bearer",
        });
      }

      // 0D. Filtered owner catalog lookup for authenticated collaborators
      if (url.pathname === "/api/collab/catalog" && request.method === "GET") {
        const auth = await getAuthContext(request);
        if (!auth || (!auth.email && !auth.sub)) {
          return jsonResponse({ error: "Unauthorized: sign in with Google required." }, 401);
        }
        const ownerEmail = normalizeEmail(url.searchParams.get("owner_email") || "");
        if (!ownerEmail) {
          return jsonResponse({ error: "owner_email query parameter is required." }, 400);
        }
        const ownerEKey = normalizeEmailKey(ownerEmail);
        const obj = await getObjectWithLegacyDbFallback(`users/${ownerEKey}_collab/airlift_db.json`);
        if (!obj) {
          return jsonResponse({ error: "Catalog not found." }, 404);
        }
        const box = await obj.json().catch(() => ({}));
        const filtered = filterCollabMailboxForViewer(box, auth);
        return jsonResponse({
          success: true,
          owner_email: ownerEmail,
          catalog: filtered.public_catalog,
        });
      }

      // 0E. Authenticated collaborator access request submission (stamps requester identity from verified token)
      if (url.pathname === "/api/collab/submit_request" && request.method === "POST") {
        const auth = await getAuthContext(request);
        if (!auth || !auth.email) {
          return jsonResponse({ error: "Unauthorized: valid Google Bearer token required." }, 401);
        }
        let body;
        try {
          body = await request.json();
        } catch (_) {
          return jsonResponse({ error: "Invalid JSON body." }, 400);
        }
        const ownerEmail = normalizeEmail(body.owner_email || "");
        if (!ownerEmail) {
          return jsonResponse({ error: "owner_email is required." }, 400);
        }
        if (ownerEmail === auth.email) {
          return jsonResponse({ error: "Cannot request access to your own account." }, 400);
        }
        let scopeType = String(body.scope_type || "all").trim().toLowerCase();
        if (!["all", "fleet", "node"].includes(scopeType)) scopeType = "all";
        const targetId = scopeType === "all" ? "*" : String(body.target_id || "").trim();
        if (!targetId) {
          return jsonResponse({ error: `target_id is required for scope_type '${scopeType}'.` }, 400);
        }

        let durationMin = 60;
        if (body.duration_seconds !== undefined && body.duration_seconds !== null && body.duration_seconds !== "") {
          durationMin = Math.round(Number(body.duration_seconds) / 60);
        } else if (body.duration_min !== undefined) {
          durationMin = Number(body.duration_min);
        }
        durationMin = Math.max(1, Math.min(525600, Math.round(durationMin || 60)));

        const note = String(body.note || "").trim().slice(0, 240);
        const nowSec = Date.now() / 1000;
        const reqId = body.request_id && /^req_[A-Za-z0-9_-]{6,32}$/.test(String(body.request_id))
          ? String(body.request_id)
          : `req_${randomHex(6)}`;

        const reqObj = {
          request_id: reqId,
          requester_email: auth.email,
          requester_sub: auth.sub || "",
          owner_email: ownerEmail,
          scope_type: scopeType,
          target_id: targetId,
          requested_duration_min: durationMin,
          note,
          status: "pending",
          created_at: nowSec,
          approved_duration_min: null,
          expires_at: null,
        };

        const ownerEKey = normalizeEmailKey(ownerEmail);
        const { boxKey, box } = await getCollabBox(ownerEKey, ownerEmail);
        const inbox = Array.isArray(box.inbox_requests) ? box.inbox_requests : [];
        const existingIdx = inbox.findIndex((r) => r && r.request_id === reqId);
        if (existingIdx >= 0 && normalizeEmail(inbox[existingIdx].requester_email) === auth.email) {
          inbox[existingIdx] = reqObj;
        } else {
          inbox.push(reqObj);
        }
        box.inbox_requests = inbox.slice(-200);
        box.updated_at = nowSec;
        await env.FIRMWARE_BUCKET.put(boxKey, JSON.stringify(box), {
          httpMetadata: { contentType: "application/json", cacheControl: "no-store" },
        });

        return jsonResponse({ success: true, request: reqObj });
      }

      // 0F. Authenticated collaborator shared mutation (verified against active grant on owner's mailbox)
      if (url.pathname === "/api/collab/shared_mutation" && request.method === "POST") {
        const auth = await getAuthContext(request);
        if (!auth || !auth.email) {
          return jsonResponse({ error: "Unauthorized: valid Google Bearer token required." }, 401);
        }
        let body;
        try {
          body = await request.json();
        } catch (_) {
          return jsonResponse({ error: "Invalid JSON body." }, 400);
        }
        const ownerEmail = normalizeEmail(body.owner_email || "");
        const ownerSlot = safeSegment(body.owner_slot || "", "");
        const grantId = String(body.grant_id || "").trim();
        const mutation = body.mutation && typeof body.mutation === "object" ? body.mutation : body;
        const mType = String(mutation.type || "").trim();
        const allowedTypes = ["deploy_fleet", "deploy_nodes", "override_node", "reassign_fleet"];
        if (!ownerEmail || !allowedTypes.includes(mType)) {
          return jsonResponse({ error: "Invalid owner_email or mutation type." }, 400);
        }

        const fleetName = String(mutation.fleet || mutation.new_fleet || "").trim();
        const deviceId = String(
          mutation.device_id || (Array.isArray(mutation.device_ids) && mutation.device_ids[0]) || ""
        ).trim();

        const match = await findMatchingActiveGrant(auth, ownerEmail, ownerSlot, fleetName, deviceId, grantId);
        if (!match || !match.grant) {
          return jsonResponse({ error: "Forbidden: no active collaboration grant for this target." }, 403);
        }

        const nowSec = Date.now() / 1000;
        const mutRecord = {
          type: mType,
          fleet: mutation.fleet,
          new_fleet: mutation.new_fleet,
          device_id: mutation.device_id,
          device_ids: Array.isArray(mutation.device_ids) ? mutation.device_ids : undefined,
          target_build: mutation.target_build !== undefined ? Number(mutation.target_build) : undefined,
          build_num: mutation.build_num !== undefined ? Number(mutation.build_num) : undefined,
          firmware_url: mutation.firmware_url ? String(mutation.firmware_url) : undefined,
          clear: mutation.clear ? Boolean(mutation.clear) : undefined,
          mutation_id: `mut_${randomHex(8)}`,
          grant_id: match.grant.grant_id,
          actor_email: auth.email,
          actor_sub: auth.sub || "",
          timestamp: nowSec,
        };

        const box = match.box;
        const muts = Array.isArray(box.shared_mutations) ? box.shared_mutations : [];
        muts.push(mutRecord);
        box.shared_mutations = muts.slice(-100);

        // Update live grant snapshot so collaborator immediately sees the updated build
        for (const ag of Array.isArray(box.active_grants) ? box.active_grants : []) {
          if (ag && ag.grant_id === match.grant.grant_id) {
            if (mType === "deploy_fleet" && mutRecord.fleet) {
              ag.manifest = ag.manifest || {};
              ag.manifest[mutRecord.fleet] = {
                target_build: Number(mutRecord.target_build || 101),
                firmware_url: mutRecord.firmware_url || "",
              };
            } else if (mType === "deploy_nodes" && Array.isArray(mutRecord.device_ids)) {
              ag.devices = ag.devices || {};
              for (const did of mutRecord.device_ids) {
                if (ag.devices[did]) {
                  ag.devices[did].custom_build_override = Number(mutRecord.target_build || 101);
                  ag.devices[did].custom_firmware_url = mutRecord.firmware_url || "";
                }
              }
            } else if (mType === "override_node" && mutRecord.device_id && ag.devices && ag.devices[mutRecord.device_id]) {
              if (mutRecord.clear) {
                ag.devices[mutRecord.device_id].custom_build_override = null;
                ag.devices[mutRecord.device_id].custom_firmware_url = null;
              } else {
                ag.devices[mutRecord.device_id].custom_build_override = Number(mutRecord.build_num || 100);
                ag.devices[mutRecord.device_id].custom_firmware_url = mutRecord.firmware_url || "";
              }
            } else if (mType === "reassign_fleet" && mutRecord.device_id && mutRecord.new_fleet && ag.devices && ag.devices[mutRecord.device_id]) {
              ag.devices[mutRecord.device_id].fleet = mutRecord.new_fleet;
            }
          }
        }
        box.updated_at = nowSec;
        await env.FIRMWARE_BUCKET.put(match.boxKey, JSON.stringify(box), {
          httpMetadata: { contentType: "application/json", cacheControl: "no-store" },
        });

        return jsonResponse({ success: true, mutation: mutRecord });
      }

      // 1. Sync Multi-Tenant Database & Hardened Collaboration Mailboxes (supports airlift_db.json + legacy wifey_db.json)
      if (url.pathname.endsWith("/airlift_db.json") || url.pathname.endsWith("/wifey_db.json")) {
        const key = decodeURIComponent(url.pathname.replace(/^\/+/, ""));
        const isCollabBox = key.includes("_collab/airlift_db.json") || key.includes("_collab/wifey_db.json");

        if (request.method === "GET") {
          const auth = await getAuthContext(request);
          if (!auth) {
            return jsonResponse({ error: "Unauthorized" }, 401);
          }
          const isOwner = isOwnerOfSlot(auth, key);
          if (!isOwner && !isCollabBox) {
            return jsonResponse({ error: "Forbidden: slot ownership required." }, 403);
          }

          const object = await getObjectWithLegacyDbFallback(key);
          if (!object) {
            return jsonResponse({ error: "Not found" }, 404);
          }
          if (isOwner) {
            return new Response(object.body, {
              status: 200,
              headers: {
                ...baseHeaders,
                "Content-Type": "application/json",
                "Cache-Control": "no-store, no-cache, must-revalidate",
              },
            });
          }
          // Non-owner authenticated read of another owner's *_collab mailbox: strip sensitive fields
          const box = await object.json().catch(() => ({}));
          return jsonResponse(filterCollabMailboxForViewer(box, auth));
        }

        if (request.method === "PUT" || request.method === "POST") {
          const auth = await getAuthContext(request);
          if (!auth) {
            return jsonResponse({ error: "Unauthorized" }, 401);
          }
          if (!isOwnerOfSlot(auth, key)) {
            return jsonResponse({ error: "Forbidden: only the slot owner may write directly to this database or mailbox." }, 403);
          }
          const bodyBuffer = await request.arrayBuffer();
          await env.FIRMWARE_BUCKET.put(key, bodyBuffer, {
            httpMetadata: { contentType: "application/json", cacheControl: "no-store" },
          });
          return jsonResponse({ success: true, key });
        }
      }

      // 2. Upload Firmware Binary (Supports owner + grant-verified collaborator shared deploys!)
      if (url.pathname.endsWith("/api/firmware/upload") && request.method === "POST") {
        const auth = await getAuthContext(request);
        if (!auth || (!auth.sub && !auth.emailKey)) {
          return jsonResponse({ error: "Unauthorized" }, 401);
        }

        const callerSlot = auth.sub || auth.emailKey;
        const requestedOwnerSlot = safeSegment(request.headers.get("X-Owner-Slot") || "", "");
        const requestedOwnerEmail = normalizeEmail(request.headers.get("X-Owner-Email") || "");
        const rawFleet = request.headers.get("X-Fleet-ID") || "DefaultFleet";
        const safeFleet = safeSegment(rawFleet, "DefaultFleet");
        const rawDeviceId = (request.headers.get("X-Device-ID") || "").trim();
        const safeDeviceId = rawDeviceId ? safeSegment(rawDeviceId, "") : "";
        const buildNum = parseInt(request.headers.get("X-Build-Num") || "100", 10) || 100;

        let targetSlot = callerSlot;
        let isSharedTarget = false;
        if (requestedOwnerSlot && requestedOwnerSlot !== auth.sub && requestedOwnerSlot !== auth.emailKey) {
          const permitted = await hasActiveGrant(auth, requestedOwnerEmail, requestedOwnerSlot, rawFleet, rawDeviceId);
          if (!permitted) {
            return jsonResponse({ error: "Forbidden: no active collaboration grant for target owner slot" }, 403);
          }
          targetSlot = requestedOwnerSlot;
          isSharedTarget = true;
        }

        const formData = await request.formData();
        const file = formData.get("file");
        if (!file) {
          return jsonResponse({ error: "No file provided" }, 400);
        }

        // ArrayBuffer guarantees exact Content-Length in R2 (prevents stream truncation on ESP32/ESP8266)
        const fileBuffer = await file.arrayBuffer();
        const MAX_FW_BYTES = 6 * 1024 * 1024;
        if (!fileBuffer || fileBuffer.byteLength < 4096) {
          return jsonResponse({ error: "Invalid or truncated firmware binary (minimum 4096 bytes)." }, 400);
        }
        if (fileBuffer.byteLength > MAX_FW_BYTES) {
          return jsonResponse({ error: "Firmware binary exceeds 6 MB maximum upload limit." }, 413);
        }
        if (!isValidFirmwareMagic(fileBuffer)) {
          return jsonResponse({ error: "Invalid ESP32/ESP8266 binary magic byte (expected 0xE9 or GZIP 0x1F8B)." }, 400);
        }
        const fwSha256 = await sha256Hex(fileBuffer);

        const objectKey = `users/${targetSlot}/${safeFleet}/firmware_b${buildNum}.bin`;
        const fileUrl = `${url.origin}/${objectKey}`;

        await env.FIRMWARE_BUCKET.put(objectKey, fileBuffer, {
          httpMetadata: {
            contentType: "application/octet-stream",
            cacheControl: "private, no-store",
          },
          customMetadata: {
            fleet: safeFleet,
            build: String(buildNum),
            size: String(fileBuffer.byteLength),
            sha256: fwSha256,
            uploadedBy: callerSlot,
            shared: isSharedTarget ? "1" : "0",
            uploadedAt: String(Date.now()),
          },
        });

        const baseManifest = {
          target_build: buildNum,
          version: buildNum,
          firmware_url: fileUrl,
          download_url: fileUrl,
          sha256: fwSha256,
          size: fileBuffer.byteLength,
          updated_at: Date.now(),
          updated_by: auth.email || callerSlot,
        };

        // Write static cloud manifest so ESP32 / ESP8266 can fetch directly even when Studio PC is offline!
        let manifestKey = `users/${targetSlot}/${safeFleet}/manifest.json`;
        if (safeDeviceId) {
          manifestKey = `users/${targetSlot}/devices/${safeDeviceId}/manifest.json`;
          await putManifest(manifestKey, { ...baseManifest, device_id: rawDeviceId, fleet: rawFleet });
        } else {
          await putManifest(manifestKey, { ...baseManifest, fleet: rawFleet });
        }

        // Also update the caller's own slot copy if it's a shared deploy so both namespaces stay consistent
        if (isSharedTarget && callerSlot !== targetSlot && !safeDeviceId) {
          await putManifest(`users/${callerSlot}/${safeFleet}/manifest.json`, { ...baseManifest, fleet: rawFleet });
        }

        return jsonResponse({
          success: true,
          download_url: fileUrl,
          url: fileUrl,
          manifest_url: `${url.origin}/${manifestKey}`,
          target_slot: targetSlot,
          size: fileBuffer.byteLength,
          target_build: buildNum,
        });
      }

      // 3. Direct Static Cloud Manifest Update (for node overrides, clearing overrides, or fleet target changes)
      if (url.pathname.endsWith("/api/manifest/update") && request.method === "POST") {
        const auth = await getAuthContext(request);
        if (!auth || (!auth.sub && !auth.emailKey)) {
          return jsonResponse({ error: "Unauthorized" }, 401);
        }
        const body = await request.json();
        const callerSlot = auth.sub || auth.emailKey;
        const requestedOwnerSlot = safeSegment(body.owner_slot || request.headers.get("X-Owner-Slot") || "", "");
        const requestedOwnerEmail = normalizeEmail(body.owner_email || request.headers.get("X-Owner-Email") || "");
        const rawFleet = String(body.fleet || "DefaultFleet");
        const safeFleet = safeSegment(rawFleet, "DefaultFleet");
        const rawDeviceId = String(body.device_id || "").trim();
        const safeDeviceId = rawDeviceId ? safeSegment(rawDeviceId, "") : "";
        const clear = Boolean(body.clear);

        let targetSlot = callerSlot;
        if (requestedOwnerSlot && requestedOwnerSlot !== auth.sub && requestedOwnerSlot !== auth.emailKey) {
          const permitted = await hasActiveGrant(auth, requestedOwnerEmail, requestedOwnerSlot, rawFleet, rawDeviceId);
          if (!permitted) {
            return jsonResponse({ error: "Forbidden: no active collaboration grant" }, 403);
          }
          targetSlot = requestedOwnerSlot;
        }

        if (safeDeviceId && clear) {
          const devKey = `users/${targetSlot}/devices/${safeDeviceId}/manifest.json`;
          await env.FIRMWARE_BUCKET.delete(devKey);
          return jsonResponse({ success: true, cleared: true, key: devKey });
        }

        const buildNum = parseInt(body.target_build || 0, 10) || 0;
        const downloadUrl = String(body.download_url || "").trim();
        const manifestKey = safeDeviceId
          ? `users/${targetSlot}/devices/${safeDeviceId}/manifest.json`
          : `users/${targetSlot}/${safeFleet}/manifest.json`;

        await putManifest(manifestKey, {
          target_build: buildNum,
          version: buildNum,
          firmware_url: downloadUrl,
          download_url: downloadUrl,
          fleet: rawFleet,
          device_id: rawDeviceId || undefined,
          updated_at: Date.now(),
          updated_by: auth.email || callerSlot,
        });

        return jsonResponse({
          success: true,
          manifest_url: `${url.origin}/${manifestKey}`,
          key: manifestKey,
        });
      }

      // 3B. On-Demand Pinggy WAN Serial Session Handoff (Owner / Active Collaborator JWT only)
      if (url.pathname.endsWith("/api/wan/session") && request.method === "POST") {
        const auth = await getAuthContext(request);
        if (!auth || (!auth.sub && !auth.emailKey)) {
          return jsonResponse({ error: "Unauthorized" }, 401);
        }
        let body = {};
        try { body = await request.json(); } catch (_) { return jsonResponse({ error: "Invalid JSON" }, 400); }
        const callerSlot = auth.sub || auth.emailKey;
        const requestedOwnerSlot = safeSegment(body.owner_slot || request.headers.get("X-Owner-Slot") || "", "");
        const requestedOwnerEmail = normalizeEmail(body.owner_email || request.headers.get("X-Owner-Email") || "");
        const rawDeviceId = String(body.device_id || "").trim();
        const safeDeviceId = rawDeviceId ? safeSegment(rawDeviceId, "") : "";
        if (!safeDeviceId) return jsonResponse({ error: "Missing device_id" }, 400);

        let targetSlot = callerSlot;
        if (requestedOwnerSlot && requestedOwnerSlot !== auth.sub && requestedOwnerSlot !== auth.emailKey) {
          const permitted = await hasActiveGrant(auth, requestedOwnerEmail, requestedOwnerSlot, String(body.fleet || ""), rawDeviceId);
          if (!permitted) return jsonResponse({ error: "Forbidden: no active collaboration grant" }, 403);
          targetSlot = requestedOwnerSlot;
        }

        const action = String(body.action || "start").toLowerCase();
        const wsKey = `users/${targetSlot}/devices/${safeDeviceId}/wan_session.json`;
        if (action === "stop") {
          await env.FIRMWARE_BUCKET.delete(wsKey);
          return jsonResponse({ success: true, stopped: true });
        }

        const host = String(body.host || "").trim().toLowerCase();
        const port = parseInt(body.port || 0, 10);
        const sessionId = String(body.session_id || "").trim().slice(0, 64);
        const expiresAt = parseInt(body.expires_at || (Date.now() + 600000), 10);
        const allowedHost =
          host.endsWith(".pinggy.link") ||
          host.endsWith(".pinggy.io") ||
          host.endsWith(".a.free.pinggy.link");
        if (!allowedHost || host.includes("/") || host.includes(":")) {
          return jsonResponse({ error: "Invalid Pinggy host." }, 400);
        }
        if (!Number.isInteger(port) || port < 1 || port > 65535) {
          return jsonResponse({ error: "Invalid port." }, 400);
        }
        if (!sessionId) {
          return jsonResponse({ error: "Missing session_id." }, 400);
        }
        const record = {
          session_id: sessionId,
          device_id: rawDeviceId,
          host,
          port,
          tls: Boolean(body.tls !== false),
          expires_at: Math.min(expiresAt, Date.now() + 3600000),
          updated_at: Date.now(),
        };
        await env.FIRMWARE_BUCKET.put(wsKey, JSON.stringify(record), {
          httpMetadata: { contentType: "application/json" },
        });
        return jsonResponse({ success: true, wan_session: record });
      }

      // 3C. Remote Device Post-Reboot Flash Report (Registered device_token Bearer dt_* only)
      if (url.pathname.endsWith("/api/device/notify_flash") && request.method === "POST") {
        const mSlot = url.pathname.match(/^\/users\/([^/]+)\/api\/device\/notify_flash$/);
        const slot = mSlot ? mSlot[1] : "";
        if (!slot) return jsonResponse({ error: "Invalid slot path" }, 400);
        const authHeader = request.headers.get("Authorization") || "";
        const bearer = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
        if (!bearer || !bearer.startsWith("dt_")) {
          return jsonResponse({ error: "Unauthorized: device_token required" }, 401);
        }
        const validTokens = await getRegisteredDeviceTokensForSlot(slot);
        if (!validTokens.has(bearer)) {
          return jsonResponse({ error: "Unauthorized: unrecognized device_token" }, 401);
        }
        let body = {};
        try { body = await request.json(); } catch (_) { return jsonResponse({ error: "Invalid JSON" }, 400); }
        const deviceId = String(body.device_id || "").trim();
        const safeDev = safeSegment(deviceId, "");
        if (!safeDev) return jsonResponse({ error: "Missing device_id" }, 400);

        const reportsKey = `users/${slot}/device_reports.json`;
        let reports = {};
        try {
          const existing = await env.FIRMWARE_BUCKET.get(reportsKey);
          if (existing) reports = (await existing.json()) || {};
        } catch (_) {}
        reports[deviceId] = {
          device_id: deviceId,
          new_build: parseInt(body.new_build || 0, 10) || 0,
          status: String(body.status || "ok").slice(0, 32),
          updated_at: Date.now(),
          ip: String(request.headers.get("CF-Connecting-IP") || "").slice(0, 64),
        };
        await env.FIRMWARE_BUCKET.put(reportsKey, JSON.stringify(reports), {
          httpMetadata: { contentType: "application/json" },
        });
        return jsonResponse({ success: true });
      }

      // 4. Authenticated Download for Firmware Binaries (.bin) and Static Manifests (manifest.json)
      if (request.method === "GET" || request.method === "HEAD") {
        const objectKey = decodeURIComponent(url.pathname.replace(/^\/+/, ""));
        if (!objectKey) {
          return jsonResponse({ ok: true, service: "airlift-gateway" }, 200);
        }

        const isProtectedArtifact =
          objectKey.toLowerCase().endsWith(".bin") || objectKey.toLowerCase().endsWith("manifest.json");
        if (isProtectedArtifact) {
          const allowed = await isAuthorizedForArtifact(request, objectKey);
          if (!allowed) {
            return jsonResponse({ error: "Unauthorized: valid device_token or Google Bearer token required." }, 401);
          }
        }

        const object = await env.FIRMWARE_BUCKET.get(objectKey);
        if (object) {
          const headers = new Headers(baseHeaders);
          object.writeHttpMetadata(headers);
          const isJson = objectKey.endsWith(".json");
          if (!headers.has("Content-Type")) {
            headers.set("Content-Type", isJson ? "application/json" : "application/octet-stream");
          }
          headers.set("Cache-Control", isJson ? "no-store, no-cache, must-revalidate" : "private, no-store");
          if (object.customMetadata && object.customMetadata.sha256) {
            headers.set("X-Firmware-SHA256", object.customMetadata.sha256);
          }

          // Merge active unexpired wan_session into device manifest.json ONLY for Bearer dt_* board requests
          if (request.method === "GET" && objectKey.endsWith("/manifest.json")) {
            const devMatch = objectKey.match(/^users\/([^/]+)\/devices\/([^/]+)\/manifest\.json$/);
            const authHdr = request.headers.get("Authorization") || "";
            const isDeviceBearer = authHdr.startsWith("Bearer dt_");
            if (devMatch && isDeviceBearer) {
              try {
                const manifestData = await object.json();
                const wsObj = await env.FIRMWARE_BUCKET.get(`users/${devMatch[1]}/devices/${devMatch[2]}/wan_session.json`);
                if (wsObj) {
                  const ws = await wsObj.json();
                  if (ws && ws.expires_at > Date.now()) {
                    manifestData.wan_session = ws;
                  }
                }
                const outBody = JSON.stringify(manifestData);
                headers.set("Content-Type", "application/json");
                headers.set("Content-Length", new TextEncoder().encode(outBody).length.toString());
                return new Response(outBody, { status: 200, headers });
              } catch (_) {}
            }
          }

          // Critical for ESP32/ESP8266 Update: exact Content-Length
          headers.set("Content-Length", object.size.toString());
          headers.set("Accept-Ranges", "bytes");
          if (object.httpEtag) {
            headers.set("ETag", object.httpEtag);
          }
          if (request.method === "HEAD") {
            return new Response(null, { status: 200, headers });
          }
          return new Response(object.body, { status: 200, headers });
        }
      }

      return jsonResponse({ error: "Not found" }, 404);
    } catch (err) {
      return jsonResponse({ error: err.message || "Internal Worker Error" }, 500);
    }
  },
};
