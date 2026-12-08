#!/usr/bin/env python3
"""
CXR Rider Hub — Automated Taiwan Speed Camera Database Builder
Merges:
  1. Taiwan NPA (內政部警政署) data.gov.tw Dataset 7320 (official fixed speed cameras)
  2. OpenStreetMap Taiwan (Geofabrik taiwan-latest.osm.pbf, highway=speed_camera)
Outputs:
  - data/speedcam_tw.json (full Taiwan merged DB)
  - data/speedcam_{north,central,south,east,islands}.json (regional splits)
"""

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

DATA_GOV_META_URL = "https://data.gov.tw/api/v2/rest/dataset/7320"
NPA_FALLBACK_CSV_URL = (
    "https://opdadm.moi.gov.tw/api/v1/no-auth/resource/api/dataset/"
    "EA5E6FCD-B82D-43B7-A5CF-E9893253187E/resource/"
    "001F6C8A-695F-42D8-9967-E832F73AE508/download"
)
GEOFABRIK_TW_PBF_URL = "https://download.geofabrik.de/asia/taiwan-latest.osm.pbf"
USER_AGENT = "CXR-Rider-Hub-SpeedCam-Builder/1.0 (+https://github.com/baoo1230/cxr-rider-hub)"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def fetch_bytes(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_file(url: str, dest: Path, timeout: int = 180) -> None:
    import subprocess
    # Prefer curl -4 (force IPv4) because GitHub Actions runners lack IPv6 routing and fail on AAAA-first hosts like Geofabrik
    cmd = [
        "curl", "-4", "-fSL", "--retry", "3", "--retry-delay", "3",
        "--max-time", str(timeout),
        "-A", USER_AGENT,
        "-o", str(dest),
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and dest.exists() and dest.stat().st_size > 1024:
        return
    print(f"[DL] curl -4 failed ({res.stderr.strip()}), falling back to urllib")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)


def parse_limit(raw: str, default: int = 50) -> int:
    if not raw:
        return default
    m = re.search(r"\d+", str(raw))
    if not m:
        return default
    val = int(m.group(0))
    return val if 20 <= val <= 130 else default


def osm_direction_to_zh(raw: str) -> str:
    if not raw:
        return "雙向"
    s = raw.strip().upper()
    if s in ("BOTH", "ALL", "BIDIRECTIONAL", "0-360", "雙向"):
        return "雙向"
    # Compass letter
    cardinal = {
        "N": "北向", "NE": "東北向", "E": "東向", "SE": "東南向",
        "S": "南向", "SW": "西南向", "W": "西向", "NW": "西北向",
    }
    if s in cardinal:
        return cardinal[s]
    # Numeric degrees (first value if semicolon-separated)
    parts = [p.strip() for p in re.split(r"[;,/]", s) if p.strip()]
    if len(parts) >= 2:
        return "雙向"
    try:
        deg = float(parts[0]) % 360.0
        if deg >= 315 or deg < 45:
            return "北向"
        if 45 <= deg < 135:
            return "東向"
        if 135 <= deg < 225:
            return "南向"
        return "西向"
    except ValueError:
        return "雙向"


def fetch_npa_cameras() -> list[dict]:
    csv_url = NPA_FALLBACK_CSV_URL
    try:
        meta = json.loads(fetch_bytes(DATA_GOV_META_URL, timeout=20).decode("utf-8"))
        for d in meta.get("result", {}).get("distribution", []):
            u = d.get("resourceDownloadUrl", "")
            if u.startswith("http"):
                csv_url = u
                break
    except Exception as e:
        print(f"[NPA] Metadata lookup failed ({e}), using fallback URL")

    print(f"[NPA] Downloading CSV from {csv_url}")
    raw_bytes = fetch_bytes(csv_url, timeout=45)
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))

    cameras = []
    seen = set()
    for row in reader:
        # Normalize keys
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        lat_s = norm.get("latitude") or norm.get("緯度") or ""
        lng_s = norm.get("longitude") or norm.get("經度") or ""
        try:
            lat = float(lat_s)
            lng = float(lng_s)
        except ValueError:
            continue
        if not (21.5 <= lat <= 26.5 and 118.0 <= lng <= 122.5):
            continue

        cid = f"{lat:.5f}_{lng:.5f}"
        if cid in seen:
            continue
        seen.add(cid)

        city = norm.get("cityname") or norm.get("縣市") or ""
        region = norm.get("regionname") or norm.get("鄉鎮") or ""
        addr = norm.get("address") or norm.get("地址") or f"{city}{region}"
        direction = norm.get("direct") or norm.get("方向") or "雙向"
        limit = parse_limit(norm.get("limit") or norm.get("速限") or "", default=50)

        cameras.append({
            "id": cid,
            "lat": round(lat, 5),
            "lng": round(lng, 5),
            "lim": limit,
            "rd": addr[:36],
            "dir": direction,
            "city": city,
            "src": "npa",
        })
    print(f"[NPA] Parsed {len(cameras)} official cameras")
    return cameras


def fetch_osm_cameras(pbf_path: Path, keep_pbf: bool = False) -> list[dict]:
    import osmium  # type: ignore

    if not pbf_path.exists():
        print(f"[OSM] Downloading {GEOFABRIK_TW_PBF_URL} -> {pbf_path}")
        download_file(GEOFABRIK_TW_PBF_URL, pbf_path, timeout=180)
    else:
        print(f"[OSM] Using cached PBF: {pbf_path}")

    class SpeedCamHandler(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.items = []

        def node(self, n):
            if not n.location.valid():
                return
            tags = n.tags
            hw = tags.get("highway", "")
            enf = tags.get("enforcement", "")
            if hw != "speed_camera" and enf != "maxspeed":
                return
            lat = n.location.lat
            lng = n.location.lon
            if not (21.5 <= lat <= 26.5 and 118.0 <= lng <= 122.5):
                return
            limit = parse_limit(tags.get("maxspeed", ""), default=50)
            direction = osm_direction_to_zh(tags.get("direction", ""))
            name = (
                tags.get("name:zh")
                or tags.get("name")
                or tags.get("addr:street")
                or tags.get("ref")
                or tags.get("description")
                or "OSM 測速照相點"
            )
            self.items.append({
                "id": f"{lat:.5f}_{lng:.5f}",
                "lat": round(lat, 5),
                "lng": round(lng, 5),
                "lim": limit,
                "rd": str(name).strip()[:36],
                "dir": direction,
                "city": "",
                "src": "osm",
            })

    handler = SpeedCamHandler()
    handler.apply_file(str(pbf_path))
    print(f"[OSM] Extracted {len(handler.items)} speed_camera nodes from Taiwan PBF")
    if not keep_pbf and pbf_path.exists():
        try:
            pbf_path.unlink()
        except OSError:
            pass
    return handler.items


def merge_and_dedup(npa_list: list[dict], osm_list: list[dict], radius_m: float = 45.0) -> tuple[list[dict], int]:
    merged = list(npa_list)
    # Build simple 0.01-deg spatial grid (~1.1km cells) for O(1) dedup
    grid: dict[tuple[int, int], list[dict]] = {}

    def cell_of(lat: float, lng: float) -> tuple[int, int]:
        return (int(lat * 100), int(lng * 100))

    def index_point(pt: dict) -> None:
        c = cell_of(pt["lat"], pt["lng"])
        grid.setdefault(c, []).append(pt)

    for pt in merged:
        index_point(pt)

    osm_added = 0
    for pt in osm_list:
        cx, cy = cell_of(pt["lat"], pt["lng"])
        duplicate = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for existing in grid.get((cx + dx, cy + dy), ()):
                    if haversine_m(pt["lat"], pt["lng"], existing["lat"], existing["lng"]) <= radius_m:
                        duplicate = True
                        break
                if duplicate:
                    break
            if duplicate:
                break
        if not duplicate:
            merged.append(pt)
            index_point(pt)
            osm_added += 1

    print(f"[MERGE] NPA={len(npa_list)}, OSM added={osm_added}, Total={len(merged)}")
    return merged, osm_added


def classify_region(pt: dict) -> str:
    lat, lng = pt["lat"], pt["lng"]
    # Offshore islands (Kinmen, Matsu, Penghu)
    if lng < 119.85:
        return "islands"
    # East Taiwan (Yilan, Hualien, Taitung)
    if lng >= 121.30 and lat < 24.85:
        return "east"
    if lng >= 121.05 and lat < 23.80:
        return "east"
    # North / Central / South by latitude
    if lat >= 24.65:
        return "north"
    if lat >= 23.45:
        return "central"
    return "south"


def strip_internal(pt: dict) -> dict:
    return {
        "id": pt["id"],
        "lat": pt["lat"],
        "lng": pt["lng"],
        "lim": pt["lim"],
        "rd": pt["rd"],
        "dir": pt["dir"],
        "src": pt["src"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="data", help="Output directory for JSON files")
    parser.add_argument("--pbf-path", default="/tmp/taiwan-latest.osm.pbf", help="Temp path for Geofabrik PBF")
    parser.add_argument("--keep-pbf", action="store_true", help="Keep downloaded PBF file")
    parser.add_argument("--skip-osm", action="store_true", help="Skip OSM merge (NPA only)")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    npa = fetch_npa_cameras()
    osm = []
    if not args.skip_osm:
        osm = fetch_osm_cameras(Path(args.pbf_path), keep_pbf=args.keep_pbf)

    merged, osm_added = merge_and_dedup(npa, osm)

    tz_tw = timezone(timedelta(hours=8))
    now_tw = datetime.now(tz_tw)
    version_date = now_tw.strftime("%Y-%m-%d")

    payload = {
        "version": version_date,
        "updated_at": now_tw.isoformat(timespec="seconds"),
        "attribution": "內政部警政署 data.gov.tw (7320) + © OpenStreetMap contributors (ODbL)",
        "counts": {
            "npa": len(npa),
            "osm_added": osm_added,
            "total": len(merged),
        },
        "cameras": [strip_internal(p) for p in merged],
    }

    full_path = out_dir / "speedcam_tw.json"
    full_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[OUT] Wrote {full_path} ({full_path.stat().st_size // 1024} KB)")

    # Write regional splits
    buckets: dict[str, list[dict]] = {r: [] for r in ("north", "central", "south", "east", "islands")}
    for p in merged:
        buckets[classify_region(p)].append(strip_internal(p))

    for region, items in buckets.items():
        r_payload = {
            "version": version_date,
            "region": region,
            "attribution": payload["attribution"],
            "count": len(items),
            "cameras": items,
        }
        rp = out_dir / f"speedcam_{region}.json"
        rp.write_text(json.dumps(r_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"[OUT] Wrote {rp} ({len(items)} cameras, {rp.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
