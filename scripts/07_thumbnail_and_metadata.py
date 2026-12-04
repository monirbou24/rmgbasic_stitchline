import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import yaml

ROOT = Path(__file__).resolve().parent.parent
ARTICLES_DIR = ROOT / "data" / "articles"
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"

DEFAULT_CHANNEL = "Stitchline"
DEFAULT_SITE_NAME = "RMG Basic"
DEFAULT_BLOG_URL = "https://rmgbasic.blogspot.com"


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
      article_dir / "assets" / p.name,
  ]
  for c in candidates:
    if c.exists() and c.is_file() and c.stat().st_size > 0:
      return c
  return None


def _clean_plain(text: str) -> str:
  t = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1", str(text or ""))
  t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
  t = re.sub(r"`([^`]+)`", r"\1", t)
  return re.sub(r"\s+", " ", t).strip()


def _load_source_md_meta(slug: str, article_dir: Path) -> dict:
  if not ARTICLES_DIR.exists():
    return {}
  candidates = list(ARTICLES_DIR.glob("*.md"))
  for md_path in candidates:
    try:
      raw = md_path.read_text(encoding="utf-8").lstrip("\ufeff")
      if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
          meta = yaml.safe_load(parts[1]) or {}
          if isinstance(meta, dict):
            m_slug = str(meta.get("slug") or md_path.stem).strip().lower()
            if m_slug == slug.lower() or md_path.stem.lower() == article_dir.name.lower():
              return meta
    except Exception:
      continue
  return {}


def _extract_research_from_scenes(scenes: list[dict]) -> list[str]:
  lines: list[str] = []
  for sc in scenes:
    stage = str(sc.get("stage") or "").lower()
    if "research" in stage or "journal" in stage or "news" in stage:
      narr = _clean_plain(str(sc.get("narration_en") or ""))
      if narr:
        prefix = f"First, let's check recent research and news in "
        if narr.lower().startswith(prefix.lower()):
          narr = narr[len(prefix) :]
          if ":" in narr:
            narr = narr.split(":", 1)[1].strip()
        for part in re.split(r"(?<=[.!?])\s+", narr):
          p = part.strip()
          if p:
            lines.append(p)
  return lines[:5]


def _extract_country_from_scenes(scenes: list[dict]) -> list[str]:
  lines: list[str] = []
  for sc in scenes:
    stage = str(sc.get("stage") or "").lower()
    if "country" in stage or "benchmark" in stage:
      narr = _clean_plain(str(sc.get("narration_en") or ""))
      if narr:
        if ":" in narr:
          narr = narr.split(":", 1)[1].strip()
        for part in re.split(r"(?<=[.!?])\s+", narr):
          p = part.strip()
          if p:
            lines.append(p)
  return lines[:5]


def _extract_challenges_from_scenes(scenes: list[dict]) -> list[str]:
  lines: list[str] = []
  for sc in scenes:
    stage = str(sc.get("stage") or "").lower()
    if "challenge" in stage or "future" in stage or "action" in stage:
      narr = _clean_plain(str(sc.get("narration_en") or ""))
      if narr:
        if ":" in narr:
          narr = narr.split(":", 1)[1].strip()
        for part in re.split(r"(?<=[.!?])\s+", narr):
          p = part.strip()
          if p:
            lines.append(p)
  return lines[:5]


def _build_tags(
    category: str,
    track: str,
    channel: str,
    site_name: str,
    extra_labels: list[str],
) -> list[str]:
  raw_tags = [
      channel,
      site_name,
      category,
      track,
      "RMG",
      "Garment Industry",
      "Textile Engineering",
      "Apparel Manufacturing",
      "Basic to Advance",
      "Research & Benchmarking",
  ] + extra_labels

  seen: set[str] = set()
  cleaned_tags: list[str] = []
  total_chars = 0

  for t in raw_tags:
    item = _clean_plain(str(t))
    if not item:
      continue
    item = item[:45]
    key = item.lower()
    if key in seen:
      continue
    # YouTube tags limit is 500 characters total across all tags
    if total_chars + len(item) + 1 > 480:
      break
    seen.add(key)
    cleaned_tags.append(item)
    total_chars += len(item) + 1

  return cleaned_tags


def _wrap_text(text: str, max_chars: int, max_lines: int) -> list[str]:
  words = [w for w in re.sub(r"\s+", " ", text).strip().split(" ") if w]
  if not words:
    return []
  lines: list[str] = []
  cur = words[0]
  for w in words[1:]:
    if len(cur) + 1 + len(w) <= max_chars:
      cur += " " + w
    else:
      lines.append(cur)
      cur = w
  lines.append(cur)
  return lines[:max_lines]


def _render_thumbnail_pil(
    out_png: Path,
    bg_image: Path | None,
    width: int,
    height: int,
    channel: str,
    category: str,
    track: str,
    headline: str,
) -> bool:
  try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont  # type: ignore

    if bg_image and bg_image.exists() and bg_image.stat().st_size > 0:
      base = Image.open(str(bg_image)).convert("RGB")
      base = base.resize((width, height), Image.Resampling.LANCZOS)
      base = base.filter(ImageFilter.GaussianBlur(radius=3))
      overlay = Image.new("RGBA", (width, height), (12, 18, 28, 175))
      img = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    else:
      img = Image.new("RGB", (width, height), color=(15, 23, 42))

    draw = ImageDraw.Draw(img)

    # Top & bottom accent bars
    draw.rectangle([0, 0, width, 18], fill=(34, 197, 94))
    draw.rectangle([0, height - 14, width, height], fill=(56, 189, 248))

    # Badge box
    badge_w = min(width - 120, 620)
    draw.rounded_rectangle(
        [60, 64, 60 + badge_w, 128],
        radius=14,
        fill=(34, 197, 94),
    )

    font_badge = ImageFont.load_default()
    font_title = ImageFont.load_default()
    font_sub = ImageFont.load_default()

    for font_path in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]:
      if Path(font_path).exists():
        font_badge = ImageFont.truetype(font_path, 28)
        font_title = ImageFont.truetype(font_path, 64)
        font_sub = ImageFont.truetype(font_path, 32)
        break

    badge_text = f"{channel.upper()}  |  {category.upper()}"[:38]
    draw.text((82, 82), badge_text, fill=(10, 15, 25), font=font_badge)

    y = 190
    for line in _wrap_text(headline, max_chars=24, max_lines=5):
      # Drop shadow for contrast
      draw.text((64, y + 4), line, fill=(0, 0, 0), font=font_title)
      draw.text((60, y), line, fill=(255, 255, 255), font=font_title)
      y += 82

    sub_line = f"{track}  •  Research & Global Benchmarking"
    draw.text(
        (60, min(height - 120, y + 36)),
        sub_line[:52],
        fill=(125, 211, 252),
        font=font_sub,
    )

    img.save(str(out_png), format="PNG")
    return out_png.exists() and out_png.stat().st_size > 0
  except Exception:
    return False


def _render_thumbnail_ffmpeg(
    out_png: Path, bg_image: Path | None, width: int, height: int
) -> bool:
  ffmpeg_bin = shutil.which("ffmpeg")
  if not ffmpeg_bin:
    return False
  try:
    if bg_image and bg_image.exists() and bg_image.stat().st_size > 0:
      cmd = [
          ffmpeg_bin,
          "-y",
          "-i",
          str(bg_image),
          "-vf",
          (
              f"scale={width}:{height}:force_original_aspect_ratio=increase,"
              f"crop={width}:{height},eq=brightness=-0.25"
          ),
          "-frames:v",
          "1",
          str(out_png),
      ]
    else:
      cmd = [
          ffmpeg_bin,
          "-y",
          "-f",
          "lavfi",
          "-i",
          f"color=c=#0f172a:s={width}x{height}:d=1",
          "-frames:v",
          "1",
          str(out_png),
      ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return (
        proc.returncode == 0
        and out_png.exists()
        and out_png.stat().st_size > 0
    )
  except Exception:
    return False


def build_thumbnail_and_metadata(
    article_dir_arg: str = "",
    thumb_width: int = 1280,
    thumb_height: int = 720,
) -> dict:
  article_dir = _resolve_target_dir(article_dir_arg)
  scenes_path = article_dir / "video_scenes.json"
  if not scenes_path.exists():
    raise FileNotFoundError(
        f"video_scenes.json not found in {article_dir}. Run 01_prepare_article.py"
        " first."
    )

  video_data = json.loads(scenes_path.read_text(encoding="utf-8")) or {}
  scenes = (
      video_data.get("scenes")
      if isinstance(video_data.get("scenes"), list)
      else []
  )

  blogger_json_path = article_dir / "blogger_post.json"
  blogger_data = (
      json.loads(blogger_json_path.read_text(encoding="utf-8"))
      if blogger_json_path.exists()
      else {}
  )

  status_json_path = article_dir / "blogger_publish_status.json"
  publish_status = (
      json.loads(status_json_path.read_text(encoding="utf-8"))
      if status_json_path.exists()
      else {}
  )

  channel = str(
      video_data.get("channel")
      or blogger_data.get("youtube_channel")
      or DEFAULT_CHANNEL
  ).strip()
  site_name = str(
      video_data.get("site_name")
      or blogger_data.get("site_name")
      or DEFAULT_SITE_NAME
  ).strip()
  blog_url = str(
      publish_status.get("published_post_url")
      or video_data.get("blog_url")
      or blogger_data.get("blog_url")
      or DEFAULT_BLOG_URL
  ).strip()
  article_slug = str(
      video_data.get("article_slug")
      or blogger_data.get("slug")
      or article_dir.name
  ).strip()
  category = str(
      video_data.get("category")
      or blogger_data.get("category")
      or "General RMG"
  ).strip()
  track = str(
      video_data.get("track")
      or blogger_data.get("track")
      or "Basic to Advance"
  ).strip()

  article_title = str(
      blogger_data.get("title")
      or publish_status.get("title")
      or article_slug.replace("-", " ").title()
  ).strip()

  raw_yt_title = str(
      video_data.get("youtube_title") or f"{article_title} | {category}"
  ).strip()
  yt_title = _clean_plain(raw_yt_title)[:100]

  md_meta = _load_source_md_meta(article_slug, article_dir)

  # Research highlights
  research_bullets: list[str] = []
  md_research = md_meta.get("research_highlights")
  if isinstance(md_research, list) and md_research:
    for item in md_research:
      if isinstance(item, dict):
        rt = _clean_plain(str(item.get("title") or ""))
        rv = _clean_plain(str(item.get("venue") or item.get("year") or ""))
        rs = _clean_plain(str(item.get("summary") or ""))
        line = f"{rt} ({rv}): {rs}" if rv else f"{rt}: {rs}"
        line = line.strip(" ():")
        if line:
          research_bullets.append(line)
      else:
        c = _clean_plain(str(item))
        if c:
          research_bullets.append(c)
  if not research_bullets:
    research_bullets = _extract_research_from_scenes(scenes)

  # Country comparison
  country_bullets: list[str] = []
  md_countries = md_meta.get("country_comparison")
  if isinstance(md_countries, list) and md_countries:
    for item in md_countries:
      if isinstance(item, dict):
        ct = _clean_plain(str(item.get("country") or ""))
        st = _clean_plain(str(item.get("strength") or ""))
        fc = _clean_plain(str(item.get("focus") or ""))
        line = f"{ct} — {st}. {fc}".strip(" —.")
        if line:
          country_bullets.append(line)
      else:
        c = _clean_plain(str(item))
        if c:
          country_bullets.append(c)
  if not country_bullets:
    country_bullets = _extract_country_from_scenes(scenes)

  # Future challenges & action plan
  challenge_bullets: list[str] = []
  md_challenges = md_meta.get("future_challenges")
  if isinstance(md_challenges, list) and md_challenges:
    for item in md_challenges:
      if isinstance(item, dict):
        ch = _clean_plain(
            str(item.get("challenge") or item.get("title") or "")
        )
        ac = _clean_plain(str(item.get("action") or ""))
        line = f"{ch} -> {ac}".strip(" ->")
        if line:
          challenge_bullets.append(line)
      else:
        c = _clean_plain(str(item))
        if c:
          challenge_bullets.append(c)
  if not challenge_bullets:
    challenge_bullets = _extract_challenges_from_scenes(scenes)

  # Section headings (Basic to Advance)
  topic_headings: list[str] = []
  for sc in scenes:
    st = str(sc.get("stage") or "").lower()
    hd = _clean_plain(str(sc.get("heading") or ""))
    if hd and "basic" in st or (
        hd
        and "research" not in st
        and "country" not in st
        and "challenge" not in st
    ):
      if hd not in topic_headings:
        topic_headings.append(hd)

  desc_lines: list[str] = [
      f"{yt_title}",
      f"Category: {category} | Track: {track} | Channel: {channel}",
      "",
      f"Read the full article on {site_name}:",
      f"{blog_url}",
      "",
  ]

  if topic_headings:
    desc_lines.append("What You Will Learn (Basic to Advance):")
    for h in topic_headings[:8]:
      desc_lines.append(f"- {h}")
    desc_lines.append("")

  if research_bullets:
    desc_lines.append("Latest Research, Journals & Industry News:")
    for rb in research_bullets[:5]:
      desc_lines.append(f"- {rb}")
    desc_lines.append("")

  if country_bullets:
    desc_lines.append(
        "Country-Wise Benchmarking (Cost, System, Research & Style):"
    )
    for cb in country_bullets[:5]:
      desc_lines.append(f"- {cb}")
    desc_lines.append("")

  if challenge_bullets:
    desc_lines.append("Upcoming Challenges & Action Plan:")
    for chb in challenge_bullets[:5]:
      desc_lines.append(f"- {chb}")
    desc_lines.append("")

  cat_hashtag = "#" + re.sub(r"[^A-Za-z0-9]+", "", category) if category else ""
  hashtags = [
      h
      for h in [
          "#Stitchline",
          "#RMGBasic",
          cat_hashtag if len(cat_hashtag) > 1 else "",
          "#GarmentIndustry",
          "#TextileEngineering",
      ]
      if h
  ]
  desc_lines.append(" ".join(hashtags))

  description_text = "\n".join(desc_lines).strip()

  raw_labels = (
      blogger_data.get("labels")
      if isinstance(blogger_data.get("labels"), list)
      else []
  )
  md_labels = (
      md_meta.get("labels") if isinstance(md_meta.get("labels"), list) else []
  )
  merged_labels = [str(x) for x in (raw_labels + md_labels) if str(x).strip()]
  tags = _build_tags(category, track, channel, site_name, merged_labels)

  # Pick background image from scene 1 or web_source asset
  bg_image: Path | None = None
  for sc in scenes:
    cand = _resolve_existing_file(str(sc.get("image_file") or ""), article_dir)
    if cand:
      bg_image = cand
      break
  if bg_image is None and (article_dir / "assets").exists():
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
      matches = sorted((article_dir / "assets").glob(f"*{ext}"))
      if matches:
        bg_image = matches[0]
        break

  thumb_path = article_dir / "thumbnail.png"
  if _render_thumbnail_pil(
      out_png=thumb_path,
      bg_image=bg_image,
      width=thumb_width,
      height=thumb_height,
      channel=channel,
      category=category,
      track=track,
      headline=article_title,
  ):
    thumb_engine = "pil_thumbnail"
  elif _render_thumbnail_ffmpeg(thumb_path, bg_image, thumb_width, thumb_height):
    thumb_engine = "ffmpeg_thumbnail"
  else:
    thumb_path.write_bytes(b"")
    thumb_engine = "fallback_placeholder"

  thumb_ready = thumb_path.exists() and thumb_path.stat().st_size > 0

  desc_path = article_dir / "youtube_description.txt"
  desc_path.write_text(description_text + "\n", encoding="utf-8")

  metadata_payload = {
      "channel": channel,
      "site_name": site_name,
      "article_slug": article_slug,
      "category": category,
      "track": track,
      "blog_url": blog_url,
      "url_verified": bool(publish_status.get("url_verified", False)),
      "title": yt_title,
      "description": description_text,
      "description_file": str(desc_path.relative_to(ROOT)),
      "tags": tags,
      "hashtags": hashtags,
      "thumbnail_file": str(thumb_path.relative_to(ROOT)),
      "thumbnail_ready": thumb_ready,
      "thumbnail_engine": thumb_engine,
      "thumbnail_resolution": {"width": thumb_width, "height": thumb_height},
      "sections_included": {
          "research_count": len(research_bullets),
          "country_comparison_count": len(country_bullets),
          "future_challenges_count": len(challenge_bullets),
      },
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
  }

  meta_path = article_dir / "youtube_metadata.json"
  meta_path.write_text(
      json.dumps(metadata_payload, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )

  video_data["youtube_metadata"] = {
      "metadata_file": str(meta_path.relative_to(ROOT)),
      "description_file": str(desc_path.relative_to(ROOT)),
      "thumbnail_file": str(thumb_path.relative_to(ROOT)),
      "thumbnail_ready": thumb_ready,
      "title": yt_title,
      "blog_url": blog_url,
  }
  scenes_path.write_text(
      json.dumps(video_data, ensure_ascii=False, indent=2), encoding="utf-8"
  )

  if LATEST_FILE.exists():
    try:
      latest_meta = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
      if latest_meta.get("latest_article_dir") == str(
          article_dir.relative_to(ROOT)
      ):
        latest_meta["latest_youtube_metadata"] = str(meta_path.relative_to(ROOT))
        latest_meta["latest_thumbnail"] = str(thumb_path.relative_to(ROOT))
        latest_meta["latest_thumbnail_ready"] = thumb_ready
        LATEST_FILE.write_text(
            json.dumps(latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
      pass

  print(
      f"[Stitchline Metadata] Prepared title, description, {len(tags)} tags"
      f" & thumbnail ({thumb_path.relative_to(ROOT)}, ready={thumb_ready})"
  )
  return metadata_payload


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Generate Stitchline YouTube title, description (with research,"
          " country comparison, future challenges, and RMG Basic blog link),"
          " tags, and thumbnail."
      )
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional specific dist/articles/<slug> directory path.",
  )
  parser.add_argument(
      "--thumb-width",
      type=int,
      default=1280,
      help="Thumbnail width in pixels (default: 1280).",
  )
  parser.add_argument(
      "--thumb-height",
      type=int,
      default=720,
      help="Thumbnail height in pixels (default: 720).",
  )
  args = parser.parse_args()

  build_thumbnail_and_metadata(
      article_dir_arg=args.article_dir,
      thumb_width=args.thumb_width,
      thumb_height=args.thumb_height,
  )


if __name__ == "__main__":
  main()
