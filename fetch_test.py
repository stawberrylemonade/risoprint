"""Try every live source once. Saves samples and report.txt into ./samples/."""
import datetime as dt, gzip, json, pathlib, re, time, traceback
import urllib.parse, urllib.request

OUT = pathlib.Path("samples"); OUT.mkdir(exist_ok=True)
UA = {"User-Agent": "riso-weather-widget/0.1 (personal, non-commercial)"}
NOW = dt.datetime.now(dt.timezone.utc)
W, S, E, N = -124.35, 43.85, -121.65, 45.85   # the approved Salem frame
LINES = []

def log(msg):
    print(msg, flush=True); LINES.append(msg)

def get(url, headers=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=90) as r:
        return r.read()

def stations():
    q = urllib.parse.urlencode({"bbox": "43.3,-125.0,46.4,-120.5", "format": "json"})
    raw = get("https://aviationweather.gov/api/data/metar?" + q)
    (OUT / "metar.json").write_bytes(raw)
    data = json.loads(raw)
    ids = sorted({d["icaoId"] for d in data})
    assert "KSLE" in ids or "KEUG" in ids, f"Salem and Eugene missing: {ids}"
    return f"{len(ids)} stations: {' '.join(ids)}"

def radar_iem():
    t = NOW - dt.timedelta(minutes=10)
    t = t.replace(minute=t.minute - t.minute % 5, second=0, microsecond=0)
    q = urllib.parse.urlencode({
        "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap",
        "LAYERS": "nexrad-n0q-wmst", "STYLES": "", "SRS": "EPSG:4326",
        "BBOX": f"{W},{S},{E},{N}", "WIDTH": 1350, "HEIGHT": 1000,
        "FORMAT": "image/png", "TRANSPARENT": "true",
        "TIME": t.strftime("%Y-%m-%dT%H:%M:00Z")})
    raw = get("https://mesonet.agron.iastate.edu/cgi-bin/wms/nexrad/n0q-t.cgi?" + q)
    assert raw[:8] == b"\x89PNG\r\n\x1a\n", f"not a PNG: {raw[:200]!r}"
    (OUT / "radar_iem.png").write_bytes(raw)
    return f"PNG, {len(raw)} bytes, valid {t:%H:%M} UTC"

def s3_keys(bucket, prefix):
    keys, token = [], None
    while True:
        q = {"list-type": "2", "prefix": prefix}
        if token:
            q["continuation-token"] = token
        xml = get(f"https://{bucket}.s3.amazonaws.com/?{urllib.parse.urlencode(q)}").decode()
        keys += re.findall(r"<Key>([^<]+)</Key>", xml)
        m = re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>", xml)
        if not m:
            return keys
        token = m.group(1)

def radar_mrms():
    product = "MergedBaseReflectivityQC_00.50"
    for back in (0, 1):
        day = (NOW - dt.timedelta(days=back)).strftime("%Y%m%d")
        keys = s3_keys("noaa-mrms-pds", f"CONUS/{product}/{day}/")
        if keys:
            break
    assert keys, f"no files listed for {product}"
    key = max(keys)
    raw = get("https://noaa-mrms-pds.s3.amazonaws.com/" + key)
    (OUT / "radar_mrms.grib2.gz").write_bytes(raw)
    n = len(gzip.decompress(raw))
    return f"{key.split('/')[-1]}, {len(raw)} bytes ({n} unpacked)"

def decode(blob):
    import eccodes
    h = eccodes.codes_new_from_message(blob)
    try:
        v = eccodes.codes_get_values(h)
        return len(v), float(v.min()), float(v.max())
    finally:
        eccodes.codes_release(h)

def wind_hrrr():
    base = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/"
    last = "no run tried"
    for back in range(1, 7):
        run = NOW - dt.timedelta(hours=back)
        url = f"{base}hrrr.{run:%Y%m%d}/conus/hrrr.t{run:%H}z.wrfsfcf00.grib2"
        try:
            idx = get(url + ".idx").decode().splitlines()
            break
        except Exception as ex:
            last = f"{run:%H}z: {ex}"
    else:
        raise RuntimeError("no HRRR index found, last " + last)
    out = []
    for name in ("UGRD", "VGRD"):
        i = next(i for i, l in enumerate(idx) if f":{name}:10 m above ground:" in l)
        a = int(idx[i].split(":")[1]); b = int(idx[i + 1].split(":")[1]) - 1
        blob = get(url, {"Range": f"bytes={a}-{b}"})
        (OUT / f"hrrr_{name}.grib2").write_bytes(blob)
        n, lo, hi = decode(blob)
        out.append(f"{name}: {len(blob)} bytes, {n} points, {lo:.1f} to {hi:.1f} m/s")
    return f"run {run:%H}z; " + "; ".join(out)

def wind_openmeteo():
    q = urllib.parse.urlencode({
        "latitude": "44.94,44.05", "longitude": "-123.03,-123.09",
        "current": "wind_speed_10m,wind_direction_10m", "models": "gfs_hrrr"})
    raw = get("https://api.open-meteo.com/v1/forecast?" + q)
    (OUT / "openmeteo.json").write_bytes(raw)
    data = json.loads(raw)
    return "; ".join(f"{d['current']['wind_speed_10m']} km/h from {d['current']['wind_direction_10m']}" for d in data)

def coast():
    raw = get("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_coastline.geojson")
    return f"{len(json.loads(raw)['features'])} coastline features, {len(raw)} bytes"

SOURCES = [("Stations (Aviation Weather Center)", stations), ("Radar (IEM)", radar_iem),
           ("Radar backup (NOAA MRMS)", radar_mrms), ("Wind (NOAA HRRR)", wind_hrrr),
           ("Wind (Open-Meteo)", wind_openmeteo), ("Coastline (Natural Earth)", coast)]

def main():
    log(f"Fetch test {NOW:%Y-%m-%d %H:%M} UTC")
    for name, fn in SOURCES:
        start = time.time()
        try:
            log(f"OK    {name}: {fn()}  [{time.time() - start:.1f}s]")
        except Exception as ex:
            log(f"FAIL  {name}: {type(ex).__name__}: {ex}  [{time.time() - start:.1f}s]")
            traceback.print_exc()
    (OUT / "report.txt").write_text("\n".join(LINES) + "\n")

if __name__ == "__main__":
    main()
