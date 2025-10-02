#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Ανάκτηση features από τα ArcGIS Portals (μέσω proxy) για ολόκληρη την Ελλάδα,
με γεωμετρία που ζητείται/έρχεται σε EPSG:102100 (outSR=102100) και
ΤΟΠΙΚΟ reprojection σε EPSG:2100 για έξοδο GeoJSON ανά Portal, έτοιμο για QGIS.

Απαιτήσεις:
  pip install requests pyproj
"""

import json
import time
from typing import Dict, List, Any, Optional
import requests
from pyproj import Transformer

# ---------------------------------------------------------------------------
# ΡΥΘΜΙΣΕΙΣ
# ---------------------------------------------------------------------------

PROXY_BASE = "https://ops.arxaiologikoktimatologio.gov.gr/arcgisproxyportal/proxy.ashx"

PORTALS: Dict[str, List[int]] = {
    "HistoricalPortal": [0, 1, 2],
    "MonumentsPortal": [0, 1, 2],
    "Museums": [0],
    "SimpleGeometriesPortal": [0, 2, 4, 6],
    "XwrosPortal": [0, 1, 2],
    "ZonesPortal": [0, 1, 2],
    "NaturalPortal": [0, 1, 2]
}

# Envelope Ελλάδας σε Web Mercator (EPSG:102100) — όπως στο request σου
ENVELOPE_102100 = {
    "xmin": 1982470.78,
    "ymin": 4460843.37,
    "xmax": 3475744.60,
    "ymax": 4668816.60,
    "spatialReference": {"wkid": 102100},
}

IN_WKID   = 102100    # inSR (το envelope που στέλνουμε)
OUT_WKID  = 102100    # outSR (τι ζητάμε από τον server) — ΜΕΝΕΙ 102100
TARGET_EPSG = 2100    # τοπικό reprojection για το GeoJSON εξόδου

PAGE_SLEEP_SECONDS = 0.2   # μικρό throttle για ευγένεια
# ΔΕΝ στέλνουμε maxAllowableOffset -> πλήρης γεωμετρία

HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Referer": "https://www.arxaiologikoktimatologio.gov.gr/",
    "Origin": "https://www.arxaiologikoktimatologio.gov.gr",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
}

# ---------------------------------------------------------------------------
# Τοπικός μετασχηματισμός 102100 -> 2100
# ---------------------------------------------------------------------------

TRANSFORMER = Transformer.from_crs(f"EPSG:{OUT_WKID}", f"EPSG:{TARGET_EPSG}", always_xy=True)

def _tx_point(x: float, y: float):
    X, Y = TRANSFORMER.transform(x, y)
    return [X, Y]

def _tx_seq(seq: List[List[float]]) -> List[List[float]]:
    # seq: [[x,y], [x,y], ...]
    return [_tx_point(x, y) for x, y in seq]

# ---------------------------------------------------------------------------
# EsriJSON → GeoJSON (με τοπικό reprojection σε 2100)
# ---------------------------------------------------------------------------

def esri_to_geojson_geom_2100(geom: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Παίρνει ESRI geometry σε 102100 και επιστρέφει GeoJSON geometry σε 2100.
    Υποστηρίζει Point, MultiPoint, Polyline (paths), Polygon (rings).
    """
    if not geom:
        return None

    if "x" in geom and "y" in geom:
        return {"type": "Point", "coordinates": _tx_point(geom["x"], geom["y"])}

    if "points" in geom and geom["points"]:
        return {"type": "MultiPoint", "coordinates": _tx_seq(geom["points"])}

    if "paths" in geom and geom["paths"] is not None:
        paths = geom["paths"] or []
        if len(paths) == 1:
            return {"type": "LineString", "coordinates": _tx_seq(paths[0])}
        else:
            return {"type": "MultiLineString", "coordinates": [_tx_seq(p) for p in paths]}

    if "rings" in geom and geom["rings"] is not None:
        rings = geom["rings"] or []
        return {"type": "Polygon", "coordinates": [_tx_seq(r) for r in rings]}

    return None

def features_to_geojson_2100(esri_features: List[Dict[str, Any]]) -> Dict[str, Any]:
    gj_feats = []
    for f in esri_features:
        attrs = f.get("attributes", {}) or {}
        geom_2100 = esri_to_geojson_geom_2100(f.get("geometry"))
        gj_feats.append({"type": "Feature", "geometry": geom_2100, "properties": attrs})

    return {
        "type": "FeatureCollection",
        "name": "ak_epsg2100",
        # Το "crs" είναι εκτός RFC 7946 αλλά το QGIS το διαβάζει — βοηθάει να δηλώνεται.
        "crs": {"type": "name", "properties": {"name": "EPSG:2100"}},
        "features": gj_feats,
    }

# ---------------------------------------------------------------------------
# ΒΟΗΘΗΤΙΚΑ (proxy + layer info)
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
# QUERY (όπως ο browser request — outSR=102100, ΧΩΡΙΣ maxAllowableOffset)
# ---------------------------------------------------------------------------

def query_layer_102100(portal: str, layer_id: int, page_size: int) -> List[Dict[str, Any]]:
    """
    Κλήσεις μέσω proxy.ashx σε …/query, με:
      - f=json, returnGeometry=true, spatialRel=Intersects
      - geometry=envelope(102100), inSR=102100
      - outSR=102100 (ΟΧΙ 2100)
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
            "outSR": OUT_WKID,           # μένει 102100
            "resultRecordCount": page_size,
            "resultOffset": offset,
            "where": "1=1",
            # ΔΕΝ στέλνουμε maxAllowableOffset
        }

        try:
            r = requests.get(base_url, headers=HEADERS, params=params, timeout=60)
            if r.status_code == 400:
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
# Συλλογή ανά Portal & έξοδος
# ---------------------------------------------------------------------------

def collect_portal_features(portal: str, layers: List[int]) -> List[Dict[str, Any]]:
    agg: List[Dict[str, Any]] = []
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
            feats = query_layer_102100(portal, lyr, page_size=page_size)
            print(f"[{portal}] Layer {lyr}: {len(feats)} features")
            agg.extend(feats)
        except Exception as e:
            print(f"[{portal}] Layer {lyr}: SKIP due to error → {e}")

    print(f"[{portal}] TOTAL: {len(agg)}")
    return agg

def write_geojson(path: str, content: Dict[str, Any]):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False)

# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    for portal, layers in PORTALS.items():
        try:
            esri_feats_102100 = collect_portal_features(portal, layers)
            gj_2100 = features_to_geojson_2100(esri_feats_102100)  # τοπικό reprojection
            out_path = f"{portal}.geojson"
            write_geojson(out_path, gj_2100)
            print(f"✓ Wrote {out_path} (features: {len(gj_2100['features'])})")
        except Exception as e:
            print(f"✗ {portal}: {e}")

if __name__ == "__main__":
    main()
