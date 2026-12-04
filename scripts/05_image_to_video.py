import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
DIST_ARTICLES_DIR = ROOT / "dist" / "articles"
LATEST_FILE = DIST_ARTICLES_DIR / "latest.json"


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


def _resolve_image_path(image_ref: str, article_dir: Path) -> Path:
  p = Path(image_ref)
  if p.is_absolute() and p.exists():
    return p
  if (ROOT / p).exists():
    return ROOT / p
  if (article_dir / p).exists():
    return article_dir / p
  if (article_dir / "assets" / p.name).exists():
    return article_dir / "assets" / p.name
  raise FileNotFoundError(f"Scene image file not found: {image_ref}")


def _build_motion_filter(
    width: int, height: int, duration_sec: float, fps: int, mode: str
) -> str:
  total_frames = max(int(round(duration_sec * fps)), fps)
  # Scale slightly larger than target resolution first so zoom/pan never exposes black edges
  upscale_w = int(round(width * 1.25))
  upscale_h = int(round(height * 1.25))

  base_prep = (
      f"scale={upscale_w}:{upscale_h}:force_original_aspect_ratio=increase,"
      f"crop={upscale_w}:{upscale_h},setsar=1"
  )

  if mode == "static":
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},setsar=1,fps={fps}"
    )

  if mode == "zoom_out":
    z_expr = f"if(eq(on,1),1.15,max(1.0,zoom-0.0008))"
    x_expr = f"(iw-iw/zoom)/2"
    y_expr = f"(ih-ih/zoom)/2"
  elif mode == "pan_right":
    z_expr = "1.12"
    x_expr = f"min(iw-iw/zoom, (iw-iw/zoom)*(on/{total_frames}))"
    y_expr = "(ih-ih/zoom)/2"
  else:
    # Default: gentle zoom_in (Ken Burns)
    z_expr = f"min(zoom+0.0008,1.16)"
    x_expr = "(iw-iw/zoom)/2"
    y_expr = "(ih-ih/zoom)/2"

  return (
      f"{base_prep},"
      f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={total_frames}:s={width}x{height}:fps={fps},"
      f"format=yuv420p"
  )


def _render_clip_with_ffmpeg(
    ffmpeg_bin: str,
    image_path: Path,
    out_mp4: Path,
    duration_sec: float,
    width: int,
    height: int,
    fps: int,
    motion_mode: str,
) -> bool:
  vf = _build_motion_filter(width, height, duration_sec, fps, motion_mode)
  cmd = [
      ffmpeg_bin,
      "-y",
      "-loop",
      "1",
      "-i",
      str(image_path),
      "-vf",
      vf,
      "-t",
      f"{duration_sec:.3f}",
      "-c:v",
      "libx264",
      "-pix_fmt",
      "yuv420p",
      "-preset",
      os.environ.get("FFMPEG_PRESET", "fast").strip() or "fast",
      "-crf",
      os.environ.get("FFMPEG_CRF", "23").strip() or "23",
      "-movflags",
      "+faststart",
      str(out_mp4),
  ]
  try:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    return (
        proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0
    )
  except Exception:
    return False


def generate_motion_clips_for_article(
    article_dir_arg: str = "",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    default_duration_sec: float = 5.0,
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
  if not scenes:
    raise ValueError(f"No scenes found inside {scenes_path}")

  channel = str(video_data.get("channel") or "Stitchline").strip()
  article_slug = str(video_data.get("article_slug") or article_dir.name).strip()

  clips_dir = article_dir / "clips"
  clips_dir.mkdir(parents=True, exist_ok=True)

  ffmpeg_bin = shutil.which("ffmpeg")
  motion_modes = ["zoom_in", "pan_right", "zoom_out"]

  updated_scenes: list[dict] = []
  clip_entries: list[dict] = []
  total_clip_duration_sec = 0.0

  for idx, raw_scene in enumerate(scenes, start=1):
    scene = dict(raw_scene) if isinstance(raw_scene, dict) else {}
    scene_num = int(scene.get("scene_number") or idx)
    stage = str(scene.get("stage") or "General").strip()
    heading = str(scene.get("heading") or f"Scene {scene_num}").strip()

    image_ref = str(scene.get("image_file") or "").strip()
    if not image_ref:
      raise ValueError(
          f"Scene {scene_num} has no image_file. Run 04_image_generator.py first."
      )

    img_path = _resolve_image_path(image_ref, article_dir)

    timing = (
        scene.get("timing") if isinstance(scene.get("timing"), dict) else {}
    )
    dur_val = timing.get("duration_sec")
    try:
      scene_duration = float(dur_val) if dur_val is not None else default_duration_sec
    except (TypeError, ValueError):
      scene_duration = default_duration_sec
    scene_duration = round(max(1.5, scene_duration), 3)

    mode = motion_modes[(idx - 1) % len(motion_modes)]
    out_clip = clips_dir / f"scene_{scene_num:02d}.mp4"

    if ffmpeg_bin and _render_clip_with_ffmpeg(
        ffmpeg_bin=ffmpeg_bin,
        image_path=img_path,
        out_mp4=out_clip,
        duration_sec=scene_duration,
        width=width,
        height=height,
        fps=fps,
        motion_mode=mode,
    ):
      clip_engine = f"ffmpeg_{mode}"
    else:
      # Fallback placeholder if ffmpeg is unavailable
      clip_engine = "image_reference_fallback"
      out_clip.write_bytes(b"")

    rel_clip_path = str(out_clip.relative_to(ROOT))
    total_clip_duration_sec = round(total_clip_duration_sec + scene_duration, 3)

    scene["clip_file"] = rel_clip_path
    scene["motion_mode"] = mode
    scene["clip_engine"] = clip_engine
    scene["clip_duration_sec"] = scene_duration
    updated_scenes.append(scene)

    clip_entries.append({
        "scene_number": scene_num,
        "stage": stage,
        "heading": heading,
        "source_image": str(img_path.relative_to(ROOT))
        if img_path.is_relative_to(ROOT)
        else str(img_path),
        "clip_file": rel_clip_path,
        "motion_mode": mode,
        "clip_engine": clip_engine,
        "duration_sec": scene_duration,
    })

  manifest = {
      "channel": channel,
      "site_name": str(video_data.get("site_name") or "RMG Basic"),
      "article_slug": article_slug,
      "ffmpeg_available": bool(ffmpeg_bin),
      "resolution": {"width": width, "height": height},
      "fps": fps,
      "clip_count": len(clip_entries),
      "total_clip_duration_sec": total_clip_duration_sec,
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "clips": clip_entries,
  }

  manifest_path = article_dir / "clips_manifest.json"
  manifest_path.write_text(
      json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
  )

  video_data["scenes"] = updated_scenes
  video_data["motion_clips"] = {
      "manifest_file": str(manifest_path.relative_to(ROOT)),
      "clips_dir": str(clips_dir.relative_to(ROOT)),
      "clip_count": len(clip_entries),
      "total_clip_duration_sec": total_clip_duration_sec,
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
        latest_meta["latest_clips_manifest"] = str(
            manifest_path.relative_to(ROOT)
        )
        LATEST_FILE.write_text(
            json.dumps(latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
      pass

  print(
      f"[Stitchline Motion] Generated {len(clip_entries)} motion clips"
      f" (~{total_clip_duration_sec}s) in {clips_dir.relative_to(ROOT)}"
  )
  return manifest


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Create scene motion video clips from static scene images and"
          " timing."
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
      help="Output clip width in pixels (default: 1080).",
  )
  parser.add_argument(
      "--height",
      type=int,
      default=1920,
      help="Output clip height in pixels (default: 1920).",
  )
  parser.add_argument(
      "--fps",
      type=int,
      default=30,
      help="Frames per second (default: 30).",
  )
  parser.add_argument(
      "--default-duration",
      type=float,
      default=5.0,
      help="Fallback duration in seconds when scene timing is missing.",
  )
  args = parser.parse_args()

  generate_motion_clips_for_article(
      article_dir_arg=args.article_dir,
      width=args.width,
      height=args.height,
      fps=args.fps,
      default_duration_sec=args.default_duration,
  )


if __name__ == "__main__":
  main()
