import argparse
import asyncio
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import wave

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


def _estimate_duration_from_text(text: str, wpm: float = 145.0) -> float:
  words = [w for w in text.strip().split() if w]
  if not words:
    return 3.0
  minutes = len(words) / max(wpm, 80.0)
  return round(max(2.5, minutes * 60.0), 3)


def _probe_audio_duration(audio_path: Path) -> float | None:
  if not audio_path.exists() or audio_path.stat().st_size == 0:
    return None

  if audio_path.suffix.lower() == ".wav":
    try:
      with wave.open(str(audio_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        if rate > 0:
          return round(frames / float(rate), 3)
    except Exception:
      pass

  # Try mutagen if installed
  try:
    from mutagen import File as MutagenFile  # type: ignore

    audio_obj = MutagenFile(str(audio_path))
    if audio_obj and getattr(audio_obj, "info", None):
      length = getattr(audio_obj.info, "length", None)
      if length and float(length) > 0:
        return round(float(length), 3)
  except Exception:
    pass

  # Try ffprobe if available
  ffprobe_bin = shutil.which("ffprobe")
  if ffprobe_bin:
    try:
      cmd = [
          ffprobe_bin,
          "-v",
          "error",
          "-show_entries",
          "format=duration",
          "-of",
          "default=noprint_wrappers=1:nokey=1",
          str(audio_path),
      ]
      proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
      if proc.returncode == 0 and proc.stdout.strip():
        val = float(proc.stdout.strip())
        if val > 0:
          return round(val, 3)
    except Exception:
      pass

  return None


async def _synth_edge_tts(text: str, voice: str, out_mp3: Path) -> bool:
  try:
    import edge_tts  # type: ignore

    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(str(out_mp3))
    return out_mp3.exists() and out_mp3.stat().st_size > 0
  except Exception:
    return False


def _synth_gtts(text: str, lang: str, out_mp3: Path) -> bool:
  try:
    from gtts import gTTS  # type: ignore

    tts = gTTS(text=text, lang=lang)
    tts.save(str(out_mp3))
    return out_mp3.exists() and out_mp3.stat().st_size > 0
  except Exception:
    return False


def _synth_pyttsx3(text: str, out_wav: Path) -> bool:
  try:
    import pyttsx3  # type: ignore

    engine = pyttsx3.init()
    engine.save_to_file(text, str(out_wav))
    engine.runAndWait()
    return out_wav.exists() and out_wav.stat().st_size > 0
  except Exception:
    return False


def _synth_silent_wav(duration_sec: float, out_wav: Path, sample_rate: int = 24000) -> bool:
  try:
    num_frames = max(1, int(math.ceil(duration_sec * sample_rate)))
    with wave.open(str(out_wav), "wb") as wf:
      wf.setnchannels(1)
      wf.setsampwidth(2)
      wf.setframerate(sample_rate)
      wf.writeframes(b"\x00\x00" * num_frames)
    return out_wav.exists() and out_wav.stat().st_size > 0
  except Exception:
    return False


def _synthesize_scene_audio(
    text: str,
    scene_audio_base: Path,
    voice: str,
    preferred_engine: str,
    fallback_duration_sec: float,
) -> tuple[Path, str]:
  engines_order = (
      [preferred_engine, "edge_tts", "gtts", "pyttsx3", "silent_wav"]
      if preferred_engine
      else ["edge_tts", "gtts", "pyttsx3", "silent_wav"]
  )
  # Deduplicate preserving order
  seen: list[str] = []
  for eng in engines_order:
    if eng and eng not in seen:
      seen.append(eng)

  for eng in seen:
    if eng == "edge_tts":
      target = scene_audio_base.with_suffix(".mp3")
      if asyncio.run(_synth_edge_tts(text, voice, target)):
        return target, "edge_tts"
    elif eng == "gtts":
      target = scene_audio_base.with_suffix(".mp3")
      if _synth_gtts(text, "en", target):
        return target, "gtts"
    elif eng == "pyttsx3":
      target = scene_audio_base.with_suffix(".wav")
      if _synth_pyttsx3(text, target):
        return target, "pyttsx3"
    elif eng == "silent_wav":
      target = scene_audio_base.with_suffix(".wav")
      if _synth_silent_wav(fallback_duration_sec, target):
        return target, "silent_wav"

  raise RuntimeError("Failed to generate scene audio using any available backend.")


def generate_voiceover_for_article(
    article_dir_arg: str = "",
    voice: str = "",
    engine: str = "",
    pad_sec: float = 0.25,
) -> dict:
  article_dir = _resolve_target_dir(article_dir_arg)
  scenes_path = article_dir / "video_scenes.json"
  if not scenes_path.exists():
    raise FileNotFoundError(
        f"video_scenes.json not found in {article_dir}. Run 01_prepare_article.py first."
    )

  video_data = json.loads(scenes_path.read_text(encoding="utf-8")) or {}
  scenes = video_data.get("scenes") if isinstance(video_data.get("scenes"), list) else []
  if not scenes:
    raise ValueError(f"No scenes found inside {scenes_path}")

  selected_voice = (
      voice.strip()
      or os.environ.get("TTS_VOICE", "en-US-AndrewNeural").strip()
  )
  selected_engine = (
      engine.strip() or os.environ.get("TTS_ENGINE", "").strip().lower()
  )

  audio_dir = article_dir / "audio"
  audio_dir.mkdir(parents=True, exist_ok=True)

  current_cursor_sec = 0.0
  timing_entries: list[dict] = []
  updated_scenes: list[dict] = []

  for idx, raw_scene in enumerate(scenes, start=1):
    scene = dict(raw_scene) if isinstance(raw_scene, dict) else {}
    scene_num = int(scene.get("scene_number") or idx)
    heading = str(scene.get("heading") or f"Scene {scene_num}").strip()
    stage = str(scene.get("stage") or "General").strip()
    narration_en = str(scene.get("narration_en") or "").strip()

    if not narration_en:
      narration_en = f"Section on {heading}."

    estimated_sec = _estimate_duration_from_text(narration_en)
    base_file = audio_dir / f"scene_{scene_num:02d}"
    audio_file, used_engine = _synthesize_scene_audio(
        text=narration_en,
        scene_audio_base=base_file,
        voice=selected_voice,
        preferred_engine=selected_engine,
        fallback_duration_sec=estimated_sec,
    )

    measured_sec = _probe_audio_duration(audio_file)
    spoken_sec = measured_sec if (measured_sec and measured_sec > 0) else estimated_sec
    total_scene_sec = round(spoken_sec + max(0.0, pad_sec), 3)

    start_sec = round(current_cursor_sec, 3)
    end_sec = round(start_sec + total_scene_sec, 3)
    current_cursor_sec = end_sec

    rel_audio_path = str(audio_file.relative_to(ROOT))
    word_count = len([w for w in narration_en.split() if w])

    scene["audio_file"] = rel_audio_path
    scene["tts_engine"] = used_engine
    scene["voice"] = selected_voice
    scene["word_count"] = word_count
    scene["timing"] = {
        "start_sec": start_sec,
        "end_sec": end_sec,
        "spoken_duration_sec": spoken_sec,
        "padding_sec": round(max(0.0, pad_sec), 3),
        "duration_sec": total_scene_sec,
    }
    updated_scenes.append(scene)

    timing_entries.append({
        "scene_number": scene_num,
        "stage": stage,
        "heading": heading,
        "audio_file": rel_audio_path,
        "tts_engine": used_engine,
        "word_count": word_count,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "spoken_duration_sec": spoken_sec,
        "duration_sec": total_scene_sec,
    })

  total_duration_sec = round(current_cursor_sec, 3)
  manifest = {
      "channel": str(video_data.get("channel") or "Stitchline"),
      "site_name": str(video_data.get("site_name") or "RMG Basic"),
      "article_slug": str(video_data.get("article_slug") or article_dir.name),
      "youtube_title": str(video_data.get("youtube_title") or ""),
      "voice": selected_voice,
      "scene_count": len(timing_entries),
      "total_duration_sec": total_duration_sec,
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "scenes": timing_entries,
  }

  manifest_path = article_dir / "voiceover_manifest.json"
  manifest_path.write_text(
      json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
  )

  video_data["scenes"] = updated_scenes
  video_data["voiceover"] = {
      "manifest_file": str(manifest_path.relative_to(ROOT)),
      "voice": selected_voice,
      "total_duration_sec": total_duration_sec,
      "scene_count": len(updated_scenes),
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
        latest_meta["latest_voiceover_manifest"] = str(
            manifest_path.relative_to(ROOT)
        )
        latest_meta["latest_video_duration_sec"] = total_duration_sec
        LATEST_FILE.write_text(
            json.dumps(latest_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
      pass

  print(
      f"[Stitchline Voiceover] Generated {len(timing_entries)} scene audio files"
      f" (~{total_duration_sec}s total) in {article_dir.relative_to(ROOT)}/audio"
  )
  return manifest


def main() -> None:
  parser = argparse.ArgumentParser(
      description=(
          "Generate English scene voiceovers and timing manifest from"
          " video_scenes.json."
      )
  )
  parser.add_argument(
      "--article-dir",
      type=str,
      default="",
      help="Optional specific dist/articles/<slug> directory path.",
  )
  parser.add_argument(
      "--voice",
      type=str,
      default="",
      help="TTS voice name (default: en-US-AndrewNeural via TTS_VOICE).",
  )
  parser.add_argument(
      "--engine",
      type=str,
      default="",
      help="Preferred engine: edge_tts, gtts, pyttsx3, or silent_wav.",
  )
  parser.add_argument(
      "--pad-sec",
      type=float,
      default=0.25,
      help="Pause/padding seconds added after each scene audio (default: 0.25).",
  )
  args = parser.parse_args()

  generate_voiceover_for_article(
      article_dir_arg=args.article_dir,
      voice=args.voice,
      engine=args.engine,
      pad_sec=args.pad_sec,
  )


if __name__ == "__main__":
  main()
