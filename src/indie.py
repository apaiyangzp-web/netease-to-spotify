import json
import re
from typing import Any

import requests

INDIE_BASE_URL = "https://www.indie.cn"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
}


def _extract_next_f_stream(html: str) -> str:
    """Reassemble Next.js App Router flight data chunks from HTML."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:\\.|[^"\\])*)"\]\)', html, re.S)
    parts: list[str] = []
    for raw in chunks:
        try:
            parts.append(json.loads(f'"{raw}"'))
        except json.JSONDecodeError:
            parts.append(raw)
    return "".join(parts)


def _extract_json_value(text: str, marker: str) -> Any:
    """Extract a JSON object or array immediately following marker."""
    idx = text.find(marker)
    if idx == -1:
        raise ValueError(f"Marker not found: {marker}")
    start = idx + len(marker)
    decoder = json.JSONDecoder()
    value, _ = decoder.raw_decode(text, start)
    return value


def _duration_to_ms(duration_str: str | None) -> int | None:
    if not duration_str or not isinstance(duration_str, str):
        return None
    parts = duration_str.strip().split(":")
    try:
        if len(parts) == 2:
            minutes, seconds = int(parts[0]), int(parts[1])
            return (minutes * 60 + seconds) * 1000
        if len(parts) == 3:
            hours, minutes, seconds = int(parts[0]), int(parts[1]), int(parts[2])
            return (hours * 3600 + minutes * 60 + seconds) * 1000
    except ValueError:
        return None
    return None


def _split_artists(artist_str: str) -> list[str]:
    if not artist_str:
        return []
    # Split common multi-artist separators while keeping normal names intact
    raw = re.split(r"\s*(?:/|、|&|feat\.?|ft\.?)\s*", artist_str, flags=re.IGNORECASE)
    artists = [a.strip() for a in raw if a.strip()]
    return artists or [artist_str.strip()]


def get_latest_vol_numbers(limit: int = 10) -> list[int]:
    """Fetch the latest journal numbers from the indie.cn homepage."""
    response = requests.get(f"{INDIE_BASE_URL}/", headers=HEADERS, timeout=20)
    response.raise_for_status()
    vols = sorted({int(x) for x in re.findall(r"/vol/(\d+)", response.text)}, reverse=True)
    return vols[:limit]


def get_journal(vol_no: int) -> dict[str, Any]:
    """Fetch metadata and song list for a single indie.cn journal issue."""
    url = f"{INDIE_BASE_URL}/vol/{vol_no}"
    response = requests.get(url, headers=HEADERS, timeout=20)
    response.raise_for_status()

    stream = _extract_next_f_stream(response.text)
    info = _extract_json_value(stream, '"journalInfo":')
    raw_songs = _extract_json_value(stream, '"songList":')

    songs: list[dict[str, Any]] = []
    for item in raw_songs:
        title = (item.get("title") or "").strip()
        artist_raw = (item.get("artist") or "").strip()
        if not title:
            continue
        songs.append(
            {
                "name": title,
                "artists": _split_artists(artist_raw),
                "album": (item.get("album") or "").strip(),
                "duration_ms": _duration_to_ms(item.get("duration")),
            }
        )

    tags = [t for t in (info.get("tags") or []) if isinstance(t, str) and t.strip()]
    return {
        "vol_no": int(info.get("journalNo") or vol_no),
        "title": (info.get("title") or f"VOL.{vol_no}").strip(),
        "date": (info.get("date") or "").strip(),
        "tags": tags,
        "summary": (info.get("summary") or "").strip(),
        "url": url,
        "songs": songs,
    }
