import { describe, expect, it } from "vitest";
import { basemapUpstreamRateLimited, basemapUpstreamSiteAllowed } from "./basemap-guard";

const ENV = {};

function request(
  host: string,
  path: string,
  headers: Record<string, string> = {},
): { request: Request; url: URL } {
  const url = new URL(`https://${host}${path}`);
  return { request: new Request(url.toString(), { headers }), url };
}

describe("basemapUpstreamSiteAllowed", () => {
  it("allows same-origin browser fetches on the deployed host", () => {
    const { request: req, url } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf", {
      "Sec-Fetch-Site": "same-origin",
      Origin: "https://fishy.example",
    });
    expect(basemapUpstreamSiteAllowed(req, url, ENV)).toBe(true);
  });

  it("rejects cross-site fetches", () => {
    const { request: req, url } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf", {
      "Sec-Fetch-Site": "cross-site",
      Origin: "https://evil.example",
    });
    expect(basemapUpstreamSiteAllowed(req, url, ENV)).toBe(false);
  });

  it("rejects origin-less production requests", () => {
    const { request: req, url } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf");
    expect(basemapUpstreamSiteAllowed(req, url, ENV)).toBe(false);
  });

  it("allows localhost without origin headers", () => {
    const { request: req, url } = request("localhost", "/api/basemap/upstream/tiles/v3/0/0/0.pbf");
    expect(basemapUpstreamSiteAllowed(req, url, ENV)).toBe(true);
  });

  it("honors extra trusted hosts from the environment", () => {
    const { request: req, url } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf", {
      "Sec-Fetch-Site": "same-site",
      Origin: "https://preview.fishy.example",
    });
    expect(basemapUpstreamSiteAllowed(req, url, { FISHY_BASEMAP_TRUSTED_HOSTS: "preview.fishy.example" })).toBe(true);
  });
});

describe("basemapUpstreamRateLimited", () => {
  it("is inactive when the rate limit binding is missing", async () => {
    const { request: req } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf");
    await expect(basemapUpstreamRateLimited(req, ENV)).resolves.toBe(false);
  });

  it("returns true when the binding rejects the caller", async () => {
    const { request: req } = request("fishy.example", "/api/basemap/upstream/tiles/v3/0/0/0.pbf", {
      "CF-Connecting-IP": "203.0.113.10",
    });
    const limiter = {
      limit: async () => ({ success: false }),
    };
    await expect(basemapUpstreamRateLimited(req, { ...ENV, BASEMAP_UPSTREAM_RATE_LIMITER: limiter })).resolves.toBe(
      true,
    );
  });
});