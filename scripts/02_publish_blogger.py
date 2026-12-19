import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import json
import os
from pathlib import Path
import re
import smtplib
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
PUBLISHED_LOG_FILE = DATA_DIR / "published_posts.json"
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"
DEFAULT_BLOG_URL = "https://rmgbasic.blogspot.com"


def _slugify(text: str) -> str:
  slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
  return slug or "rmg-technical-guide"


def _normalize_slug(slug_or_title: str) -> str:
  cleaned = re.sub(r"-\d{8}-\d{6}(?:-\d+)?$", "", (slug_or_title or "").strip().lower())
  return _slugify(cleaned)


def _load_published_records(log_path: Path = PUBLISHED_LOG_FILE) -> list[dict]:
  if not log_path.exists():
    return []
  try:
    raw = json.loads(log_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
      return [x for x in raw if isinstance(x, dict)]
  except Exception:
    pass
  return []


def _is_in_published_log(slug: str, title: str, log_path: Path = PUBLISHED_LOG_FILE) -> bool:
  norm_slug = _normalize_slug(slug)
  norm_title = _normalize_slug(title)
  for rec in _load_published_records(log_path):
    if rec.get("blogger") is True:
      rec_slug = _normalize_slug(str(rec.get("slug") or ""))
      rec_title = _normalize_slug(str(rec.get("title") or ""))
      if (norm_slug and rec_slug == norm_slug) or (norm_title and rec_title == norm_title):
        return True
  return False


def _record_blogger_published(
    slug: str,
    title: str,
    article_dir: str,
    post_url: str,
    log_path: Path = PUBLISHED_LOG_FILE,
) -> None:
  log_path.parent.mkdir(parents=True, exist_ok=True)
  records = _load_published_records(log_path)
  norm_slug = _normalize_slug(slug)
  norm_title = _normalize_slug(title)

  matched = None
  for rec in records:
    rec_slug = _normalize_slug(str(rec.get("slug") or ""))
    rec_title = _normalize_slug(str(rec.get("title") or ""))
    if (norm_slug and rec_slug == norm_slug) or (norm_title and rec_title == norm_title):
      matched = rec
      break

  if matched is None:
    matched = {
        "slug": norm_slug or slug,
        "title": title,
        "blogger": False,
        "youtube": False,
    }
    records.append(matched)

  matched["blogger"] = True
  matched["article_dir"] = article_dir
  matched["blogger_post_url"] = post_url
  matched["blogger_published_utc"] = datetime.now(timezone.utc).isoformat()
  log_path.write_text(
      json.dumps(records, ensure_ascii=False, indent=2) + "\n",
      encoding="utf-8",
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


def _lookup_published_url_from_feed(
    blog_url: str, title: str, retries: int = 4, delay_sec: int = 5
) -> str:
  base = (blog_url or DEFAULT_BLOG_URL).strip().rstrip("/") or DEFAULT_BLOG_URL
  default_feed = f"{base}/feeds/posts/default?alt=json"
  raw_feed = os.environ.get("BLOGGER_FEED_URL", "").strip()
  feed_url = (
      raw_feed
      if raw_feed.startswith(("http://", "https://"))
      else default_feed
  )
  target_title = title.strip().lower()

  for attempt in range(retries):
    try:
      req = Request(
          feed_url,
          headers={"User-Agent": "RMG-Basic-Stitchline-Publisher/1.0"},
      )
      with urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))

      entries = (data.get("feed") or {}).get("entry") or []
      for entry in entries:
        entry_title = (
            ((entry.get("title") or {}).get("$t") or "").strip().lower()
        )
        if entry_title == target_title:
          for link in entry.get("link") or []:
            if link.get("rel") == "alternate" and link.get("href"):
              return str(link["href"]).strip()
    except (URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
      pass

    if attempt < retries - 1:
      time.sleep(delay_sec)

  return ""


def publish_blogger_post(
    article_dir_arg: str = "",
    dry_run: bool = False,
    force: bool = False,
) -> dict:
  article_dir = _resolve_target_dir(article_dir_arg)
  post_json_path = article_dir / "blogger_post.json"
  post_html_path = article_dir / "blogger_post.html"

  if post_json_path.exists():
    payload = json.loads(post_json_path.read_text(encoding="utf-8")) or {}
    title = str(payload.get("title") or article_dir.name).strip()
    slug = str(payload.get("slug") or article_dir.name).strip()
    category = str(payload.get("category") or "General RMG").strip()
    blog_url = (
        str(payload.get("blog_url") or DEFAULT_BLOG_URL).strip()
        or DEFAULT_BLOG_URL
    )
    html_body = str(payload.get("html") or "").strip()
    raw_labels = (
        payload.get("labels") if isinstance(payload.get("labels"), list) else []
    )
  elif post_html_path.exists():
    title = article_dir.name.replace("-", " ").title()
    slug = article_dir.name
    category = "General RMG"
    blog_url = DEFAULT_BLOG_URL
    html_body = post_html_path.read_text(encoding="utf-8").strip()
    raw_labels = ["RMG Basic"]
  else:
    raise FileNotFoundError(
        f"Neither blogger_post.json nor blogger_post.html found in {article_dir}"
    )

  if not html_body:
    raise ValueError("HTML body is empty; cannot publish post.")

  labels = [str(lbl).strip() for lbl in raw_labels if str(lbl).strip()]
  subject = f"{title} / {', '.join(labels[:6])}" if labels else title

  smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
  raw_port = os.environ.get("SMTP_PORT", "587").strip()
  try:
    smtp_port = int(raw_port) if raw_port else 587
  except ValueError:
    smtp_port = 587
  smtp_user = os.environ.get("SMTP_USER", "").strip()
  smtp_pass = os.environ.get("SMTP_PASS", "").strip()
  blogger_to = os.environ.get("BLOGGER_POST_EMAIL", "").strip()
  explicit_post_url = os.environ.get("PUBLISHED_POST_URL", "").strip()
  rel_article_dir = (
      str(article_dir.relative_to(ROOT))
      if article_dir.is_relative_to(ROOT)
      else str(article_dir)
  )

  now_iso = datetime.now(timezone.utc).isoformat()

  if not dry_run and not force:
    if _is_in_published_log(slug, title):
      skip_record = {
          "status": "skipped_duplicate",
          "published": False,
          "site_name": "RMG Basic",
          "youtube_channel": "Stitchline",
          "blog_url": blog_url,
          "title": title,
          "slug": slug,
          "article_dir": rel_article_dir,
          "reason": "Already recorded as published in data/published_posts.json",
          "timestamp_utc": now_iso,
      }
      print(f"[RMG Basic] Skipped duplicate post (log): {title}")
      return skip_record

    existing_feed_url = _lookup_published_url_from_feed(blog_url, title, retries=1)
    if existing_feed_url:
      _record_blogger_published(slug, title, rel_article_dir, existing_feed_url)
      skip_record = {
          "status": "skipped_duplicate",
          "published": False,
          "site_name": "RMG Basic",
          "youtube_channel": "Stitchline",
          "blog_url": blog_url,
          "published_post_url": existing_feed_url,
          "url_verified": True,
          "title": title,
          "slug": slug,
          "article_dir": rel_article_dir,
          "reason": "Already found in Blogger feed",
          "timestamp_utc": now_iso,
      }
      print(f"[RMG Basic] Skipped duplicate post (feed): {existing_feed_url}")
      return skip_record

  if dry_run:
    status_record = {
        "status": "dry_run",
        "published": False,
        "site_name": "RMG Basic",
        "youtube_channel": "Stitchline",
        "blog_url": blog_url,
        "published_post_url": explicit_post_url or blog_url,
        "url_verified": bool(explicit_post_url),
        "title": title,
        "slug": slug,
        "category": category,
        "labels": labels,
        "subject": subject,
        "to_email": blogger_to or "<BLOGGER_POST_EMAIL not set>",
        "article_dir": rel_article_dir,
        "timestamp_utc": now_iso,
    }
    print("[DRY RUN] Blogger post payload checked:")
    print(f"  Title      : {title}")
    print(f"  Labels     : {', '.join(labels)}")
    print(f"  Subject    : {subject}")
    print(f"  To Email   : {status_record['to_email']}")
    print(f"  HTML Bytes : {len(html_body.encode('utf-8'))}")
    return status_record

  missing = [
      key
      for key, val in [
          ("SMTP_USER", smtp_user),
          ("SMTP_PASS", smtp_pass),
          ("BLOGGER_POST_EMAIL", blogger_to),
      ]
      if not val
  ]
  if missing:
    raise RuntimeError(
        f"Missing required environment variables/secrets: {', '.join(missing)}"
    )

  msg = EmailMessage()
  msg["Subject"] = subject
  msg["From"] = smtp_user
  msg["To"] = blogger_to
  msg.set_content("This article was generated as HTML for RMG Basic.")
  msg.add_alternative(html_body, subtype="html")

  try:
    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
      server.starttls()
      server.login(smtp_user, smtp_pass)
      server.send_message(msg)
  except Exception as exc:
    fail_record = {
        "status": "failed",
        "published": False,
        "site_name": "RMG Basic",
        "youtube_channel": "Stitchline",
        "blog_url": blog_url,
        "published_post_url": blog_url,
        "url_verified": False,
        "title": title,
        "slug": slug,
        "category": category,
        "labels": labels,
        "subject": subject,
        "error": str(exc),
        "article_dir": rel_article_dir,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    (article_dir / "blogger_publish_status.json").write_text(
        json.dumps(fail_record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    raise RuntimeError(f"Failed to send post to Blogger: {exc}") from exc

  resolved_url = explicit_post_url or _lookup_published_url_from_feed(
      blog_url, title
  )
  url_verified = bool(resolved_url)
  final_post_url = resolved_url or blog_url

  status_record = {
      "status": "published",
      "published": True,
      "site_name": "RMG Basic",
      "youtube_channel": "Stitchline",
      "blog_url": blog_url,
      "published_post_url": final_post_url,
      "url_verified": url_verified,
      "title": title,
      "slug": slug,
      "category": category,
      "labels": labels,
      "subject": subject,
      "article_dir": rel_article_dir,
      "timestamp_utc": datetime.now(timezone.utc).isoformat(),
  }

  (article_dir / "blogger_publish_status.json").write_text(
      json.dumps(status_record, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )

  _record_blogger_published(slug, title, rel_article_dir, final_post_url)

  latest_meta = {}
  if LATEST_FILE.exists():
    try:
      latest_meta = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
    except Exception:
      latest_meta = {}

  latest_meta.update({
      "site_name": "RMG Basic",
      "youtube_channel": "Stitchline",
      "blog_url": blog_url,
      "latest_article_dir": rel_article_dir,
      "latest_blogger_status": "published",
      "latest_published_post_url": final_post_url,
      "latest_url_verified": url_verified,
      "latest_published_at_utc": status_record["timestamp_utc"],
  })
  LATEST_FILE.write_text(
      json.dumps(latest_meta, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )

  print(f"[RMG Basic] Published post: {title}")
  print(
      f"[RMG Basic] Post URL ({'verified' if url_verified else 'fallback'}):"
      f" {final_post_url}"
  )
  return status_record


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Publish prepared RMG Basic article to Blogger via Email-to-Post."
      )
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional specific dist/articles/<slug> directory path.",
  )
  parser.add_argument(
      "--dry-run",
      action="store_true",
      help="Validate payload and print details without sending email.",
  )
  parser.add_argument(
      "--force",
      action="store_true",
      help="Publish even if already recorded in data/published_posts.json or Blogger feed.",
  )
  args = parser.parse_args()

  env_dry = os.environ.get("DRY_RUN", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }
  publish_blogger_post(
      article_dir_arg=args.article_dir,
      dry_run=(args.dry_run or env_dry),
      force=args.force,
  )


if __name__ == "__main__":
  main()
