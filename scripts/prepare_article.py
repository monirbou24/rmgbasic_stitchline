import json
from pathlib import Path
import re
import yaml

ROOT = Path(__file__).resolve().parent.parent
ARTICLES_DIR = ROOT / "data" / "articles"
DIST_DIR = ROOT / "dist" / "articles"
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


def markdown_to_simple_html(md_text: str) -> str:
  html_blocks: list[str] = []
  list_items: list[str] = []

  def flush_list():
    nonlocal list_items
    if list_items:
      html_blocks.append("<ul>\n" + "\n".join(list_items) + "\n</ul>")
      list_items = []

  for line in md_text.splitlines():
    s = line.strip()
    if not s:
      flush_list()
      continue

    s_formatted = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)

    if s_formatted.startswith("### "):
      flush_list()
      html_blocks.append(f"<h3>{s_formatted[4:].strip()}</h3>")
    elif s_formatted.startswith("## "):
      flush_list()
      html_blocks.append(f"<h2>{s_formatted[3:].strip()}</h2>")
    elif s_formatted.startswith(("* ", "- ")):
      list_items.append(f"  <li>{s_formatted[2:].strip()}</li>")
    else:
      flush_list()
      html_blocks.append(f"<p>{s_formatted}</p>")

  flush_list()
  return "\n".join(html_blocks)


def clean_for_narration(sec_text: str) -> str:
  lines = []
  for line in sec_text.splitlines():
    s = line.strip()
    if not s:
      continue
    s = re.sub(r"^\*\s+|^\-\s+", "", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    lines.append(s)
  return " ".join(lines)


def build_research_html(research_items: list) -> str:
  if not research_items:
    return ""
  items_html = []
  for item in research_items:
    if isinstance(item, dict):
      r_title = str(item.get("title") or "").strip()
      r_venue = str(item.get("venue") or item.get("year") or "").strip()
      r_summary = str(item.get("summary") or "").strip()
      r_url = str(item.get("url") or "").strip()
      meta_part = f" <em>({r_venue})</em>" if r_venue else ""
      link_part = (
          f" <a href='{r_url}' target='_blank' rel='noopener'>[Source]</a>"
          if r_url
          else ""
      )
      sum_part = f"<br/><span>{r_summary}</span>" if r_summary else ""
      items_html.append(
          f"  <li><strong>{r_title}</strong>{meta_part}{link_part}{sum_part}</li>"
      )
    else:
      items_html.append(f"  <li>{str(item).strip()}</li>")

  return (
      "<h2>Latest Journal, Research &amp; Industry News</h2>\n<ul>\n"
      + "\n".join(items_html)
      + "\n</ul>"
  )


def build_country_comparison_html(country_items: list) -> str:
  if not country_items:
    return ""
  rows_html = []
  for item in country_items:
    if isinstance(item, dict):
      country = str(item.get("country") or "").strip()
      strength = str(item.get("strength") or "").strip()
      focus = str(item.get("focus") or "").strip()
      rows_html.append(
          "  <tr>"
          f"<td><strong>{country}</strong></td>"
          f"<td>{strength}</td>"
          f"<td>{focus}</td>"
          "</tr>"
      )
  if not rows_html:
    return ""
  return (
      "<h2>Country-Wise Benchmarking (Cost, System, Research &amp;"
      " Styling)</h2>\n"
      "<table border='1' cellpadding='8' cellspacing='0'"
      " style='border-collapse:collapse;width:100%;'>\n"
      "  <thead><tr><th>Country</th><th>Key Advantage</th><th>Cost /"
      " System / Style Focus</th></tr></thead>\n"
      "  <tbody>\n"
      + "\n".join(rows_html)
      + "\n  </tbody>\n</table>"
  )


def build_future_challenges_html(challenge_items: list) -> str:
  if not challenge_items:
    return ""
  items_html = []
  for item in challenge_items:
    if isinstance(item, dict):
      c_title = str(item.get("challenge") or item.get("title") or "").strip()
      c_action = str(item.get("action") or "").strip()
      line_txt = f"<strong>{c_title}:</strong> {c_action}".strip(": ")
      items_html.append(f"  <li>{line_txt}</li>")
    else:
      items_html.append(f"  <li>{str(item).strip()}</li>")
  return (
      "<h2>Upcoming Challenges &amp; Action Plan</h2>\n<ul>\n"
      + "\n".join(items_html)
      + "\n</ul>"
  )


def build_article_assets(md_path: Path) -> Path:
  raw = md_path.read_text(encoding="utf-8")
  meta, body = parse_frontmatter_and_body(raw)

  slug = str(meta.get("slug") or md_path.stem).strip()
  category = str(meta.get("category") or "General RMG").strip()
  level_track = str(meta.get("track") or "Basic to Advance").strip()
  title = str(meta.get("title") or slug.replace("-", " ").title()).strip()
  yt_title = str(meta.get("youtube_title") or title).strip()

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
  for tag in [SITE_NAME, category, level_track]:
    if tag and tag not in labels:
      labels.append(tag)

  out_dir = DIST_DIR / slug
  out_dir.mkdir(parents=True, exist_ok=True)

  html_parts = []
  scenes = []
  narration_lines = [
      f"# [{VIDEO_CHANNEL_NAME} / {SITE_NAME}] {yt_title}",
      f"Category: {category} | Track: {level_track}",
      "",
  ]
  scene_idx = 1

  # ১. ওয়েব সোর্স ছবি
  if web_image_url:
    credit_html = (
        f"<a href='{web_image_source_url}' target='_blank'"
        f" rel='noopener'>{web_image_credit}</a>"
        if web_image_source_url
        else web_image_credit
    )
    html_parts.append(
        f"<figure><img src='{web_image_url}' alt='{web_image_alt}'"
        " style='max-width:100%;height:auto;'/><figcaption>Image source:"
        f" {credit_html}</figcaption></figure>"
    )

  # ২. নতুন জার্নাল, রিসার্চ ও নিউজ (সবার আগে)
  research_html = build_research_html(research_items)
  if research_html:
    html_parts.append(research_html)
    res_parts = []
    for item in research_items:
      if isinstance(item, dict):
        res_parts.append(
            f"{item.get('title', '')}. {item.get('summary', '')}".strip()
        )
      else:
        res_parts.append(str(item))
    res_narr = (
        f"Recent research and news in {category}: " + " ".join(res_parts)
    )
    scenes.append({
        "scene_number": scene_idx,
        "stage": "Research & News",
        "heading": "Latest Journal, Research & Industry News",
        "narration_en": res_narr,
        "visual_prompt": (
            f"Research and textile engineering visuals for {category}, modern"
            " lab and industry data presentation, clean lighting, no text"
            " overlay"
        ),
    })
    narration_lines.append(f"[Scene {scene_idx}: Research & News]")
    narration_lines.append(res_narr)
    narration_lines.append("")
    scene_idx += 1

  # ৩. Basic থেকে Advance সেকশনগুলো
  sections = split_into_sections(body)
  for heading, sec_body in sections:
    html_parts.append(f"<h2>{heading}</h2>\n{markdown_to_simple_html(sec_body)}")
    narration = clean_for_narration(sec_body)
    scenes.append({
        "scene_number": scene_idx,
        "stage": "Basic to Advance",
        "heading": heading,
        "narration_en": narration,
        "visual_prompt": (
            f"Garment production visual for '{heading}' in {category} ({title}),"
            " authentic factory workflow, realistic lighting, no text overlay"
        ),
    })
    narration_lines.append(f"[Scene {scene_idx}: {heading}]")
    narration_lines.append(narration)
    narration_lines.append("")
    scene_idx += 1

  # ৪. দেশভিত্তিক তুলনা (Cost, System, Research, Profit & Style)
  country_html = build_country_comparison_html(country_items)
  if country_html:
    html_parts.append(country_html)
    c_parts = []
    for item in country_items:
      if isinstance(item, dict):
        c_parts.append(
            f"{item.get('country', '')}: {item.get('strength', '')}."
            f" {item.get('focus', '')}".strip()
        )
    c_narr = f"Country comparison for {category}: " + " ".join(c_parts)
    scenes.append({
        "scene_number": scene_idx,
        "stage": "Country Comparison",
        "heading": "Country-Wise Benchmarking",
        "narration_en": c_narr,
        "visual_prompt": (
            "Global apparel manufacturing comparison visual across major"
            f" textile hubs for {category}, modern production & design"
            " context, no text overlay"
        ),
    })
    narration_lines.append(f"[Scene {scene_idx}: Country Comparison]")
    narration_lines.append(c_narr)
    narration_lines.append("")
    scene_idx += 1

  # ৫. ভবিষ্যতের চ্যালেঞ্জ ও করণীয়
  challenges_html = build_future_challenges_html(challenge_items)
  if challenges_html:
    html_parts.append(challenges_html)
    ch_parts = []
    for item in challenge_items:
      if isinstance(item, dict):
        ch_parts.append(
            f"{item.get('challenge') or item.get('title') or ''}:"
            f" {item.get('action') or ''}".strip(": ")
        )
      else:
        ch_parts.append(str(item))
    ch_narr = "Upcoming challenges and action steps: " + " ".join(ch_parts)
    scenes.append({
        "scene_number": scene_idx,
        "stage": "Future Challenges & Actions",
        "heading": "Upcoming Challenges & Action Plan",
        "narration_en": ch_narr,
        "visual_prompt": (
            f"Future-ready garment industry planning for {category}, smart"
            " sustainability and efficiency workflow, clean visual, no text"
            " overlay"
        ),
    })
    narration_lines.append(f"[Scene {scene_idx}: Future Challenges & Actions]")
    narration_lines.append(ch_narr)
    narration_lines.append("")
    scene_idx += 1

  footer_html = (
      f"<hr><p>Published by <strong>{SITE_NAME}</strong> &bull; Video on"
      f" <strong>{VIDEO_CHANNEL_NAME}</strong> &bull; More guides at"
      f" <a href='{BLOG_URL}'>{BLOG_URL}</a></p>"
  )
  full_html = "\n\n".join(html_parts + [footer_html])

  blogger_payload = {
      "brand": SITE_NAME,
      "youtube_channel": VIDEO_CHANNEL_NAME,
      "blog_url": BLOG_URL,
      "category": category,
      "track": level_track,
      "title": title,
      "slug": slug,
      "labels": labels,
      "web_image_url": web_image_url,
      "web_image_source_url": web_image_source_url,
      "html": full_html,
  }
  (out_dir / "blogger_post.json").write_text(
      json.dumps(blogger_payload, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )
  (out_dir / "blogger_post.html").write_text(full_html, encoding="utf-8")

  video_payload = {
      "channel": VIDEO_CHANNEL_NAME,
      "site_brand": SITE_NAME,
      "category": category,
      "track": level_track,
      "article_slug": slug,
      "youtube_title": yt_title,
      "blog_url": BLOG_URL,
      "web_image_url": web_image_url,
      "scenes": scenes,
  }
  (out_dir / "video_scenes.json").write_text(
      json.dumps(video_payload, ensure_ascii=False, indent=2),
      encoding="utf-8",
  )
  (out_dir / "narration_en.txt").write_text(
      "\n".join(narration_lines), encoding="utf-8"
  )

  return out_dir


def main():
  if not ARTICLES_DIR.exists():
    raise FileNotFoundError("data/articles ফোল্ডার পাওয়া যায়নি।")

  md_files = sorted(ARTICLES_DIR.glob("*.md"))
  if not md_files:
    raise RuntimeError("data/articles ফোল্ডারে কোনো .md আর্টিকেল ফাইল নেই।")

  DIST_DIR.mkdir(parents=True, exist_ok=True)
  latest_path = None
  for md_file in md_files:
    latest_path = build_article_assets(md_file)

  if latest_path:
    (DIST_DIR / "latest.json").write_text(
        json.dumps(
            {
                "site_brand": SITE_NAME,
                "youtube_channel": VIDEO_CHANNEL_NAME,
                "blog_url": BLOG_URL,
                "latest_article_dir": str(latest_path.relative_to(ROOT)),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"[{SITE_NAME} -> {VIDEO_CHANNEL_NAME}] Prepared assets in:"
        f" {latest_path.relative_to(ROOT)}"
    )


if __name__ == "__main__":
  main()
