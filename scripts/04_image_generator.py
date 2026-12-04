import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"

USER_AGENT = "RMG-Basic-Stitchline-ImageGen/1.0"


def _resolve_target_dir(explicit_dir: str = "") -> Path:
  if explicit_dir:
    candidate = Path(explicit_dir)
    if not candidate.is_absolute():
      if (ROOT / candidate).exists():
        candidate = ROOT / candidate
      elif (DIST_ARTICLES_DIR / candidate).exists():
        candidate = DIST_ARTICLES_DIR / candidate
    if not candidate.exists():
      raise FileNotFoundError(f"Target article directory not found: {explicit_dir}")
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
        "No prepared article found in dist/articles. Run 01_prepare_article.py first."
    )
  return subdirs[0]


def _is_valid_web_url(url: str) -> bool:
  if not url:
    return False
  try:
    parsed = urlparse(url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
  except Exception:
    return False


def _guess_image_ext(url: str, content_type: str = "") -> str:
  ct = content_type.lower()
  if "png" in ct:
    return ".png"
  if "webp" in ct:
    return ".webp"
  if "gif" in ct:
    return ".gif"
  if "jpeg" in ct or "jpg" in ct:
    return ".jpg"

  ext = Path(urlparse(url).path).suffix.lower()
  if ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
    return ".jpg" if ext == ".jpeg" else ext
  return ".jpg"


def _download_web_image(url: str, dest_base: Path) -> Path | None:
  if not _is_valid_web_url(url):
    return None
  try:
    req = Request(url.strip(), headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=25) as resp:
      content_type = resp.headers.get("Content-Type", "")
      if content_type and "image" not in content_type.lower():
        return None
      data = resp.read()
      if not data or len(data) < 256:
        return None
      ext = _guess_image_ext(url, content_type)
      out_path = dest_base.with_suffix(ext)
      out_path.write_bytes(data)
      return out_path
  except Exception:
    return None


def _generate_via_custom_url(
    prompt: str, width: int, height: int, out_png: Path
) -> bool:
  base_url = os.environ.get("IMAGE_GEN_URL", "").strip()
  if not base_url:
    return False
  try:
    encoded_prompt = quote(prompt.strip())
    if "{prompt}" in base_url:
      url = base_url.replace("{prompt}", encoded_prompt)
    else:
      sep = "&" if "?" in base_url else "?"
      url = f"{base_url}{sep}prompt={encoded_prompt}&width={width}&height={height}"

    headers = {"User-Agent": USER_AGENT}
    api_key = os.environ.get("IMAGE_GEN_API_KEY", "").strip()
    if api_key:
      headers["Authorization"] = f"Bearer {api_key}"

    req = Request(url, headers=headers)
    with urlopen(req, timeout=40) as resp:
      data = resp.read()
      if data and len(data) > 256:
        out_png.write_bytes(data)
        return True
  except Exception:
    return False
  return False


def _generate_via_openai(
    prompt: str, width: int, height: int, out_png: Path
) -> bool:
  api_key = os.environ.get("OPENAI_API_KEY", "").strip()
  if not api_key:
    return False
  try:
    import base64

    size = f"{width}x{height}"
    if size not in {"1024x1024", "1536x1024", "1024x1536"}:
      size = "1024x1536" if height > width else "1536x1024"

    body = json.dumps({
        "model": os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1").strip(),
        "prompt": prompt,
        "size": size,
    }).encode("utf-8")

    req = Request(
        "https://api.openai.com/v1/images/generations",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urlopen(req, timeout=60) as resp:
      res_json = json.loads(resp.read().decode("utf-8"))

    items = res_json.get("data") or []
    if not items:
      return False

    first = items[0]
    if first.get("b64_json"):
      out_png.write_bytes(base64.b64decode(first["b64_json"]))
      return out_png.exists() and out_png.stat().st_size > 0
    if first.get("url"):
      downloaded = _download_web_image(str(first["url"]), out_png.with_suffix(""))
      if downloaded:
        shutil.copyfile(downloaded, out_png)
        return True
  except Exception:
    return False
  return False


def _wrap_lines(text: str, max_chars: int = 36) -> list[str]:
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
  return lines[:6]


def _render_editorial_fallback_pil(
    out_png: Path,
    width: int,
    height: int,
    channel: str,
    category: str,
    stage: str,
    heading: str,
    prompt: str,
) -> bool:
  try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    img = Image.new("RGB", (width, height), color=(18, 26, 38))
    draw = ImageDraw.Draw(img)

    # Subtle accent bar and border
    accent = (34, 197, 94) if "Research" in stage else (56, 189, 248)
    draw.rectangle([0, 0, width, 16], fill=accent)
    draw.rectangle(
        [48, 48, width - 48, height - 48], outline=(51, 65, 85), width=3
    )

    font_sm = ImageFont.load_default()
    font_lg = ImageFont.load_default()
    for font_candidate in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]:
      if Path(font_candidate).exists():
        font_lg = ImageFont.truetype(font_candidate, 42)
        font_sm = ImageFont.truetype(font_candidate.replace("-Bold", ""), 24)
        break

    y = 90
    draw.text(
        (84, y),
        f"{channel.upper()}  |  {category}  |  {stage}",
        fill=accent,
        font=font_sm,
    )
    y += 56

    for line in _wrap_lines(heading, max_chars=28):
      draw.text((84, y), line, fill=(248, 250, 252), font=font_lg)
      y += 54

    y += 24
    draw.line([(84, y), (width - 84, y)], fill=(71, 85, 105), width=2)
    y += 28

    for line in _wrap_lines(f"Visual Context: {prompt}", max_chars=48):
      draw.text((84, y), line, fill=(203, 213, 225), font=font_sm)
      y += 36

    img.save(str(out_png), format="PNG")
    return out_png.exists() and out_png.stat().st_size > 0
  except Exception:
    return False


def _render_editorial_fallback_ffmpeg(
    out_png: Path, width: int, height: int
) -> bool:
  ffmpeg_bin = shutil.which("ffmpeg")
  if not ffmpeg_bin:
    return False
  try:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=#121a26:s={width}x{height}:d=1",
        "-frames:v",
        "1",
        str(out_png),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    return (
        proc.returncode == 0
        and out_png.exists()
        and out_png.stat().st_size > 0
    )
  except Exception:
    return False


def _generate_scene_image(
    out_png: Path,
    width: int,
    height: int,
    channel: str,
    category: str,
    stage: str,
    heading: str,
    prompt: str,
    preferred_engine: str = "",
) -> tuple[Path, str]:
  order = (
      [preferred_engine, "openai", "custom_url", "pil", "ffmpeg"]
      if preferred_engine
      else ["openai", "custom_url", "pil", "ffmpeg"]
  )
  seen: list[str] = []
  for eng in order:
    if eng and eng not in seen:
      seen.append(eng)

  for eng in seen:
    if eng == "openai" and _generate_via_openai(prompt, width, height, out_png):
      return out_png, "openai_image"
    if eng == "custom_url" and _generate_via_custom_url(
        prompt, width, height, out_png
    ):
      return out_png, "custom_image_url"
    if eng == "pil" and _render_editorial_fallback_pil(
        out_png, width, height, channel, category, stage, heading, prompt
    ):
      return out_png, "pil_card"
    if eng == "ffmpeg" and _render_editorial_fallback_ffmpeg(
        out_png, width, height
    ):
      return out_png, "ffmpeg_solid"

  raise RuntimeError(f"Unable to generate image for scene: {heading}")


def generate_images_for_article(
    article_dir_arg: str = "",
    width: int = 1080,
    height: int = 1920,
    engine: str = "",
) -> dict:
  article_dir = _resolve_target_dir(article_dir_arg)
  scenes_path = article_dir / "video_scenes.json"
  if not scenes_path.exists():
    raise FileNotFoundError(
        f"video_scenes.json not found in {article_dir}. Run 01_prepare_article.py first."
    )

  video_data = json.loads(scenes_path.read_text(encoding="utf-8")) or {}
  scenes = (
      video_data.get("scenes")
      if isinstance(video_data.get("scenes"), list)
      else []
  )
  if not scenes:
    raise ValueError(f"No scenes found inside {scenes_path}")

  channel = str(video_data.get("channel") or "Stitchline").strip()
  category = str(video_data.get("category") or "General RMG").strip()
  article_slug = str(video_data.get("article_slug") or article_dir.name).strip()

  # Extract web_image_url from video_scenes.json or blogger_post.json
  web_image_url = str(video_data.get("web_image_url") or "").strip()
  web_image_source_url = ""
  web_image_credit = "Web Source"

  blogger_json_path = article_dir / "blogger_post.json"
  if blogger_json_path.exists():
    try:
      b_data = json.loads(blogger_json_path.read_text(encoding="utf-8")) or {}
      web_obj = (
          b_data.get("web_image")
          if isinstance(b_data.get("web_image"), dict)
          else {}
      )
      if not web_image_url:
        web_image_url = str(
            web_obj.get("url") or b_data.get("web_image_url") or ""
        ).strip()
      web_image_source_url = str(
          web_obj.get("source_url") or b_data.get("web_image_source_url") or ""
      ).strip()
      web_image_credit = str(
          web_obj.get("credit") or b_data.get("web_image_credit") or "Web Source"
      ).strip()
    except Exception:
      pass

  assets_dir = article_dir / "assets"
  assets_dir.mkdir(parents=True, exist_ok=True)

  downloaded_web_img: Path | None = None
  if web_image_url:
    downloaded_web_img = _download_web_image(
        web_image_url, assets_dir / "web_source"
    )

  selected_engine = (
      engine.strip() or os.environ.get("IMAGE_GEN_ENGINE", "").strip().lower()
  )
  updated_scenes: list[dict] = []
  image_manifest_items: list[dict] = []

  for idx, raw_scene in enumerate(scenes, start=1):
    scene = dict(raw_scene) if isinstance(raw_scene, dict) else {}
    scene_num = int(scene.get("scene_number") or idx)
    stage = str(scene.get("stage") or "General").strip()
    heading = str(scene.get("heading") or f"Scene {scene_num}").strip()
    prompt = str(scene.get("visual_prompt") or "").strip()
    if not prompt:
      prompt = (
          f"Garment manufacturing visual for {heading} in {category}, clean"
          " editorial composition, no text overlay"
      )

    # Use valid web source image for Scene 1 if available; otherwise generate per visual_prompt
    if idx == 1 and downloaded_web_img and downloaded_web_img.exists():
      ext = downloaded_web_img.suffix or ".jpg"
      target_img = assets_dir / f"scene_{scene_num:02d}{ext}"
      shutil.copyfile(downloaded_web_img, target_img)
      source_type = "web_source_image"
      source_ref = web_image_url
    else:
      target_img = assets_dir / f"scene_{scene_num:02d}.png"
      _, source_type = _generate_scene_image(
          out_png=target_img,
          width=width,
          height=height,
          channel=channel,
          category=category,
          stage=stage,
          heading=heading,
          prompt=prompt,
          preferred_engine=selected_engine,
      )
      source_ref = prompt

    rel_img_path = str(target_img.relative_to(ROOT))
    scene["image_file"] = rel_img_path
    scene["image_source_type"] = source_type
    scene["image_source_ref"] = source_ref
    updated_scenes.append(scene)

    image_manifest_items.append({
        "scene_number": scene_num,
        "stage": stage,
        "heading": heading,
        "image_file": rel_img_path,
        "source_type": source_type,
        "source_ref": source_ref,
    })

  manifest = {
      "channel": channel,
      "site_name": str(video_data.get("site_name") or "RMG Basic"),
      "article_slug": article_slug,
      "category": category,
      "resolution": {"width": width, "height": height},
      "web_image": {
          "provided_url": web_image_url,
          "downloaded": bool(downloaded_web_img),
          "downloaded_file": (
              str(downloaded_web_img.relative_to(ROOT))
              if downloaded_web_img
              else ""
          ),
          "source_url": web_image_source_url,
          "credit": web_image_credit,
      },
      "total_images": len(image_manifest_items),
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "scenes": image_manifest_items,
  }

  manifest_path = article_dir / "image_manifest.json"
  manifest_path.write_text(
      json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
  )

  video_data["scenes"] = updated_scenes
  video_data["visuals"] = {
      "manifest_file": str(manifest_path.relative_to(ROOT)),
      "assets_dir": str(assets_dir.relative_to(ROOT)),
      "resolution": {"width": width, "height": height},
      "web_image_used": bool(downloaded_web_img),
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
        latest_meta["latest_image_manifest"] = str(
            manifest_path.relative_to(ROOT)
        )
        latest_meta["latest_web_image_used"] = bool(downloaded_web_img)
        LATEST_FILE.write_text(
            json.dumps(latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
      pass

  print(
      f"[Stitchline Visuals] Prepared {len(image_manifest_items)} scene images"
      f" in {assets_dir.relative_to(ROOT)} (web_image_used="
      f"{bool(downloaded_web_img)})"
  )
  return manifest


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Download valid web source image and generate scene visuals from"
          " visual_prompt."
      )
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional specific dist/articles/<slug> directory path.",
  )
  parser.add_argument(
      "--width",
      type=int,
      default=1080,
      help="Target image width in pixels (default: 1080).",
  )
  parser.add_argument(
      "--height",
      type=int,
      default=1920,
      help="Target image height in pixels (default: 1920).",
  )
  parser.add_argument(
      "--engine",
      type=str,
      default="",
      help=(
          "Preferred generator engine: openai, custom_url, pil, or ffmpeg."
      ),
  )
  args = parser.parse_args()

  generate_images_for_article(
      article_dir_arg=args.article_dir,
      width=args.width,
      height=args.height,
      engine=args.engine,
  )


if __name__ == "__main__":
  main()
