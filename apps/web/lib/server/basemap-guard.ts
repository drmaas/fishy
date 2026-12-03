import type { FishyEnv } from "./config";

const LOCAL_DEV_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

export interface BasemapRateLimiter {
  limit(options: { key: string; delta?: number }): Promise<{ success: boolean }>;
}

export interface BasemapRateLimitEnv extends FishyEnv {
  BASEMAP_UPSTREAM_RATE_LIMITER?: BasemapRateLimiter;
}

function isLocalDevHost(hostname: string): boolean {
  const host = hostname.toLowerCase();
  if (LOCAL_DEV_HOSTS.has(host)) return true;
  return host.endsWith(".localhost");
}

function trustedHosts(env: FishyEnv, requestHost: string): Set<string> {
  const hosts = new Set<string>();
  hosts.add(requestHost.toLowerCase());
  const extra = env.FISHY_BASEMAP_TRUSTED_HOSTS;
  if (extra && extra.length > 0) {
    for (const part of extra.split(",")) {
      const trimmed = part.trim().toLowerCase();
      if (trimmed) hosts.add(trimmed);
    }
  }
  if (isLocalDevHost(requestHost)) {
    for (const local of LOCAL_DEV_HOSTS) hosts.add(local);
  }
  return hosts;
}

function headerUrlHostAllowed(value: string, allowed: Set<string>): boolean {
  try {
    return allowed.has(new URL(value).hostname.toLowerCase());
  } catch {
    return false;
  }
}

function originOrRefererMatches(request: Request, url: URL, env: FishyEnv): boolean {
  const allowed = trustedHosts(env, url.hostname);
  const origin = request.headers.get("Origin");
  if (origin) return headerUrlHostAllowed(origin, allowed);
  const referer = request.headers.get("Referer");
  if (referer) return headerUrlHostAllowed(referer, allowed);
  return false;
}

/** True when the request may use the MapTiler upstream proxy (same-site or local dev). */
export function basemapUpstreamSiteAllowed(request: Request, url: URL, env: FishyEnv): boolean {
  const requestHost = url.hostname.toLowerCase();
  if (isLocalDevHost(requestHost)) return true;

  const secFetchSite = request.headers.get("Sec-Fetch-Site")?.toLowerCase();
  if (secFetchSite === "cross-site" || secFetchSite === "none") return false;
  if (secFetchSite === "same-origin" || secFetchSite === "same-site") {
    return originOrRefererMatches(request, url, env);
  }
  return originOrRefererMatches(request, url, env);
}

/** True when the caller exceeded the optional per-IP upstream rate limit. */
export async function basemapUpstreamRateLimited(request: Request, env: BasemapRateLimitEnv): Promise<boolean> {
  const limiter = env.BASEMAP_UPSTREAM_RATE_LIMITER;
  if (!limiter) return false;
  const ip =
    request.headers.get("CF-Connecting-IP") ??
    request.headers.get("cf-connecting-ip") ??
    request.headers.get("X-Forwarded-For")?.split(",")[0]?.trim();
  if (!ip) return false;
  try {
    const { success } = await limiter.limit({ key: ip });
    return !success;
  } catch {
    return false;
  }
}