import argparse
import json
from pathlib import Path
import re
import yaml

ROOT = Path(__file__).resolve().parent.parent
ARTICLES_DIR = ROOT / "data" / "articles"
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"

SITE_NAME = "RMG Basic"
VIDEO_CHANNEL_NAME = "Stitchline"
BLOG_URL = "https://rmgbasic.blogspot.com"


def parse_frontmatter_and_body(raw_text: str) -> tuple[dict, str]:
  text = raw_text.lstrip("\ufeff")
  if text.startswith("---"):
    parts = text.split("---", 2)
    if len(parts) == 3:
      meta = yaml.safe_load(parts[1]) or {}
      body = parts[2].strip()
      return (meta if isinstance(meta, dict) else {}), body
  return {}, text.strip()


def slugify(text: str) -> str:
  cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
  return cleaned or "rmg-article"


def split_into_sections(body: str) -> list[tuple[str, str]]:
  sections: list[tuple[str, str]] = []
  current_heading = "Basic Fundamentals"
  current_lines: list[str] = []

  for line in body.splitlines():
    stripped = line.strip()
    if stripped.startswith("## "):
      if any(l.strip() for l in current_lines):
        sections.append((current_heading, "\n".join(current_lines).strip()))
      current_heading = stripped[3:].strip()
      current_lines = []
    else:
      current_lines.append(line)

  if any(l.strip() for l in current_lines):
    sections.append((current_heading, "\n".join(current_lines).strip()))

  return sections


def _inline_markdown_to_html(text: str) -> str:
  # Link: [label](url)
  text = re.sub(
      r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
      r"<a href='\2' target='_blank' rel='noopener'>\1</a>",
      text,
  )
  # Bold: **text**
  text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
  # Inline code: `code`
  text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
  return text


def markdown_to_simple_html(md_text: str) -> str:
  html_blocks: list[str] = []
  list_items: list[str] = []

  def flush_list() -> None:
    nonlocal list_items
    if list_items:
      html_blocks.append("<ul>\n" + "\n".join(list_items) + "\n</ul>")
      list_items = []

  for line in md_text.splitlines():
    s = line.strip()
    if not s:
      flush_list()
      continue

    formatted = _inline_markdown_to_html(s)

    if formatted.startswith("### "):
      flush_list()
      html_blocks.append(f"<h3>{formatted[4:].strip()}</h3>")
    elif formatted.startswith("## "):
      flush_list()
      html_blocks.append(f"<h2>{formatted[3:].strip()}</h2>")
    elif formatted.startswith(("* ", "- ")):
      list_items.append(f"  <li>{formatted[2:].strip()}</li>")
    else:
      flush_list()
      html_blocks.append(f"<p>{formatted}</p>")

  flush_list()
  return "\n".join(html_blocks)


def clean_for_narration(sec_text: str) -> str:
  lines: list[str] = []
  for line in sec_text.splitlines():
    s = line.strip()
    if not s:
      continue
    s = re.sub(r"^#{1,6}\s+", "", s)
    s = re.sub(r"^\*\s+|^\-\s+", "", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    lines.append(s)
  return " ".join(lines).strip()


def build_web_image_html(
    url: str, alt: str, source_url: str, credit: str
) -> str:
  if not url:
    return ""
  safe_alt = alt.replace("'", "&apos;")
  if source_url:
    credit_html = (
        f"<a href='{source_url}' target='_blank' rel='noopener'>{credit}</a>"
    )
  else:
    credit_html = credit
  return (
      "<figure style='margin:0 0 20px 0;'>"
      f"<img src='{url}' alt='{safe_alt}'"
      " style='max-width:100%;height:auto;border-radius:6px;'/>"
      f"<figcaption style='font-size:0.9em;color:#555;margin-top:6px;'>Image"
      f" Source: {credit_html}</figcaption>"
      "</figure>"
  )


def build_research_html(research_items: list) -> str:
  if not research_items:
    return ""
  items_html: list[str] = []
  for item in research_items:
    if isinstance(item, dict):
      r_title = _inline_markdown_to_html(str(item.get("title") or "").strip())
      r_venue = str(item.get("venue") or item.get("year") or "").strip()
      r_summary = _inline_markdown_to_html(
          str(item.get("summary") or "").strip()
      )
      r_url = str(item.get("url") or "").strip()

      if not r_title and not r_summary:
        continue
      venue_part = f" <em>({r_venue})</em>" if r_venue else ""
      link_part = (
          f" <a href='{r_url}' target='_blank' rel='noopener'>[Reference]</a>"
          if r_url
          else ""
      )
      sum_part = f"<br/><span>{r_summary}</span>" if r_summary else ""
      items_html.append(
          f"  <li><strong>{r_title}</strong>{venue_part}{link_part}{sum_part}</li>"
      )
    else:
      txt = _inline_markdown_to_html(str(item).strip())
      if txt:
        items_html.append(f"  <li>{txt}</li>")

  if not items_html:
    return ""
  return (
      "<h2>Latest Research, Journal &amp; Industry News</h2>\n<ul>\n"
      + "\n".join(items_html)
      + "\n</ul>"
  )


def build_country_comparison_html(country_items: list) -> str:
  if not country_items:
    return ""
  rows_html: list[str] = []
  for item in country_items:
    if isinstance(item, dict):
      country = _inline_markdown_to_html(
          str(item.get("country") or "").strip()
      )
      strength = _inline_markdown_to_html(
          str(item.get("strength") or "").strip()
      )
      focus = _inline_markdown_to_html(str(item.get("focus") or "").strip())
      if any([country, strength, focus]):
        rows_html.append(
            "  <tr>"
            f"<td><strong>{country}</strong></td>"
            f"<td>{strength}</td>"
            f"<td>{focus}</td>"
            "</tr>"
        )
    else:
      txt = _inline_markdown_to_html(str(item).strip())
      if txt:
        rows_html.append(f"  <tr><td colspan='3'>{txt}</td></tr>")

  if not rows_html:
    return ""
  return (
      "<h2>Country-Wise Benchmarking (Cost, System, Research &amp;"
      " Styling)</h2>\n"
      "<table border='1' cellpadding='8' cellspacing='0'"
      " style='border-collapse:collapse;width:100%;'>\n"
      "  <thead><tr><th>Country</th><th>Key Edge</th><th>Cost / System /"
      " Research / Style Focus</th></tr></thead>\n"
      "  <tbody>\n"
      + "\n".join(rows_html)
      + "\n  </tbody>\n</table>"
  )


def build_future_challenges_html(challenge_items: list) -> str:
  if not challenge_items:
    return ""
  items_html: list[str] = []
  for item in challenge_items:
    if isinstance(item, dict):
      c_title = _inline_markdown_to_html(
          str(item.get("challenge") or item.get("title") or "").strip()
      )
      c_action = _inline_markdown_to_html(
          str(item.get("action") or "").strip()
      )
      line = f"<strong>{c_title}:</strong> {c_action}".strip(": ")
      if line:
        items_html.append(f"  <li>{line}</li>")
    else:
      txt = _inline_markdown_to_html(str(item).strip())
      if txt:
        items_html.append(f"  <li>{txt}</li>")

  if not items_html:
    return ""
  return (
      "<h2>Upcoming Challenges &amp; Action Plan</h2>\n<ul>\n"
      + "\n".join(items_html)
      + "\n</ul>"
  )


def prepare_single_article(md_path: Path) -> Path:
  raw = md_path.read_text(encoding="utf-8")
  meta, body = parse_frontmatter_and_body(raw)

  raw_slug = str(meta.get("slug") or md_path.stem).strip()
  slug = slugify(raw_slug)
  category = str(meta.get("category") or "General RMG").strip()
  track = str(meta.get("track") or "Basic to Advance").strip()
  title = str(meta.get("title") or slug.replace("-", " ").title()).strip()
  yt_title = str(meta.get("youtube_title") or f"{title} | {category}").strip()

  web_image_url = str(meta.get("web_image_url") or "").strip()
  web_image_alt = str(meta.get("web_image_alt") or title).strip()
  web_image_source_url = str(meta.get("web_image_source_url") or "").strip()
  web_image_credit = str(meta.get("web_image_credit") or "Web Source").strip()

  research_items = (
      meta.get("research_highlights")
      if isinstance(meta.get("research_highlights"), list)
      else []
  )
  country_items = (
      meta.get("country_comparison")
      if isinstance(meta.get("country_comparison"), list)
      else []
  )
  challenge_items = (
      meta.get("future_challenges")
      if isinstance(meta.get("future_challenges"), list)
      else []
  )

  labels = meta.get("labels") if isinstance(meta.get("labels"), list) else []
  clean_labels = [str(x).strip() for x in labels if str(x).strip()]
  for tag in [SITE_NAME, category, track]:
    if tag and tag not in clean_labels:
      clean_labels.append(tag)

  out_dir = DIST_ARTICLES_DIR / slug
  out_dir.mkdir(parents=True, exist_ok=True)

  html_parts: list[str] = []
  scenes: list[dict] = []
  narration_lines: list[str] = [
      f"# [{VIDEO_CHANNEL_NAME} | {SITE_NAME}] {yt_title}",
      f"Category: {category} | Track: {track}",
      "",
  ]
  scene_num = 1

  # ১. ওয়েব সোর্স ছবি
  web_img_html = build_web_image_html(
      web_image_url, web_image_alt, web_image_source_url, web_image_credit
  )
  if web_img_html:
    html_parts.append(web_img_html)

  # ২. নতুন রিসার্চ / জার্নাল / নিউজ (আর্টিকেল ও ভিডিও উভয় ক্ষেত্রেই আগে)
  research_html = build_research_html(research_items)
  if research_html:
    html_parts.append(research_html)
    res_narr_parts: list[str] = []
    for item in research_items:
      if isinstance(item, dict):
        t = clean_for_narration(str(item.get("title") or ""))
        s = clean_for_narration(str(item.get("summary") or ""))
        combined = f"{t}. {s}".strip(". ")
        if combined:
          res_narr_parts.append(combined)
      else:
        c = clean_for_narration(str(item))
        if c:
          res_narr_parts.append(c)

    if res_narr_parts:
      res_narration = (
          f"First, let's check recent research and news in {category}: "
          + " ".join(res_narr_parts)
      )
      scenes.append({
          "scene_number": scene_num,
          "stage": "Research & News",
          "heading": "Latest Research, Journal & Industry News",
          "narration_en": res_narration,
          "visual_prompt": (
              f"Academic and industrial research scene for {category} in"
              " garment manufacturing, fabric lab analysis and clean data"
              " charts, no text overlay"
          ),
      })
      narration_lines.append(f"[Scene {scene_num}: Research & News]")
      narration_lines.append(res_narration)
      narration_lines.append("")
      scene_num += 1

  # ৩. Basic থেকে Advance সেকশনগুলো
  sections = split_into_sections(body)
  for heading, sec_body in sections:
    sec_html = markdown_to_simple_html(sec_body)
    html_parts.append(f"<h2>{heading}</h2>\n{sec_html}")

    narration = clean_for_narration(sec_body)
    if narration:
      scenes.append({
          "scene_number": scene_num,
          "stage": "Basic to Advance",
          "heading": heading,
          "narration_en": narration,
          "visual_prompt": (
              f"Apparel production and technical workflow for '{heading}' in"
              f" {category} ({title}), realistic garment factory lighting, no"
              " text overlay"
          ),
      })
      narration_lines.append(f"[Scene {scene_num}: {heading}]")
      narration_lines.append(narration)
      narration_lines.append("")
      scene_num += 1

  # ৪. দেশভিত্তিক তুলনা
  country_html = build_country_comparison_html(country_items)
  if country_html:
    html_parts.append(country_html)
    c_parts: list[str] = []
    for item in country_items:
      if isinstance(item, dict):
        ctry = clean_for_narration(str(item.get("country") or ""))
        strg = clean_for_narration(str(item.get("strength") or ""))
        fcs = clean_for_narration(str(item.get("focus") or ""))
        line = f"{ctry}: {strg}. {fcs}".strip(" :.")
        if line:
          c_parts.append(line)
      else:
        c = clean_for_narration(str(item))
        if c:
          c_parts.append(c)

    if c_parts:
      c_narr = f"Country-wise comparison for {category}: " + " ".join(c_parts)
      scenes.append({
          "scene_number": scene_num,
          "stage": "Country Comparison",
          "heading": "Country-Wise Benchmarking",
          "narration_en": c_narr,
          "visual_prompt": (
              "Global garment manufacturing comparison across apparel hubs for"
              f" {category}, modern factory and design studio context, no text"
              " overlay"
          ),
      })
      narration_lines.append(f"[Scene {scene_num}: Country Comparison]")
      narration_lines.append(c_narr)
      narration_lines.append("")
      scene_num += 1

  # ৫. ভবিষ্যতের চ্যালেঞ্জ ও করণীয়
  challenges_html = build_future_challenges_html(challenge_items)
  if challenges_html:
    html_parts.append(challenges_html)
    ch_parts: list[str] = []
    for item in challenge_items:
      if isinstance(item, dict):
        ch_t = clean_for_narration(
            str(item.get("challenge") or item.get("title") or "")
        )
        ch_a = clean_for_narration(str(item.get("action") or ""))
        line = f"{ch_t}: {ch_a}".strip(": ")
        if line:
          ch_parts.append(line)
      else:
        c = clean_for_narration(str(item))
        if c:
          ch_parts.append(c)

    if ch_parts:
      ch_narr = (
          f"Upcoming challenges and action steps for {category}: "
          + " ".join(ch_parts)
      )
      scenes.append({
          "scene_number": scene_num,
          "stage": "Future Challenges & Actions",
          "heading": "Upcoming Challenges & Action Plan",
          "narration_en": ch_narr,
          "visual_prompt": (
              f"Future readiness and sustainable action plan in {category} for"
              " garment manufacturing, clean modern editorial scene, no text"
              " overlay"
          ),
      })
      narration_lines.append(f"[Scene {scene_num}: Future Challenges & Actions]")
      narration_lines.append(ch_narr)
      narration_lines.append("")
      scene_num += 1

  footer_html = (
      "<hr style='margin:24px 0;'/>"
      f"<p>Published on <strong>{SITE_NAME}</strong> "
      f"(<a href='{BLOG_URL}' target='_blank' rel='noopener'>{BLOG_URL}</a>)"
      f" &bull; Companion video series by <strong>{VIDEO_CHANNEL_NAME}</strong>.</p>"
  )
  full_html = "\n\n".join(html_parts + [footer_html])

  blogger_payload = {
      "site_name": SITE_NAME,
      "youtube_channel": VIDEO_CHANNEL_NAME,
      "blog_url": BLOG_URL,
      "category": category,
      "track": track,
      "title": title,
      "slug": slug,
      "labels": clean_labels,
      "web_image": {
          "url": web_image_url,
          "alt": web_image_alt,
          "source_url": web_image_source_url,
          "credit": web_image_credit,
      },
      "research_count": len(research_items),
      "country_comparison_count": len(country_items),
      "future_challenges_count": len(challenge_items),
      "html": full_html,
  }
  (out_dir / "blogger_post.json").write_text(
      json.dumps(blogger_payload, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )
  (out_dir / "blogger_post.html").write_text(full_html, encoding="utf-8")

  video_payload = {
      "channel": VIDEO_CHANNEL_NAME,
      "site_name": SITE_NAME,
      "blog_url": BLOG_URL,
      "category": category,
      "track": track,
      "article_slug": slug,
      "youtube_title": yt_title,
      "web_image_url": web_image_url,
      "total_scenes": len(scenes),
      "scenes": scenes,
  }
  (out_dir / "video_scenes.json").write_text(
      json.dumps(video_payload, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )
  (out_dir / "narration_en.txt").write_text(
      "\n".join(narration_lines).strip() + "\n", encoding="utf-8"
  )

  return out_dir


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Prepare Blogger HTML & Stitchline video scenes from RMG Markdown"
          " articles."
      )
  )
  parser.add_argument(
      "--file",
      type=str,
      default="",
      help="Optional specific .md file path (relative to repo root or filename).",
  )
  args = parser.parse_args()

  if not ARTICLES_DIR.exists():
    raise FileNotFoundError(
        f"Articles directory not found: {ARTICLES_DIR}"
    )

  if args.file:
    candidate = Path(args.file)
    if not candidate.is_absolute():
      if (ROOT / candidate).exists():
        candidate = ROOT / candidate
      elif (ARTICLES_DIR / candidate).exists():
        candidate = ARTICLES_DIR / candidate
    if not candidate.exists():
      raise FileNotFoundError(f"Specified article file not found: {args.file}")
    md_files = [candidate]
  else:
    md_files = sorted(ARTICLES_DIR.glob("*.md"))

  if not md_files:
    raise RuntimeError(
        f"No .md article files found in {ARTICLES_DIR}"
    )

  DIST_ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
  latest_dir: Path | None = None

  for md_file in md_files:
    latest_dir = prepare_single_article(md_file)

  if latest_dir is not None:
    latest_meta = {
        "site_name": SITE_NAME,
        "youtube_channel": VIDEO_CHANNEL_NAME,
        "blog_url": BLOG_URL,
        "latest_article_dir": str(latest_dir.relative_to(ROOT)),
    }
    (DIST_ARTICLES_DIR / "latest.json").write_text(
        json.dumps(latest_meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"[{SITE_NAME} -> {VIDEO_CHANNEL_NAME}] Prepared:"
        f" {latest_dir.relative_to(ROOT)}"
    )


if __name__ == "__main__":
  main()
