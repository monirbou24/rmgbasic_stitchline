import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
PUBLISHED_LOG_FILE = DATA_DIR / "published_posts.json"
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"

PIPELINE_STEPS = [
    ("01", "prepare", "01_prepare_article.py"),
    ("02", "blogger", "02_publish_blogger.py"),
    ("03", "voiceover", "03_voiceover_studio.py"),
    ("04", "images", "04_image_generator.py"),
    ("05", "clips", "05_image_to_video.py"),
    ("06", "video", "06_faceless_video_builder.py"),
    ("07", "metadata", "07_thumbnail_and_metadata.py"),
    ("08", "youtube", "08_youtube_uploader.py"),
]


def _slugify(text: str) -> str:
  slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
  return slug or "rmg-technical-guide"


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


def _save_published_records(records: list[dict], log_path: Path = PUBLISHED_LOG_FILE) -> None:
  log_path.parent.mkdir(parents=True, exist_ok=True)
  log_path.write_text(
      json.dumps(records, ensure_ascii=False, indent=2) + "\n",
      encoding="utf-8",
  )


def _extract_article_slug(article_file: str, article_dir: str) -> str:
  if article_dir:
    name = Path(article_dir).name
    cleaned = re.sub(r"-\d{8}-\d{6}(?:-\d+)?$", "", name)
    return _slugify(cleaned)
  if article_file:
    stem = Path(article_file).stem
    cleaned = re.sub(r"-\d{8}-\d{6}(?:-\d+)?$", "", stem)
    return _slugify(cleaned)
  latest_dir = _resolve_latest_article_dir()
  if latest_dir:
    cleaned = re.sub(r"-\d{8}-\d{6}(?:-\d+)?$", "", latest_dir.name)
    return _slugify(cleaned)
  return ""


def _is_already_published(slug: str, target: str = "blogger") -> bool:
  if not slug:
    return False
  for rec in _load_published_records():
    rec_slug = _slugify(str(rec.get("slug") or rec.get("title") or ""))
    if rec_slug == slug and rec.get(target) is True:
      return True
  return False


def _mark_published(
    slug: str,
    article_dir: str,
    target: str = "blogger",
    dry_run: bool = False,
) -> None:
  if not slug or dry_run:
    return
  records = _load_published_records()
  matched = None
  for rec in records:
    if _slugify(str(rec.get("slug") or rec.get("title") or "")) == slug:
      matched = rec
      break

  if matched is None:
    matched = {
        "slug": slug,
        "article_dir": article_dir,
        "blogger": False,
        "youtube": False,
    }
    records.append(matched)

  matched[target] = True
  if article_dir:
    matched["article_dir"] = article_dir
  matched[f"{target}_published_utc"] = datetime.now(timezone.utc).isoformat()
  _save_published_records(records)


def _resolve_latest_article_dir() -> Path | None:
  if LATEST_FILE.exists():
    try:
      data = json.loads(LATEST_FILE.read_text(encoding="utf-8")) or {}
      rel = data.get("latest_article_dir")
      if rel:
        p = ROOT / str(rel)
        if p.exists():
          return p
    except Exception:
      pass

  if DIST_ARTICLES_DIR.exists():
    dirs = sorted(
        [p for p in DIST_ARTICLES_DIR.iterdir() if p.is_dir()],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if dirs:
      return dirs[0]
  return None


def _build_step_command(
    step_code: str,
    script_path: Path,
    article_file: str,
    article_dir: str,
    dry_run: bool,
) -> list[str]:
  cmd = [sys.executable, str(script_path)]

  if step_code == "01":
    if article_file:
      cmd.extend(["--file", article_file])
    return cmd

  if article_dir:
    cmd.extend(["--article-dir", article_dir])

  if dry_run and step_code in {"02", "08"}:
    cmd.append("--dry-run")

  return cmd


def run_master_pipeline(
    article_file: str = "",
    article_dir: str = "",
    start_from: str = "",
    only_step: str = "",
    skip_blogger: bool = False,
    skip_youtube: bool = False,
    force_publish: bool = False,
    dry_run: bool = False,
    continue_on_error: bool = False,
) -> dict:
  started_at = datetime.now(timezone.utc).isoformat()
  selected_steps: list[tuple[str, str, Path]] = []

  only_norm = only_step.strip().lower()
  start_norm = start_from.strip().lower()
  started_window = not bool(start_norm)

  for code, name, filename in PIPELINE_STEPS:
    script_path = SCRIPTS_DIR / filename
    tokens = {code.lower(), name.lower(), filename.lower()}

    if only_norm:
      if only_norm in tokens:
        selected_steps.append((code, name, script_path))
      continue

    if not started_window:
      if start_norm in tokens:
        started_window = True
      else:
        continue

    if started_window:
      selected_steps.append((code, name, script_path))

  if not selected_steps:
    raise ValueError(
        f"No matching pipeline step found for start_from='{start_from}' or"
        f" only_step='{only_step}'."
    )

  current_article_dir = article_dir.strip()
  step_results: list[dict] = []
  overall_status = "completed"

  for code, name, script_path in selected_steps:
    if name == "blogger" and skip_blogger:
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "skipped",
          "reason": "skip_blogger enabled",
      })
      continue

    if name == "youtube" and skip_youtube:
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "skipped",
          "reason": "skip_youtube enabled",
      })
      continue

    active_slug = _extract_article_slug(article_file.strip(), current_article_dir)

    if name == "blogger" and not force_publish and _is_already_published(active_slug, "blogger"):
      print(f"[Master Pipeline] Skipping Blogger step: slug '{active_slug}' already published.")
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "skipped",
          "reason": f"duplicate slug '{active_slug}' already published to Blogger",
      })
      continue

    if name == "youtube" and not force_publish and _is_already_published(active_slug, "youtube"):
      print(f"[Master Pipeline] Skipping YouTube step: slug '{active_slug}' already uploaded.")
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "skipped",
          "reason": f"duplicate slug '{active_slug}' already uploaded to YouTube",
      })
      continue

    if not script_path.exists():
      err = f"Script file missing: {script_path}"
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "failed",
          "error": err,
      })
      overall_status = "failed"
      if not continue_on_error:
        break
      continue

    cmd = _build_step_command(
        step_code=code,
        script_path=script_path,
        article_file=article_file.strip(),
        article_dir=current_article_dir,
        dry_run=dry_run,
    )

    print(f"\n[Master Pipeline] Running Step {code} ({name}): {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(ROOT), text=True)

    if proc.returncode == 0:
      resolved_dir = _resolve_latest_article_dir()
      if resolved_dir and not current_article_dir:
        current_article_dir = str(resolved_dir.relative_to(ROOT))
      final_slug = _extract_article_slug(article_file.strip(), current_article_dir)
      if name == "blogger":
        _mark_published(final_slug, current_article_dir, "blogger", dry_run=dry_run)
      elif name == "youtube":
        _mark_published(final_slug, current_article_dir, "youtube", dry_run=dry_run)
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "success",
          "returncode": proc.returncode,
          "article_dir": current_article_dir,
      })
    else:
      step_results.append({
          "step": code,
          "name": name,
          "script": script_path.name,
          "status": "failed",
          "returncode": proc.returncode,
          "article_dir": current_article_dir,
      })
      overall_status = "partial_failed" if continue_on_error else "failed"
      print(
          f"[Master Pipeline] Step {code} ({name}) failed with exit code"
          f" {proc.returncode}."
      )
      if not continue_on_error:
        break

  finished_at = datetime.now(timezone.utc).isoformat()
  report = {
      "channel": "Stitchline",
      "site_name": "RMG Basic",
      "blog_url": "https://rmgbasic.blogspot.com",
      "status": overall_status,
      "dry_run": dry_run,
      "article_file": article_file.strip(),
      "article_dir": current_article_dir,
      "started_at_utc": started_at,
      "finished_at_utc": finished_at,
      "steps": step_results,
  }

  target_out = _resolve_latest_article_dir()
  if target_out and target_out.exists():
    report_path = target_out / "pipeline_run_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["report_file"] = str(report_path.relative_to(ROOT))

  print(
      f"\n[Master Pipeline] Finished with status='{overall_status}' for"
      f" article_dir='{current_article_dir or 'N/A'}'"
  )
  return report


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Master pipeline for RMG Basic (Blogger) and Stitchline (YouTube)"
          " automation."
      )
  )
  parser.add_argument(
      "--file",
      type=str,
      default="",
      help="Optional Markdown article path for step 01_prepare_article.py.",
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional existing dist/articles/<slug> directory.",
  )
  parser.add_argument(
      "--start-from",
      type=str,
      default="",
      help="Start from step code or name (e.g. 01, 02, blogger, 03, voiceover, 07, 08).",
  )
  parser.add_argument(
      "--only-step",
      type=str,
      default="",
      help="Run only one specific step code or name (e.g. 01, blogger, 07).",
  )
  parser.add_argument(
      "--skip-blogger",
      action="store_true",
      help="Skip 02_publish_blogger.py.",
  )
  parser.add_argument(
      "--skip-youtube",
      action="store_true",
      help="Skip 08_youtube_uploader.py.",
  )
  parser.add_argument(
      "--force-publish",
      action="store_true",
      help="Allow re-publishing even if slug is already in data/published_posts.json.",
  )
  parser.add_argument(
      "--dry-run",
      action="store_true",
      help="Pass --dry-run to external publisher/uploader steps (02 and 08).",
  )
  parser.add_argument(
      "--continue-on-error",
      action="store_true",
      help="Continue remaining steps even if a step returns non-zero.",
  )
  args = parser.parse_args()

  env_dry = os.environ.get("DRY_RUN", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }
  env_skip_blog = os.environ.get("SKIP_BLOGGER", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }
  env_skip_yt = os.environ.get("SKIP_YOUTUBE", "").strip().lower() in {
      "1",
      "true",
      "yes",
  }

  result = run_master_pipeline(
      article_file=args.file,
      article_dir=args.article_dir,
      start_from=args.start_from,
      only_step=args.only_step,
      skip_blogger=(args.skip_blogger or env_skip_blog),
      skip_youtube=(args.skip_youtube or env_skip_yt),
      force_publish=args.force_publish,
      dry_run=(args.dry_run or env_dry),
      continue_on_error=args.continue_on_error,
  )

  if result.get("status") != "completed":
    sys.exit(1)


if __name__ == "__main__":
  main()
