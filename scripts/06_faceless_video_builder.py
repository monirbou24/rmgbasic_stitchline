import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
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


def _resolve_existing_file(ref_path: str, article_dir: Path) -> Path | None:
  if not ref_path:
    return None
  p = Path(ref_path)
  candidates = [
      p,
      ROOT / p,
      article_dir / p,
      article_dir / "clips" / p.name,
      article_dir / "audio" / p.name,
      article_dir / "assets" / p.name,
  ]
  for c in candidates:
    if c.exists() and c.is_file() and c.stat().st_size > 0:
      return c
  return None


def _format_srt_timestamp(seconds: float) -> str:
  total_ms = max(0, int(round(seconds * 1000.0)))
  hours = total_ms // 3_600_000
  rem = total_ms % 3_600_000
  minutes = rem // 60_000
  rem = rem % 60_000
  secs = rem // 1000
  millis = rem % 1000
  return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap_subtitle_lines(
    text: str, max_chars_per_line: int = 34, max_lines: int = 2
) -> list[str]:
  cleaned = re.sub(r"\s+", " ", text).strip()
  if not cleaned:
    return []
  words = cleaned.split(" ")
  lines: list[str] = []
  cur = words[0]
  for w in words[1:]:
    if len(cur) + 1 + len(w) <= max_chars_per_line:
      cur += " " + w
    else:
      lines.append(cur)
      cur = w
  lines.append(cur)

  if len(lines) <= max_lines:
    return lines

  kept = lines[: max_lines - 1]
  tail = " ".join(lines[max_lines - 1 :])
  if len(tail) > max_chars_per_line:
    tail = tail[: max_chars_per_line - 3].rstrip() + "..."
  kept.append(tail)
  return kept


def _split_into_short_phrases(
    narration: str, max_words_per_cue: int = 10
) -> list[str]:
  cleaned = re.sub(r"\s+", " ", narration).strip()
  if not cleaned:
    return []

  # First split on sentence boundaries, then soft clause boundaries (, ; : – —)
  clauses = [
      c.strip()
      for c in re.split(r"(?<=[.!?])\s+|(?<=[,;:])\s+|\s+[–—-]\s+", cleaned)
      if c.strip()
  ]

  phrases: list[str] = []
  for clause in clauses:
    words = clause.split(" ")
    if len(words) <= max_words_per_cue:
      phrases.append(clause)
    else:
      for i in range(0, len(words), max_words_per_cue):
        chunk = " ".join(words[i : i + max_words_per_cue]).strip()
        if chunk:
          phrases.append(chunk)
  return phrases


def _chunk_narration_for_srt(
    narration: str, start_sec: float, end_sec: float
) -> list[tuple[float, float, str]]:
  duration = max(0.5, end_sec - start_sec)
  phrases = _split_into_short_phrases(narration, max_words_per_cue=10)
  if not phrases:
    return [(start_sec, end_sec, narration.strip())]

  weights = [max(1, len(p.split())) for p in phrases]
  total_w = sum(weights)

  cues: list[tuple[float, float, str]] = []
  cursor = start_sec
  for i, (phrase, w) in enumerate(zip(phrases, weights)):
    if i == len(phrases) - 1:
      seg_end = end_sec
    else:
      seg_dur = duration * (w / float(total_w))
      seg_end = min(end_sec, cursor + seg_dur)
    if seg_end > cursor + 0.15:
      wrapped = "\n".join(
          _wrap_subtitle_lines(phrase, max_chars_per_line=34, max_lines=2)
      )
      cues.append((round(cursor, 3), round(seg_end, 3), wrapped))
      cursor = seg_end

  if not cues:
    wrapped = "\n".join(
        _wrap_subtitle_lines(narration, max_chars_per_line=34, max_lines=2)
    )
    cues.append((round(start_sec, 3), round(end_sec, 3), wrapped))
  return cues


def build_srt_file(scenes: list[dict], srt_path: Path) -> int:
  srt_blocks: list[str] = []
  cue_idx = 1
  running_sec = 0.0

  for idx, scene in enumerate(scenes, start=1):
    timing = (
        scene.get("timing") if isinstance(scene.get("timing"), dict) else {}
    )
    start_val = timing.get("start_sec")
    end_val = timing.get("end_sec")
    spoken_val = timing.get("spoken_duration_sec")
    dur_val = timing.get("duration_sec")

    try:
      dur = float(dur_val) if dur_val is not None else 5.0
    except (TypeError, ValueError):
      dur = 5.0
    dur = max(1.0, dur)

    try:
      s_sec = float(start_val) if start_val is not None else running_sec
    except (TypeError, ValueError):
      s_sec = running_sec

    try:
      e_sec = float(end_val) if end_val is not None else (s_sec + dur)
    except (TypeError, ValueError):
      e_sec = s_sec + dur

    # Align subtitle end with spoken duration so captions don't linger into padding
    if spoken_val is not None:
      try:
        spoken_sec = float(spoken_val)
        if spoken_sec > 0.3:
          e_sec = min(e_sec, round(s_sec + spoken_sec, 3))
      except (TypeError, ValueError):
        pass

    running_sec = max(running_sec, float(end_val) if end_val is not None else e_sec)

    narration = str(
        scene.get("narration_en") or scene.get("heading") or f"Scene {idx}"
    ).strip()

    for c_start, c_end, c_text in _chunk_narration_for_srt(
        narration, s_sec, e_sec
    ):
      if not c_text:
        continue
      ts_line = (
          f"{_format_srt_timestamp(c_start)} --> {_format_srt_timestamp(c_end)}"
      )
      srt_blocks.append(f"{cue_idx}\n{ts_line}\n{c_text}\n")
      cue_idx += 1

  srt_path.write_text("\n".join(srt_blocks).strip() + "\n", encoding="utf-8")
  return cue_idx - 1


def _escape_ffmpeg_subtitles_path(srt_path: Path) -> str:
  resolved = str(srt_path.resolve()).replace("\\", "/")
  resolved = resolved.replace(":", "\\:").replace("'", "\\'")
  return resolved


def _render_final_video_ffmpeg(
    ffmpeg_bin: str,
    scene_items: list[dict],
    srt_path: Path,
    out_mp4: Path,
    width: int,
    height: int,
    fps: int,
    burn_subtitles: bool = True,
) -> tuple[bool, str]:
  work_dir = out_mp4.parent / "_render_work"
  work_dir.mkdir(parents=True, exist_ok=True)
  normalized_clips: list[Path] = []
  audio_clips: list[Path] = []

  try:
    for i, item in enumerate(scene_items, start=1):
      dur = float(item["duration_sec"])
      clip_file: Path | None = item["clip_file"]
      img_file: Path | None = item["image_file"]
      aud_file: Path | None = item["audio_file"]

      norm_clip = work_dir / f"norm_{i:02d}.mp4"
      if clip_file is not None:
        cmd_v = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(clip_file),
            "-t",
            f"{dur:.3f}",
            "-vf",
            (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps}"
            ),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            os.environ.get("FFMPEG_PRESET", "fast").strip() or "fast",
            "-crf",
            os.environ.get("FFMPEG_CRF", "23").strip() or "23",
            "-an",
            str(norm_clip),
        ]
      elif img_file is not None:
        cmd_v = [
            ffmpeg_bin,
            "-y",
            "-loop",
            "1",
            "-i",
            str(img_file),
            "-t",
            f"{dur:.3f}",
            "-vf",
            (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps}"
            ),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            os.environ.get("FFMPEG_PRESET", "fast").strip() or "fast",
            "-crf",
            os.environ.get("FFMPEG_CRF", "23").strip() or "23",
            "-an",
            str(norm_clip),
        ]
      else:
        cmd_v = [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=#121a26:s={width}x{height}:r={fps}:d={dur:.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "fast",
            str(norm_clip),
        ]

      p_v = subprocess.run(cmd_v, capture_output=True, text=True, timeout=180)
      if p_v.returncode != 0 or not norm_clip.exists():
        return False, "failed_normalizing_scene_clip"
      normalized_clips.append(norm_clip)

      norm_aud = work_dir / f"aud_{i:02d}.aac"
      if aud_file is not None:
        cmd_a = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(aud_file),
            "-af",
            f"apad=whole_dur={dur:.3f}",
            "-t",
            f"{dur:.3f}",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "192k",
            str(norm_aud),
        ]
      else:
        cmd_a = [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=44100:cl=stereo:d={dur:.3f}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(norm_aud),
        ]

      p_a = subprocess.run(cmd_a, capture_output=True, text=True, timeout=120)
      if p_a.returncode != 0 or not norm_aud.exists():
        return False, "failed_normalizing_scene_audio"
      audio_clips.append(norm_aud)

    video_list_txt = work_dir / "videos.txt"
    audio_list_txt = work_dir / "audios.txt"
    video_list_txt.write_text(
        "\n".join(f"file '{c.resolve().as_posix()}'" for c in normalized_clips)
        + "\n",
        encoding="utf-8",
    )
    audio_list_txt.write_text(
        "\n".join(f"file '{a.resolve().as_posix()}'" for a in audio_clips)
        + "\n",
        encoding="utf-8",
    )

    merged_raw = work_dir / "merged_raw.mp4"
    cmd_merge = [
        ffmpeg_bin,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(video_list_txt),
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(audio_list_txt),
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(merged_raw),
    ]
    p_m = subprocess.run(cmd_merge, capture_output=True, text=True, timeout=180)
    if p_m.returncode != 0 or not merged_raw.exists():
      return False, "failed_concatenating_video_and_audio"

    if burn_subtitles and srt_path.exists() and srt_path.stat().st_size > 0:
      escaped_srt = _escape_ffmpeg_subtitles_path(srt_path)
      force_style = (
          "FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
          "BackColour=&H88000000,BorderStyle=3,Outline=1,Shadow=0,MarginV=140"
      )
      cmd_sub = [
          ffmpeg_bin,
          "-y",
          "-i",
          str(merged_raw),
          "-vf",
          f"subtitles='{escaped_srt}':force_style='{force_style}'",
          "-c:v",
          "libx264",
          "-pix_fmt",
          "yuv420p",
          "-preset",
          os.environ.get("FFMPEG_PRESET", "fast").strip() or "fast",
          "-crf",
          os.environ.get("FFMPEG_CRF", "23").strip() or "23",
          "-c:a",
          "copy",
          "-movflags",
          "+faststart",
          str(out_mp4),
      ]
      p_s = subprocess.run(cmd_sub, capture_output=True, text=True, timeout=240)
      if (
          p_s.returncode == 0
          and out_mp4.exists()
          and out_mp4.stat().st_size > 0
      ):
        return True, "ffmpeg_concat_with_burned_subtitles"

    shutil.copyfile(merged_raw, out_mp4)
    return (
        out_mp4.exists() and out_mp4.stat().st_size > 0,
        "ffmpeg_concat_without_burn",
    )
  finally:
    shutil.rmtree(work_dir, ignore_errors=True)


def build_final_video_for_article(
    article_dir_arg: str = "",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    burn_subtitles: bool = True,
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
  site_name = str(video_data.get("site_name") or "RMG Basic").strip()
  article_slug = str(video_data.get("article_slug") or article_dir.name).strip()

  srt_path = article_dir / "subtitles.srt"
  cue_count = build_srt_file(scenes, srt_path)

  scene_items: list[dict] = []
  total_duration_sec = 0.0

  for idx, raw_scene in enumerate(scenes, start=1):
    scene = dict(raw_scene) if isinstance(raw_scene, dict) else {}
    timing = (
        scene.get("timing") if isinstance(scene.get("timing"), dict) else {}
    )
    dur_val = timing.get("duration_sec") or scene.get("clip_duration_sec")
    try:
      dur = float(dur_val) if dur_val is not None else 5.0
    except (TypeError, ValueError):
      dur = 5.0
    dur = round(max(1.5, dur), 3)
    total_duration_sec = round(total_duration_sec + dur, 3)

    clip_file = _resolve_existing_file(
        str(scene.get("clip_file") or ""), article_dir
    )
    image_file = _resolve_existing_file(
        str(scene.get("image_file") or ""), article_dir
    )
    audio_file = _resolve_existing_file(
        str(scene.get("audio_file") or ""), article_dir
    )

    scene_items.append({
        "scene_number": int(scene.get("scene_number") or idx),
        "duration_sec": dur,
        "clip_file": clip_file,
        "image_file": image_file,
        "audio_file": audio_file,
    })

  out_mp4 = article_dir / "final_video.mp4"
  ffmpeg_bin = shutil.which("ffmpeg")

  if ffmpeg_bin:
    ok, render_engine = _render_final_video_ffmpeg(
        ffmpeg_bin=ffmpeg_bin,
        scene_items=scene_items,
        srt_path=srt_path,
        out_mp4=out_mp4,
        width=width,
        height=height,
        fps=fps,
        burn_subtitles=burn_subtitles,
    )
    if not ok:
      out_mp4.write_bytes(b"")
      render_engine = "ffmpeg_render_failed_placeholder"
  else:
    out_mp4.write_bytes(b"")
    render_engine = "ffmpeg_missing_placeholder"

  file_size_bytes = out_mp4.stat().st_size if out_mp4.exists() else 0

  manifest = {
      "channel": channel,
      "site_name": site_name,
      "article_slug": article_slug,
      "final_video_file": str(out_mp4.relative_to(ROOT)),
      "subtitles_file": str(srt_path.relative_to(ROOT)),
      "subtitle_cues": cue_count,
      "render_engine": render_engine,
      "video_ready": file_size_bytes > 0,
      "file_size_bytes": file_size_bytes,
      "resolution": {"width": width, "height": height},
      "fps": fps,
      "scene_count": len(scene_items),
      "total_duration_sec": total_duration_sec,
      "rendered_at_utc": datetime.now(timezone.utc).isoformat(),
  }

  manifest_path = article_dir / "render_manifest.json"
  manifest_path.write_text(
      json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
  )

  video_data["final_video"] = {
      "video_file": str(out_mp4.relative_to(ROOT)),
      "subtitles_file": str(srt_path.relative_to(ROOT)),
      "manifest_file": str(manifest_path.relative_to(ROOT)),
      "render_engine": render_engine,
      "video_ready": file_size_bytes > 0,
      "total_duration_sec": total_duration_sec,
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
        latest_meta["latest_final_video"] = str(out_mp4.relative_to(ROOT))
        latest_meta["latest_subtitles_file"] = str(srt_path.relative_to(ROOT))
        latest_meta["latest_video_ready"] = file_size_bytes > 0
        LATEST_FILE.write_text(
            json.dumps(latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
      pass

  print(
      f"[Stitchline Video] Rendered {out_mp4.relative_to(ROOT)}"
      f" (ready={file_size_bytes > 0}, cues={cue_count},"
      f" duration={total_duration_sec}s)"
  )
  return manifest


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Combine scene clips, voiceover audio, and subtitles into"
          " final_video.mp4."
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
      help="Output video width in pixels (default: 1080).",
  )
  parser.add_argument(
      "--height",
      type=int,
      default=1920,
      help="Output video height in pixels (default: 1920).",
  )
  parser.add_argument(
      "--fps",
      type=int,
      default=30,
      help="Frames per second (default: 30).",
  )
  parser.add_argument(
      "--no-subtitles",
      action="store_true",
      help="Generate subtitles.srt without burning captions onto video.",
  )
  args = parser.parse_args()

  build_final_video_for_article(
      article_dir_arg=args.article_dir,
      width=args.width,
      height=args.height,
      fps=args.fps,
      burn_subtitles=not args.no_subtitles,
  )


if __name__ == "__main__":
  main()
