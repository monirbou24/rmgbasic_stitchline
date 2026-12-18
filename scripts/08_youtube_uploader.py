import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"

DEFAULT_CHANNEL = "Stitchline"
DEFAULT_SITE_NAME = "RMG Basic"
DEFAULT_BLOG_URL = "https://rmgbasic.blogspot.com"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_MINE_URL = (
    "https://www.googleapis.com/youtube/v3/channels"
    "?part=snippet&mine=true"
)
UPLOAD_INIT_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos"
    "?uploadType=resumable&part=snippet,status"
)
THUMBNAIL_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
    "?uploadType=media"
)


def _resolve_target_dir(explicit_dir: str = "") -> Path:
  if explicit_dir:
    candidate = Path(explicit_dir)
    if not candidate.is_absolute():
      if (ROOT / candidate).exists():
        candidate = ROOT / candidate
      elif (DIST_ARTICLES_DIR / candidate).exists():
        candidate = DIST_ARTICLES_DIR / candidate
    if not candidate.exists():
      raise FileNotFoundError(
          f"Target article directory not found: {explicit_dir}"
      )
    return candidate

  if LATEST_FILE.exists():
    try:
      latest_data = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
      rel_dir = latest_data.get("latest_article_dir")
      if rel_dir:
        candidate = ROOT / str(rel_dir)
        if candidate.exists():
          return candidate
    except Exception:
      pass

  if not DIST_ARTICLES_DIR.exists():
    raise FileNotFoundError(
        f"Dist articles directory not found: {DIST_ARTICLES_DIR}"
    )

  subdirs = sorted(
      [p for p in DIST_ARTICLES_DIR.iterdir() if p.is_dir()],
      key=lambda p: p.stat().st_mtime,
      reverse=True,
  )
  if not subdirs:
    raise FileNotFoundError(
        "No prepared article found in dist/articles. Run 01_prepare_article.py"
        " first."
    )
  return subdirs[0]


def _resolve_existing_file(ref_path: str, article_dir: Path) -> Path | None:
  if not ref_path:
    return None
  p = Path(ref_path)
  candidates = [
      p,
      ROOT / p,
      article_dir / p,
  ]
  for c in candidates:
    if c.exists() and c.is_file() and c.stat().st_size > 0:
      return c
  return None


def _refresh_access_token(
    client_id: str, client_secret: str, refresh_token: str
) -> str:
  payload = urlencode({
      "client_id": client_id,
      "client_secret": client_secret,
      "refresh_token": refresh_token,
      "grant_type": "refresh_token",
  }).encode("utf-8")

  req = Request(
      TOKEN_URL,
      data=payload,
      headers={
          "Content-Type": "application/x-www-form-urlencoded",
          "User-Agent": "Stitchline-YouTube-Uploader/1.0",
      },
      method="POST",
  )
  with urlopen(req, timeout=30) as resp:
    data = json.loads(resp.read().decode("utf-8"))

  token = str(data.get("access_token") or "").strip()
  if not token:
    raise RuntimeError("Failed to obtain access_token from Google OAuth2.")
  return token


def _verify_expected_channel(
    access_token: str,
    expected_channel_id: str = "",
    expected_handle: str = "",
    expected_title: str = "",
) -> dict:
  expected_channel_id = expected_channel_id.strip()
  expected_handle = expected_handle.strip().lstrip("@").lower()
  expected_title = expected_title.strip().lower()

  req = Request(
      CHANNELS_MINE_URL,
      headers={
          "Authorization": f"Bearer {access_token}",
          "Accept": "application/json",
          "User-Agent": "Stitchline-YouTube-Uploader/1.0",
      },
      method="GET",
  )
  with urlopen(req, timeout=30) as resp:
    payload = json.loads(resp.read().decode("utf-8"))

  items = payload.get("items") or []
  if not items:
    raise RuntimeError(
        "No YouTube channel found for the authorized OAuth token (mine=true returned empty)."
    )

  matched = None
  for item in items:
    item_id = str(item.get("id") or "").strip()
    snippet = item.get("snippet") or {}
    title = str(snippet.get("title") or "").strip()
    custom_url = str(snippet.get("customUrl") or "").strip().lstrip("@").lower()

    if expected_channel_id and item_id == expected_channel_id:
      matched = (item_id, title, custom_url)
      break
    if not expected_channel_id and expected_handle and custom_url == expected_handle:
      matched = (item_id, title, custom_url)
      break
    if not expected_channel_id and not expected_handle and expected_title and title.lower() == expected_title:
      matched = (item_id, title, custom_url)
      break

  first_item = items[0]
  actual_id = str(first_item.get("id") or "").strip()
  actual_snippet = first_item.get("snippet") or {}
  actual_title = str(actual_snippet.get("title") or "").strip()
  actual_custom_url = str(actual_snippet.get("customUrl") or "").strip()

  if expected_channel_id or expected_handle or expected_title:
    if not matched:
      raise RuntimeError(
          "Channel safety guard blocked upload! "
          f"Expected channel_id='{expected_channel_id or '-'}', "
          f"handle='@{expected_handle}' if expected_handle else '-', "
          f"title='{expected_title or '-'}', "
          f"but token resolves to '{actual_title}' (@{actual_custom_url.lstrip('@')}, id={actual_id})."
      )
    actual_id, actual_title, actual_custom_url_norm = matched
    actual_custom_url = f"@{actual_custom_url_norm}" if actual_custom_url_norm else ""

  return {
      "channel_id": actual_id,
      "title": actual_title,
      "custom_url": actual_custom_url,
  }


def _start_resumable_upload(
    access_token: str,
    video_size_bytes: int,
    metadata_body: dict,
) -> str:
  body_bytes = json.dumps(metadata_body, ensure_ascii=False).encode("utf-8")
  req = Request(
      UPLOAD_INIT_URL,
      data=body_bytes,
      headers={
          "Authorization": f"Bearer {access_token}",
          "Content-Type": "application/json; charset=UTF-8",
          "X-Upload-Content-Length": str(video_size_bytes),
          "X-Upload-Content-Type": "video/mp4",
          "User-Agent": "Stitchline-YouTube-Uploader/1.0",
      },
      method="POST",
  )
  with urlopen(req, timeout=30) as resp:
    upload_uri = resp.headers.get("Location", "").strip()
  if not upload_uri:
    raise RuntimeError("YouTube resumable upload session did not return Location URI.")
  return upload_uri


def _upload_video_chunks(
    upload_uri: str,
    video_path: Path,
    chunk_size: int = 5 * 1024 * 1024,
) -> dict:
  file_size = video_path.stat().st_size
  uploaded = 0

  with video_path.open("rb") as f:
    while uploaded < file_size:
      chunk = f.read(chunk_size)
      if not chunk:
        break
      start = uploaded
      end = start + len(chunk) - 1
      headers = {
          "Content-Length": str(len(chunk)),
          "Content-Range": f"bytes {start}-{end}/{file_size}",
          "Content-Type": "video/mp4",
          "User-Agent": "Stitchline-YouTube-Uploader/1.0",
      }
      req = Request(upload_uri, data=chunk, headers=headers, method="PUT")

      try:
        with urlopen(req, timeout=300) as resp:
          raw_resp = resp.read().decode("utf-8", errors="ignore").strip()
          if raw_resp:
            parsed = json.loads(raw_resp)
            if parsed.get("id"):
              return parsed
        uploaded = end + 1
      except HTTPError as http_err:
        if http_err.code == 308:
          range_hdr = http_err.headers.get("Range", "")
          if "-" in range_hdr:
            try:
              last_byte = int(range_hdr.split("-")[-1].strip())
              uploaded = last_byte + 1
              continue
            except ValueError:
              pass
          uploaded = end + 1
          continue
        raise

  raise RuntimeError("Video upload finished without returning a YouTube video ID.")


def _set_video_thumbnail(
    access_token: str, video_id: str, thumb_path: Path
) -> bool:
  if not thumb_path.exists() or thumb_path.stat().st_size == 0:
    return False

  ext = thumb_path.suffix.lower()
  mime_type = "image/jpeg" if ext in {".jpg", ".jpeg"} else "image/png"
  data = thumb_path.read_bytes()
  url = f"{THUMBNAIL_UPLOAD_URL}&videoId={video_id}"

  for attempt in range(3):
    req = Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": mime_type,
            "Content-Length": str(len(data)),
            "User-Agent": "Stitchline-YouTube-Uploader/1.0",
        },
        method="POST",
    )
    try:
      with urlopen(req, timeout=60) as resp:
        if 200 <= resp.status < 300:
          return True
    except Exception:
      if attempt < 2:
        time.sleep(3)
  return False


def _rel_to_root(path: Path) -> str:
  try:
    return str(path.resolve().relative_to(ROOT.resolve()))
  except ValueError:
    return str(path)


def upload_to_stitchline_youtube(
    article_dir_arg: str = "",
    privacy_status: str = "",
    category_id: str = "",
    dry_run: bool = False,
) -> dict:
  article_dir = _resolve_target_dir(article_dir_arg)

  meta_json_path = article_dir / "youtube_metadata.json"
  if not meta_json_path.exists():
    raise FileNotFoundError(
        f"youtube_metadata.json not found in {article_dir}. Run"
        " 07_thumbnail_and_metadata.py first."
    )

  meta_data = json.loads(meta_json_path.read_text(encoding="utf-8")) or {}
  channel = str(meta_data.get("channel") or DEFAULT_CHANNEL).strip()
  site_name = str(meta_data.get("site_name") or DEFAULT_SITE_NAME).strip()
  article_slug = str(meta_data.get("article_slug") or article_dir.name).strip()
  category = str(meta_data.get("category") or "General RMG").strip()
  blog_url = str(meta_data.get("blog_url") or DEFAULT_BLOG_URL).strip()

  title = str(
      meta_data.get("title") or f"{article_slug.replace('-', ' ').title()}"
  ).strip()[:100]
  description = str(meta_data.get("description") or "").strip()[:5000]
  tags = (
      [str(t).strip() for t in meta_data.get("tags", []) if str(t).strip()]
      if isinstance(meta_data.get("tags"), list)
      else []
  )

  video_ref = str(meta_data.get("final_video_file") or "")
  if not video_ref and (article_dir / "final_video.mp4").exists():
    video_ref = str((article_dir / "final_video.mp4").relative_to(ROOT))
  video_path = _resolve_existing_file(video_ref, article_dir)

  thumb_ref = str(meta_data.get("thumbnail_file") or "")
  if not thumb_ref and (article_dir / "thumbnail.png").exists():
    thumb_ref = str((article_dir / "thumbnail.png").relative_to(ROOT))
  thumb_path = _resolve_existing_file(thumb_ref, article_dir)

  final_privacy = (
      privacy_status.strip()
      or os.environ.get("YOUTUBE_PRIVACY_STATUS", "unlisted").strip().lower()
  )
  if final_privacy not in {"private", "unlisted", "public"}:
    final_privacy = "unlisted"

  final_category_id = (
      category_id.strip()
      or os.environ.get("YOUTUBE_CATEGORY_ID", "27").strip()
      or "27"
  )

  expected_channel_id = os.environ.get("YOUTUBE_CHANNEL_ID", "").strip()
  expected_handle = os.environ.get("YOUTUBE_CHANNEL_HANDLE", "").strip()
  expected_title = os.environ.get("YOUTUBE_CHANNEL_TITLE", "").strip()

  now_iso = datetime.now(timezone.utc).isoformat()

  if dry_run:
    record = {
        "status": "dry_run",
        "uploaded": False,
        "channel": channel,
        "expected_channel_id": expected_channel_id,
        "site_name": site_name,
        "article_slug": article_slug,
        "category": category,
        "blog_url": blog_url,
        "title": title,
        "description_length": len(description),
        "tags_count": len(tags),
        "privacy_status": final_privacy,
        "category_id": final_category_id,
        "video_file": _rel_to_root(video_path) if video_path else "",
        "video_ready": bool(video_path),
        "thumbnail_file": _rel_to_root(thumb_path) if thumb_path else "",
        "thumbnail_ready": bool(thumb_path),
        "article_dir": _rel_to_root(article_dir),
        "timestamp_utc": now_iso,
    }
    print("[DRY RUN] Stitchline YouTube upload checked:")
    print(f"  Channel           : {channel}")
    print(f"  Expected ChannelID: {expected_channel_id or '(not set)'}")
    print(f"  Title             : {title}")
    print(f"  Video Ready       : {bool(video_path)}")
    print(f"  Thumb Ready       : {bool(thumb_path)}")
    print(f"  Tags Count        : {len(tags)}")
    print(f"  Privacy           : {final_privacy}")
    return record

  if not video_path or not video_path.exists() or video_path.stat().st_size == 0:
    err_msg = (
        "final_video.mp4 is missing or empty. Run 06_faceless_video_builder.py"
        " with ffmpeg first."
    )
    fail_rec = {
        "status": "failed",
        "uploaded": False,
        "channel": channel,
        "site_name": site_name,
        "article_slug": article_slug,
        "title": title,
        "error": err_msg,
        "article_dir": _rel_to_root(article_dir),
        "timestamp_utc": now_iso,
    }
    (article_dir / "youtube_upload_status.json").write_text(
        json.dumps(fail_rec, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    raise RuntimeError(err_msg)

  client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
  client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
  refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()

  missing_creds = [
      name
      for name, val in [
          ("YOUTUBE_CLIENT_ID", client_id),
          ("YOUTUBE_CLIENT_SECRET", client_secret),
          ("YOUTUBE_REFRESH_TOKEN", refresh_token),
      ]
      if not val
  ]
  if missing_creds:
    raise RuntimeError(
        "Missing required YouTube OAuth secrets/env vars: "
        + ", ".join(missing_creds)
    )

  try:
    access_token = _refresh_access_token(client_id, client_secret, refresh_token)
    verified_channel = _verify_expected_channel(
        access_token=access_token,
        expected_channel_id=expected_channel_id,
        expected_handle=expected_handle,
        expected_title=expected_title,
    )
    print(
        f"[{channel}] Verified OAuth channel: {verified_channel['title']} "
        f"({verified_channel['custom_url'] or 'no handle'}, id={verified_channel['channel_id']})"
    )

    yt_body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags[:30],
            "categoryId": final_category_id,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": final_privacy,
            "selfDeclaredMadeForKids": False,
        },
    }
    upload_uri = _start_resumable_upload(
        access_token=access_token,
        video_size_bytes=video_path.stat().st_size,
        metadata_body=yt_body,
    )
    upload_resp = _upload_video_chunks(upload_uri=upload_uri, video_path=video_path)
    video_id = str(upload_resp.get("id") or "").strip()
    if not video_id:
      raise RuntimeError("Uploaded video response did not include video ID.")

    thumb_set = False
    if thumb_path and thumb_path.exists() and thumb_path.stat().st_size > 0:
      thumb_set = _set_video_thumbnail(access_token, video_id, thumb_path)

    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    success_record = {
        "status": "uploaded",
        "uploaded": True,
        "channel": channel,
        "verified_channel_id": verified_channel["channel_id"],
        "verified_channel_title": verified_channel["title"],
        "verified_channel_handle": verified_channel["custom_url"],
        "site_name": site_name,
        "article_slug": article_slug,
        "category": category,
        "blog_url": blog_url,
        "title": title,
        "video_id": video_id,
        "youtube_url": watch_url,
        "thumbnail_set": thumb_set,
        "privacy_status": final_privacy,
        "article_dir": _rel_to_root(article_dir),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }

    (article_dir / "youtube_upload_status.json").write_text(
        json.dumps(success_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if LATEST_FILE.exists():
      try:
        latest_meta = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
        if latest_meta.get("latest_article_dir") == _rel_to_root(article_dir):
          latest_meta.update({
              "latest_youtube_status": "uploaded",
              "latest_youtube_video_id": video_id,
              "latest_youtube_url": watch_url,
              "latest_thumbnail_set": thumb_set,
          })
          LATEST_FILE.write_text(
              json.dumps(latest_meta, ensure_ascii=False, indent=2),
              encoding="utf-8",
          )
      except Exception:
        pass

    print(f"[{channel}] Uploaded to YouTube: {title}")
    print(f"[{channel}] Watch URL: {watch_url} (thumbnail_set={thumb_set})")
    return success_record

  except (HTTPError, URLError, Exception) as exc:
    fail_record = {
        "status": "failed",
        "uploaded": False,
        "channel": channel,
        "site_name": site_name,
        "article_slug": article_slug,
        "title": title,
        "error": str(exc),
        "article_dir": _rel_to_root(article_dir),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    (article_dir / "youtube_upload_status.json").write_text(
        json.dumps(fail_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    raise RuntimeError(f"Failed to upload video to Stitchline YouTube: {exc}") from exc


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Upload rendered final_video.mp4, metadata, and thumbnail to"
          " Stitchline YouTube channel."
      )
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional specific dist/articles/<slug> directory path.",
  )
  parser.add_argument(
      "--privacy",
      type=str,
      default="",
      help="YouTube privacyStatus: private, unlisted, or public.",
  )
  parser.add_argument(
      "--category-id",
      type=str,
      default="",
      help="YouTube videoCategoryId (default: 27 for Education).",
  )
  parser.add_argument(
      "--dry-run",
      action="store_true",
      help="Validate video, thumbnail, and metadata without uploading.",
  )
  args = parser.parse_args()

  env_dry = os.environ.get("DRY_RUN", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }
  upload_to_stitchline_youtube(
      article_dir_arg=args.article_dir,
      privacy_status=args.privacy,
      category_id=args.category_id,
      dry_run=(args.dry_run or env_dry),
  )


if __name__ == "__main__":
  main()
