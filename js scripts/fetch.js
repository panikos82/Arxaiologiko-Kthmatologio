// ak_fetch_raw_esrijson.js
// Node 18+ (global fetch). Γράφει RAW Esri JSON ανά Portal, χωρίς reprojection,
// χωρίς maxAllowableOffset (πλήρης γεωμετρία), με preflight + pagination.

import { writeFile } from "node:fs/promises";

// ------------------------------------------------------------
// Ρυθμίσεις
// ------------------------------------------------------------
const PROXY_BASE =
  "https://ops.arxaiologikoktimatologio.gov.gr/arcgisproxyportal/proxy.ashx";
const ARCGIS_BASE =
  "https://ops.arxaiologikoktimatologio.gov.gr/arcgis/rest/services/Portal";

// Portals & διαθέσιμοι layers
const PORTALS = {
  HistoricalPortal: [0, 1, 2],
  MonumentsPortal: [0, 1, 2],
  MuseumsPortal: [0],
  SimpleGeometriesPortal: [0, 2, 4, 6],
  XwrosPortal: [0, 1, 2],
  ZonesPortal: [0, 1, 2],
};

// Envelope Ελλάδας σε EPSG:102100 (όπως μου έδωσες)
const ENVELOPE_102100 = {
  xmin: 1982470.78,
  ymin: 4460843.37,
  xmax: 3475744.6,
  ymax: 4668816.6,
  spatialReference: { wkid: 102100 },
};

const IN_WKID = 102100; // inSR
const OUT_WKID = 102100; // outSR (κρατάμε όπως δίνει ο server)
const SLEEP_BETWEEN_CALLS_MS = 200;

// ------------------------------------------------------------
// Helpers
// ------------------------------------------------------------
const HEADERS = {
  Accept: "*/*",
  "Accept-Language": "en-US,en;q=0.9",
  Connection: "keep-alive",
  Referer: "https://www.arxaiologikoktimatologio.gov.gr/",
  Origin: "https://www.arxaiologikoktimatologio.gov.gr",
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
};

function proxyUrl(fullTargetUrl) {
  // proxy.ashx?<full target url>
  return `${PROXY_BASE}?${fullTargetUrl}`;
}

async function sleep(ms) {
  if (ms > 0) await new Promise((r) => setTimeout(r, ms));
}

async function httpGetJson(url, params) {
  const qs = new URLSearchParams(params);
  const resp = await fetch(`${url}&${qs.toString()}`, { headers: HEADERS });
  const text = await resp.text();
  if (!resp.ok) {
    throw new Error(
      `HTTP ${resp.status} ${resp.statusText}\nURL: ${resp.url}\nBody: ${text.slice(
        0,
        500
      )}`
    );
  }
  try {
    return JSON.parse(text);
  } catch (e) {
    throw new Error(`Invalid JSON from ${url}: ${e}\nBody: ${text.slice(0, 500)}`);
  }
}

async function httpPostJson(url, params) {
  const body = new URLSearchParams(params).toString();
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      ...HEADERS,
      "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
    },
    body,
  });
  const text = await resp.text();
  if (!resp.ok) {
    throw new Error(
      `HTTP ${resp.status} ${resp.statusText}\nURL: ${resp.url}\nBody: ${text.slice(
        0,
        500
      )}`
    );
  }
  try {
    return JSON.parse(text);
  } catch (e) {
    throw new Error(`Invalid JSON (POST) from ${url}: ${e}\nBody: ${text.slice(0, 500)}`);
  }
}

async function layerInfo(portal, layerId) {
  const target = `${ARCGIS_BASE}/${portal}/MapServer/${layerId}`;
  const url = proxyUrl(target);
  try {
    return await httpGetJson(url, { f: "pjson" });
  } catch (e) {
    console.warn(`  ! Info failed for ${portal}/${layerId}: ${e.message}`);
    return null;
  }
}

function supportsQuery(info) {
  const caps = (info?.capabilities ?? "").toString();
  return caps.includes("Query");
}

function layerMaxRecordCount(info, fallback = 1000) {
  const v = info?.maxRecordCount;
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : fallback;
}

// ------------------------------------------------------------
// Core: fetch features RAW (no reprojection, no maxAllowableOffset)
// ------------------------------------------------------------
async function fetchLayerRaw(portal, layerId, pageSize) {
  const target = `${ARCGIS_BASE}/${portal}/MapServer/${layerId}/query`;
  const url = proxyUrl(target);
  const geometryParam = JSON.stringify(ENVELOPE_102100);

  let all = [];
  let offset = 0;

  while (true) {
    const params = {
      f: "json",
      returnGeometry: "true",
      spatialRel: "esriSpatialRelIntersects",
      geometry: geometryParam, // θα URL-encoded από URLSearchParams
      geometryType: "esriGeometryEnvelope",
      inSR: IN_WKID,
      outFields: "*",
      outSR: OUT_WKID,
      resultRecordCount: pageSize,
      resultOffset: offset,
      where: "1=1",
      returnExceededLimitFeatures: "true",
      // ΔΕΝ στέλνουμε maxAllowableOffset => πλήρης γεωμετρία
    };

    let data;
    try {
      data = await httpGetJson(url, params);
    } catch (e) {
      // Retry ως POST σε περίπτωση 400 ή περίεργου proxy
      if (e.message.startsWith("HTTP 400")) {
        try {
          data = await httpPostJson(url, params);
        } catch (e2) {
          throw new Error(
            `Request failed (GET→POST) for ${portal}/${layerId} @ offset ${offset}:\n${e2.message}`
          );
        }
      } else {
        throw new Error(
          `Request failed (GET) for ${portal}/${layerId} @ offset ${offset}:\n${e.message}`
        );
      }
    }

    if (data?.error) {
      throw new Error(
        `ArcGIS error for ${portal}/${layerId} @ offset ${offset}: ${JSON.stringify(
          data.error
        )}`
      );
    }

    const feats = Array.isArray(data?.features) ? data.features : [];
    all = all.concat(feats);

    if (feats.length < pageSize) break; // last page
    offset += pageSize;
    await sleep(SLEEP_BETWEEN_CALLS_MS);
  }

  return all;
}

// ------------------------------------------------------------
// Main
// ------------------------------------------------------------
async function main() {
  // Μαζεύουμε RAW features ανά Portal
  for (const [portal, layers] of Object.entries(PORTALS)) {
    console.log(`[${portal}] layers: ${layers.join(", ")}`);
    const portalFeatures = [];
    const usedLayers = [];

    for (const layerId of layers) {
      console.log(`  - Layer ${layerId}: preflight…`);
      const info = await layerInfo(portal, layerId);
      if (!info) {
        console.warn(`    skip (no info)`);
        continue;
      }
      if (!supportsQuery(info)) {
        console.warn(`    skip (no Query capability)`);
        continue;
      }
      const pageSize = layerMaxRecordCount(info, 1000);
      console.log(`    maxRecordCount=${pageSize} → querying…`);

      try {
        const feats = await fetchLayerRaw(portal, layerId, pageSize);
        console.log(`    +${feats.length} features`);
        portalFeatures.push(...feats);
        usedLayers.push({
          layerId,
          name: info.name,
          type: info.type,
          maxRecordCount: info.maxRecordCount,
          geometryType: info.geometryType,
        });
      } catch (e) {
        console.warn(`    SKIP due to error → ${e.message}`);
      }
    }

    console.log(`[${portal}] TOTAL: ${portalFeatures.length}`);

    // Γράφουμε ένα RAW Esri JSON ανά Portal (spatialReference + features)
    const outObj = {
      spatialReference: { wkid: OUT_WKID },
      features: portalFeatures,
      sourceLayers: usedLayers,
    };
    const outPath = `${portal}.json`;
    await writeFile(outPath, JSON.stringify(outObj, null, 2), "utf8");
    console.log(`[WRITE] ${outPath}  (features: ${portalFeatures.length})\n`);
  }
}

// Εκτέλεση
main().catch((err) => {
  console.error("FATAL:", err);
  process.exit(1);
});
