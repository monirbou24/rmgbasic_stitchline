import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ARTICLES_DIR = DATA_DIR / "articles"
TOPICS_FILE = DATA_DIR / "topics.json"
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"

DEFAULT_TOPICS = [
    {
        "title": "SMV Calculation in Garment Sewing: Step-by-Step Guide for IE Professionals",
        "category": "Industrial Engineering",
        "tags": ["SMV", "SAM", "Industrial Engineering", "Sewing Floor", "RMG Basic"],
        "focus": "Standard Minute Value calculation, allowances, capacity planning, and target output.",
        "status": "pending",
    },
    {
        "title": "Identifying and Eliminating Sewing Line Bottlenecks in Knit & Woven RMG",
        "category": "Line Balancing",
        "tags": ["Line Balancing", "Bottleneck", "Sewing Floor", "IE & Planning", "Stitchline"],
        "focus": "WIP control, pitch time analysis, operation breakdown, and workstation rebalancing.",
        "status": "pending",
    },
    {
        "title": "WIP Management on the Sewing Floor: Practical Controls for Higher Efficiency",
        "category": "Sewing Floor",
        "tags": ["WIP", "Sewing Efficiency", "Garment Manufacturing", "Line Balancing", "RMG Basic"],
        "focus": "Work-in-progress limits, bundle flow, quality defect containment, and throughput stability.",
        "status": "pending",
    },
    {
        "title": "Hourly Target Setting and Efficiency Tracking in Garment Production Lines",
        "category": "IE & Planning",
        "tags": ["Hourly Target", "Line Efficiency", "SAM", "Production Planning", "RMG Basic"],
        "focus": "Setting realistic hourly targets, learning curves, operator skill matrix, and variance review.",
        "status": "pending",
    },
    {
        "title": "Thread Consumption Estimation Basics for Sewing Operations in RMG",
        "category": "Garment Costing",
        "tags": ["Thread Consumption", "Stitch Type", "SPI", "Garment Costing", "Stitchline"],
        "focus": "Stitch per inch (SPI), seam allowance, stitch class factors, and wastage allowance.",
        "status": "pending",
    },
]


def _slugify(text: str) -> str:
  slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
  return slug or "rmg-technical-guide"


def _ensure_topics_file(topics_path: Path) -> list[dict]:
  topics_path.parent.mkdir(parents=True, exist_ok=True)
  if not topics_path.exists():
    topics_path.write_text(
        json.dumps(DEFAULT_TOPICS, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return [dict(t) for t in DEFAULT_TOPICS]

  try:
    raw = json.loads(topics_path.read_text(encoding="utf-8"))
    if isinstance(raw, list) and raw:
      return [item for item in raw if isinstance(item, dict)]
  except Exception:
    pass

  topics_path.write_text(
      json.dumps(DEFAULT_TOPICS, ensure_ascii=False, indent=2) + "\n",
      encoding="utf-8",
  )
  return [dict(t) for t in DEFAULT_TOPICS]


def _save_topics_file(topics_path: Path, topics: list[dict]) -> None:
  topics_path.parent.mkdir(parents=True, exist_ok=True)
  topics_path.write_text(
      json.dumps(topics, ensure_ascii=False, indent=2) + "\n",
      encoding="utf-8",
  )


def _pick_next_topic(
    topics: list[dict],
    explicit_title: str = "",
    category: str = "",
    focus: str = "",
) -> tuple[dict, int | None]:
  if explicit_title.strip():
    tag_list = [
        c.strip()
        for c in [
            category.strip() or "Industrial Engineering",
            "RMG Basic",
            "Stitchline",
            "Sewing Floor",
        ]
        if c.strip()
    ]
    return (
        {
            "title": explicit_title.strip(),
            "category": category.strip() or "Industrial Engineering",
            "tags": tag_list,
            "focus": focus.strip()
            or "Practical concepts, floor execution, common pitfalls, and optimization steps.",
            "status": "custom",
        },
        None,
    )

  for idx, item in enumerate(topics):
    status = str(item.get("status") or "pending").strip().lower()
    if status == "pending":
      merged = dict(item)
      if category.strip():
        merged["category"] = category.strip()
      if focus.strip():
        merged["focus"] = focus.strip()
      return merged, idx

  first = dict(topics[0])
  if category.strip():
    first["category"] = category.strip()
  if focus.strip():
    first["focus"] = focus.strip()
  return first, 0


def _build_prompt(topic: dict) -> tuple[str, str]:
  title = str(topic.get("title") or "").strip()
  category = str(topic.get("category") or "Industrial Engineering").strip()
  tags = topic.get("tags") if isinstance(topic.get("tags"), list) else []
  focus = str(topic.get("focus") or "").strip()

  system_msg = (
      "You are a senior RMG Industrial Engineering & production operations "
      "writer for RMG Basic and Stitchline."
  )
  user_msg = (
      "Write a clear, practical, structured technical article in English for "
      "RMG (Ready-Made Garments) professionals, Industrial Engineers, line "
      "supervisors, and merchandisers.\n"
      f"Title: {title}\n"
      f"Category: {category}\n"
      f"Key Focus: {focus}\n"
      f"Suggested Tags: {', '.join(str(t) for t in tags)}\n\n"
      "Formatting rules:\n"
      "- Output ONLY valid Markdown.\n"
      "- Include YAML frontmatter at the top with keys: title, category, tags, summary.\n"
      "- Use clear H2/H3 headings, bullet points, practical formulas/metrics where relevant, "
      "and a concise action checklist at the end.\n"
      "- Keep tone informative, floor-focused, and easy to adapt into a 6-scene educational video."
  )
  return system_msg, user_msg


def _ensure_frontmatter(content: str, topic: dict) -> str:
  title = str(topic.get("title") or "RMG Sewing Floor Guide").strip()
  category = str(topic.get("category") or "Industrial Engineering").strip()
  raw_tags = topic.get("tags") if isinstance(topic.get("tags"), list) else []
  tags = [str(t).strip() for t in raw_tags if str(t).strip()]
  if not tags:
    tags = [category, "RMG Basic", "Stitchline", "Sewing Floor"]
  focus = str(
      topic.get("focus")
      or "Practical concepts, floor execution, common pitfalls, and optimization steps."
  ).strip()

  cleaned = content.strip()
  if cleaned.startswith("```"):
    cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned).strip()

  if not cleaned.startswith("---"):
    yaml_tags = "\n".join(f"  - {t}" for t in tags)
    frontmatter = (
        "---\n"
        f'title: "{title.replace(chr(34), chr(39))}"\n'
        f'category: "{category.replace(chr(34), chr(39))}"\n'
        f"tags:\n{yaml_tags}\n"
        f'summary: "{focus.replace(chr(34), chr(39))}"\n'
        "---\n\n"
    )
    cleaned = frontmatter + cleaned

  return cleaned + "\n"


def _generate_with_openai(topic: dict) -> str | None:
  api_key = os.environ.get("OPENAI_API_KEY", "").strip()
  if not api_key:
    return None

  model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
  endpoint = (
      os.environ.get(
          "OPENAI_CHAT_URL", "[https://api.openai.com/v1/chat/completions](https://api.openai.com/v1/chat/completions)"
      ).strip()
      or "[https://api.openai.com/v1/chat/completions](https://api.openai.com/v1/chat/completions)"
  )

  system_msg, user_msg = _build_prompt(topic)
  payload = {
      "model": model,
      "temperature": 0.6,
      "messages": [
          {"role": "system", "content": system_msg},
          {"role": "user", "content": user_msg},
      ],
  }

  req = Request(
      endpoint,
      data=json.dumps(payload).encode("utf-8"),
      headers={
          "Content-Type": "application/json",
          "Authorization": f"Bearer {api_key}",
          "User-Agent": "RMGBasic-Stitchline-Generator/1.0",
      },
      method="POST",
  )

  try:
    with urlopen(req, timeout=45) as resp:
      data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices") or []
    if choices:
      content = str(
          (choices[0].get("message") or {}).get("content") or ""
      ).strip()
      if content:
        return _ensure_frontmatter(content, topic)
  except (HTTPError, URLError, Exception):
    return None

  return None


def _generate_with_cloudflare(topic: dict) -> str | None:
  api_key = (
      os.environ.get("CLOUDFLARE_API_KEY", "").strip()
      or os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
  )
  account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
  if not api_key or not account_id:
    return None

  model = (
      os.environ.get("CLOUDFLARE_AI_MODEL", "@cf/meta/llama-3.1-8b-instruct").strip()
      or "@cf/meta/llama-3.1-8b-instruct"
  )
  endpoint = (
      f"[https://api.cloudflare.com/client/v4/accounts/](https://api.cloudflare.com/client/v4/accounts/){account_id}/ai/run/{model}"
  )

  system_msg, user_msg = _build_prompt(topic)
  payload = {
      "messages": [
          {"role": "system", "content": system_msg},
          {"role": "user", "content": user_msg},
      ],
      "max_tokens": 1800,
      "temperature": 0.6,
  }

  req = Request(
      endpoint,
      data=json.dumps(payload).encode("utf-8"),
      headers={
          "Content-Type": "application/json",
          "Authorization": f"Bearer {api_key}",
          "User-Agent": "RMGBasic-Stitchline-Generator/1.0",
      },
      method="POST",
  )

  try:
    with urlopen(req, timeout=60) as resp:
      data = json.loads(resp.read().decode("utf-8"))
    if not data.get("success", True):
      return None
    result = data.get("result")
    text = ""
    if isinstance(result, dict):
      text = str(result.get("response") or "").strip()
    elif isinstance(result, str):
      text = result.strip()
    if text:
      return _ensure_frontmatter(text, topic)
  except (HTTPError, URLError, Exception):
    return None

  return None


def _generate_with_template(topic: dict) -> str:
  title = str(topic.get("title") or "RMG Sewing Floor Guide").strip()
  category = str(topic.get("category") or "Industrial Engineering").strip()
  raw_tags = topic.get("tags") if isinstance(topic.get("tags"), list) else []
  tags = [str(t).strip() for t in raw_tags if str(t).strip()]
  if not tags:
    tags = [category, "RMG Basic", "Stitchline", "Sewing Floor"]
  focus = str(
      topic.get("focus")
      or "Practical fundamentals, floor execution, bottleneck control, and continuous improvement."
  ).strip()

  yaml_tags = "\n".join(f"  - {t}" for t in tags)
  summary = (
      f"Practical guide to {title.lower()} covering core principles, sewing floor "
      f"execution, common pitfalls, and optimization steps."
  )

  return (
      "---\n"
      f'title: "{title.replace(chr(34), chr(39))}"\n'
      f'category: "{category.replace(chr(34), chr(39))}"\n'
      f"tags:\n{yaml_tags}\n"
      f'summary: "{summary.replace(chr(34), chr(39))}"\n'
      "---\n\n"
      f"# {title}\n\n"
      "## 1. Overview and Why It Matters in RMG\n"
      f"In modern apparel manufacturing, **{title}** directly shapes sewing line "
      "productivity, delivery reliability, and unit conversion cost. "
      f"This guide focuses on: {focus}\n\n"
      "When floor teams rely on guesswork instead of measurable standards, lines "
      "experience uneven workload, rising work-in-progress (WIP), and missed hourly "
      "targets.\n\n"
      "## 2. Core Concepts and Key Metrics\n"
      "- **Standard Time & Workload:** Break operations into measurable elements "
      "with realistic allowances for personal needs, fatigue, and unavoidable delays.\n"
      "- **Pitch Time & Takt Alignment:** Compare workstation cycle times against "
      "line pitch so no single operator becomes a structural constraint.\n"
      "- **Quality at the Source:** Track defect rates per operation early so rework "
      "does not silently drain line capacity.\n\n"
      "## 3. Practical Sewing Floor Application\n"
      "1. Audit the current operation breakdown and verify actual operator cycle times.\n"
      "2. Identify stations with higher workload or recurring bundle pile-ups.\n"
      "3. Reallocate helper support or rebalance tasks across adjacent machines.\n"
      "4. Set clear hourly output checkpoints visible to line supervisors and operators.\n\n"
      "## 4. Common Pitfalls and How to Prevent Them\n"
      "- **Ignoring Style Complexity Changes:** Always re-verify standards when fabric "
      "weight, seam construction, or trim attachments change.\n"
      "- **Excessive Bundle Accumulation:** Keep WIP controlled and balanced rather than "
      "pushing large batches onto slow stations.\n"
      "- **Late Hourly Review:** Review hourly gaps immediately instead of waiting until "
      "the end of the shift.\n\n"
      "## 5. Quick Action Checklist\n"
      "- Confirm baseline data and operation sequence before making line changes.\n"
      "- Monitor bottleneck station output every hour.\n"
      "- Standardize best practices once efficiency stabilizes.\n"
  )


def _choose_output_path(articles_dir: Path, slug: str, force_unique: bool) -> Path:
  articles_dir.mkdir(parents=True, exist_ok=True)
  base_candidate = articles_dir / f"{slug}.md"
  if not force_unique and not base_candidate.exists():
    return base_candidate

  stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
  candidate = articles_dir / f"{slug}-{stamp}.md"
  counter = 1
  while candidate.exists():
    candidate = articles_dir / f"{slug}-{stamp}-{counter}.md"
    counter += 1
  return candidate


def generate_article_markdown(
    topics_file: Path = TOPICS_FILE,
    articles_dir: Path = ARTICLES_DIR,
    explicit_title: str = "",
    category: str = "",
    focus: str = "",
    mark_used: bool = True,
) -> Path:
  topics = _ensure_topics_file(topics_file)
  selected_topic, matched_idx = _pick_next_topic(
      topics=topics,
      explicit_title=explicit_title,
      category=category,
      focus=focus,
  )

  title = str(selected_topic.get("title") or "RMG Sewing Floor Guide").strip()
  slug = _slugify(title)

  markdown_content = _generate_with_openai(selected_topic)
  generator_mode = "openai"
  if not markdown_content:
    markdown_content = _generate_with_cloudflare(selected_topic)
    generator_mode = "cloudflare"
  if not markdown_content:
    markdown_content = _generate_with_template(selected_topic)
    generator_mode = "template"

  force_unique = matched_idx is not None and str(
      topics[matched_idx].get("status") or ""
  ).strip().lower() != "pending"
  out_file = _choose_output_path(articles_dir, slug, force_unique=force_unique)
  out_file.write_text(markdown_content, encoding="utf-8")

  if mark_used and matched_idx is not None and 0 <= matched_idx < len(topics):
    topics[matched_idx]["status"] = "used"
    topics[matched_idx]["last_generated_file"] = str(out_file.relative_to(ROOT))
    topics[matched_idx]["last_generated_utc"] = (
        datetime.now(timezone.utc).isoformat()
    )
    _save_topics_file(topics_file, topics)

  rel_out = str(out_file.relative_to(ROOT))
  print(f"[Auto Article Generator] Created {rel_out} (mode={generator_mode})")
  return out_file


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Automatically generate a Markdown article from topic queue or prompt."
      )
  )
  parser.add_argument(
      "--topics-file",
      type=str,
      default=str(TOPICS_FILE),
      help="Path to JSON topic list (default: data/topics.json).",
  )
  parser.add_argument(
      "--output-dir",
      type=str,
      default=str(ARTICLES_DIR),
      help="Output directory for generated .md files (default: data/articles).",
  )
  parser.add_argument(
      "--title",
      type=str,
      default="",
      help="Optional explicit article title instead of reading from topics queue.",
  )
  parser.add_argument(
      "--category",
      type=str,
      default="",
      help="Optional category override.",
  )
  parser.add_argument(
      "--focus",
      type=str,
      default="",
      help="Optional focus/summary note.",
  )
  parser.add_argument(
      "--keep-pending",
      action="store_true",
      help="Do not mark the selected queue item as used.",
  )
  args = parser.parse_args()

  generate_article_markdown(
      topics_file=Path(args.topics_file),
      articles_dir=Path(args.output_dir),
      explicit_title=args.title,
      category=args.category,
      focus=args.focus,
      mark_used=not args.keep_pending,
  )


if __name__ == "__main__":
  main()
