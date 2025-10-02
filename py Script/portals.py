
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Ανάκτηση raw ESRI JSON features από τα ArcGIS Portals μέσω proxy.
- ΧΩΡΙΣ reprojection / μετατροπή γεωμετρίας
- ΧΩΡΙΣ maxAllowableOffset (πλήρης γεωμετρία)
- Preflight ανά layer για capabilities & maxRecordCount
- Pagination με resultRecordCount/resultOffset
- GET με fallback σε POST σε περίπτωση 400
- Έξοδος: ένα <Portal>.json με ΟΛΑ τα features από τα δηλωμένα layers

Απαιτήσεις:
  pip install requests
"""

import json
import time
from typing import Dict, List, Any, Optional
import requests

# ---------------------------------------------------------------------------
# ΡΥΘΜΙΣΕΙΣ
# ---------------------------------------------------------------------------

PROXY_BASE = "https://ops.arxaiologikoktimatologio.gov.gr/arcgisproxyportal/proxy.ashx"

PORTALS: Dict[str, List[int]] = {
    "HistoricalPortal": [0, 1, 2],
    "MonumentsPortal": [0, 1, 2],
    "MuseumsPortal": [0],
    "SimpleGeometriesPortal": [0, 2, 4, 6],
    "XwrosPortal": [0, 1, 2],
    "ZonesPortal": [0, 1, 2],
    "NaturalPortal": [0, 2]
}

# Envelope Ελλάδας σε Web Mercator (EPSG:102100) — όπως το δίνεις
ENVELOPE_102100 = {
    "xmin": 1982470.78,
    "ymin": 4460843.37,
    "xmax": 3475744.60,
    "ymax": 4668816.60,
    "spatialReference": {"wkid": 102100},
}

IN_WKID = 102100     # inSR που στέλνουμε (envelope)
OUT_WKID = 102100    # outSR που ζητάμε από τον server (ΚΑΜΙΑ αλλαγή)

PAGE_SLEEP_SECONDS = 0.2   # μικρό throttle ανά σελίδα για ευγένεια

# HTTP headers τύπου browser
HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Referer": "https://www.arxaiologikoktimatologio.gov.gr/",
    "Origin": "https://www.arxaiologikoktimatologio.gov.gr",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
}

# ---------------------------------------------------------------------------
# ΒΟΗΘΗΤΙΚΑ
# ---------------------------------------------------------------------------

def proxy_url(full_target_url: str) -> str:
    """Χτίζει το proxy URL με το πλήρες target URL μετά το '?'. """
    return f"{PROXY_BASE}?{full_target_url}"

def layer_info(portal: str, layer_id: int) -> Optional[Dict[str, Any]]:
    """Preflight: …/MapServer/<id>?f=pjson → capabilities, maxRecordCount, κτλ."""
    target = f"https://ops.arxaiologikoktimatologio.gov.gr/arcgis/rest/services/Portal/{portal}/MapServer/{layer_id}"
    url = proxy_url(target)
    try:
        r = requests.get(url, headers=HEADERS, params={"f": "pjson"}, timeout=30)
        if r.status_code >= 400:
            print(f"  ! Info HTTP {r.status_code} → {r.url}")
            return None
        return r.json()
    except Exception as e:
        print(f"  ! Info failed for {portal}/{layer_id}: {e}")
        return None

def supports_query(layer_json: Dict[str, Any]) -> bool:
    caps = (layer_json or {}).get("capabilities", "") or ""
    return "Query" in caps

def layer_max_record_count(layer_json: Dict[str, Any], default=1000) -> int:
    mrc = (layer_json or {}).get("maxRecordCount")
    try:
        return int(mrc) if mrc is not None else default
    except Exception:
        return default

# ---------------------------------------------------------------------------
# QUERY (raw ESRI JSON, outSR=102100, ΧΩΡΙΣ maxAllowableOffset)
# ---------------------------------------------------------------------------

def query_layer_raw(portal: str, layer_id: int, page_size: int) -> List[Dict[str, Any]]:
    """
    Κλήσεις μέσω proxy.ashx σε …/query, με:
      - f=json, returnGeometry=true, spatialRel=Intersects
      - geometry=envelope(102100), inSR=102100
      - outSR=102100 (ΔΕΝ αλλάζουμε SR)
      - outFields=*
      - resultRecordCount/resultOffset για pagination
      - ΧΩΡΙΣ maxAllowableOffset (πλήρης γεωμετρία)
    Αν πάρουμε 400 με GET, retry ως POST.
    """
    target = f"https://ops.arxaiologikoktimatologio.gov.gr/arcgis/rest/services/Portal/{portal}/MapServer/{layer_id}/query"
    base_url = proxy_url(target)

    all_feats: List[Dict[str, Any]] = []
    offset = 0

    while True:
        params = {
            "f": "json",
            "returnGeometry": "true",
            "spatialRel": "esriSpatialRelIntersects",
            "geometry": json.dumps(ENVELOPE_102100, ensure_ascii=False),
            "geometryType": "esriGeometryEnvelope",
            "inSR": IN_WKID,
            "outFields": "*",
            "outSR": OUT_WKID,
            "resultRecordCount": page_size,
            "resultOffset": offset,
            "where": "1=1",
        }

        try:
            r = requests.get(base_url, headers=HEADERS, params=params, timeout=60)
            if r.status_code == 400:
                # Κάποια layers/proxy απαιτούν POST
                r = requests.post(base_url, headers=HEADERS, data=params, timeout=60)
            if r.status_code >= 400:
                print("  ! HTTP", r.status_code, "→", r.url)
                r.raise_for_status()
            data = r.json()
        except Exception as e:
            raise RuntimeError(f"Request failed for {portal}/{layer_id} @ offset {offset}: {e}")

        if "error" in data:
            raise RuntimeError(f"ArcGIS error on {portal}/{layer_id}: {data['error']}")

        feats = data.get("features", [])
        all_feats.extend(feats)

        if not feats or len(feats) < page_size:
            break

        offset += page_size
        time.sleep(PAGE_SLEEP_SECONDS)

    return all_feats

# ---------------------------------------------------------------------------
# Συλλογή ανά Portal & Έξοδος RAW ESRI JSON
# ---------------------------------------------------------------------------

def collect_portal_raw(portal: str, layers: List[int]) -> Dict[str, Any]:
    """
    Ενώνει τα features από όλα τα δηλωμένα layers του portal, ΧΩΡΙΣ καμία μετατροπή.
    Επιστρέφει raw ESRI JSON αντικείμενο με spatialReference=102100 και features = [...]
    Συν το metadata των layers που τραβήχτηκαν (χρήσιμο για debug).
    """
    all_features: List[Dict[str, Any]] = []
    used_layers: List[Dict[str, Any]] = []

    for lyr in layers:
        print(f"[{portal}] Layer {lyr}: preflight…")
        info = layer_info(portal, lyr)
        if not info:
            print(f"[{portal}] Layer {lyr}: skip (no info)")
            continue
        if not supports_query(info):
            print(f"[{portal}] Layer {lyr}: skip (no Query capability)")
            continue

        page_size = layer_max_record_count(info, default=1000)
        print(f"[{portal}] Layer {lyr}: maxRecordCount={page_size} → querying…")

        try:
            feats = query_layer_raw(portal, lyr, page_size=page_size)
            print(f"[{portal}] Layer {lyr}: {len(feats)} features")
            all_features.extend(feats)
            used_layers.append({
                "layerId": lyr,
                "name": info.get("name"),
                "type": info.get("type"),
                "maxRecordCount": info.get("maxRecordCount"),
                "geometryType": info.get("geometryType"),
            })
        except Exception as e:
            print(f"[{portal}] Layer {lyr}: SKIP due to error → {e}")

    print(f"[{portal}] TOTAL features: {len(all_features)}")

    # Χτίζουμε ΕΝΑ raw ESRI JSON per portal
    return {
        "objectIdFieldName": "OBJECTID",  # πιθανόν να διαφέρει ανά layer, το κρατάμε ενδεικτικά
        "globalIdFieldName": "",          # συνήθως κενό
        "geometryType": None,             # μικτό περιεχόμενο από πολλά layers → αφήνεται None
        "spatialReference": {"wkid": OUT_WKID},
        "fields": [],                     # δεν ενοποιούμε τα schemas τώρα
        "features": all_features,         # ωμά features όπως δόθηκαν από το API
        "sourceLayers": used_layers,      # βοήθημα για να ξέρεις τι ενσωματώθηκε
    }

def write_json(path: str, content: Dict[str, Any]):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False)

# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    for portal, layers in PORTALS.items():
        try:
            raw_bundle = collect_portal_raw(portal, layers)
            out_path = f"{portal}.json"
            write_json(out_path, raw_bundle)
            print(f"✓ Wrote {out_path} (features: {len(raw_bundle.get('features', []))})")
        except Exception as e:
            print(f"✗ {portal}: {e}")

if __name__ == "__main__":
    main()
